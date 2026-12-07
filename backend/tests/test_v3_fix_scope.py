"""3.0.0 release review fixes: environment scoping in the client / server infrastructure views, Nginx routes and
architecture layouts; Servers CSV export filters; deleting a server that still has database records."""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import engine
from app.main import app
from app.routers import auth as auth_router

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"
DEV_PW = "D3vOnly!Passw0rd#x"
# Names that only exist in PROD: a DEV-only user must never see them
PROD_NAMES = ["prod-db", "prod-app", "prod-nginx", "alpha_prod_secretdb", "alpha-prod.example.com",
              "secret-prod.example.com", "Billing"]


@pytest.fixture(scope="module")
def admin():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, config_backups, report_runs, app_settings, databases, "
            "domain_routes RESTART IDENTITY CASCADE"))
        c.execute(text("DELETE FROM server_role_types WHERE NOT is_system"))
    auth_router._attempts.clear()  # the whole suite shares one client IP for the login rate limit
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c
    auth_router._attempts.clear()  # leave the login budget for the next test modules


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


def post(c, path, body):
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture(scope="module")
def world(admin):
    """Client Alpha runs in PROD and DEV. A DEV-only user (Admin role) must see only the DEV half."""
    env = ids(admin, "/api/environments")
    alpha = post(admin, "/api/clients", {"name": "Alpha"})["id"]
    srv = {}
    for name, e, roles in (("prod-db", "PROD", ["database"]), ("prod-nginx", "PROD", ["proxy"]),
                           ("prod-app", "PROD", ["application"]), ("dev-app", "DEV", ["application"])):
        srv[name] = post(admin, "/api/servers", {"name": name, "environment_id": env[e], "roles": roles,
                                                 "client_ids": [alpha]})["id"]
    tagid = post(admin, "/api/applications", {"name": "TagID"})["id"]
    billing = post(admin, "/api/applications", {"name": "Billing"})["id"]

    def inst(app_id, component, server, e, domain_id=None):
        return post(admin, "/api/deployments", {
            "application_id": app_id, "component": component, "server_id": srv[server], "environment_id": env[e],
            "client_id": alpha, "port": 8000, "service_type": "api", "current_version": "1.0",
            "domain_id": domain_id})["id"]

    prod_api, dev_api = inst(tagid, "api", "prod-app", "PROD"), inst(tagid, "api", "dev-app", "DEV")
    inst(billing, "billing", "prod-app", "PROD")
    post(admin, "/api/databases", {"name": "alpha_dev", "server_id": srv["dev-app"], "client_id": alpha,
                                   "connection_ids": [dev_api]})
    post(admin, "/api/databases", {"name": "alpha_prod_secretdb", "server_id": srv["prod-db"], "client_id": alpha,
                                   "connection_ids": [prod_api, dev_api]})
    dom = {}
    dom["prod"] = post(admin, "/api/domains", {"name": "alpha-prod.example.com", "server_id": srv["prod-nginx"],
                                               "client_id": alpha})["id"]
    dom["dev"] = post(admin, "/api/domains", {"name": "alpha-dev.example.com", "server_id": srv["dev-app"],
                                              "client_id": alpha})["id"]
    # no environment recorded: visible to everybody, but its PROD route / entry server are not
    dom["shared"] = post(admin, "/api/domains", {"name": "alpha-shared.example.com", "client_id": alpha})["id"]
    # a PROD domain whose Nginx sends traffic to the DEV container
    dom["secret"] = post(admin, "/api/domains", {"name": "secret-prod.example.com", "server_id": srv["prod-nginx"],
                                                 "client_id": alpha})["id"]
    route = {
        "prod": post(admin, f"/api/domains/{dom['prod']}/routes", {"path": "/api", "upstream_instance_id": prod_api}),
        "dev": post(admin, f"/api/domains/{dom['dev']}/routes", {"path": "/api", "upstream_instance_id": dev_api}),
        "shared_dev": post(admin, f"/api/domains/{dom['shared']}/routes",
                           {"path": "/dev", "upstream_instance_id": dev_api}),
        "shared_prod": post(admin, f"/api/domains/{dom['shared']}/routes",
                            {"path": "/prod", "upstream_instance_id": prod_api}),
        "secret": post(admin, f"/api/domains/{dom['secret']}/routes", {"path": "/x", "upstream_instance_id": dev_api}),
    }
    inst(tagid, "ui", "dev-app", "DEV", domain_id=dom["secret"])  # a DEV container that names the PROD domain
    role = ids(admin, "/api/roles")["Admin"]
    post(admin, "/api/users", {"username": "devonly", "password": DEV_PW, "must_change_password": False,
                               "role_ids": [role], "all_environments": False, "environment_ids": [env["DEV"]]})
    with TestClient(app, headers=H) as dev:
        assert dev.post("/api/auth/login", json={"username": "devonly", "password": DEV_PW}).status_code == 200
        yield {"env": env, "alpha": alpha, "srv": srv, "dom": dom, "route": route, "dev": dev,
               "prod_api": prod_api, "dev_api": dev_api}


def hidden(payload) -> list[str]:
    raw = json.dumps(payload)
    return [n for n in PROD_NAMES if n in raw]


# ---------------------------------------------------------------- UPG-3 / P23-1


def test_client_infrastructure_is_scoped(admin, world):
    dev, alpha = world["dev"], world["alpha"]
    full = admin.get(f"/api/clients/{alpha}/infrastructure").json()
    assert {d["name"] for d in full["databases"]} == {"alpha_dev", "alpha_prod_secretdb"}
    assert len(full["domains"]) == 4

    infra = dev.get(f"/api/clients/{alpha}/infrastructure")
    assert infra.status_code == 200
    data = infra.json()
    assert hidden(data) == []
    assert [s["name"] for s in data["servers"]] == ["dev-app"]
    assert [d["name"] for d in data["databases"]] == ["alpha_dev"]
    doms = {d["name"]: d for d in data["domains"]}
    assert set(doms) == {"alpha-dev.example.com", "alpha-shared.example.com"}
    assert [r["path"] for r in doms["alpha-shared.example.com"]["routes"]] == ["/dev"]
    assert doms["alpha-dev.example.com"]["entry_server"] == "dev-app"


def test_hosted_clients_is_scoped(admin, world):
    dev, srv = world["dev"], world["srv"]
    full = admin.get(f"/api/servers/{srv['dev-app']}/hosted").json()
    assert "secret-prod.example.com" in json.dumps(full)

    data = dev.get(f"/api/servers/{srv['dev-app']}/hosted").json()
    assert hidden(data) == []
    group = next(g for g in data["clients"] if g["client"] and g["client"]["name"] == "Alpha")
    assert {d["name"] for d in group["domains"]} == {"alpha-dev.example.com", "alpha-shared.example.com"}
    assert [d["name"] for i in group["instances"] for d in i["databases"]] == ["alpha_dev"]


def test_client_card_counts_are_scoped(admin, world):
    dev, alpha = world["dev"], world["alpha"]
    a = admin.get(f"/api/clients/{alpha}").json()
    assert (a["database_count"], a["domain_count"], a["applications"]) == (2, 4, ["Billing", "TagID"])
    d = dev.get(f"/api/clients/{alpha}").json()
    assert (d["server_count"], d["database_count"], d["domain_count"], d["applications"]) == (1, 1, 2, ["TagID"])
    listed = next(c for c in dev.get("/api/clients").json() if c["id"] == alpha)
    assert (listed["database_count"], listed["domain_count"]) == (1, 2)


# ---------------------------------------------------------------- P23-2


def test_routes_on_other_environments_cannot_be_changed(admin, world):
    dev, dom, route = world["dev"], world["dom"], world["route"]
    body = {"path": "/evil", "upstream_instance_id": world["dev_api"]}
    assert dev.post(f"/api/domains/{dom['prod']}/routes", json=body).status_code == 404
    assert dev.put(f"/api/domain-routes/{route['prod']['id']}", json=body).status_code == 404
    assert dev.delete(f"/api/domain-routes/{route['prod']['id']}").status_code == 404
    # a domain without an environment, but the route's current upstream is in PROD
    assert dev.put(f"/api/domain-routes/{route['shared_prod']['id']}", json=body).status_code == 404
    assert dev.delete(f"/api/domain-routes/{route['shared_prod']['id']}").status_code == 404
    # the domain itself
    assert dev.put(f"/api/domains/{dom['prod']}", json={"name": "alpha-prod.example.com"}).status_code == 404
    assert dev.delete(f"/api/domains/{dom['prod']}").status_code == 404

    # nothing in PROD changed
    prod = next(d for d in admin.get("/api/domains").json() if d["id"] == dom["prod"])
    assert [(r["path"], r["upstream_server"]["name"]) for r in prod["routes"]] == [("/api", "prod-app")]
    shared = next(d for d in admin.get("/api/domains").json() if d["id"] == dom["shared"])
    assert [r["path"] for r in shared["routes"]] == ["/dev", "/prod"]

    # what the user can see still works
    r = dev.put(f"/api/domain-routes/{route['shared_dev']['id']}", json={"path": "/dev2",
                                                                         "upstream_instance_id": world["dev_api"]})
    assert r.status_code == 200, r.text
    r = dev.post(f"/api/domains/{dom['dev']}/routes", json={"path": "/ui", "upstream_instance_id": world["dev_api"]})
    assert r.status_code == 201, r.text
    assert dev.delete(f"/api/domain-routes/{r.json()['id']}").status_code == 204
    assert admin.put(f"/api/domain-routes/{route['shared_dev']['id']}",
                     json={"path": "/dev", "upstream_instance_id": world["dev_api"]}).status_code == 200


# ---------------------------------------------------------------- P23-3


def _layout(nodes, edges=(), theme="technical"):
    return {"theme": theme, "nodes": list(nodes), "edges": list(edges)}


def _node(nid, x, kind=None, **data):
    return {"id": nid, "position": {"x": x, "y": 0}, "data": {"kind": kind or "server", **data}}


def _edge(eid, source, target):
    return {"id": eid, "source": source, "target": target, "data": {"kind": "manual"}}


@pytest.mark.parametrize("base", ["/api/architecture/full", "client"])
def test_layout_hides_and_keeps_other_environments(admin, world, base):
    dev = world["dev"]
    if base == "client":
        base = f"/api/clients/{world['alpha']}/architecture"
    admin_layout = _layout(
        [_node("srv:prod-db", 1, label="PROD DB renamed"), _node("srv:dev-app", 2),
         _node("dom:alpha-prod.example.com", 3, kind="domain"), _node("c:1", 4, kind="custom", label="Cloudflare")],
        [_edge("m:1", "c:1", "srv:prod-db"), _edge("m:2", "c:1", "srv:dev-app")])
    assert admin.put(base, json={"layout": admin_layout}).status_code == 200

    got = dev.get(base).json()
    assert hidden(got) == []
    assert {n["id"] for n in got["saved"]["nodes"]} == {"srv:dev-app", "c:1"}
    assert [e["id"] for e in got["saved"]["edges"]] == ["m:2"]

    # the DEV-only user saves: only what they can see changes; PROD positions, names and connections stay
    mine = _layout([_node("srv:dev-app", 20), _node("c:2", 5, kind="note", label="Note"),
                    _node("srv:prod-db", 999, label="hijacked")],
                   [_edge("m:3", "c:2", "srv:dev-app"), _edge("m:4", "c:2", "srv:prod-db")], theme="professional")
    assert dev.put(base, json={"layout": mine}).status_code == 200

    saved = admin.get(base).json()["saved"]
    nodes = {n["id"]: n for n in saved["nodes"]}
    assert set(nodes) == {"srv:prod-db", "dom:alpha-prod.example.com", "srv:dev-app", "c:2"}
    assert nodes["srv:prod-db"]["position"]["x"] == 1 and nodes["srv:prod-db"]["data"]["label"] == "PROD DB renamed"
    assert nodes["srv:dev-app"]["position"]["x"] == 20
    assert {e["id"] for e in saved["edges"]} == {"m:1", "m:3"}
    assert saved["theme"] == "professional"

    # resetting the shared layout is for users who see every environment
    assert dev.delete(base).status_code == 403
    assert admin.get(base).json()["saved"] is not None
    assert admin.delete(base).status_code == 204
    assert admin.get(base).json()["saved"] is None


# ---------------------------------------------------------------- P23-8


def _csv_names(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return sorted(r["Server Name"] for r in csv.DictReader(io.StringIO(resp.text)))


def test_export_uses_role_and_client_filters(admin, world):
    env = world["env"]
    post(admin, "/api/servers", {"name": "new-srv", "environment_id": env["DEV"]})
    for params in ({"role": "none"}, {"role": "database"}, {"client_id": world["alpha"]}):
        listed = sorted(s["name"] for s in admin.get("/api/servers", params=params).json())
        assert _csv_names(admin.get("/api/servers/export", params=params)) == listed, params
    assert _csv_names(admin.get("/api/servers/export", params={"role": "none"})) == ["new-srv"]


# ---------------------------------------------------------------- P23-10


def test_server_with_databases_is_not_deleted_silently(admin, world):
    env = world["env"]
    s = post(admin, "/api/servers", {"name": "db-box", "environment_id": env["DEV"], "roles": ["database"]})["id"]
    d = post(admin, "/api/databases", {"name": "keep_me", "server_id": s})["id"]
    r = admin.delete(f"/api/servers/{s}")
    assert r.status_code == 409 and "keep_me" in r.json()["detail"]
    assert "keep_me" in [x["name"] for x in admin.get("/api/databases").json()]
    assert admin.delete(f"/api/databases/{d}").status_code == 204
    assert admin.delete(f"/api/servers/{s}").status_code == 204
