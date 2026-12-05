"""CloudOps 3.0 Phase 2/3: multi-role servers, optional IPs, shared servers, instances per client,
shared databases, Nginx routes, client/server views and relation-based diagrams."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import engine
from app.main import app

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"


@pytest.fixture(scope="module")
def admin():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, config_backups, report_runs, app_settings, databases, "
            "domain_routes RESTART IDENTITY CASCADE"))
        c.execute(text("DELETE FROM server_role_types WHERE NOT is_system"))
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


def server(c, name, env, roles, networks=(), client_ids=()):
    r = c.post("/api/servers", json={"name": name, "environment_id": env, "roles": list(roles),
                                     "networks": list(networks), "client_ids": list(client_ids)})
    assert r.status_code == 201, r.text
    return r.json()


def test_server_roles_and_optional_ips(admin):
    env = ids(admin, "/api/environments")
    assert "SIMULATION" in env
    codes = {r["code"] for r in admin.get("/api/server-roles").json()}
    assert {"proxy", "web", "frontend", "application", "worker", "database", "cache", "monitoring", "storage",
            "shared", "other"} <= codes

    # custom role
    r = admin.post("/api/server-roles", json={"code": "rfid_gateway", "name": "RFID Gateway"})
    assert r.status_code == 201, r.text
    custom_id = r.json()["id"]
    system_id = next(x["id"] for x in admin.get("/api/server-roles").json() if x["code"] == "proxy")
    assert admin.delete(f"/api/server-roles/{system_id}").status_code == 400

    # no IPs at all is fine
    s = server(admin, "no-ip-box", env["DEV"], ["other"])
    assert s["networks"] == [] and s["primary_ip"] is None and s["roles"] == ["other"]

    # several roles + custom role; IPs optional; primary picked automatically (private first)
    s = server(admin, "all-in-one", env["SIMULATION"], ["proxy", "frontend", "application", "database", "cache",
                                                       "rfid_gateway"],
               [{"ip_type": "public", "ip_address": "52.0.0.9"}, {"ip_type": "private", "ip_address": "10.0.0.9"},
                {"ip_type": "vpn", "ip_address": "100.64.0.9", "label": "NetBird"},
                {"ip_type": "additional", "ip_address": "10.1.0.9"}, {"ip_type": "additional", "ip_address": "10.2.0.9"}])
    assert s["primary_ip"] == "10.0.0.9"
    assert sum(n["is_primary"] for n in s["networks"]) == 1
    assert s["roles"][:2] == ["proxy", "frontend"] and "rfid_gateway" in s["roles"]
    assert admin.delete(f"/api/server-roles/{custom_id}").status_code == 409  # in use

    # explicit primary survives an update that changes it
    body = {"name": "all-in-one", "environment_id": env["SIMULATION"], "roles": ["application"],
            "networks": [{"ip_type": "public", "ip_address": "52.0.0.9", "is_primary": True},
                         {"ip_type": "private", "ip_address": "10.0.0.9"}]}
    r = admin.put(f"/api/servers/{s['id']}", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["primary_ip"] == "52.0.0.9" and r.json()["roles"] == ["application"]

    # validation: two primaries, duplicate IP, unknown role
    bad = {**body, "networks": [{"ip_type": "public", "ip_address": "52.0.0.9", "is_primary": True},
                                {"ip_type": "private", "ip_address": "10.0.0.9", "is_primary": True}]}
    assert admin.put(f"/api/servers/{s['id']}", json=bad).status_code == 422
    dup = {**body, "networks": [{"ip_type": "public", "ip_address": "52.0.0.9"},
                                {"ip_type": "additional", "ip_address": "52.0.0.9"}]}
    assert admin.put(f"/api/servers/{s['id']}", json=dup).status_code == 422
    assert admin.put(f"/api/servers/{s['id']}", json={**body, "roles": ["nope"]}).status_code == 400

    none = admin.get("/api/servers", params={"role": "none"}).json()
    assert none == []
    assert [x["name"] for x in admin.get("/api/servers", params={"role": "other"}).json()] == ["no-ip-box"]


def test_twelve_clients_on_one_server_and_shared_db(admin):
    env = ids(admin, "/api/environments")
    names = [f"Client{i:02d}" for i in range(1, 13)]
    cids = [admin.post("/api/clients", json={"name": n, "environment_id": env["PROD"]}).json()["id"] for n in names]
    nginx = server(admin, "srv-p-nginx", env["PROD"], ["proxy"], [{"ip_type": "public", "ip_address": "52.10.0.1"}],
                   cids)
    app_srv = server(admin, "srv-p-app-shared", env["PROD"], ["application", "worker"],
                     [{"ip_type": "private", "ip_address": "10.129.0.106"}], cids)
    db_srv = server(admin, "srv-p-03-db", env["PROD"], ["database"], [{"ip_type": "private", "ip_address": "10.129.0.3"}],
                    cids[:3])
    assert app_srv["shared"] is True and len(app_srv["clients"]) == 12

    a = admin.post("/api/applications", json={"name": "TagID API"}).json()
    pg = admin.post("/api/applications", json={"name": "PostgreSQL"}).json()
    engine_inst = admin.post("/api/deployments", json={
        "application_id": pg["id"], "component": "postgres", "server_id": db_srv["id"], "environment_id": env["PROD"],
        "current_version": "18.1", "service_type": "database", "port": 5432}).json()
    inst = {}
    for i, cid in enumerate(cids):
        r = admin.post("/api/deployments", json={
            "application_id": a["id"], "component": "backend", "server_id": app_srv["id"], "environment_id": env["PROD"],
            "client_id": cid, "container_name": f"tagid-api-{i + 1:02d}", "port": 8100 + i, "current_version": "4.27.0",
            "service_type": "api"})
        assert r.status_code == 201, r.text  # same app/component/server/env, different client: allowed
        inst[cid] = r.json()
    dup = admin.post("/api/deployments", json={
        "application_id": a["id"], "component": "backend", "server_id": app_srv["id"], "environment_id": env["PROD"],
        "client_id": cids[0], "current_version": "1"})
    assert dup.status_code == 409

    # one shared database server, one database per client
    for i, cid in enumerate(cids[:3]):
        r = admin.post("/api/databases", json={"name": f"tagid_c{i + 1}", "server_id": db_srv["id"], "client_id": cid,
                                               "port": 5432, "instance_id": engine_inst["id"],
                                               "connection_ids": [inst[cid]["id"]]})
        assert r.status_code == 201, r.text
    assert admin.post("/api/databases", json={"name": "tagid_c1", "server_id": db_srv["id"], "port": 5432}).status_code == 409

    # shared Nginx: domain on the proxy, routed to client 1's container
    d = admin.post("/api/domains", json={"name": "c1.tagid.example", "server_id": nginx["id"], "client_id": cids[0]}).json()
    assert d["client"]["name"] == "Client01" and d["target"] == "52.10.0.1"
    r = admin.post(f"/api/domains/{d['id']}/routes", json={"path": "/api", "upstream_instance_id": inst[cids[0]]["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["upstream_port"] == 8100 and r.json()["upstream_server"]["name"] == "srv-p-app-shared"
    assert "Client01" in r.json()["upstream_instance_label"]

    # server view: all 12 clients with their containers and ports; DB mapping for the first three
    hosted = admin.get(f"/api/servers/{app_srv['id']}/hosted").json()
    clients = {g["client"]["name"]: g for g in hosted["clients"] if g["client"]}
    assert len(clients) == 12
    c1 = clients["Client01"]["instances"][0]
    assert (c1["container_name"], c1["port"], c1["version"]) == ("tagid-api-01", 8100, "4.27.0")
    assert c1["databases"][0]["name"] == "tagid_c1" and c1["databases"][0]["server"] == "srv-p-03-db"
    dbv = admin.get(f"/api/servers/{db_srv['id']}/hosted").json()
    db_clients = {g["client"]["name"]: g for g in dbv["clients"] if g["client"]}
    assert db_clients["Client02"]["databases"][0]["name"] == "tagid_c2"
    assert "TagID API / backend" in db_clients["Client02"]["databases"][0]["used_by"]

    # client view: dedicated vs shared, what each server is used for
    infra = admin.get(f"/api/clients/{cids[0]}/infrastructure").json()
    by_name = {s["name"]: s for s in infra["servers"]}
    assert set(by_name) == {"srv-p-nginx", "srv-p-app-shared", "srv-p-03-db"}
    assert all(s["shared"] for s in by_name.values())
    assert "nginx" in by_name["srv-p-nginx"]["used_for"] and "database" in by_name["srv-p-03-db"]["used_for"]
    assert infra["instances"][0]["databases"][0]["name"] == "tagid_c1"
    assert infra["domains"][0]["routes"][0]["port"] == 8100
    assert {x["name"] for x in infra["databases"]} == {"tagid_c1"}
    c = admin.get(f"/api/clients/{cids[0]}").json()
    assert (c["server_count"], c["shared_server_count"], c["service_count"], c["database_count"]) == (3, 3, 1, 1)
    assert c["applications"] == ["TagID API"]

    # client diagram: only this client's container, the shared DB engine and its own database
    g = admin.get(f"/api/clients/{cids[0]}/architecture").json()["generated"]
    labels = [n["data"]["label"] for n in g["nodes"]]
    assert labels.count("backend") == 1 and "postgres" in labels and "tagid_c1" in labels and "tagid_c2" not in labels
    kinds = {e["data"]["kind"] for e in g["edges"]}
    assert {"dns", "route", "proxy", "db"} <= kinds and "inferred" not in kinds
    proxy_edge = next(e for e in g["edges"] if e["data"]["kind"] == "proxy")
    assert proxy_edge["source"] == "srv:srv-p-nginx" and proxy_edge["label"] == "c1.tagid.example/api :8100"

    # full view: every client's container on the shared server, saved layout round-trip
    full = admin.get("/api/architecture/full").json()
    assert [n["data"]["label"] for n in full["generated"]["nodes"]].count("backend") == 12
    assert full["generated"]["summary"]["shared_servers"] == 3
    layout = {"nodes": [{"id": "srv:srv-p-03-db", "position": {"x": 1, "y": 2}}], "edges": []}
    assert admin.put("/api/architecture/full", json={"layout": layout}).status_code == 200
    assert admin.get("/api/architecture/full").json()["saved"]["nodes"][0]["position"] == {"x": 1, "y": 2}

    # unlink / relink keeps everything else
    assert admin.delete(f"/api/clients/{cids[11]}/servers/{app_srv['id']}").status_code == 204
    assert len(admin.get(f"/api/servers/{app_srv['id']}").json()["clients"]) == 11
    assert admin.post(f"/api/clients/{cids[11]}/servers", json={"server_id": app_srv["id"]}).status_code == 201
    assert admin.post(f"/api/clients/{cids[11]}/servers", json={"server_id": app_srv["id"]}).status_code == 409

    actions = {a["action"] for a in admin.get("/api/audit-logs", params={"page_size": 200}).json()["items"]}
    assert {"DATABASE_CREATED", "DOMAIN_ROUTE_CREATED", "CLIENT_SERVER_LINKED", "CLIENT_SERVER_UNLINKED",
            "SERVER_ROLE_CREATED"} <= actions


def test_backup_round_trip_keeps_shared_mapping(admin):
    doc = admin.get("/api/backup/inventory").json()
    assert doc["manifest"]["format_version"] == 2
    data = doc["data"]
    app_srv = next(s for s in data["servers"] if s["name"] == "srv-p-app-shared")
    assert len(app_srv["clients"]) == 12 and app_srv["roles"] == ["application", "worker"]
    assert len(data["databases"]) == 3 and data["domain_routes"][0]["path"] == "/api"
    assert any(r["code"] == "rfid_gateway" for r in data["server_role_types"])
    plan = admin.post("/api/backup/import/preview",
                      files={"file": ("i.json", __import__("json").dumps(doc))}).json()["plan"]
    assert plan["servers"]["new"] == 0 and plan["services"]["new"] == 0


def test_developer_cannot_change_mapping(admin):
    env = ids(admin, "/api/environments")
    dev_role = ids(admin, "/api/roles")["Developer"]
    pw = "Dev3l0per!Passw0rd"
    r = admin.post("/api/users", json={"username": "dev1", "full_name": "Dev", "password": pw, "role_ids": [dev_role],
                                       "all_environments": True})
    assert r.status_code == 201, r.text
    with TestClient(app, headers=H) as dev:
        dev.post("/api/auth/login", json={"username": "dev1", "password": pw})
        dev.post("/api/auth/change-password", json={"current_password": pw, "new_password": pw + "x"})
        srv = ids(admin, "/api/servers")["srv-p-03-db"]
        assert dev.get(f"/api/servers/{srv}/hosted").status_code == 200
        assert dev.post("/api/databases", json={"name": "x", "server_id": srv}).status_code == 403
        assert dev.post("/api/server-roles", json={"code": "x1", "name": "X1"}).status_code == 403
        cid = ids(admin, "/api/clients")["Client01"]
        assert dev.post(f"/api/clients/{cid}/servers", json={"server_id": srv}).status_code == 403
        assert dev.put("/api/architecture/full", json={"layout": {}}).status_code == 403
        assert env  # env lookup visible
