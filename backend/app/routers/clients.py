"""Clients (customer workspaces), their domains, templates and architecture diagrams."""

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, status
import ipaddress

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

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
    ServerSpec,
    ServiceDependency,
)
from ..schemas import SERVICE_TYPES, ClientIn, ClientOut, DomainIn, DomainOut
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
    interval_changed = d.check_interval_min != body.check_interval_min
    for k, v in body.model_dump().items():
        if k == "ssl_expires_at" and not renamed and d.ssl_checked_at and d.ssl_issuer:
            continue  # a checked certificate's date is authoritative; the hand-typed one only fills the gap
        setattr(d, k, v)
    if renamed:  # another host: forget the old host's results, check it on the next scheduler tick
        for f in ("ssl_issuer", "ssl_subject", "ssl_valid_from", "ssl_error", "ssl_checked_at", "https_ok",
                  "dns_ok", "resolved_ip", "http_status", "latency_ms"):
            setattr(d, f, None)
        d.ssl_status = "unknown"
    if renamed or interval_changed:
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
    name: str = Field(min_length=1, max_length=128)
    roles: list[str] = Field(min_length=1)
    environment_id: int
    private_ip: str | None = None
    public_ip: str | None = None
    vpn_ip: str | None = None
    ssh_user: str | None = None

    @field_validator("private_ip", "public_ip", "vpn_ip")
    @classmethod
    def _ip(cls, v):
        if v and v.strip():
            ipaddress.ip_interface(v.strip())
            return v.strip()
        return None


class TemplateService(BaseModel):
    server_index: int = Field(ge=0)
    application: str = Field(min_length=1, max_length=128)
    component: str = Field(min_length=1, max_length=128)
    service_type: str = Field(pattern=SERVICE_TYPES)
    port: int | None = Field(default=None, ge=1, le=65535)


class TemplateDependency(BaseModel):
    from_index: int = Field(ge=0)
    to_index: int = Field(ge=0)


class TemplateApplyIn(BaseModel):
    template: str = Field(pattern=r"^(single|multi_server|three_tier|shared_db|shared_nginx|shared_app|custom)$")
    servers: list[TemplateServer] = Field(min_length=1)
    services: list[TemplateService] = []
    dependencies: list[TemplateDependency] = []


@router.post("/clients/{client_id}/apply-template")
def apply_template(client_id: int, body: TemplateApplyIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(require("clients.update", "servers.create", "versions.create"))):
    """Create the servers / services / connections the user confirmed in the template wizard."""
    c = _get_client(db, client_id)
    created_servers: list[Server] = []
    for t in body.servers:
        get_env(db, t.environment_id)
        p.require_env(t.environment_id)
        if db.scalar(select(Server.id).where(Server.name == t.name.strip())):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Server '{t.name}' already exists — rename it in the wizard")
        role_types = get_role_types(db, t.roles)
        s = Server(name=t.name.strip(), environment_id=t.environment_id, role_types=role_types,
                   server_type=" + ".join(r.name for r in role_types)[:64], ssh_user=t.ssh_user, ssh_port=22,
                   created_by_id=p.user.id, updated_by_id=p.user.id, spec=ServerSpec(),
                   client_links=[ClientServer(client_id=c.id)])
        s.networks = build_networks([{"ip_type": kind, "ip_address": ip.strip(), "label": None, "is_primary": False}
                                     for kind, ip in (("private", t.private_ip), ("public", t.public_ip),
                                                      ("vpn", t.vpn_ip)) if ip and ip.strip()])
        db.add(s)
        created_servers.append(s)
    db.flush()

    apps = {a.name.lower(): a for a in db.scalars(select(Application))}
    created_services: list[ApplicationVersion] = []
    for t in body.services:
        if t.server_index >= len(created_servers):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Service refers to an unknown server")
        srv = created_servers[t.server_index]
        app = apps.get(t.application.lower())
        if app is None:
            app = Application(name=t.application, category=t.service_type)
            db.add(app)
            db.flush()
            apps[app.name.lower()] = app
        svc = ApplicationVersion(application_id=app.id, component=t.component, server_id=srv.id,
                                 environment_id=srv.environment_id, current_version="-", service_type=t.service_type,
                                 port=t.port, updated_by_id=p.user.id, client_id=c.id)
        db.add(svc)
        created_services.append(svc)
    db.flush()
    for dep in body.dependencies:
        if max(dep.from_index, dep.to_index) >= len(created_services) or dep.from_index == dep.to_index:
            continue
        a, b = created_services[dep.from_index], created_services[dep.to_index]
        db.add(ServiceDependency(from_service_id=a.id, to_service_id=b.id, port=b.port))
    c.architecture_type = body.template
    audit(db, request, "TEMPLATE_APPLIED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"template": body.template, "servers": [s.name for s in created_servers],
                   "services": len(created_services)})
    db.commit()
    return {"servers": len(created_servers), "services": len(created_services)}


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
