"""CloudOps 3.0 Phase 5: release groups (version consistency), deployment groups and deployment requests
(request → review → mark deployed/failed). The portal records deployments; it never runs them."""

import pytest
from fastapi.testclient import TestClient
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
            "application_versions, version_history, app_settings, target_groups, deployment_requests "
            "RESTART IDENTITY CASCADE"))
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


@pytest.fixture(scope="module")
def world(admin):
    env = ids(admin, "/api/environments")
    s1 = admin.post("/api/servers", json={"name": "app-01", "environment_id": env["PROD"], "roles": ["application"]}).json()
    s2 = admin.post("/api/servers", json={"name": "app-02", "environment_id": env["PROD"], "roles": ["application"]}).json()
    c1 = admin.post("/api/clients", json={"name": "Metro"}).json()
    c2 = admin.post("/api/clients", json={"name": "Snitch"}).json()
    a = admin.post("/api/applications", json={"name": "TagID"}).json()
    inst = {}
    for srv, cli, ver in ((s1, c1, "4.26.0"), (s2, c2, "4.27.0")):
        for comp in ("backend", "frontend"):
            r = admin.post("/api/deployments", json={
                "application_id": a["id"], "component": comp, "server_id": srv["id"], "environment_id": env["PROD"],
                "client_id": cli["id"], "current_version": ver})
            assert r.status_code == 201, r.text
            inst[(cli["name"], comp)] = r.json()["id"]
    return {"env": env, "s1": s1, "s2": s2, "c1": c1, "c2": c2, "app": a, "inst": inst}


def test_release_group_consistency(admin, world):
    w = world
    r = admin.post("/api/groups", json={"kind": "release", "name": "Retail", "members": [
        {"client_id": w["c1"]["id"]}, {"client_id": w["c2"]["id"], "server_id": w["s2"]["id"]}]})
    assert r.status_code == 201, r.text
    g = r.json()
    assert [m["display"] for m in g["members"]] == ["Metro", "Snitch @ app-02"]
    assert admin.post("/api/groups", json={"kind": "release", "name": "Retail"}).status_code == 409
    bad = admin.post("/api/groups", json={"kind": "release", "name": "X", "members": [{"label": "nothing"}]})
    assert bad.status_code == 422

    c = admin.get(f"/api/groups/{g['id']}/consistency").json()
    assert [(x["component"], x["state"]) for x in c["columns"]] == [("backend", "mismatch"), ("frontend", "mismatch")]
    assert c["mismatches"] == 2
    assert c["rows"][0]["cells"][0]["versions"] == ["4.26.0"]

    # a single-member group can never mismatch: groups are only compared inside themselves
    solo = admin.post("/api/groups", json={"kind": "release", "name": "Solo", "members": [{"client_id": w["c1"]["id"]}]}).json()
    assert admin.get(f"/api/groups/{solo['id']}/consistency").json()["mismatches"] == 0
    assert admin.delete(f"/api/groups/{solo['id']}").status_code == 204


def test_request_review_and_deploy(admin, world):
    w = world
    dg = admin.post("/api/groups", json={"kind": "deployment", "name": "Metro PROD", "environment_id": w["env"]["PROD"],
                                         "members": [{"client_id": w["c1"]["id"]}]}).json()
    body = {"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"], "deployment_group_id": dg["id"],
            "requested_version": " 4.27.0 ", "github_release_url": "https://github.com/acme/tagid/releases/tag/4.27.0"}
    r = admin.post("/api/deploy-requests", json=body)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "submitted" and req["requested_version"] == "4.27.0"
    assert sorted(t["component"] for t in req["targets"]) == ["backend", "frontend"]  # Metro only, both parts
    assert req["current_version"] == "4.26.0"
    assert {"edit", "review", "cancel", "comment"} <= set(req["actions"])

    # nothing matches → clear error
    none = admin.post("/api/deploy-requests", json={**body, "deployment_group_id": None, "client_id": w["c1"]["id"],
                                                     "server_id": w["s2"]["id"]})
    assert none.status_code == 400 and "Nothing to deploy" in none.json()["detail"]

    rid = req["id"]
    assert admin.post(f"/api/deploy-requests/{rid}/review", json={"action": "request_changes"}).status_code == 400
    r = admin.post(f"/api/deploy-requests/{rid}/review", json={"action": "request_changes", "comment": "add notes"}).json()
    assert r["status"] == "changes_requested"
    assert admin.post(f"/api/deploy-requests/{rid}/result", json={"result": "deployed"}).status_code == 409
    r = admin.put(f"/api/deploy-requests/{rid}", json={**body, "notes": "rollout after 9pm"}).json()
    assert r["status"] == "submitted"  # requester's edit sends it back for review
    admin.post(f"/api/deploy-requests/{rid}/comments", json={"body": "looks good"})
    r = admin.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve"}).json()
    assert r["status"] == "approved" and r["reviewed_by_name"] == "admin" and "result" in r["actions"]

    r = admin.post(f"/api/deploy-requests/{rid}/result", json={"result": "deployed", "notes": "done"}).json()
    assert r["status"] == "deployed" and r["actions"] == ["comment"]
    kinds = [c["kind"] for c in r["comments"]]
    assert kinds.count("comment") == 1 and kinds.count("event") >= 5

    deps = {d["id"]: d for d in admin.get("/api/deployments").json()}
    metro_be = deps[w["inst"][("Metro", "backend")]]
    assert metro_be["current_version"] == "4.27.0" and metro_be["previous_version"] == "4.26.0"
    assert metro_be["github_url"].endswith("/4.27.0")
    hist = admin.get(f"/api/version-history?deployment_id={metro_be['id']}").json()
    assert hist[0]["source"] == "deployment" and hist[0]["deployment_request_id"] == rid
    assert hist[0]["client_name"] == "Metro"
    assert deps[w["inst"][("Snitch", "backend")]]["current_version"] == "4.27.0"  # untouched

    # the release group is now consistent
    g = ids(admin, "/api/groups?kind=release")["Retail"]
    assert admin.get(f"/api/groups/{g}/consistency").json()["mismatches"] == 0

    assert {"DEPLOY_REQUEST_CREATED", "DEPLOY_REQUEST_APPROVED", "DEPLOY_REQUEST_DEPLOYED"} <= {
        a["action"] for a in admin.get("/api/audit-logs?page_size=100").json()["items"]}


def test_failed_and_cancel(admin, world):
    w = world
    body = {"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"], "client_id": w["c2"]["id"],
            "component": "backend", "requested_version": "4.28.0"}
    rid = admin.post("/api/deploy-requests", json=body).json()["id"]
    admin.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve"})
    r = admin.post(f"/api/deploy-requests/{rid}/result", json={"result": "failed", "notes": "migration error"}).json()
    assert r["status"] == "failed"
    assert {d["id"]: d for d in admin.get("/api/deployments").json()}[w["inst"][("Snitch", "backend")]][
        "current_version"] == "4.27.0"

    rid2 = admin.post("/api/deploy-requests", json=body).json()["id"]
    assert admin.post(f"/api/deploy-requests/{rid2}/cancel").json()["status"] == "cancelled"
    assert admin.post(f"/api/deploy-requests/{rid2}/review", json={"action": "approve"}).status_code == 409
    open_ids = [x["id"] for x in admin.get("/api/deploy-requests?state=open").json()]
    assert rid not in open_ids and rid2 not in open_ids


def test_developer_requests_manager_approves(admin, world):
    w = world
    roles = ids(admin, "/api/roles")
    assert "Manager" in roles
    users = {}
    auth_router._attempts.clear()  # the whole suite shares one client IP for the login rate limit
    for name, role in (("dev2", "Developer"), ("mgr1", "Manager")):
        pw = "S0me!Passw0rd#x"
        r = admin.post("/api/users", json={"username": name, "full_name": name, "password": pw,
                                           "role_ids": [roles[role]], "all_environments": True})
        assert r.status_code == 201, r.text
        c = TestClient(app, headers=H)
        c.post("/api/auth/login", json={"username": name, "password": pw})
        c.post("/api/auth/change-password", json={"current_password": pw, "new_password": pw + "y"})
        assert c.get("/api/auth/me").status_code == 200, f"{name} could not sign in"
        users[name] = c
    dev, mgr = users["dev2"], users["mgr1"]

    body = {"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"], "client_id": w["c2"]["id"],
            "component": "frontend", "requested_version": "4.28.0"}
    r = dev.post("/api/deploy-requests", json=body)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert "review" not in r.json()["actions"]
    assert dev.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve"}).status_code == 409
    assert [x["id"] for x in dev.get("/api/deploy-requests").json()] == [rid]  # only their own
    assert dev.post("/api/groups", json={"kind": "deployment", "name": "nope"}).status_code == 403

    assert len(mgr.get("/api/deploy-requests").json()) >= 3  # sees everyone's
    assert mgr.post("/api/deploy-requests", json=body).status_code == 403  # managers review, they do not request
    assert mgr.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve"}).json()["status"] == "approved"
    assert mgr.post(f"/api/deploy-requests/{rid}/result", json={"result": "deployed"}).json()["status"] == "deployed"
    for c in users.values():
        c.close()


def test_groups_survive_backup_restore(admin, world):
    raw = admin.get("/api/backup/inventory").content
    doc = __import__("json").loads(raw)
    assert {g["name"] for g in doc["data"]["groups"]} >= {"Retail", "Metro PROD"}
    assert any(h["source"] == "deployment" for h in doc["data"]["version_history"])
    with engine.begin() as c:
        c.execute(text("TRUNCATE target_groups RESTART IDENTITY CASCADE"))
    r = admin.post("/api/backup/import/apply", files={"file": ("i.json", raw)},
                   data={"mode": "merge", "current_password": NEW_PW})
    assert r.status_code == 200, r.text
    assert r.json()["stats"]["groups_restored"] >= 2
    retail = [g for g in admin.get("/api/groups?kind=release").json() if g["name"] == "Retail"][0]
    assert [m["display"] for m in retail["members"]] == ["Metro", "Snitch @ app-02"]
