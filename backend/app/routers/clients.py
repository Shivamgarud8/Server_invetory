"""Clients (customer workspaces), their domains, templates and architecture diagrams."""

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, status
import ipaddress

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import monitoring
from ..audit import audit, diff
from ..db import get_db
from ..deps import Principal, require
from ..models import (
    AppSetting,
    Application,
    ApplicationVersion,
    ArchitectureLayout,
    Client,
    ClientServer,
    Credential,
    Database,
    Domain,
    Server,
    ServerNetwork,
    ServerSpec,
    ServiceDependency,
)
from ..schemas import ARCH_TYPES, SERVICE_TYPES, ClientIn, ClientOut, DomainIn, DomainOut
from .common import get_env, like, scope
from ..architecture import build_graph
from .infrastructure import _db_scope, _domain_scope, _domain_visible
from .servers import build_networks, get_role_types

router = APIRouter(prefix="/api", tags=["clients"])

_CLIENT_FIELDS = ["name", "code", "description", "architecture_type", "environment_id", "color", "contact", "notes",
                  "runbook", "backup_policy", "recovery_plan", "grafana_url"]


def client_server_ids(client_id: int):
    return select(ClientServer.server_id).where(ClientServer.client_id == client_id)


def _get_client(db: Session, client_id: int) -> Client:
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    return c


def _client_out(db: Session, p: Principal, c: Client) -> ClientOut:
    o = ClientOut.model_validate(c)
    servers = list(db.scalars(scope(select(Server), Server.environment_id, p.env_ids())
                              .where(Server.id.in_(client_server_ids(c.id)))).unique())
    o.server_count = len(servers)
    o.shared_server_count = sum(1 for s in servers if s.shared)
    o.environments = sorted({s.environment.name for s in servers})
    health: dict[str, int] = defaultdict(int)
    for s in servers:
        health[s.health_status] += 1
    o.health = dict(health)
    inst = scope(select(ApplicationVersion), ApplicationVersion.environment_id, p.env_ids()).where(
        ApplicationVersion.client_id == c.id)
    o.service_count = db.scalar(select(func.count()).select_from(inst.subquery())) or 0
    o.applications = sorted(set(db.scalars(
        scope(select(Application.name).join(ApplicationVersion, ApplicationVersion.application_id == Application.id),
              ApplicationVersion.environment_id, p.env_ids())
        .where(ApplicationVersion.client_id == c.id))))
    dbs = _db_scope(p, select(Database.id)).where(Database.client_id == c.id)
    o.database_count = db.scalar(select(func.count()).select_from(dbs.subquery())) or 0
    o.domain_count = db.scalar(
        _domain_scope(p, select(func.count()).select_from(Domain)).where(Domain.client_id == c.id)) or 0
    o.credential_count = db.scalar(
        scope(select(func.count()).select_from(Credential), Credential.environment_id, p.env_ids())
        .where(Credential.client_id == c.id)) or 0
    return o


# ---------------------------------------------------------------- clients CRUD


@router.get("/clients", response_model=list[ClientOut])
def list_clients(q: str | None = None, db: Session = Depends(get_db), p: Principal = Depends(require("clients.view"))):
    stmt = select(Client).order_by(Client.name)
    if q:
        stmt = stmt.where(Client.name.ilike(like(q.strip())))
    return [_client_out(db, p, c) for c in db.scalars(stmt)]


@router.get("/clients/{client_id}", response_model=ClientOut)
def get_client(client_id: int, db: Session = Depends(get_db), p: Principal = Depends(require("clients.view"))):
    return _client_out(db, p, _get_client(db, client_id))


@router.post("/clients", response_model=ClientOut, status_code=201)
def create_client(body: ClientIn, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.create"))):
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    c = Client(**body.model_dump())
    c.name = c.name.strip()
    db.add(c)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A client with this name already exists")
    audit(db, request, "CLIENT_CREATED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name)
    db.commit()
    return _client_out(db, p, c)


@router.put("/clients/{client_id}", response_model=ClientOut)
def update_client(client_id: int, body: ClientIn, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.update"))):
    c = _get_client(db, client_id)
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    before = {f: getattr(c, f) for f in _CLIENT_FIELDS}
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    c.name = c.name.strip()
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A client with this name already exists")
    changes = diff(before, {f: getattr(c, f) for f in _CLIENT_FIELDS})
    if changes:
        audit(db, request, "CLIENT_UPDATED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
              details=changes)
    db.commit()
    return _client_out(db, p, c)


@router.delete("/clients/{client_id}", status_code=204)
def delete_client(client_id: int, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.delete"))):
    c = _get_client(db, client_id)
    audit(db, request, "CLIENT_DELETED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"note": "servers, domains and credentials were kept and unlinked"})
    db.delete(c)
    db.commit()


# ---------------------------------------------------------------- domains


def _domain_q(p: Principal, client_id: int | None, q: str | None):
    stmt = _domain_scope(p, select(Domain).order_by(Domain.name))
    if client_id:
        stmt = stmt.where(Domain.client_id == client_id)
    if q:
        stmt = stmt.where(Domain.name.ilike(like(q.strip())))
    return stmt


def _apply_domain(db: Session, p: Principal, d: Domain, body: DomainIn) -> None:
    if body.client_id is not None:
        _get_client(db, body.client_id)
    if body.environment_id is not None:
        get_env(db, body.environment_id)
        p.require_env(body.environment_id)
    srv = None
    if body.server_id is not None:
        srv = db.get(Server, body.server_id)
        if not srv or not p.can_env(srv.environment_id):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
    renamed = d.name != body.name
    rescheme = (d.scheme or monitoring.SCHEME_HTTPS) != body.scheme
    interval_changed = d.check_interval_min != body.check_interval_min
    for k, v in body.model_dump().items():
        if k == "monitor_name":
            continue
        if k == "ssl_expires_at" and not renamed and d.ssl_checked_at and d.ssl_issuer:
            continue  # a checked certificate's date is authoritative; the hand-typed one only fills the gap
        setattr(d, k, v)
    if body.monitor_name:
        d.monitor_name = body.monitor_name
    elif not monitoring.is_auto_monitor_name(d.monitor_name):  # no name given: the next "Domain N"
        d.monitor_name = monitoring.next_monitor_name(db)
    if renamed or rescheme:  # another host or protocol: forget the old results, check it on the next scheduler tick
        for f in ("ssl_issuer", "ssl_subject", "ssl_valid_from", "ssl_error", "ssl_checked_at", "https_ok",
                  "dns_ok", "resolved_ip", "http_status", "latency_ms"):
            setattr(d, f, None)
        d.ssl_status = "unknown"
    if renamed or rescheme or interval_changed:
        d.next_check_at = None  # due now: the scheduler picks it up on its next tick (new domains too)
    if srv is not None:
        if d.client_id is None and len(srv.client_links) == 1:  # a dedicated server tells us the client
            d.client_id = srv.client_links[0].client_id
        d.environment_id = d.environment_id or srv.environment_id
        if not d.target:
            pub = next((n for n in srv.networks if n.ip_type == "public"), None)
            d.target = str(pub.ip_address).split("/")[0] if pub else srv.primary_ip


@router.get("/domains", response_model=list[DomainOut])
def list_domains(client_id: int | None = None, q: str | None = None, db: Session = Depends(get_db),
                 p: Principal = Depends(require("clients.view"))):
    return list(db.scalars(_domain_q(p, client_id, q)))


@router.post("/domains", response_model=DomainOut, status_code=201)
def create_domain(body: DomainIn, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.create"))):
    d = Domain()
    _apply_domain(db, p, d, body)
    db.add(d)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This domain already exists")
    audit(db, request, "DOMAIN_CREATED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name)
    db.commit()
    db.refresh(d)
    return d


@router.put("/domains/{domain_id}", response_model=DomainOut)
def update_domain(domain_id: int, body: DomainIn, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.update"))):
    d = db.get(Domain, domain_id)
    if not d or not _domain_visible(p, d):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Domain not found")
    _apply_domain(db, p, d, body)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This domain already exists")
    audit(db, request, "DOMAIN_UPDATED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name)
    db.commit()
    db.refresh(d)
    return d


@router.delete("/domains/{domain_id}", status_code=204)
def delete_domain(domain_id: int, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.delete"))):
    d = db.get(Domain, domain_id)
    if not d or not _domain_visible(p, d):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Domain not found")
    audit(db, request, "DOMAIN_DELETED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name)
    db.delete(d)
    db.commit()


# ---------------------------------------------------------------- templates


class TemplateServer(BaseModel):
    """One server row of the wizard: a saved server (server_id) that is linked, or a new one that is created."""

    server_id: int | None = None
    name: str | None = Field(default=None, max_length=128)
    roles: list[str] = []
    environment_id: int | None = None
    private_ip: str | None = None
    public_ip: str | None = None
    vpn_ip: str | None = None
    ssh_user: str | None = None
    # Nginx usage for this client: dedicated | shared; None = automatic
    usage: str | None = Field(default=None, pattern=r"^(dedicated|shared)$")

    @field_validator("private_ip", "public_ip", "vpn_ip")
    @classmethod
    def _ip(cls, v):
        if v and v.strip():
            ipaddress.ip_interface(v.strip())
            return v.strip().split("/")[0]
        return None


class TemplateService(BaseModel):
    server_index: int = Field(ge=0)
    application: str = Field(min_length=1, max_length=128)
    component: str = Field(min_length=1, max_length=128)
    service_type: str = Field(pattern=SERVICE_TYPES)
    port: int | None = Field(default=None, ge=1, le=65535)
    container_name: str | None = Field(default=None, max_length=128)


class TemplateDependency(BaseModel):
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)


class TemplateDatabase(BaseModel):
    server_index: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=128)
    engine: str = Field(default="postgresql", max_length=32)
    port: int | None = Field(default=None, ge=1, le=65535)


class TemplateDomain(BaseModel):
    server_index: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=255)


class TemplateApplyIn(BaseModel):
    template: str = Field(pattern=ARCH_TYPES)
    servers: list[TemplateServer] = Field(min_length=1)
    services: list[TemplateService] = []
    dependencies: list[TemplateDependency] = []
    databases: list[TemplateDatabase] = []
    domains: list[TemplateDomain] = []


def _ip_owner(db: Session, ip: str) -> Server | None:
    return db.scalar(select(Server).join(ServerNetwork).where(func.host(ServerNetwork.ip_address) == ip).limit(1))


def _template_server(db: Session, p: Principal, c: Client, t: TemplateServer, seen: set[int]) -> tuple[Server, bool]:
    """The saved server to link, or a new one. Never creates a second record for a name or IP that exists."""
    if t.server_id is not None:
        s = db.get(Server, t.server_id)
        if not s or not p.can_env(s.environment_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Server not found")
        if s.id in seen:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{s.name} is listed twice — keep it in one tier")
        seen.add(s.id)
        link = db.get(ClientServer, (c.id, s.id))
        if link is None:
            link = ClientServer(client_id=c.id, server_id=s.id)
            db.add(link)
        if t.usage is not None or "usage" in t.model_fields_set:
            link.usage = t.usage
        return s, False
    name = (t.name or "").strip()
    if not name or not t.roles or t.environment_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A new server needs a name, an environment and at least one role")
    get_env(db, t.environment_id)
    p.require_env(t.environment_id)
    same = db.scalar(select(Server).where(func.lower(Server.name) == name.lower()))
    if same:
        raise HTTPException(status.HTTP_409_CONFLICT, f"A server named '{same.name}' already exists — pick it from the list instead")
    for ip in (t.private_ip, t.public_ip, t.vpn_ip):
        owner = ip and _ip_owner(db, ip)
        if owner:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{ip} already belongs to server '{owner.name}' — pick it from the list instead")
    role_types = get_role_types(db, t.roles)
    s = Server(name=name, environment_id=t.environment_id, role_types=role_types,
               server_type=" + ".join(r.name for r in role_types)[:64], ssh_user=t.ssh_user, ssh_port=22,
               created_by_id=p.user.id, updated_by_id=p.user.id, spec=ServerSpec(),
               client_links=[ClientServer(client_id=c.id, usage=t.usage)])
    s.networks = build_networks([{"ip_type": kind, "ip_address": ip, "label": None, "is_primary": False}
                                 for kind, ip in (("private", t.private_ip), ("public", t.public_ip), ("vpn", t.vpn_ip)) if ip])
    db.add(s)
    db.flush()
    return s, True


@router.post("/clients/{client_id}/apply-template")
def apply_template(client_id: int, body: TemplateApplyIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(require("clients.update", "servers.create", "versions.create"))):
    """Link the saved servers and create the new servers, services, databases, domains and connections the
    user confirmed in the template wizard. Saved servers are linked, never copied."""
    c = _get_client(db, client_id)
    servers: list[Server] = []
    created: list[str] = []
    linked: list[str] = []
    seen: set[int] = set()
    names = [(t.name or "").strip().lower() for t in body.servers if t.server_id is None]
    if len(names) != len(set(names)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Two new servers have the same name")
    for t in body.servers:
        s, new = _template_server(db, p, c, t, seen)
        servers.append(s)
        (created if new else linked).append(s.name)

    def server_at(i: int) -> Server:
        if i >= len(servers):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A row refers to an unknown server")
        return servers[i]

    apps = {a.name.lower(): a for a in db.scalars(select(Application))}
    services: list[ApplicationVersion | None] = []
    for t in body.services:
        srv = server_at(t.server_index)
        app = apps.get(t.application.strip().lower())
        if app is None:
            app = Application(name=t.application.strip(), category=t.service_type)
            db.add(app)
            db.flush()
            apps[app.name.lower()] = app
        existing = db.scalar(select(ApplicationVersion).where(
            ApplicationVersion.application_id == app.id, ApplicationVersion.component == t.component.strip(),
            ApplicationVersion.server_id == srv.id, ApplicationVersion.environment_id == srv.environment_id,
            ApplicationVersion.client_id == c.id))
        if existing:  # already recorded for this client: keep it, connect to it
            services.append(existing)
            continue
        svc = ApplicationVersion(application_id=app.id, component=t.component.strip(), server_id=srv.id,
                                 environment_id=srv.environment_id, current_version="-", service_type=t.service_type,
                                 port=t.port, container_name=(t.container_name or "").strip() or None,
                                 updated_by_id=p.user.id, client_id=c.id)
        db.add(svc)
        services.append(svc)
    db.flush()
    for dep in body.dependencies:
        if max(dep.from_index, dep.to_index) >= len(services) or dep.from_index == dep.to_index:
            continue
        a, b = services[dep.from_index], services[dep.to_index]
        if not db.scalar(select(ServiceDependency.id).where(ServiceDependency.from_service_id == a.id,
                                                             ServiceDependency.to_service_id == b.id)):
            db.add(ServiceDependency(from_service_id=a.id, to_service_id=b.id, port=b.port))

    n_db = 0
    for t in body.databases:
        srv = server_at(t.server_index)
        if db.scalar(select(Database.id).where(Database.server_id == srv.id, Database.name == t.name.strip(),
                                               Database.client_id == c.id)):
            continue
        db.add(Database(name=t.name.strip(), engine=t.engine or "postgresql", server_id=srv.id, client_id=c.id,
                        environment_id=srv.environment_id, port=t.port))
        n_db += 1

    n_dom = 0
    skipped_domains: list[str] = []
    for t in body.domains:
        srv = server_at(t.server_index)
        typed = t.name.strip().lower()  # "http://name" picks the http check; anything else is https
        din = DomainIn(name=typed, client_id=c.id, server_id=srv.id,
                       scheme=monitoring.SCHEME_HTTP if typed.startswith("http://") else monitoring.SCHEME_HTTPS)
        name = din.name
        if db.scalar(select(Domain.id).where(Domain.name == name)):
            skipped_domains.append(name)
            continue
        d = Domain()
        _apply_domain(db, p, d, din)
        db.add(d)
        db.flush()
        n_dom += 1

    c.architecture_type = body.template
    audit(db, request, "TEMPLATE_APPLIED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"template": body.template, "created": created, "linked": linked,
                   "services": len(body.services), "databases": n_db, "domains": n_dom})
    db.commit()
    return {"servers": len(created), "linked": len(linked), "services": len([s for s in services if s]),
            "databases": n_db, "domains": n_dom, "skipped_domains": skipped_domains}


# ---------------------------------------------------------------- architecture

FULL_LAYOUT_KEY = "architecture.full"
DRAWN_KINDS = ("custom", "note")  # boxes and notes drawn by users; they belong to no environment


class LayoutIn(BaseModel):
    layout: dict


def _split_layout(layout: dict | None, visible: set[str]) -> tuple[dict, dict]:
    """Split a saved layout into the part a user may see and the rest. `visible` = node ids of the diagram
    generated for that user (already limited to their environments); drawn boxes and notes are seen by everyone."""
    shown: dict = {"nodes": [], "edges": []}
    rest: dict = {"nodes": [], "edges": []}
    for n in (layout or {}).get("nodes") or []:
        ok = isinstance(n, dict) and (n.get("id") in visible or (n.get("data") or {}).get("kind") in DRAWN_KINDS)
        (shown if ok else rest)["nodes"].append(n)
    ids = visible | {n.get("id") for n in shown["nodes"]}
    for e in (layout or {}).get("edges") or []:
        ok = isinstance(e, dict) and e.get("source") in ids and e.get("target") in ids
        (shown if ok else rest)["edges"].append(e)
    return shown, rest


def _layout_for(p: Principal, layout: dict | None, generated: dict) -> dict | None:
    """The saved layout without the nodes and connections of environments the user cannot see."""
    if not layout or p.env_ids() is None:
        return layout
    shown, _ = _split_layout(layout, {n["id"] for n in generated["nodes"]})
    return {**layout, **shown}


def _layout_to_save(p: Principal, old: dict | None, new: dict, generated: dict) -> dict:
    """Users who see every environment save the layout as sent. A user limited to some environments only changes
    what they can see: positions, names and connections of the other environments' nodes stay as saved."""
    if p.env_ids() is None:
        return new
    visible = {n["id"] for n in generated["nodes"]}
    mine, _ = _split_layout(new, visible)
    _, others = _split_layout(old, visible)
    return {**(old or {}), **new, "nodes": others["nodes"] + mine["nodes"], "edges": others["edges"] + mine["edges"]}


def _no_partial_reset(p: Principal) -> None:
    if p.env_ids() is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only users who can see every environment can reset this layout")


def _layout_details(layout: dict) -> dict:
    return {"nodes": len(layout.get("nodes") or []), "edges": len(layout.get("edges") or [])}


@router.get("/clients/{client_id}/architecture")
def get_architecture(client_id: int, db: Session = Depends(get_db), p: Principal = Depends(require("clients.view"))):
    c = _get_client(db, client_id)
    saved = db.get(ArchitectureLayout, c.id)
    generated = build_graph(db, p, c)
    return {"generated": generated,
            "saved": _layout_for(p, saved.layout, generated) if saved else None,
            "saved_at": saved.updated_at if saved else None,
            "saved_by": saved.updated_by if saved else None}


@router.put("/clients/{client_id}/architecture")
def save_architecture(client_id: int, body: LayoutIn, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(require("clients.update"))):
    c = _get_client(db, client_id)
    if len(str(body.layout)) > 2_000_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Layout too large")
    row = db.get(ArchitectureLayout, c.id) or ArchitectureLayout(client_id=c.id, layout={})
    row.layout = _layout_to_save(p, row.layout, body.layout, build_graph(db, p, c))
    row.updated_by = p.user.username
    db.merge(row)
    audit(db, request, "ARCHITECTURE_SAVED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details=_layout_details(row.layout))
    db.commit()
    return {"ok": True}


@router.delete("/clients/{client_id}/architecture", status_code=204)
def reset_architecture(client_id: int, request: Request, db: Session = Depends(get_db),
                       p: Principal = Depends(require("clients.update"))):
    c = _get_client(db, client_id)
    _no_partial_reset(p)
    row = db.get(ArchitectureLayout, c.id)
    if row:
        db.delete(row)
        audit(db, request, "ARCHITECTURE_RESET", p.user, entity_type="client", entity_id=c.id, entity_label=c.name)
        db.commit()


@router.get("/architecture/full")
def get_full_architecture(db: Session = Depends(get_db), p: Principal = Depends(require("clients.view", "servers.view"))):
    """Complete infrastructure: every server, client instance, database, domain and route the user may see."""
    saved = db.get(AppSetting, FULL_LAYOUT_KEY)
    generated = build_graph(db, p, None)
    return {"generated": generated,
            "saved": _layout_for(p, saved.value.get("layout"), generated) if saved else None,
            "saved_at": saved.updated_at if saved else None,
            "saved_by": saved.value.get("updated_by") if saved else None}


@router.put("/architecture/full")
def save_full_architecture(body: LayoutIn, request: Request, db: Session = Depends(get_db),
                           p: Principal = Depends(require("clients.update", "servers.view"))):
    if len(str(body.layout)) > 4_000_000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Layout too large")
    row = db.get(AppSetting, FULL_LAYOUT_KEY) or AppSetting(key=FULL_LAYOUT_KEY, value={})
    layout = _layout_to_save(p, (row.value or {}).get("layout"), body.layout, build_graph(db, p, None))
    row.value = {"layout": layout, "updated_by": p.user.username}
    db.merge(row)
    audit(db, request, "ARCHITECTURE_SAVED", p.user, entity_type="architecture", entity_label="Full infrastructure",
          details=_layout_details(layout))
    db.commit()
    return {"ok": True}


@router.delete("/architecture/full", status_code=204)
def reset_full_architecture(request: Request, db: Session = Depends(get_db),
                            p: Principal = Depends(require("clients.update", "servers.view"))):
    _no_partial_reset(p)
    row = db.get(AppSetting, FULL_LAYOUT_KEY)
    if row:
        db.delete(row)
        audit(db, request, "ARCHITECTURE_RESET", p.user, entity_type="architecture", entity_label="Full infrastructure")
        db.commit()
