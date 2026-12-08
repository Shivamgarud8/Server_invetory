from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit, diff
from ..db import get_db
from ..deps import Principal, require
from ..models import (
    ApplicationVersion,
    Client,
    ClientServer,
    Credential,
    Database,
    Domain,
    DomainRoute,
    Server,
    ServerNetwork,
    ServerRoleType,
    ServerSpec,
    database_connections,
    server_roles,
    server_tags,
)
from ..schemas import ROLE_DETAIL_SECTIONS, RoleDetails, ServerIn, ServerOut
from .common import csv_response, get_env, get_tags, like, scope
from .infrastructure import _domain_scope, _domain_visible, _route_visible, _server_name

# Preferred order when nobody marked a primary IP (same order the reachability checks use)
PRIMARY_PREFERENCE = {"private": 0, "vpn": 1, "public": 2, "additional": 3}

router = APIRouter(prefix="/api/servers", tags=["servers"])

_FIELDS = [
    "name", "hostname", "environment_id", "server_type", "provider", "location", "os_name",
    "os_version", "kernel_version", "architecture", "docker_version", "compose_version", "status", "owner",
    "purpose", "notes", "ssh_user", "ssh_port", "ssh_auth_method", "ssh_key_ref", "mount_points", "exposed_ports",
    "firewall_notes", "backup_policy", "recovery_instructions", "prometheus_instance", "cadvisor_instance",
    "grafana_url",
]


def _query(p: Principal, q: str | None, environment_id: int | None, status_: str | None,
           server_type: str | None, tag_id: int | None, client_id: int | None = None, role: str | None = None):
    stmt = scope(select(Server), Server.environment_id, p.env_ids())
    if q:
        t = like(q.strip())
        ip_match = select(ServerNetwork.server_id).where(cast(ServerNetwork.ip_address, String).ilike(t))
        stmt = stmt.where(
            or_(
                Server.name.ilike(t), Server.hostname.ilike(t), Server.purpose.ilike(t), Server.owner.ilike(t),
                Server.server_type.ilike(t), Server.os_name.ilike(t), Server.id.in_(ip_match),
            )
        )
    if environment_id:
        stmt = stmt.where(Server.environment_id == environment_id)
    if client_id:
        stmt = stmt.where(Server.id.in_(select(ClientServer.server_id).where(ClientServer.client_id == client_id)))
    if role == "none":
        stmt = stmt.where(~Server.id.in_(select(server_roles.c.server_id)))
    elif role:
        stmt = stmt.where(Server.id.in_(
            select(server_roles.c.server_id).join(ServerRoleType, ServerRoleType.id == server_roles.c.role_type_id)
            .where(ServerRoleType.code == role)))
    if status_:
        stmt = stmt.where(Server.status == status_)
    if server_type:
        stmt = stmt.where(Server.server_type == server_type)
    if tag_id:
        stmt = stmt.where(Server.id.in_(select(server_tags.c.server_id).where(server_tags.c.tag_id == tag_id)))
    return stmt.order_by(Server.name)


def _counts(db: Session, ids: list[int]) -> tuple[dict, dict]:
    if not ids:
        return {}, {}
    creds = dict(db.execute(
        select(Credential.server_id, func.count()).where(Credential.server_id.in_(ids)).group_by(Credential.server_id)
    ).all())
    deps = dict(db.execute(
        select(ApplicationVersion.server_id, func.count())
        .where(ApplicationVersion.server_id.in_(ids)).group_by(ApplicationVersion.server_id)
    ).all())
    return creds, deps


def _out(s: Server, creds: dict, deps: dict) -> ServerOut:
    o = ServerOut.model_validate(s)
    o.credential_count = creds.get(s.id, 0)
    o.deployment_count = deps.get(s.id, 0)
    return o


def _snapshot(s: Server) -> dict:
    d = {f: getattr(s, f) for f in _FIELDS}
    d["environment_id"] = s.environment.name if s.environment else s.environment_id
    d["clients"] = sorted(c.name for c in s.clients)
    d["roles"] = list(s.roles)
    if s.spec:
        for k in ("cpu_cores", "ram_gb", "disk_gb", "disk_usage_pct"):
            v = getattr(s.spec, k)
            d[k] = float(v) if v is not None else None
    d["networks"] = sorted(f"{n.ip_type}:{n.ip_address}{' (primary)' if n.is_primary else ''}" for n in s.networks)
    d["tags"] = sorted(t.name for t in s.tags)
    return d


def get_role_types(db: Session, codes: list[str]) -> list[ServerRoleType]:
    if not codes:
        return []
    found = {r.code: r for r in db.scalars(select(ServerRoleType).where(ServerRoleType.code.in_(codes)))}
    missing = [c for c in codes if c not in found]
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown server role: {', '.join(missing)}")
    return [found[c] for c in codes]


def build_networks(items) -> list[ServerNetwork]:
    """All IPs are optional; when there is at least one, exactly one is the primary."""
    nets = [ServerNetwork(**(n.model_dump() if hasattr(n, "model_dump") else n)) for n in items]
    if nets and not any(n.is_primary for n in nets):
        min(nets, key=lambda n: PRIMARY_PREFERENCE.get(n.ip_type, 9)).is_primary = True
    return nets


def set_client_links(db: Session, s: Server, client_ids: list[int]) -> None:
    ids = list(dict.fromkeys(client_ids))
    if ids and len(list(db.scalars(select(Client.id).where(Client.id.in_(ids))))) != len(ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client")
    keep = {link.client_id: link for link in s.client_links}
    s.client_links = [keep.get(cid) or ClientServer(client_id=cid) for cid in ids]


def role_details_for(details: RoleDetails | None, roles: list[str]) -> dict | None:
    """Keep only the sections of the roles the server has, without empty values."""
    if details is None:
        return None
    out = {}
    for key, codes in ROLE_DETAIL_SECTIONS.items():
        section = getattr(details, key)
        if section is not None and any(c in roles for c in codes):
            out[key] = section.model_dump(exclude_none=True)
    return out or None


def _apply(db: Session, s: Server, body: ServerIn) -> None:
    get_env(db, body.environment_id)
    if s.id is not None and s.networks:
        # Remove old IPs first so the "one primary per server" index never sees two primaries at once
        s.networks = []
        db.flush()
    for f in _FIELDS:
        setattr(s, f, getattr(body, f))
    s.name = body.name.strip()
    s.server_type = (body.server_type or "").strip()
    if s.spec is None:
        s.spec = ServerSpec()
    # Only the sizes that were sent: older clients that do not know a field keep its stored value
    for k, v in body.spec.model_dump(exclude_unset=True).items():
        setattr(s.spec, k, v)
    if "role_details" in body.model_fields_set:
        s.role_details = role_details_for(body.role_details, body.roles)
    s.role_types = get_role_types(db, body.roles)
    set_client_links(db, s, body.client_ids)
    s.networks = build_networks(body.networks)
    s.tags = get_tags(db, body.tag_ids)


def get_server_scoped(db: Session, p: Principal, server_id: int) -> Server:
    s = db.get(Server, server_id)
    if not s or not p.can_env(s.environment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Server not found")
    return s


@router.get("", response_model=list[ServerOut])
def list_servers(
    q: str | None = None, environment_id: int | None = None, status_: str | None = Query(None, alias="status"),
    server_type: str | None = None, tag_id: int | None = None, client_id: int | None = None, role: str | None = None,
    db: Session = Depends(get_db), p: Principal = Depends(require("servers.view")),
):
    servers = list(db.scalars(_query(p, q, environment_id, status_, server_type, tag_id, client_id, role)).unique())
    creds, deps = _counts(db, [s.id for s in servers])
    return [_out(s, creds, deps) for s in servers]


@router.get("/export")
def export_servers(
    request: Request, q: str | None = None, environment_id: int | None = None,
    status_: str | None = Query(None, alias="status"), server_type: str | None = None, tag_id: int | None = None,
    client_id: int | None = None, role: str | None = None,
    db: Session = Depends(get_db), p: Principal = Depends(require("servers.view")),
):
    servers = list(db.scalars(_query(p, q, environment_id, status_, server_type, tag_id, client_id, role)).unique())
    audit(db, request, "SERVERS_EXPORTED", p.user, details={"count": len(servers)})
    db.commit()

    def ips(s, t):
        return ", ".join(str(n.ip_address) for n in s.networks if n.ip_type == t)

    header = ["Server Name", "Hostname", "Clients", "Shared", "Environment", "Roles", "Server Type", "Primary IP",
              "Private IP", "Public IP", "VPN / NetBird IP", "Additional IPs",
              "Provider", "Location", "OS", "OS Version", "Kernel", "Architecture", "CPU Cores", "RAM (GB)",
              "Disk (GB)", "Disk Usage %", "Docker", "Compose", "Status", "Owner", "Purpose", "Tags", "Notes"]
    rows = [[
        s.name, s.hostname, ", ".join(c.name for c in s.clients), "yes" if s.shared else "no", s.environment.name,
        ", ".join(s.roles), s.server_type, s.primary_ip,
        ips(s, "private"), ips(s, "public"), ips(s, "vpn"), ips(s, "additional"),
        s.provider, s.location, s.os_name, s.os_version, s.kernel_version, s.architecture,
        s.spec.cpu_cores if s.spec else None, s.spec.ram_gb if s.spec else None, s.spec.disk_gb if s.spec else None,
        s.spec.disk_usage_pct if s.spec else None, s.docker_version, s.compose_version, s.status, s.owner,
        s.purpose, " ".join(t.name for t in s.tags), s.notes,
    ] for s in servers]
    return csv_response("servers", header, rows)


@router.get("/{server_id}", response_model=ServerOut)
def get_server(server_id: int, db: Session = Depends(get_db), p: Principal = Depends(require("servers.view"))):
    s = get_server_scoped(db, p, server_id)
    creds, deps = _counts(db, [s.id])
    return _out(s, creds, deps)


@router.post("", response_model=ServerOut, status_code=201)
def create_server(body: ServerIn, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("servers.create"))):
    p.require_env(body.environment_id)
    s = Server(created_by_id=p.user.id, updated_by_id=p.user.id)
    _apply(db, s, body)
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A server with this name already exists")
    db.refresh(s)
    audit(db, request, "SERVER_CREATED", p.user, entity_type="server", entity_id=s.id, entity_label=s.name,
          details=_snapshot(s))
    db.commit()
    return _out(s, {}, {})


@router.put("/{server_id}", response_model=ServerOut)
def update_server(
    server_id: int, body: ServerIn, request: Request, db: Session = Depends(get_db),
    p: Principal = Depends(require("servers.update")),
):
    s = get_server_scoped(db, p, server_id)
    p.require_env(body.environment_id)
    before = _snapshot(s)
    _apply(db, s, body)
    s.updated_by_id = p.user.id
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A server with this name already exists")
    db.refresh(s)
    changes = diff(before, _snapshot(s))
    if changes:
        audit(db, request, "SERVER_UPDATED", p.user, entity_type="server", entity_id=s.id, entity_label=s.name,
              details=changes)
    db.commit()
    creds, deps = _counts(db, [s.id])
    return _out(s, creds, deps)


@router.delete("/{server_id}", status_code=204)
def delete_server(server_id: int, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require("servers.delete"))):
    s = get_server_scoped(db, p, server_id)
    # Database records live on their server and would be deleted with it: make the user move or delete them first
    dbs = list(db.scalars(select(Database.name).where(Database.server_id == s.id).order_by(Database.name)))
    if dbs:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{s.name} still has {len(dbs)} database record(s): {', '.join(dbs)}. "
                            "Move them to another server or delete them first.")
    audit(db, request, "SERVER_DELETED", p.user, entity_type="server", entity_id=s.id, entity_label=s.name,
          details=_snapshot(s))
    db.delete(s)
    db.commit()


@router.get("/{server_id}/hosted")
def hosted_clients(server_id: int, db: Session = Depends(get_db), p: Principal = Depends(require("servers.view"))):
    """Server view: every client this server serves, with its apps, containers, ports, databases and domains."""
    s = get_server_scoped(db, p, server_id)
    instances = list(db.scalars(select(ApplicationVersion).where(ApplicationVersion.server_id == s.id)).unique())
    dbs = list(db.scalars(select(Database).where(Database.server_id == s.id)).unique())
    routed = list(db.scalars(select(DomainRoute).where(
        (DomainRoute.upstream_server_id == s.id) |
        DomainRoute.upstream_instance_id.in_([i.id for i in instances] or [-1]))).unique())
    proxied = list(db.scalars(select(Domain).where(Domain.server_id == s.id)).unique())
    domain_names = dict(db.execute(_domain_scope(p, select(Domain.id, Domain.name)).where(
        Domain.id.in_([i.domain_id for i in instances if i.domain_id] or [-1]))).all())
    conn = {}
    used = select(database_connections.c.database_id).where(
        database_connections.c.instance_id.in_([i.id for i in instances] or [-1]))
    for d in db.scalars(select(Database).where(Database.id.in_(used))).unique():
        if not p.can_env(d.server.environment_id):
            continue
        for i in d.connections:
            if i.server_id == s.id:
                conn.setdefault(i.id, []).append({"id": d.id, "name": d.name, "server": d.server.name, "engine": d.engine})

    groups: dict = {}

    def group(client):
        key = client.id if client else 0
        if key not in groups:
            groups[key] = {"client": {"id": client.id, "name": client.name, "color": client.color} if client else None,
                           "linked": False, "instances": [], "databases": [], "domains": []}
        return groups[key]

    for link in s.client_links:
        group(link.client)["linked"] = True
    for i in instances:
        if not p.can_env(i.environment_id):
            continue
        group(i.client)["instances"].append({
            "id": i.id, "application": i.application.name, "component": i.component, "service_type": i.service_type,
            "container_name": i.container_name, "port": i.port, "version": i.current_version,
            "environment": i.environment.name, "deployed_at": i.deployed_at,
            "domain": domain_names.get(i.domain_id), "databases": conn.get(i.id, [])})
    for d in dbs:
        group(d.client)["databases"].append({"id": d.id, "name": d.name, "engine": d.engine, "port": d.port,
                                             "used_by": [x.application.name + " / " + x.component
                                                         for x in d.connections if p.can_env(x.environment_id)]})
    for r in routed:
        if not _domain_visible(p, r.domain) or not _route_visible(p, r):
            continue
        group(r.domain.client)["domains"].append({"name": r.domain.name, "path": r.path, "port": r.upstream_port,
                                                  "via": _server_name(p, r.domain.server)})
    for d in proxied:
        if not _domain_visible(p, d):
            continue
        group(d.client)["domains"].append({"name": d.name, "path": None, "port": None, "via": "this server (entry point)"})
    out = sorted(groups.values(), key=lambda g: (g["client"] is None, (g["client"] or {}).get("name", "").lower()))
    return {"server": {"id": s.id, "name": s.name, "roles": s.roles, "shared": s.shared, "primary_ip": s.primary_ip},
            "clients": out}
