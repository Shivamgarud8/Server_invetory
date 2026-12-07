"""3.0.0 release review, "ui" group: importer fixes (P23-5, P23-6) and the API contracts the UI fixes rely on
(FE-2 keep request targets, FE-3 old diagram ids, FE-4 GitHub link, FE-5 Architecture permissions)."""

import csv
import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import text

from app.db import engine
from app.main import app
from app.routers import auth as auth_router

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"


@pytest.fixture(scope="module")
def admin():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, app_settings, target_groups, deployment_requests, "
            "architecture_layouts, databases, domain_routes RESTART IDENTITY CASCADE"))
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


def xlsx(rows) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def nets(c, sid):
    s = c.get(f"/api/servers/{sid}").json()
    return sorted((n["ip_type"], n["ip_address"].split("/")[0], n["label"], n["is_primary"]) for n in s["networks"])


def user_with(admin, name, perms):
    """A signed-in client for a user who has exactly these permissions (custom allows, no role)."""
    pw = "S0me!Passw0rd#x"
    r = admin.post("/api/users", json={"username": name, "full_name": name, "password": pw, "role_ids": [],
                                       "overrides": [{"code": p, "granted": True} for p in perms],
                                       "all_environments": True})
    assert r.status_code == 201, r.text
    auth_router._attempts.clear()  # the whole suite shares one client IP for the login rate limit
    c = TestClient(app, headers=H)
    c.post("/api/auth/login", json={"username": name, "password": pw})
    c.post("/api/auth/change-password", json={"current_password": pw, "new_password": pw + "y"})
    assert c.get("/api/auth/me").status_code == 200, f"{name} could not sign in"
    return c


# ---------------------------------------------------------------- P23-6 servers CSV round trip


def test_reimporting_servers_export_keeps_vpn_and_additional_ips(admin):
    env = ids(admin, "/api/environments")
    r = admin.post("/api/servers", json={"name": "rt-box", "environment_id": env["PROD"], "roles": ["application"],
                                         "networks": [
                                             {"ip_type": "private", "ip_address": "10.0.0.7"},
                                             {"ip_type": "vpn", "ip_address": "100.64.0.7", "is_primary": True},
                                             {"ip_type": "additional", "ip_address": "10.9.0.7", "label": "backup-net"},
                                         ]})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    before = nets(admin, sid)
    assert len(before) == 3

    export = admin.get("/api/servers/export").content
    r = admin.post("/api/import/servers", files={"file": ("servers.csv", export)}, data={"dry_run": "false"}).json()
    assert not r["errors"], r
    assert r["counts"]["update"] == 1, r
    assert "VPN / NetBird IP" not in r["unmapped_columns"] and "Additional IPs" not in r["unmapped_columns"], r
    assert nets(admin, sid) == before  # same IPs, same labels, same primary

    # A sheet with only some IP columns changes only those IP types
    sheet = xlsx([["Server Name", "Environment", "Public IP"], ["rt-box", "PROD", "203.0.113.7"]])
    r = admin.post("/api/import/servers", files={"file": ("s.xlsx", sheet)}, data={"dry_run": "false"}).json()
    assert not r["errors"], r
    assert nets(admin, sid) == sorted(before + [("public", "203.0.113.7", None, False)])

    # A new private IP replaces the old private one; the others stay
    sheet = xlsx([["Server Name", "Environment", "Private IP"], ["rt-box", "PROD", "10.0.0.8"]])
    admin.post("/api/import/servers", files={"file": ("s.xlsx", sheet)}, data={"dry_run": "false"})
    after = nets(admin, sid)
    assert ("private", "10.0.0.8", None, False) in after and not any(ip == "10.0.0.7" for _, ip, _, _ in after)
    assert ("vpn", "100.64.0.7", None, True) in after and ("additional", "10.9.0.7", "backup-net", False) in after

    # The Primary IP column of the export picks the primary again
    rows = list(csv.reader(io.StringIO(admin.get("/api/servers/export").content.decode("utf-8-sig"))))
    head = rows[0]
    rows[1][head.index("Primary IP")] = "10.0.0.8"
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    r = admin.post("/api/import/servers", files={"file": ("s.csv", buf.getvalue().encode())},
                   data={"dry_run": "false"}).json()
    assert not r["errors"], r
    assert [ip for _, ip, _, primary in nets(admin, sid) if primary] == ["10.0.0.8"]


# ---------------------------------------------------------------- P23-5 versions import on shared servers


@pytest.fixture(scope="module")
def shared(admin):
    env = ids(admin, "/api/environments")
    ca = admin.post("/api/clients", json={"name": "Alpha"}).json()
    cb = admin.post("/api/clients", json={"name": "Beta"}).json()
    s = admin.post("/api/servers", json={"name": "shared-all", "environment_id": env["PROD"], "roles": ["application"],
                                         "client_ids": [ca["id"], cb["id"]]}).json()
    a = admin.post("/api/applications", json={"name": "TagID"}).json()
    inst = {}
    for cli in (ca, cb):
        r = admin.post("/api/deployments", json={"application_id": a["id"], "component": "api", "server_id": s["id"],
                                                 "environment_id": env["PROD"], "client_id": cli["id"],
                                                 "current_version": "v1.0"})
        assert r.status_code == 201, r.text
        inst[cli["name"]] = r.json()["id"]
    return {"env": env, "server": s, "app": a, "inst": inst}


def versions_of(admin, inst):
    by_id = {d["id"]: d["current_version"] for d in admin.get("/api/deployments").json()}
    return {name: by_id[i] for name, i in inst.items()}


def test_versions_import_without_client_refuses_ambiguous_rows(admin, shared):
    sheet = xlsx([["Application", "Component", "Server", "Environment", "Version"],
                  ["TagID", "api", "shared-all", "PROD", "v9.9.9"]])
    for dry in ("true", "false"):
        r = admin.post("/api/import/versions", files={"file": ("v.xlsx", sheet)}, data={"dry_run": dry}).json()
        assert r["counts"]["update"] == 0, r
        assert r["errors"] and "Client" in r["errors"][0]["error"], r
    assert versions_of(admin, shared["inst"]) == {"Alpha": "v1.0", "Beta": "v1.0"}


def test_versions_import_with_client_updates_only_that_client(admin, shared):
    sheet = xlsx([["Application", "Component", "Client", "Server", "Environment", "Version"],
                  ["TagID", "api", "Beta", "shared-all", "PROD", "v2.0"]])
    r = admin.post("/api/import/versions", files={"file": ("v.xlsx", sheet)}, data={"dry_run": "false"}).json()
    assert not r["errors"] and r["counts"]["update"] == 1, r
    assert versions_of(admin, shared["inst"]) == {"Alpha": "v1.0", "Beta": "v2.0"}
    h = admin.get("/api/version-history", params={"deployment_id": shared["inst"]["Beta"]}).json()[0]
    assert h["new_version"] == "v2.0" and h["client_name"] == "Beta"

    bad = xlsx([["Application", "Component", "Client", "Server", "Environment", "Version"],
                ["TagID", "api", "Nobody", "shared-all", "PROD", "v3.0"]])
    r = admin.post("/api/import/versions", files={"file": ("v.xlsx", bad)}, data={"dry_run": "false"}).json()
    assert r["errors"] and "unknown client" in r["errors"][0]["error"], r

    # A new client on the same server gets its own instance
    admin.post("/api/clients", json={"name": "Gamma"})
    new = xlsx([["Application", "Component", "Customer", "Server", "Environment", "Version"],
                ["TagID", "api", "gamma", "shared-all", "PROD", "v1.5"]])
    r = admin.post("/api/import/versions", files={"file": ("v.xlsx", new)}, data={"dry_run": "false"}).json()
    assert not r["errors"] and r["counts"]["create"] == 1, r
    gamma = [d for d in admin.get("/api/deployments").json() if (d["client"] or {}).get("name") == "Gamma"]
    assert [(d["component"], d["current_version"]) for d in gamma] == [("api", "v1.5")]


def test_versions_import_without_client_updates_a_unique_match(admin, shared):
    env = shared["env"]
    r = admin.post("/api/deployments", json={"application_id": shared["app"]["id"], "component": "worker",
                                             "server_id": shared["server"]["id"], "environment_id": env["PROD"],
                                             "client_id": None, "current_version": "v1.0"})
    assert r.status_code == 201, r.text
    sheet = xlsx([["Application", "Component", "Server", "Environment", "Version"],
                  ["TagID", "worker", "shared-all", "PROD", "v1.1"]])
    r2 = admin.post("/api/import/versions", files={"file": ("v.xlsx", sheet)}, data={"dry_run": "false"}).json()
    assert not r2["errors"] and r2["counts"]["update"] == 1, r2
    assert [d["current_version"] for d in admin.get("/api/deployments").json() if d["id"] == r.json()["id"]] == ["v1.1"]


def test_versions_template_has_client_column(admin):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(admin.get("/api/import/versions/template").content))
    assert "Client" in [c.value for c in wb.active[1]]


# ---------------------------------------------------------------- contracts the UI fixes rely on


def test_edit_request_with_target_ids_keeps_its_targets(admin, shared):
    """FE-2: the edit form sends target_ids of the original targets when the "Where" fields are unchanged."""
    w = shared
    body = {"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"], "component": "api",
            "client_id": None, "server_id": w["server"]["id"], "requested_version": "v4.0"}
    # narrowed to one client's instance by explicit targets
    r = admin.post("/api/deploy-requests", json={**body, "target_ids": [w["inst"]["Alpha"]]})
    assert r.status_code == 201, r.text
    req = r.json()
    assert [t["id"] for t in req["targets"]] == [w["inst"]["Alpha"]]
    r = admin.put(f"/api/deploy-requests/{req['id']}",
                  json={**body, "requested_version": "v4.0.1", "target_ids": [t["id"] for t in req["targets"]]})
    assert r.status_code == 200, r.text
    assert r.json()["requested_version"] == "v4.0.1"
    assert [t["id"] for t in r.json()["targets"]] == [w["inst"]["Alpha"]]


def test_github_link_and_history_source(admin, shared):
    """FE-4: the edit form sends github_url explicitly; history says where a version came from."""
    w = shared
    dep = [d for d in admin.get("/api/deployments").json() if d["id"] == w["inst"]["Alpha"]][0]
    link = "https://github.com/acme/tagid/releases/tag/v5.0"
    r = admin.post(f"/api/deployments/{dep['id']}/version", json={"new_version": "v5.0", "github_url": link})
    assert r.status_code == 200 and r.json()["github_url"] == link, r.text
    dep = r.json()
    form = {"application_id": dep["application"]["id"], "component": dep["component"],
            "server_id": dep["server"]["id"], "environment_id": dep["environment"]["id"],
            "client_id": dep["client"]["id"], "current_version": dep["current_version"], "protocol": "HTTP",
            "github_url": dep["github_url"]}
    r = admin.put(f"/api/deployments/{dep['id']}", json=form)
    assert r.status_code == 200 and r.json()["github_url"] == link, r.text
    h = admin.get("/api/version-history", params={"deployment_id": dep["id"]}).json()[0]
    assert (h["new_version"], h["github_url"], h["source"], h["deployment_request_id"]) == ("v5.0", link, "manual", None)


def test_service_ids_extend_the_old_ids(admin, shared):
    """FE-3: 2.1.0 saved service boxes as svc:{app}|{part}|{server}|{env}; 3.0.0 adds |{client or -}.
    The diagram loader maps old saved ids to the new ones by stripping that last part."""
    cid = ids(admin, "/api/clients")["Alpha"]
    g = admin.get(f"/api/clients/{cid}/architecture").json()["generated"]
    svc = {n["id"]: n["data"] for n in g["nodes"] if n["data"]["kind"] == "service"}
    assert "svc:TagID|api|shared-all|PROD|Alpha" in svc
    for nid, d in svc.items():
        assert nid.endswith("|" + (d["client"] or "-")), nid


def test_full_architecture_needs_servers_view(admin):
    """FE-5: the Architecture page is only shown to users who have clients.view and servers.view."""
    only_clients = user_with(admin, "arch1", ["dashboard.view", "clients.view"])
    assert only_clients.get("/api/architecture/full").status_code == 403
    both = user_with(admin, "arch2", ["dashboard.view", "clients.view", "servers.view"])
    assert both.get("/api/architecture/full").status_code == 200
    only_clients.close()
    both.close()
