"""Shared-infrastructure mapping: which clients use which servers, databases and their users,
Nginx routes, server role types, and the client-wise infrastructure view."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit, diff
from ..db import get_db
from ..deps import Principal, get_principal, require
from ..models import (
    ApplicationVersion,
    Client,
    ClientServer,
    Database,
    Domain,
    DomainRoute,
    Server,
    ServerRoleType,
    server_roles,
)
from ..schemas import (
    ClientServerIn,
    ClientServerUsageIn,
    DatabaseIn,
    DatabaseOut,
    RouteIn,
    RouteOut,
    ServerRoleTypeIn,
    ServerRoleTypeOut,
)
from .common import get_env, scope

router = APIRouter(prefix="/api", tags=["infrastructure"])


def _client(db: Session, client_id: int) -> Client:
    c = db.get(Client, client_id)
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    return c


def _server(db: Session, p: Principal, server_id: int | None, required=True) -> Server | None:
    if server_id is None and not required:
        return None
    s = db.get(Server, server_id) if server_id is not None else None
    if not s or not p.can_env(s.environment_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown server")
    return s


def _instance(db: Session, p: Principal, instance_id: int | None) -> ApplicationVersion | None:
    if instance_id is None:
        return None
    i = db.get(ApplicationVersion, instance_id)
    if not i or not p.can_env(i.environment_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown application instance")
    return i


# ---------------------------------------------------------------- environment scoping (same rules as the lists)


def _db_scope(p: Principal, stmt):
    """Databases are visible when their server's environment is."""
    env_ids = p.env_ids()
    if env_ids is None:
        return stmt
    return stmt.join(Server, Database.server_id == Server.id).where(Server.environment_id.in_(env_ids or {-1}))


def _domain_scope(p: Principal, stmt):
    """Domains are visible when they have no environment or one of the user's environments."""
    env_ids = p.env_ids()
    if env_ids is None:
        return stmt
    return stmt.where(Domain.environment_id.is_(None) | Domain.environment_id.in_(env_ids or {-1}))


def _domain_visible(p: Principal, d: Domain) -> bool:
    return d.environment_id is None or p.can_env(d.environment_id)


def _route_visible(p: Principal, r: DomainRoute) -> bool:
    """A route is visible when its upstream server and application are both in the user's environments."""
    s, i = r.upstream_server, r.upstream_instance
    return (s is None or p.can_env(s.environment_id)) and (i is None or p.can_env(i.environment_id))


def _server_name(p: Principal, s: Server | None) -> str | None:
    return s.name if s and p.can_env(s.environment_id) else None


# ---------------------------------------------------------------- server role types


@router.get("/server-roles", response_model=list[ServerRoleTypeOut])
def list_server_roles(db: Session = Depends(get_db), _: Principal = Depends(get_principal)):
    return list(db.scalars(select(ServerRoleType).order_by(ServerRoleType.sort_order, ServerRoleType.name)))


@router.post("/server-roles", response_model=ServerRoleTypeOut, status_code=201)
def create_server_role(body: ServerRoleTypeIn, request: Request, db: Session = Depends(get_db),
                       p: Principal = Depends(require("settings.manage"))):
    r = ServerRoleType(code=body.code, name=body.name.strip(), sort_order=body.sort_order, is_system=False)
    db.add(r)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A role with this code or name already exists")
    audit(db, request, "SERVER_ROLE_CREATED", p.user, entity_type="server_role", entity_id=r.id, entity_label=r.name)
    db.commit()
    return r


@router.put("/server-roles/{role_id}", response_model=ServerRoleTypeOut)
def update_server_role(role_id: int, body: ServerRoleTypeIn, request: Request, db: Session = Depends(get_db),
                       p: Principal = Depends(require("settings.manage"))):
    r = db.get(ServerRoleType, role_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if r.is_system and body.code != r.code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The code of a built-in role cannot change")
    before = {"code": r.code, "name": r.name, "sort_order": r.sort_order}
    r.code, r.name, r.sort_order = body.code, body.name.strip(), body.sort_order
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A role with this code or name already exists")
    audit(db, request, "SERVER_ROLE_UPDATED", p.user, entity_type="server_role", entity_id=r.id, entity_label=r.name,
          details=diff(before, {"code": r.code, "name": r.name, "sort_order": r.sort_order}))
    db.commit()
    return r


@router.delete("/server-roles/{role_id}", status_code=204)
def delete_server_role(role_id: int, request: Request, db: Session = Depends(get_db),
                       p: Principal = Depends(require("settings.manage"))):
    r = db.get(ServerRoleType, role_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found")
    if r.is_system:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Built-in roles cannot be deleted")
    if db.scalar(select(server_roles.c.server_id).where(server_roles.c.role_type_id == r.id).limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Still assigned to servers — remove it from them first")
    audit(db, request, "SERVER_ROLE_DELETED", p.user, entity_type="server_role", entity_id=r.id, entity_label=r.name)
    db.delete(r)
    db.commit()


# ---------------------------------------------------------------- client ↔ server links


def usage_shared(s: Server, client_id: int, link: ClientServer | None) -> bool:
    """Shared or dedicated for this client: the hand-picked value, else counted (more than one client = shared)."""
    if link is not None and link.usage:
        return link.usage == "shared"
    return s.shared or any(x.id != client_id for x in s.clients)


@router.post("/clients/{client_id}/servers", status_code=201)
def link_server(client_id: int, body: ClientServerIn, request: Request, db: Session = Depends(get_db),
                p: Principal = Depends(require("clients.update"))):
    c = _client(db, client_id)
    s = _server(db, p, body.server_id)
    if db.get(ClientServer, (c.id, s.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{s.name} is already linked to {c.name}")
    db.add(ClientServer(client_id=c.id, server_id=s.id, notes=body.notes))
    audit(db, request, "CLIENT_SERVER_LINKED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"server": s.name, "shared_with": [x.name for x in s.clients]})
    db.commit()
    return {"ok": True}


@router.put("/clients/{client_id}/servers/{server_id}")
def set_server_usage(client_id: int, server_id: int, body: ClientServerUsageIn, request: Request,
                     db: Session = Depends(get_db), p: Principal = Depends(require("clients.update"))):
    """Mark a linked server (usually Nginx) as dedicated or shared for this client; null = automatic."""
    c = _client(db, client_id)
    link = db.get(ClientServer, (c.id, server_id))
    if not link:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not linked")
    s = _server(db, p, server_id)
    link.usage = body.usage
    audit(db, request, "CLIENT_SERVER_USAGE_SET", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"server": s.name, "usage": body.usage or "automatic"})
    db.commit()
    return {"ok": True, "usage": link.usage, "shared": usage_shared(s, c.id, link)}


@router.delete("/clients/{client_id}/servers/{server_id}", status_code=204)
def unlink_server(client_id: int, server_id: int, request: Request, db: Session = Depends(get_db),
                  p: Principal = Depends(require("clients.update"))):
    c = _client(db, client_id)
    link = db.get(ClientServer, (c.id, server_id))
    if not link:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not linked")
    s = _server(db, p, server_id)
    audit(db, request, "CLIENT_SERVER_UNLINKED", p.user, entity_type="client", entity_id=c.id, entity_label=c.name,
          details={"server": s.name})
    db.delete(link)
    db.commit()


# ---------------------------------------------------------------- client-wise infrastructure view


def _ips(s: Server) -> list[dict]:
    return [{"type": n.ip_type, "ip": str(n.ip_address).split("/")[0], "label": n.label, "primary": n.is_primary}
            for n in s.networks]


@router.get("/clients/{client_id}/infrastructure")
def client_infrastructure(client_id: int, db: Session = Depends(get_db),
                          p: Principal = Depends(require("clients.view"))):
    """Everything a client runs on, marking which servers are dedicated and which are shared."""
    c = _client(db, client_id)
    env_ids = p.env_ids()
    instances = list(db.scalars(scope(select(ApplicationVersion), ApplicationVersion.environment_id, env_ids)
                                .where(ApplicationVersion.client_id == c.id)).unique())
    inst_ids = [i.id for i in instances] or [-1]
    dbs = list(db.scalars(_db_scope(p, select(Database)).where(or_(
        Database.client_id == c.id,
        Database.id.in_(select(Database.id).join(Database.connections).where(ApplicationVersion.id.in_(inst_ids))),
    ))).unique())
    domains = list(db.scalars(_domain_scope(p, select(Domain)).where(Domain.client_id == c.id)
                              .order_by(Domain.name)).unique())
    routes = {d.id: [r for r in d.routes if _route_visible(p, r)] for d in domains}
    links = {x.server_id: x for x in db.scalars(select(ClientServer).where(ClientServer.client_id == c.id))}
    linked = set(links)

    why: dict[int, set[str]] = {sid: {"linked"} for sid in linked}
    for i in instances:
        if i.server_id:
            why.setdefault(i.server_id, set()).add("application")
    for d in dbs:
        why.setdefault(d.server_id, set()).add("database")
    for d in domains:
        if d.server_id:
            why.setdefault(d.server_id, set()).add("nginx")
        for r in routes[d.id]:
            if r.upstream_server_id:
                why.setdefault(r.upstream_server_id, set()).add("upstream")
    servers = [s for s in db.scalars(select(Server).where(Server.id.in_(list(why) or [-1]))).unique()
               if p.can_env(s.environment_id)]

    conn: dict[int, list[dict]] = {}
    for d in dbs:
        for i in d.connections:
            conn.setdefault(i.id, []).append({"id": d.id, "name": d.name, "server": d.server.name})
    domain_by_id = {d.id: d.name for d in domains}

    return {
        "client": {"id": c.id, "name": c.name, "code": c.code, "color": c.color,
                   "environment": c.environment.name if c.environment else None},
        "servers": sorted(({
            "id": s.id, "name": s.name, "roles": s.roles, "environment": s.environment.name,
            "env_color": s.environment.color, "primary_ip": s.primary_ip, "ips": _ips(s),
            "health_status": s.health_status, "shared": usage_shared(s, c.id, links.get(s.id)),
            "usage": links[s.id].usage if s.id in links else None,
            "clients": [x.name for x in s.clients], "linked": s.id in linked, "used_for": sorted(why[s.id]),
        } for s in servers), key=lambda x: x["name"].lower()),
        "instances": sorted(({
            "id": i.id, "application": i.application.name, "component": i.component, "service_type": i.service_type,
            "container_name": i.container_name, "port": i.port, "version": i.current_version,
            "previous_version": i.previous_version, "image": i.image, "environment": i.environment.name,
            "server": i.server.name if i.server else None, "server_id": i.server_id,
            "domain": domain_by_id.get(i.domain_id), "databases": conn.get(i.id, []), "deployed_at": i.deployed_at,
        } for i in instances), key=lambda x: (x["application"].lower(), x["component"].lower())),
        "databases": [{
            "id": d.id, "name": d.name, "engine": d.engine, "port": d.port, "server": d.server.name,
            "server_id": d.server_id, "owned": d.client_id == c.id,
            "used_by": [f"{i.application.name} / {i.component}" for i in d.connections if p.can_env(i.environment_id)],
        } for d in sorted(dbs, key=lambda x: x.name)],
        "domains": [{
            "id": d.id, "name": d.name, "entry_server": _server_name(p, d.server),
            "ssl_expires_at": d.ssl_expires_at, "health_status": d.health_status,
            "routes": [{"path": r.path, "upstream": r.upstream_instance_label or (r.upstream_server.name if r.upstream_server else None),
                        "port": r.upstream_port} for r in routes[d.id]],
        } for d in domains],
    }


# ---------------------------------------------------------------- databases


def _db_snapshot(d: Database) -> dict:
    return {"name": d.name, "engine": d.engine, "server": d.server.name if d.server else d.server_id,
            "client": d.client.name if d.client else None, "port": d.port,
            "connections": sorted(f"{i.application.name}/{i.component}" for i in d.connections)}


def _apply_db(db: Session, p: Principal, d: Database, body: DatabaseIn) -> None:
    _server(db, p, body.server_id)
    _instance(db, p, body.instance_id)
    if body.client_id is not None:
        _client(db, body.client_id)
    if body.environment_id is not None:
        get_env(db, body.environment_id)
    for k, v in body.model_dump(exclude={"connection_ids"}).items():
        setattr(d, k, v)
    d.name = body.name.strip()
    d.connections = [_instance(db, p, i) for i in dict.fromkeys(body.connection_ids)]


@router.get("/databases", response_model=list[DatabaseOut])
def list_databases(client_id: int | None = None, server_id: int | None = None, db: Session = Depends(get_db),
                   p: Principal = Depends(require("clients.view"))):
    stmt = _db_scope(p, select(Database))
    if client_id:
        stmt = stmt.where(Database.client_id == client_id)
    if server_id:
        stmt = stmt.where(Database.server_id == server_id)
    return list(db.scalars(stmt.order_by(Database.name)).unique())


@router.post("/databases", response_model=DatabaseOut, status_code=201)
def create_database(body: DatabaseIn, request: Request, db: Session = Depends(get_db),
                    p: Principal = Depends(require("clients.create"))):
    d = Database()
    _apply_db(db, p, d, body)
    dup = db.scalar(select(Database.id).where(Database.server_id == d.server_id, Database.name == d.name,
                                              Database.port.is_(None) if d.port is None else Database.port == d.port))
    if dup:
        raise HTTPException(status.HTTP_409_CONFLICT, "This database is already recorded on that server")
    db.add(d)
    db.flush()
    db.refresh(d)
    audit(db, request, "DATABASE_CREATED", p.user, entity_type="database", entity_id=d.id, entity_label=d.name,
          details=_db_snapshot(d))
    db.commit()
    return d


@router.put("/databases/{db_id}", response_model=DatabaseOut)
def update_database(db_id: int, body: DatabaseIn, request: Request, db: Session = Depends(get_db),
                    p: Principal = Depends(require("clients.update"))):
    d = db.get(Database, db_id)
    if not d or not p.can_env(d.server.environment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Database not found")
    before = _db_snapshot(d)
    _apply_db(db, p, d, body)
    db.flush()
    db.refresh(d)
    changes = diff(before, _db_snapshot(d))
    if changes:
        audit(db, request, "DATABASE_UPDATED", p.user, entity_type="database", entity_id=d.id, entity_label=d.name,
              details=changes)
    db.commit()
    return d


@router.delete("/databases/{db_id}", status_code=204)
def delete_database(db_id: int, request: Request, db: Session = Depends(get_db),
                    p: Principal = Depends(require("clients.delete"))):
    d = db.get(Database, db_id)
    if not d or not p.can_env(d.server.environment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Database not found")
    audit(db, request, "DATABASE_DELETED", p.user, entity_type="database", entity_id=d.id, entity_label=d.name,
          details=_db_snapshot(d))
    db.delete(d)
    db.commit()


# ---------------------------------------------------------------- Nginx routes


def _route_out(r: DomainRoute) -> RouteOut:
    return RouteOut.model_validate(r)


def _get_domain(db: Session, p: Principal, domain_id: int) -> Domain:
    d = db.get(Domain, domain_id)
    if not d or not _domain_visible(p, d):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Domain not found")
    return d


def _get_route(db: Session, p: Principal, route_id: int) -> DomainRoute:
    r = db.get(DomainRoute, route_id)
    if not r or not _domain_visible(p, r.domain) or not _route_visible(p, r):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Route not found")
    return r


def _apply_route(db: Session, p: Principal, r: DomainRoute, body: RouteIn) -> None:
    if body.upstream_server_id is None and body.upstream_instance_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose an upstream server or application")
    _server(db, p, body.upstream_server_id, required=False)
    inst = _instance(db, p, body.upstream_instance_id)
    r.path = body.path.strip() or "/"
    r.upstream_instance_id = body.upstream_instance_id
    r.upstream_server_id = body.upstream_server_id or (inst.server_id if inst else None)
    r.upstream_port = body.upstream_port or (inst.port if inst else None)
    r.notes = body.notes


@router.post("/domains/{domain_id}/routes", response_model=RouteOut, status_code=201)
def create_route(domain_id: int, body: RouteIn, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(require("clients.update"))):
    d = _get_domain(db, p, domain_id)
    r = DomainRoute(domain_id=d.id)
    _apply_route(db, p, r, body)
    db.add(r)
    db.flush()
    db.refresh(r)
    audit(db, request, "DOMAIN_ROUTE_CREATED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name,
          details={"path": r.path, "upstream": r.upstream_instance_label or (r.upstream_server.name if r.upstream_server else None),
                   "port": r.upstream_port})
    db.commit()
    return _route_out(r)


@router.put("/domain-routes/{route_id}", response_model=RouteOut)
def update_route(route_id: int, body: RouteIn, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(require("clients.update"))):
    r = _get_route(db, p, route_id)
    before = {"path": r.path, "server": r.upstream_server_id, "instance": r.upstream_instance_id, "port": r.upstream_port}
    _apply_route(db, p, r, body)
    db.flush()
    db.refresh(r)
    audit(db, request, "DOMAIN_ROUTE_UPDATED", p.user, entity_type="domain", entity_id=r.domain_id,
          entity_label=r.domain.name, details=diff(before, {"path": r.path, "server": r.upstream_server_id,
                                                           "instance": r.upstream_instance_id, "port": r.upstream_port}))
    db.commit()
    return _route_out(r)


@router.delete("/domain-routes/{route_id}", status_code=204)
def delete_route(route_id: int, request: Request, db: Session = Depends(get_db),
                 p: Principal = Depends(require("clients.update"))):
    r = _get_route(db, p, route_id)
    audit(db, request, "DOMAIN_ROUTE_DELETED", p.user, entity_type="domain", entity_id=r.domain_id,
          entity_label=r.domain.name, details={"path": r.path})
    db.delete(r)
    db.commit()
