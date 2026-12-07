"""Architecture diagrams generated only from saved relationships (no templates, no guessed links).

Sources: client ↔ server links, application instances (with client, container, port, domain), databases and
the instances connected to them, Nginx domain routes (domain → proxy server → upstream app:port) and
service dependencies. Two views: one client, or the complete infrastructure.
"""

from collections import defaultdict

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .deps import Principal
from .models import (
    ApplicationVersion,
    Client,
    ClientServer,
    Credential,
    Database,
    Domain,
    Server,
    ServiceDependency,
    database_connections,
)
from .routers.common import scope

SVC_W, SVC_H, GAP, ROW_MAX = 170, 56, 14, 5
SVC_ORDER = {"proxy": 0, "ui": 1, "client_app": 1, "api": 2, "worker": 3, "migration": 3, "cache": 4, "queue": 5,
             "storage": 6, "database": 7, "monitoring": 8, "other": 9}
EDGE_ROLES = {"proxy", "web", "frontend"}
DATA_ROLES = {"database", "cache", "storage"}


def tier_of(roles: list[str]) -> int:
    """Row of a server in the diagram: 2 = entry (Nginx/web), 3 = applications, 4 = data."""
    r = set(roles)
    if r and r <= EDGE_ROLES:
        return 2
    if r and r <= DATA_ROLES:
        return 4
    return 3


def svc_node_id(s: ApplicationVersion) -> str:
    return (f"svc:{s.application.name}|{s.component}|{s.server.name if s.server else '-'}|{s.environment.name}"
            f"|{s.client.name if s.client else '-'}")


def db_node_id(d: Database) -> str:
    return f"db:{d.server.name}|{d.name}|{d.port or ''}"


def _ip(s: Server, kind: str) -> str | None:
    n = next((n for n in s.networks if n.ip_type == kind), None)
    return str(n.ip_address).split("/")[0] if n else None


def _collect(db: Session, p: Principal, client: Client | None):
    env_ids = p.env_ids()
    inst_q = scope(select(ApplicationVersion), ApplicationVersion.environment_id, env_ids)
    if client is None:
        servers = list(db.scalars(scope(select(Server), Server.environment_id, env_ids)).unique())
        instances = list(db.scalars(inst_q.where(ApplicationVersion.server_id.is_not(None))).unique())
        databases = list(db.scalars(select(Database)).unique())
        domains = list(db.scalars(select(Domain)).unique())
    else:
        instances = list(db.scalars(inst_q.where(ApplicationVersion.client_id == client.id)).unique())
        inst_ids = [i.id for i in instances] or [-1]
        used_dbs = select(database_connections.c.database_id).where(database_connections.c.instance_id.in_(inst_ids))
        databases = list(db.scalars(select(Database).where(
            or_(Database.client_id == client.id, Database.id.in_(used_dbs)))).unique())
        domains = list(db.scalars(select(Domain).where(Domain.client_id == client.id)).unique())
        server_ids = set(db.scalars(select(ClientServer.server_id).where(ClientServer.client_id == client.id)))
        server_ids |= {i.server_id for i in instances if i.server_id}
        server_ids |= {d.server_id for d in databases}
        server_ids |= {d.server_id for d in domains if d.server_id}
        for d in domains:
            for r in d.routes:
                if r.upstream_server_id:
                    server_ids.add(r.upstream_server_id)
                if r.upstream_instance and r.upstream_instance.server_id:
                    server_ids.add(r.upstream_instance.server_id)
        servers = list(db.scalars(scope(select(Server), Server.environment_id, env_ids)
                                  .where(Server.id.in_(server_ids or {-1}))).unique())
        # Shared building blocks on those servers that belong to no single client (Nginx, PostgreSQL engine…)
        visible = {s.id for s in servers}
        instances += list(db.scalars(inst_q.where(ApplicationVersion.client_id.is_(None),
                                                  ApplicationVersion.server_id.in_(visible or {-1}))).unique())
        # …and the route targets of this client's domains
        known = {i.id for i in instances}
        for d in domains:
            for r in d.routes:
                if r.upstream_instance and r.upstream_instance.id not in known and p.can_env(r.upstream_instance.environment_id):
                    instances.append(r.upstream_instance)
                    known.add(r.upstream_instance.id)
    visible = {s.id for s in servers}
    instances = [i for i in instances if i.server_id in visible]
    databases = [d for d in databases if d.server_id in visible]
    domains = [d for d in domains if d.environment_id is None or p.can_env(d.environment_id)]
    return servers, instances, databases, domains


def build_graph(db: Session, p: Principal, client: Client | None) -> dict:
    servers, instances, databases, domains = _collect(db, p, client)
    full = client is None
    srv_by_id = {s.id: s for s in servers}
    inst_by_id = {i.id: i for i in instances}
    srv_ids = list(srv_by_id) or [-1]
    cred_counts = dict(db.execute(select(Credential.server_id, func.count()).where(
        Credential.server_id.in_(srv_ids)).group_by(Credential.server_id)).all())

    nodes: list[dict] = []
    edges: list[dict] = []
    tiers: dict[int, list[dict]] = defaultdict(list)

    def add_edge(eid, source, target, label, kind, **extra):
        edges.append({"id": eid, "source": source, "target": target, "label": label, "data": {"kind": kind, **extra}})

    if domains:
        n = {"id": "internet", "type": "infra", "position": {"x": 0, "y": 0},
             "data": {"kind": "internet", "label": "Internet / Users"}}
        nodes.append(n)
        tiers[0].append(n)
    for d in domains:
        sub = f"{d.record_type} → {d.target or (d.server.name if d.server else '?')}"
        if full and d.client:
            sub = f"{d.client.name} · {sub}"
        n = {"id": f"dom:{d.name}", "type": "infra", "position": {"x": 0, "y": 0},
             "data": {"kind": "domain", "ref_id": d.id, "label": d.name, "subtitle": sub, "health": d.health_status,
                      "client": d.client.name if d.client else None, "color": d.client.color if full and d.client else None}}
        nodes.append(n)
        tiers[1].append(n)
        add_edge(f"e:internet>{n['id']}", "internet", n["id"], "DNS", "dns")

    children: dict[int, list[tuple[str, object]]] = defaultdict(list)
    for i in instances:
        children[i.server_id].append(("svc", i))
    for d in databases:
        children[d.server_id].append(("db", d))
    for lst in children.values():
        lst.sort(key=lambda x: (SVC_ORDER.get(x[1].service_type, 9), x[1].component.lower()) if x[0] == "svc"
                 else (7.5, x[1].name.lower()))

    for s in sorted(servers, key=lambda x: x.name.lower()):
        kids = children.get(s.id, [])
        cols = min(3, max(1, len(kids))) if len(kids) > 4 else (2 if len(kids) > 1 else 1)
        rows = (len(kids) + cols - 1) // cols
        w = max(280, cols * (SVC_W + GAP) + GAP)
        h = 96 + rows * (SVC_H + GAP) + (GAP if kids else 0)
        sid = f"srv:{s.name}"
        others = [c.name for c in s.clients if client is None or c.id != client.id]
        n = {"id": sid, "type": "server", "position": {"x": 0, "y": 0}, "style": {"width": w, "height": h},
             "data": {"kind": "server", "ref_id": s.id, "label": s.name, "roles": s.roles,
                      "role": s.roles[0] if len(s.roles) == 1 else ("combined" if s.roles else "other"),
                      "env": s.environment.name, "env_color": s.environment.color,
                      "ip": s.primary_ip, "private_ip": _ip(s, "private"), "public_ip": _ip(s, "public"),
                      "vpn_ip": _ip(s, "vpn"),
                      "extra_ips": [str(x.ip_address).split("/")[0] for x in s.networks if x.ip_type == "additional"],
                      "health": s.health_status, "credentials": cred_counts.get(s.id, 0),
                      "shared": s.shared, "clients": [c.name for c in s.clients], "other_clients": others}}
        nodes.append(n)
        tiers[tier_of(s.roles)].append(n)
        for idx, (kind, obj) in enumerate(kids):
            pos = {"x": GAP + (idx % cols) * (SVC_W + GAP), "y": 90 + (idx // cols) * (SVC_H + GAP)}
            common = {"type": "service", "parentId": sid, "extent": "parent", "position": pos,
                      "style": {"width": SVC_W, "height": SVC_H}}
            if kind == "svc":
                i = obj
                nodes.append({"id": svc_node_id(i), **common,
                              "data": {"kind": "service", "ref_id": i.id, "label": i.component,
                                       "app": i.application.name, "service_type": i.service_type, "port": i.port,
                                       "version": i.current_version, "container": i.container_name,
                                       "client": i.client.name if i.client else None,
                                       "client_color": i.client.color if i.client else None}})
            else:
                d = obj
                nodes.append({"id": db_node_id(d), **common,
                              "data": {"kind": "database", "ref_id": d.id, "label": d.name, "app": d.engine,
                                       "service_type": "database", "port": d.port,
                                       "client": d.client.name if d.client else None,
                                       "client_color": d.client.color if d.client else None}})

    # Domain → its entry server (Nginx), then Nginx → upstream app:port per route
    for d in domains:
        dom = f"dom:{d.name}"
        entry = f"srv:{d.server.name}" if d.server and d.server_id in srv_by_id else None
        if entry:
            add_edge(f"e:{dom}>{entry}", dom, entry, "HTTPS", "route")
        for r in d.routes:
            if r.upstream_instance_id and r.upstream_instance_id in inst_by_id:
                target = svc_node_id(inst_by_id[r.upstream_instance_id])
            elif r.upstream_server_id and r.upstream_server_id in srv_by_id:
                target = f"srv:{srv_by_id[r.upstream_server_id].name}"
            else:
                continue
            label = " ".join(x for x in [d.name + (r.path if r.path != "/" else ""),
                                          f":{r.upstream_port}" if r.upstream_port else None] if x)
            add_edge(f"e:route:{r.id}", entry or dom, target, label, "proxy", ref_id=r.id)
        # An instance that names this domain but has no explicit route is still shown as served by it
        if not d.routes:
            for i in instances:
                if i.domain_id == d.id:
                    add_edge(f"e:{dom}>svc:{i.id}", entry or dom, svc_node_id(i), f":{i.port}" if i.port else None,
                             "proxy")

    # Application → database connections
    for d in databases:
        for i in d.connections:
            if i.id in inst_by_id:
                add_edge(f"e:db:{d.id}:{i.id}", svc_node_id(i), db_node_id(d),
                         " ".join(x for x in [d.engine, f":{d.port}" if d.port else None] if x), "db")

    # Recorded service dependencies
    ids = list(inst_by_id) or [-1]
    for dep in db.scalars(select(ServiceDependency).where(ServiceDependency.from_service_id.in_(ids),
                                                          ServiceDependency.to_service_id.in_(ids))):
        a, b = inst_by_id[dep.from_service_id], inst_by_id[dep.to_service_id]
        lbl = " ".join(x for x in [dep.protocol, f":{dep.port}" if dep.port else None, dep.label] if x) or None
        add_edge(f"e:dep:{dep.id}", svc_node_id(a), svc_node_id(b), lbl, "dependency", ref_id=dep.id)

    # Top-down layout: one band per tier, wrapped into rows of ROW_MAX nodes, centred
    y = 0
    for t in sorted(tiers):
        row_nodes = tiers[t]
        for start in range(0, len(row_nodes), ROW_MAX):
            row = row_nodes[start:start + ROW_MAX]
            widths = [(n.get("style") or {}).get("width", 230) for n in row]
            total = sum(widths) + 60 * (len(row) - 1)
            x = -total / 2
            for n, w in zip(row, widths):
                n["position"] = {"x": x, "y": y}
                x += w + 60
            y += max([(n.get("style") or {}).get("height", 70) for n in row] + [70]) + 80
        y += 20
    return {"nodes": nodes, "edges": edges,
            "summary": {"servers": len(servers), "shared_servers": sum(1 for s in servers if s.shared),
                        "instances": len(instances), "databases": len(databases), "domains": len(domains)}}


