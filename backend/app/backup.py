"""Inventory export / import (disaster recovery).

The inventory JSON uses natural keys (names) for every reference, so it can be restored into an empty
portal on a new server. Secrets are only ever included inside a passphrase-encrypted recovery bundle.
"""

import hashlib
import json
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Application,
    ApplicationVersion,
    ArchitectureLayout,
    AuditLog,
    Client,
    ClientServer,
    ConfigBackup,
    Credential,
    CredentialType,
    Database,
    Domain,
    DomainRoute,
    Environment,
    Server,
    ServerNetwork,
    ServerRoleType,
    ServerSpec,
    ServiceDependency,
    Tag,
    TargetGroup,
    TargetGroupMember,
    VersionHistory,
)
from .security import get_vault

FORMAT = "tagid-inventory"
FORMAT_VERSION = 2  # 2: server roles/clients lists, instance client/container/domain, databases, routes
APP_VERSION = "3.0.0"
SNAPSHOT_KEEP = 30


def _iso(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _num(v):
    return float(v) if v is not None else None


def svc_key(s: ApplicationVersion) -> str:
    return (f"{s.application.name}|{s.component}|{s.server.name if s.server else '-'}|{s.environment.name}"
            f"|{s.client.name if s.client else '-'}")


def _legacy_key(key: str) -> str:
    """Format-1 files keyed services without the client part."""
    return key if key.count("|") >= 4 else key + "|*"


LEGACY_ROLE = {"application": ["application"], "database": ["database"], "proxy": ["proxy"],
               "monitoring": ["monitoring"], "storage": ["storage"], "other": ["other"], "combined": []}


def cred_key(c: Credential) -> str:
    return f"{c.name}|{c.environment.name}|{c.username or ''}"


# ---------------------------------------------------------------- serialisers (also used to diff on import)

CLIENT_F = ["name", "code", "description", "architecture_type", "color", "contact", "notes", "runbook",
            "backup_policy", "recovery_plan", "grafana_url"]
SERVER_F = ["name", "hostname", "server_type", "provider", "location", "os_name", "os_version",
            "kernel_version", "architecture", "docker_version", "compose_version", "status", "owner", "purpose",
            "notes", "ssh_user", "ssh_port", "ssh_auth_method", "ssh_key_ref", "mount_points", "exposed_ports",
            "firewall_notes", "backup_policy", "recovery_instructions", "prometheus_instance", "cadvisor_instance",
            "grafana_url", "role_details"]
DOMAIN_F = ["name", "record_type", "target", "dns_provider", "ssl_provider", "ssl_expires_at", "purpose", "notes",
            "monitor_enabled", "check_interval_min", "scheme", "monitor_name"]
SERVICE_F = ["component", "current_version", "previous_version", "image", "service_type", "port", "protocol",
             "health_url", "container_name", "notes"]
CRED_F = ["name", "category", "host", "port", "username", "url", "service", "description", "owner", "status",
          "expires_at", "rotation_policy", "rotation_interval_days", "next_rotation_at", "notes", "kind", "email",
          "auth_method"]


def ser_client(c: Client) -> dict:
    d = {f: getattr(c, f) for f in CLIENT_F}
    d["environment"] = c.environment.name if c.environment else None
    return d


def ser_server(s: Server) -> dict:
    d = {f: getattr(s, f) for f in SERVER_F}
    d["environment"] = s.environment.name
    d["roles"] = list(s.roles)
    d["clients"] = sorted(c.name for c in s.clients)
    d["client_usage"] = {link.client.name: link.usage for link in s.client_links if link.usage}
    d["spec"] = {k: _num(getattr(s.spec, k)) if s.spec else None
                 for k in ("cpu_cores", "ram_gb", "disk_gb", "disk_usage_pct", "extra_storage_gb")}
    if d["spec"]["cpu_cores"] is not None:
        d["spec"]["cpu_cores"] = int(d["spec"]["cpu_cores"])
    d["networks"] = sorted(({"ip_type": n.ip_type, "ip_address": str(n.ip_address), "label": n.label,
                             "is_primary": n.is_primary}
                            for n in s.networks), key=lambda x: (x["ip_type"], x["ip_address"]))
    d["tags"] = sorted(t.name for t in s.tags)
    return d


def ser_domain(d: Domain) -> dict:
    o = {f: _iso(getattr(d, f)) for f in DOMAIN_F}
    o["client"] = d.client.name if d.client else None
    o["environment"] = d.environment.name if d.environment else None
    o["server"] = d.server.name if d.server else None
    return o


def ser_service(s: ApplicationVersion) -> dict:
    d = {f: getattr(s, f) for f in SERVICE_F}
    d.update(key=svc_key(s), application=s.application.name, server=s.server.name if s.server else None,
             environment=s.environment.name, client=s.client.name if s.client else None,
             domain=s.domain.name if s.domain else None)
    return d


def ser_database(d: Database) -> dict:
    return {"name": d.name, "engine": d.engine, "server": d.server.name, "port": d.port, "notes": d.notes,
            "client": d.client.name if d.client else None, "environment": d.environment.name if d.environment else None,
            "instance": svc_key(d.instance) if d.instance else None,
            "connections": sorted(svc_key(i) for i in d.connections)}


def ser_route(r: DomainRoute) -> dict:
    return {"domain": r.domain.name, "path": r.path, "upstream_port": r.upstream_port, "notes": r.notes,
            "upstream_server": r.upstream_server.name if r.upstream_server else None,
            "upstream_instance": svc_key(r.upstream_instance) if r.upstream_instance else None}


def ser_credential(c: Credential) -> dict:
    d = {f: _iso(getattr(c, f)) for f in CRED_F}
    d.update(key=cred_key(c), type=c.credential_type.name, environment=c.environment.name,
             client=c.client.name if c.client else None, server=c.server.name if c.server else None,
             linked_service=svc_key(c.linked_service) if c.linked_service else None,
             tags=sorted(t.name for t in c.tags))
    return d


# ---------------------------------------------------------------- export


def checksum(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def build_inventory(db: Session, *, include_secrets: bool = False) -> dict:
    services = list(db.scalars(select(ApplicationVersion)).unique())
    svc_by_id = {s.id: s for s in services}
    creds = list(db.scalars(select(Credential)).unique())
    data = {
        "environments": [{"name": e.name, "color": e.color, "sort_order": e.sort_order, "is_production": e.is_production}
                         for e in db.scalars(select(Environment).order_by(Environment.sort_order))],
        "tags": [{"name": t.name, "color": t.color} for t in db.scalars(select(Tag).order_by(Tag.name))],
        "credential_types": [{"name": t.name, "default_port": t.default_port}
                             for t in db.scalars(select(CredentialType).order_by(CredentialType.name))],
        "server_role_types": [{"code": r.code, "name": r.name, "sort_order": r.sort_order}
                              for r in db.scalars(select(ServerRoleType).where(ServerRoleType.is_system.is_(False))
                                                  .order_by(ServerRoleType.code))],
        "clients": [ser_client(c) for c in db.scalars(select(Client).order_by(Client.name))],
        "servers": [ser_server(s) for s in db.scalars(select(Server).order_by(Server.name)).unique()],
        "domains": [ser_domain(d) for d in db.scalars(select(Domain).order_by(Domain.name))],
        "applications": [{"name": a.name, "category": a.category, "description": a.description,
                          "repository_url": a.repository_url}
                         for a in db.scalars(select(Application).order_by(Application.name))],
        "services": sorted((ser_service(s) for s in services), key=lambda x: x["key"]),
        "dependencies": sorted(({"from": svc_key(svc_by_id[d.from_service_id]), "to": svc_key(svc_by_id[d.to_service_id]),
                                 "protocol": d.protocol, "port": d.port, "label": d.label}
                                for d in db.scalars(select(ServiceDependency))), key=lambda x: (x["from"], x["to"])),
        "databases": sorted((ser_database(d) for d in db.scalars(select(Database)).unique()),
                            key=lambda x: (x["server"], x["name"])),
        "domain_routes": sorted((ser_route(r) for r in db.scalars(select(DomainRoute)).unique()),
                                key=lambda x: (x["domain"], x["path"])),
        "credentials": sorted((ser_credential(c) | {"has_secret": c.has_secret,
                                                    "password_changed_at": _iso(c.password_changed_at)}
                               for c in creds), key=lambda x: x["key"]),
        "architecture_layouts": [{"client": db.get(Client, l.client_id).name, "layout": l.layout}
                                 for l in db.scalars(select(ArchitectureLayout))],
        "version_history": [{"application": h.application_name, "component": h.component, "server": h.server_name,
                             "environment": h.environment_name, "old_version": h.old_version,
                             "new_version": h.new_version, "changed_by": h.changed_by,
                             "changed_at": _iso(h.changed_at), "notes": h.notes, "client": h.client_name,
                             "image": h.image, "github_url": h.github_url, "source": h.source}
                            for h in db.scalars(select(VersionHistory).order_by(VersionHistory.id.desc()).limit(2000))],
        "groups": [{"kind": g.kind, "name": g.name, "description": g.description, "color": g.color,
                    "environment": g.environment.name if g.environment else None,
                    "members": [{"server": m.server.name if m.server else None,
                                 "client": m.client.name if m.client else None, "label": m.label} for m in g.members]}
                   for g in db.scalars(select(TargetGroup).order_by(TargetGroup.kind, TargetGroup.name))],
        "change_log": [{"at": _iso(a.created_at), "user": a.username, "action": a.action, "entity": a.entity_label}
                       for a in db.scalars(select(AuditLog).where(AuditLog.action.notlike("LOGIN%"))
                                           .order_by(AuditLog.id.desc()).limit(500))],
    }
    if include_secrets:
        vault = get_vault()
        secrets = []
        for c in creds:
            if c.has_secret and c.secret_provider == vault.name:
                secrets.append({"credential": cred_key(c), "password": vault.read(c.id, c.secret_enc)})
        data["secrets"] = secrets
    counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
    return {"manifest": {"format": FORMAT, "format_version": FORMAT_VERSION, "app_version": APP_VERSION,
                         "generated_at": datetime.now(timezone.utc).isoformat(), "includes_secrets": include_secrets,
                         "counts": counts, "checksum_sha256": checksum(data)},
            "data": data}


def take_snapshot(db: Session, kind: str, actor: str | None) -> ConfigBackup:
    inv = build_inventory(db)
    raw = json.dumps(inv, default=str)
    snap = ConfigBackup(kind=kind, checksum=inv["manifest"]["checksum_sha256"], size_bytes=len(raw),
                        summary=inv["manifest"]["counts"], content=json.loads(raw), created_by=actor)
    db.add(snap)
    db.flush()
    for old in db.scalars(select(ConfigBackup).order_by(ConfigBackup.id.desc()).offset(SNAPSHOT_KEEP)):
        db.delete(old)
    return snap


# ---------------------------------------------------------------- import


class ImportErrorWithDetail(ValueError):
    pass


def validate(doc: dict) -> dict:
    m = doc.get("manifest") if isinstance(doc, dict) else None
    data = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(m, dict) or not isinstance(data, dict):
        raise ImportErrorWithDetail("Not a TagID inventory file (manifest/data missing)")
    if m.get("format") != FORMAT:
        raise ImportErrorWithDetail(f"Unknown format '{m.get('format')}'")
    if int(m.get("format_version", 0)) > FORMAT_VERSION:
        raise ImportErrorWithDetail(f"File format v{m.get('format_version')} is newer than this portal supports")
    if m.get("checksum_sha256") != checksum(data):
        raise ImportErrorWithDetail("Checksum mismatch — the file is corrupted or was edited")
    return data


def _pick(d: dict, fields: list[str]) -> dict:
    return {f: d.get(f) for f in fields}


def plan(db: Session, data: dict) -> dict:
    """Preview: what would be created, updated (with field differences) or left unchanged."""
    result: dict[str, dict] = {}

    def compare(kind, incoming, existing_map, key_fn, ser_fn, ignore=()):
        new, upd, same, conflicts = 0, 0, 0, []
        for item in incoming:
            k = key_fn(item)
            ex = existing_map.get(k)
            if ex is None:
                new += 1
                continue
            cur = ser_fn(ex)
            changed = sorted(f for f in item if f in cur and f not in ignore and cur[f] != item[f])
            if changed:
                upd += 1
                conflicts.append({"key": k, "fields": changed[:12]})
            else:
                same += 1
        result[kind] = {"new": new, "update": upd, "unchanged": same, "conflicts": conflicts[:100]}

    compare("clients", data.get("clients", []), {c.name: c for c in db.scalars(select(Client))},
            lambda x: x["name"], ser_client)
    compare("servers", data.get("servers", []), {s.name: s for s in db.scalars(select(Server)).unique()},
            lambda x: x["name"], ser_server)
    compare("domains", data.get("domains", []), {d.name: d for d in db.scalars(select(Domain))},
            lambda x: x["name"], ser_domain)
    svc_map = {svc_key(s): s for s in db.scalars(select(ApplicationVersion)).unique()}
    legacy: dict[str, list] = {}
    for k, v in list(svc_map.items()):
        legacy.setdefault(k.rsplit("|", 1)[0] + "|*", []).append(v)
    svc_map.update({k: v[0] for k, v in legacy.items() if len(v) == 1})
    compare("services", data.get("services", []), svc_map, lambda x: _legacy_key(x["key"]) if x["key"].count("|") < 4
            else x["key"], ser_service)
    compare("credentials", data.get("credentials", []),
            {cred_key(c): c for c in db.scalars(select(Credential)).unique()}, lambda x: x["key"], ser_credential,
            ignore=("has_secret", "password_changed_at"))
    result["dependencies"] = {"total": len(data.get("dependencies", []))}
    result["databases"] = {"total": len(data.get("databases", []))}
    result["domain_routes"] = {"total": len(data.get("domain_routes", []))}
    result["architecture_layouts"] = {"total": len(data.get("architecture_layouts", []))}
    result["secrets"] = {"total": len(data.get("secrets", []))}
    return result


def apply(db: Session, data: dict, *, mode: str, restore_secrets: bool, overwrite_secrets: bool, actor: str,
          store_secret_fn) -> dict:
    """Write the inventory. mode: 'merge' (create + update) or 'add_only' (create missing, keep existing)."""
    upd = mode == "merge"
    stats: dict[str, int] = {}

    def bump(k):
        stats[k] = stats.get(k, 0) + 1

    envs = {e.name: e for e in db.scalars(select(Environment))}
    for e in data.get("environments", []):
        if e["name"] not in envs:
            envs[e["name"]] = Environment(**e)
            db.add(envs[e["name"]])
            bump("environments_created")
    tags = {t.name: t for t in db.scalars(select(Tag))}
    for t in data.get("tags", []):
        if t["name"] not in tags:
            tags[t["name"]] = Tag(**t)
            db.add(tags[t["name"]])
    types = {t.name: t for t in db.scalars(select(CredentialType))}
    for t in data.get("credential_types", []):
        if t["name"] not in types:
            types[t["name"]] = CredentialType(**t)
            db.add(types[t["name"]])
    roles = {r.code: r for r in db.scalars(select(ServerRoleType))}
    for r in data.get("server_role_types", []):
        if r["code"] not in roles:
            roles[r["code"]] = ServerRoleType(code=r["code"], name=r["name"], sort_order=r.get("sort_order", 100))
            db.add(roles[r["code"]])
    db.flush()

    def env(name):
        if name not in envs:
            raise ImportErrorWithDetail(f"Unknown environment '{name}'")
        return envs[name]

    clients = {c.name: c for c in db.scalars(select(Client))}
    for item in data.get("clients", []):
        c = clients.get(item["name"])
        if c is None:
            c = Client()
            db.add(c)
            clients[item["name"]] = c
            bump("clients_created")
        elif not upd:
            continue
        else:
            bump("clients_updated")
        for f in CLIENT_F:
            if f in item:
                setattr(c, f, item[f])
        if "environment" in item:
            c.environment = envs.get(item["environment"]) if item["environment"] else None
    db.flush()

    servers = {s.name: s for s in db.scalars(select(Server)).unique()}
    for item in data.get("servers", []):
        s = servers.get(item["name"])
        if s is None:
            s = Server(spec=ServerSpec())
            db.add(s)
            servers[item["name"]] = s
            bump("servers_created")
        elif not upd:
            continue
        else:
            bump("servers_updated")
        for f in SERVER_F:
            if f in item:
                setattr(s, f, item[f])
        s.environment = env(item["environment"])
        codes = item["roles"] if "roles" in item else LEGACY_ROLE.get(item.get("role") or "", [])
        s.role_types = [roles[c] for c in codes if c in roles]
        names = item["clients"] if "clients" in item else ([item["client"]] if item.get("client") else [])
        keep = {link.client_id: link for link in s.client_links}
        s.client_links = [keep.get(clients[n].id) or ClientServer(client_id=clients[n].id) for n in names if n in clients]
        if "client_usage" in item:  # bundles older than 3.0.1 have none: keep what is set
            name_of = {clients[n].id: n for n in names if n in clients}
            for link in s.client_links:
                link.usage = item["client_usage"].get(name_of.get(link.client_id))
        if s.spec is None:
            s.spec = ServerSpec()
        for k, v in (item.get("spec") or {}).items():
            setattr(s.spec, k, v)
        if s.networks:
            s.networks = []
            db.flush()
        nets = []
        for n in item.get("networks", []):
            n = dict(n)
            if n.get("ip_type") in ("network", "management"):  # format 1
                n["label"] = n.get("label") or n["ip_type"]
                n["ip_type"] = "additional"
            nets.append(n)
        from .routers.servers import build_networks
        s.networks = build_networks(nets)
        s.tags = [tags[t] for t in item.get("tags", []) if t in tags]
    db.flush()

    domains = {d.name: d for d in db.scalars(select(Domain))}
    for item in data.get("domains", []):
        d = domains.get(item["name"])
        if d is None:
            d = Domain()
            db.add(d)
            domains[item["name"]] = d
            bump("domains_created")
        elif not upd:
            continue
        else:
            bump("domains_updated")
        for f in DOMAIN_F:
            if f in item:
                setattr(d, f, date.fromisoformat(item[f]) if f == "ssl_expires_at" and item[f] else item[f])
        d.client = clients.get(item.get("client")) if item.get("client") else None
        d.environment = envs.get(item.get("environment")) if item.get("environment") else None
        d.server = servers.get(item.get("server")) if item.get("server") else None
    db.flush()

    apps = {a.name: a for a in db.scalars(select(Application))}
    for item in data.get("applications", []):
        if item["name"] not in apps:
            apps[item["name"]] = Application(**item)
            db.add(apps[item["name"]])
    db.flush()

    svcs = {svc_key(s): s for s in db.scalars(select(ApplicationVersion)).unique()}
    # format-1 keys have no client part: match them to an existing instance when that is unambiguous
    by_legacy: dict[str, list] = {}
    for k, v in svcs.items():
        by_legacy.setdefault(k.rsplit("|", 1)[0] + "|*", []).append(v)

    def find_svc(key):
        if key in svcs:
            return svcs[key]
        cand = by_legacy.get(_legacy_key(key), [])
        return cand[0] if len(cand) == 1 else None

    for item in data.get("services", []):
        s = find_svc(item["key"])
        if s is None:
            if item["application"] not in apps:
                apps[item["application"]] = Application(name=item["application"])
                db.add(apps[item["application"]])
                db.flush()
            s = ApplicationVersion(application_id=apps[item["application"]].id)
            db.add(s)
            bump("services_created")
        elif not upd:
            continue
        else:
            bump("services_updated")
        for f in SERVICE_F:
            if f in item:
                setattr(s, f, item[f])
        s.server_id = servers[item["server"]].id if item.get("server") in servers else None
        s.environment_id = env(item["environment"]).id
        if "client" in item:
            s.client_id = clients[item["client"]].id if item.get("client") in clients else None
        elif s.client_id is None and s.server_id:  # format 1: a dedicated server tells us the client
            srv = db.get(Server, s.server_id)
            if srv and len(srv.client_links) == 1:
                s.client_id = srv.client_links[0].client_id
        if item.get("domain"):
            s.domain_id = domains[item["domain"]].id if item["domain"] in domains else None
        db.flush()
        db.refresh(s)
        svcs[item["key"]] = s
        svcs[svc_key(s)] = s

    existing_deps = {(d.from_service_id, d.to_service_id) for d in db.scalars(select(ServiceDependency))}
    for item in data.get("dependencies", []):
        a, b = find_svc(item["from"]), find_svc(item["to"])
        if a and b and (a.id, b.id) not in existing_deps:
            db.add(ServiceDependency(from_service_id=a.id, to_service_id=b.id, protocol=item.get("protocol"),
                                     port=item.get("port"), label=item.get("label")))
            existing_deps.add((a.id, b.id))
            bump("dependencies_created")
    db.flush()

    vault_name = get_vault().name
    creds = {cred_key(c): c for c in db.scalars(select(Credential)).unique()}
    for item in data.get("credentials", []):
        c = creds.get(item["key"])
        if c is None:
            c = Credential(secret_provider=vault_name, has_secret=False)
            db.add(c)
            bump("credentials_created")
        elif not upd:
            continue
        else:
            bump("credentials_updated")
        for f in CRED_F:
            if f in item:
                v = item[f]
                if f in ("expires_at", "next_rotation_at") and v:
                    v = date.fromisoformat(v)
                setattr(c, f, v)
        if item["type"] not in types:
            types[item["type"]] = CredentialType(name=item["type"])
            db.add(types[item["type"]])
            db.flush()
        c.credential_type_id = types[item["type"]].id
        if "kind" not in item:  # bundles older than 3.0.1: SSH-style types become SSH logins, as migration 0006 does
            t = types[item["type"]]
            ssh = t.default_port == 22 or t.name.lower() in ("ssh", "root", "server user")
            c.kind, c.auth_method = ("ssh", "password") if ssh else ("access", None)
        c.environment_id = env(item["environment"]).id
        c.client_id = clients[item["client"]].id if item.get("client") in clients else None
        c.server_id = servers[item["server"]].id if item.get("server") in servers else None
        linked = find_svc(item["linked_service"]) if item.get("linked_service") else None
        c.service_id = linked.id if linked else None
        c.tags = [tags[t] for t in item.get("tags", []) if t in tags]
        db.flush()
        db.refresh(c)
        creds[item["key"]] = c

    existing_dbs = {(d.server.name, d.name, d.port): d for d in db.scalars(select(Database)).unique()}
    for item in data.get("databases", []):
        if item["server"] not in servers:
            continue
        key = (item["server"], item["name"], item.get("port"))
        d = existing_dbs.get(key)
        if d is None:
            d = Database(server_id=servers[item["server"]].id, name=item["name"])
            db.add(d)
            existing_dbs[key] = d
            bump("databases_created")
        elif not upd:
            continue
        d.engine, d.port, d.notes = item.get("engine") or "postgresql", item.get("port"), item.get("notes")
        d.client_id = clients[item["client"]].id if item.get("client") in clients else None
        d.environment_id = envs[item["environment"]].id if item.get("environment") in envs else None
        inst = find_svc(item["instance"]) if item.get("instance") else None
        d.instance_id = inst.id if inst else None
        d.connections = [x for x in (find_svc(k) for k in item.get("connections", [])) if x]
    db.flush()

    have_routes = {(r.domain.name, r.path) for r in db.scalars(select(DomainRoute)).unique()}
    for item in data.get("domain_routes", []):
        if item["domain"] not in domains or (item["domain"], item["path"]) in have_routes:
            continue
        inst = find_svc(item["upstream_instance"]) if item.get("upstream_instance") else None
        db.add(DomainRoute(domain_id=domains[item["domain"]].id, path=item["path"], notes=item.get("notes"),
                           upstream_port=item.get("upstream_port"), upstream_instance_id=inst.id if inst else None,
                           upstream_server_id=servers[item["upstream_server"]].id
                           if item.get("upstream_server") in servers else None))
        have_routes.add((item["domain"], item["path"]))
        bump("routes_created")
    db.flush()

    if restore_secrets:
        for sec in data.get("secrets", []):
            c = creds.get(sec["credential"])
            if c is None or (c.has_secret and not overwrite_secrets):
                bump("secrets_skipped")
                continue
            store_secret_fn(db, c, sec["password"], actor, "Restored from recovery bundle", is_change=False)
            bump("secrets_restored")

    for item in data.get("architecture_layouts", []):
        c = clients.get(item["client"])
        if c is None:
            continue
        row = db.get(ArchitectureLayout, c.id)
        if row is None or upd:
            db.merge(ArchitectureLayout(client_id=c.id, layout=item["layout"], updated_by=actor))
            bump("layouts_restored")

    if not db.scalar(select(VersionHistory.id).limit(1)):
        for h in data.get("version_history", []):
            db.add(VersionHistory(application_name=h["application"], component=h["component"],
                                  server_name=h.get("server"), environment_name=h["environment"],
                                  old_version=h.get("old_version"), new_version=h["new_version"],
                                  changed_by=h.get("changed_by"), changed_at=datetime.fromisoformat(h["changed_at"]),
                                  notes=h.get("notes"), client_name=h.get("client"), image=h.get("image"),
                                  github_url=h.get("github_url"), source=h.get("source") or "manual"))

    # Release / deployment groups: added when missing (matched by kind + name); members whose server or client
    # is not in this inventory are skipped.
    have_groups = {(g.kind, g.name) for g in db.scalars(select(TargetGroup))}
    for g in data.get("groups", []):
        if (g["kind"], g["name"]) in have_groups:
            continue
        e = db.scalar(select(Environment).where(Environment.name == g["environment"])) if g.get("environment") else None
        grp = TargetGroup(kind=g["kind"], name=g["name"], description=g.get("description"),
                          color=g.get("color") or "#6b7280", environment_id=e.id if e else None)
        seen = set()
        for i, m in enumerate(g.get("members", [])):
            srv = servers.get(m["server"]) if m.get("server") else None
            cli = clients.get(m["client"]) if m.get("client") else None
            if (m.get("server") and srv is None) or (m.get("client") and cli is None) or (srv is None and cli is None):
                continue
            k = (srv.id if srv else None, cli.id if cli else None)
            if k in seen:
                continue
            seen.add(k)
            grp.members.append(TargetGroupMember(server_id=k[0], client_id=k[1], label=m.get("label"), sort_order=i))
        db.add(grp)
        bump("groups_restored")
    db.flush()
    return stats
