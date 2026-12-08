"""CloudOps 3.0.0 release review, "deploy" group: regression tests for release/deployment groups, deployment
requests, version tracking and domain monitoring. No test reaches the internet: SSL and uptime checks are stubbed."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import monitoring, scheduler
from app.db import SessionLocal, engine
from app.main import app
from app.routers import auth as auth_router
from app.routers.releases import _retag

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"
USER_PW = "S0me!Passw0rd#xyz"
NOW = datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def admin():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, config_backups, report_runs, app_settings, target_groups, "
            "deployment_requests, service_dependencies, ssl_checks, uptime_checks, downtime_events "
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
    prod = admin.post("/api/servers", json={"name": "prod-01", "environment_id": env["PROD"], "roles": ["application"]}).json()
    uat = admin.post("/api/servers", json={"name": "uat-01", "environment_id": env["UAT"], "roles": ["application"]}).json()
    metro = admin.post("/api/clients", json={"name": "Metro"}).json()
    snitch = admin.post("/api/clients", json={"name": "Snitch"}).json()
    a = admin.post("/api/applications", json={"name": "TagID"}).json()
    return {"env": env, "prod": prod, "uat": uat, "metro": metro, "snitch": snitch, "app": a}


_users: list[TestClient] = []


def login_as(admin, name: str, role: str, env_ids: list[int] | None = None) -> TestClient:
    """A signed-in client for a new user with one built-in role, optionally limited to some environments."""
    roles = ids(admin, "/api/roles")
    r = admin.post("/api/users", json={"username": name, "full_name": name, "password": USER_PW,
                                       "must_change_password": False, "role_ids": [roles[role]],
                                       "all_environments": env_ids is None, "environment_ids": env_ids or []})
    assert r.status_code == 201, r.text
    auth_router._attempts.clear()  # the whole suite shares one client IP for the login rate limit
    c = TestClient(app, headers=H)
    assert c.post("/api/auth/login", json={"username": name, "password": USER_PW}).status_code == 200
    _users.append(c)
    return c


@pytest.fixture(scope="module", autouse=True)
def _close_users():
    yield
    for c in _users:
        c.close()


def instance(admin, w, component: str, *, server="prod", env="PROD", client=None, **extra) -> dict:
    body = {"application_id": w["app"]["id"], "component": component, "server_id": w[server]["id"] if server else None,
            "environment_id": w["env"][env], "client_id": w[client]["id"] if client else None,
            "current_version": "1.0", **extra}
    r = admin.post("/api/deployments", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def deploy(admin, w, body: dict) -> dict:
    """Create, approve and mark a deployment request deployed."""
    r = admin.post("/api/deploy-requests", json={"application_id": w["app"]["id"], **body})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert admin.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve"}).status_code == 200
    r = admin.post(f"/api/deploy-requests/{rid}/result", json={"result": "deployed"})
    assert r.status_code == 200, r.text
    return r.json()


def deployments(admin) -> dict[int, dict]:
    return {d["id"]: d for d in admin.get("/api/deployments").json()}


# ---------------------------------------------------------------- REL-1 groups respect environment restrictions


def test_rel1_groups_respect_environment_restriction(admin, world):
    w = world
    prod_env, uat_env = w["env"]["PROD"], w["env"]["UAT"]
    instance(admin, w, "rel1-api", server="prod", env="PROD")
    instance(admin, w, "rel1-api", server="uat", env="UAT")

    def group(kind, name, env_id, members):
        r = admin.post("/api/groups", json={"kind": kind, "name": name, "environment_id": env_id, "members": members})
        assert r.status_code == 201, r.text
        return r.json()

    prodrel = group("release", "PRODREL", prod_env, [{"server_id": w["prod"]["id"]}])
    proddg = group("deployment", "PRODDG", prod_env, [{"server_id": w["prod"]["id"]}])
    shared = group("release", "ALL", None, [{"server_id": w["prod"]["id"]}, {"server_id": w["uat"]["id"]}])
    mixed = group("release", "UAT-MIX", uat_env, [{"server_id": w["uat"]["id"]}, {"server_id": w["prod"]["id"]}])

    devops = login_as(admin, "uatdevops", "DevOps", [uat_env])
    uadmin = login_as(admin, "uatadmin", "Admin", [uat_env])

    # Reading: PROD groups are hidden, members on PROD servers are hidden, consistency shows only UAT rows
    rel = {g["name"]: g for g in devops.get("/api/groups?kind=release").json()}
    assert set(rel) == {"ALL", "UAT-MIX"}
    assert [m["display"] for m in rel["ALL"]["members"]] == ["uat-01"]
    assert [m["display"] for m in rel["UAT-MIX"]["members"]] == ["uat-01"]
    assert devops.get("/api/groups?kind=deployment").json() == []
    assert uadmin.get("/api/groups?kind=deployment").json() == []
    assert devops.get(f"/api/groups/{prodrel['id']}/consistency").status_code == 404
    rows = devops.get(f"/api/groups/{shared['id']}/consistency").json()["rows"]
    assert [r["display"] for r in rows] == ["uat-01"]

    # Writing: no edits or deletes of PROD groups, no new PROD or all-environment groups, no PROD members
    assert devops.put(f"/api/groups/{prodrel['id']}", json={"kind": "release", "name": "PRODREL-hijacked"}).status_code == 404
    assert devops.delete(f"/api/groups/{prodrel['id']}").status_code == 404
    assert uadmin.put(f"/api/groups/{proddg['id']}", json={"kind": "deployment", "name": "PRODDG", "members": []}).status_code == 404
    assert devops.post("/api/groups", json={"kind": "release", "name": "P2", "environment_id": prod_env}).status_code == 403
    assert devops.post("/api/groups", json={"kind": "release", "name": "G2"}).status_code == 403
    assert devops.put(f"/api/groups/{shared['id']}", json={"kind": "release", "name": "ALL"}).status_code == 403
    assert devops.delete(f"/api/groups/{shared['id']}").status_code == 403
    bad = devops.post("/api/groups", json={"kind": "release", "name": "U2", "environment_id": uat_env,
                                           "members": [{"server_id": w["prod"]["id"]}]})
    assert bad.status_code == 400
    ok = devops.post("/api/groups", json={"kind": "release", "name": "U2", "environment_id": uat_env,
                                          "members": [{"server_id": w["uat"]["id"]}]})
    assert ok.status_code == 201, ok.text
    assert devops.put(f"/api/groups/{ok.json()['id']}", json={"kind": "release", "name": "U2", "environment_id": prod_env}
                      ).status_code == 403

    # Saving a group keeps the members this user cannot see
    r = devops.put(f"/api/groups/{mixed['id']}", json={"kind": "release", "name": "UAT-MIX", "environment_id": uat_env,
                                                        "members": [{"server_id": w["uat"]["id"], "label": "UAT box"}]})
    assert r.status_code == 200, r.text
    assert [m["display"] for m in r.json()["members"]] == ["UAT box"]
    full = {g["name"]: g for g in admin.get("/api/groups?kind=release").json()}["UAT-MIX"]
    assert [m["display"] for m in full["members"]] == ["UAT box", "prod-01"]

    # A deployment request cannot use a group from another environment
    req = devops.post("/api/deploy-requests", json={"application_id": w["app"]["id"], "environment_id": uat_env,
                                                    "deployment_group_id": proddg["id"], "requested_version": "2.0"})
    assert req.status_code == 404

    # Unrestricted users are unaffected
    assert {g["name"] for g in admin.get("/api/groups?kind=release").json()} >= {"PRODREL", "ALL", "UAT-MIX", "U2"}
    for g in (prodrel, proddg, shared, mixed):
        assert admin.delete(f"/api/groups/{g['id']}").status_code == 204


# ---------------------------------------------------------------- REL-2 image tag only replaces the tag


def test_rel2_retag_rules():
    assert _retag("harbor.internal/tagid/admin-api:4.26.0", "4.27.0") == "harbor.internal/tagid/admin-api:4.27.0"
    assert _retag("harbor.internal:5000/tagid/admin-ui", "4.27.0") == "harbor.internal:5000/tagid/admin-ui:4.27.0"
    assert _retag("harbor.internal:5000/tagid/ui@sha256:abc", "4.27.0") == "harbor.internal:5000/tagid/ui:4.27.0"
    assert _retag("redis:7", "7.2") == "redis:7.2"
    assert _retag("redis", "7.2") == "redis:7.2"
    assert _retag("v4.26.0", "v4.27.0") == "v4.27.0"  # a bare tag typed as the image is replaced
    assert _retag(None, "4.27.0") == "4.27.0"
    assert _retag("harbor/x/api:1", "other.registry/x/api:2") == "other.registry/x/api:2"  # a full reference as given


def test_rel2_deployed_keeps_each_image_repository(admin, world):
    w = world
    be = instance(admin, w, "rel2-backend", client="metro", image="harbor.internal/tagid/admin-api:4.26.0")
    fe = instance(admin, w, "rel2-frontend", client="metro", image="harbor.internal:5000/tagid/admin-ui@sha256:abc")
    wk = instance(admin, w, "rel2-worker", client="metro")
    target_ids = [be["id"], fe["id"], wk["id"]]
    deploy(admin, w, {"environment_id": w["env"]["PROD"], "target_ids": target_ids, "requested_version": "4.27.0",
                      "image_tag": "4.27.0"})
    d = deployments(admin)
    assert d[be["id"]]["image"] == "harbor.internal/tagid/admin-api:4.27.0"
    assert d[fe["id"]]["image"] == "harbor.internal:5000/tagid/admin-ui:4.27.0"
    assert d[wk["id"]]["image"] == "4.27.0"

    # No image tag in the request: images stay as they are
    deploy(admin, w, {"environment_id": w["env"]["PROD"], "target_ids": target_ids, "requested_version": "4.28.0"})
    d = deployments(admin)
    assert d[be["id"]]["current_version"] == "4.28.0"
    assert d[be["id"]]["image"] == "harbor.internal/tagid/admin-api:4.27.0"


# ---------------------------------------------------------------- VER-1 / VER-2 GitHub link and image on edit / rollback


def test_ver1_edit_keeps_github_url_unless_sent(admin, world):
    w = world
    d = instance(admin, w, "ver1", github_url="https://github.com/acme/api/releases/tag/1.0")
    body = {"application_id": w["app"]["id"], "component": "ver1", "server_id": w["prod"]["id"],
            "environment_id": w["env"]["PROD"], "current_version": "1.0", "notes": "port change", "port": 8080}
    r = admin.put(f"/api/deployments/{d['id']}", json=body)
    assert r.status_code == 200 and r.json()["github_url"] == "https://github.com/acme/api/releases/tag/1.0"
    r = admin.put(f"/api/deployments/{d['id']}", json={**body, "github_url": "https://github.com/acme/api/releases/tag/1.1"})
    assert r.json()["github_url"].endswith("/1.1")
    r = admin.put(f"/api/deployments/{d['id']}", json={**body, "github_url": ""})
    assert r.status_code == 200 and r.json()["github_url"] is None


def test_ver2_rollback_restores_previous_image_and_link(admin, world):
    w = world
    d = instance(admin, w, "ver2", image="harbor/acme/api:1.0", github_url="https://github.com/acme/api/releases/tag/1.0")
    r = admin.post(f"/api/deployments/{d['id']}/version", json={
        "new_version": "2.0", "image": "harbor/acme/api:2.0", "github_url": "https://github.com/acme/api/releases/tag/2.0"})
    assert r.status_code == 200 and r.json()["image"] == "harbor/acme/api:2.0"
    r = admin.post(f"/api/deployments/{d['id']}/rollback")
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["current_version"], out["previous_version"]) == ("1.0", "2.0")
    assert out["image"] == "harbor/acme/api:1.0" and out["github_url"].endswith("/1.0")
    hist = admin.get(f"/api/version-history?deployment_id={d['id']}").json()[0]
    assert hist["new_version"] == "1.0" and hist["image"] == "harbor/acme/api:1.0" and hist["github_url"].endswith("/1.0")

    # The older version had no GitHub link recorded: the newer release's link is removed, the image is kept
    e = instance(admin, w, "ver2b", image="harbor/acme/web:1.0")
    admin.post(f"/api/deployments/{e['id']}/version", json={
        "new_version": "2.0", "github_url": "https://github.com/acme/web/releases/tag/2.0"})
    out = admin.post(f"/api/deployments/{e['id']}/rollback").json()
    assert out["current_version"] == "1.0" and out["github_url"] is None and out["image"] == "harbor/acme/web:1.0"


# ---------------------------------------------------------------- UPG-7 / P23-7 service dependencies by client


def test_upg7_service_dependencies_filter_by_client(admin, world):
    w = world
    a = instance(admin, w, "upg7-api", client="metro")
    b = instance(admin, w, "upg7-db")
    c = instance(admin, w, "upg7-other", client="snitch")
    d1 = admin.post("/api/service-dependencies", json={"from_service_id": a["id"], "to_service_id": b["id"]}).json()
    d2 = admin.post("/api/service-dependencies", json={"from_service_id": c["id"], "to_service_id": b["id"]}).json()
    r = admin.get(f"/api/service-dependencies?client_id={w['metro']['id']}")
    assert r.status_code == 200, r.text
    got = {x["id"] for x in r.json()}
    assert d1["id"] in got and d2["id"] not in got
    assert {x["id"] for x in admin.get("/api/service-dependencies").json()} >= {d1["id"], d2["id"]}


# ---------------------------------------------------------------- P23-4 no duplicate shared instances


def test_p23_4_shared_instance_cannot_be_recorded_twice(admin, world):
    w = world
    first = instance(admin, w, "p234-redis")
    body = {"application_id": w["app"]["id"], "component": "p234-redis", "server_id": w["prod"]["id"],
            "environment_id": w["env"]["PROD"], "current_version": "7"}
    assert admin.post("/api/deployments", json=body).status_code == 409
    nosrv = {**body, "component": "p234-nosrv", "server_id": None}
    assert admin.post("/api/deployments", json=nosrv).status_code == 201
    assert admin.post("/api/deployments", json=nosrv).status_code == 409
    # the same component for a client is a different instance
    other = admin.post("/api/deployments", json={**body, "client_id": w["metro"]["id"]})
    assert other.status_code == 201
    # editing it into the shared instance's place is refused; editing it otherwise works
    assert admin.put(f"/api/deployments/{other.json()['id']}", json=body).status_code == 409
    r = admin.put(f"/api/deployments/{first['id']}", json={**body, "current_version": "1.0", "notes": "shared cache"})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- VAL-1 blank versions


def test_val1_blank_versions_are_rejected(admin, world):
    w = world
    d = instance(admin, w, "val1", current_version=" 3.1 ")
    assert d["current_version"] == "3.1"
    body = {"application_id": w["app"]["id"], "component": "val1-x", "server_id": w["prod"]["id"],
            "environment_id": w["env"]["PROD"], "current_version": "   "}
    assert admin.post("/api/deployments", json=body).status_code == 422
    assert admin.post(f"/api/deployments/{d['id']}/version", json={"new_version": "   "}).status_code == 422
    req = {"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"], "target_ids": [d["id"]],
           "requested_version": "   "}
    assert admin.post("/api/deploy-requests", json=req).status_code == 422
    assert admin.post("/api/deploy-requests", json={**req, "requested_version": " 3.2 "}).json()["requested_version"] == "3.2"


# ---------------------------------------------------------------- PERM-2 comments


def test_perm2_only_requester_and_reviewers_comment(admin, world):
    w = world
    d = instance(admin, w, "perm2")
    dev = login_as(admin, "perm2dev", "Developer")
    auditor = login_as(admin, "perm2aud", "Auditor")
    devops = login_as(admin, "perm2ops", "DevOps")
    manager = login_as(admin, "perm2mgr", "Manager")
    r = dev.post("/api/deploy-requests", json={"application_id": w["app"]["id"], "environment_id": w["env"]["PROD"],
                                               "target_ids": [d["id"]], "requested_version": "1.1"})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    assert "comment" in r.json()["actions"]
    for c in (auditor, devops):
        got = c.get(f"/api/deploy-requests/{rid}")
        assert got.status_code == 200 and "comment" not in got.json()["actions"]  # can still read it
        assert c.post(f"/api/deploy-requests/{rid}/comments", json={"body": "x"}).status_code == 403
    for c in (dev, manager):
        assert c.post(f"/api/deploy-requests/{rid}/comments", json={"body": "ok"}).status_code == 200
    comments = [x for x in admin.get(f"/api/deploy-requests/{rid}").json()["comments"] if x["kind"] == "comment"]
    assert [x["author"] for x in comments] == ["perm2dev", "perm2mgr"]


# ---------------------------------------------------------------- monitoring


@pytest.fixture()
def domain(admin, world):
    r = admin.post("/api/domains", json={"name": "fix-deploy.example.test", "environment_id": world["env"]["PROD"]})
    assert r.status_code == 201, r.text
    yield r.json()
    admin.delete(f"/api/domains/{r.json()['id']}")


VALID_CERT = {"status": "valid", "https_ok": True, "error": None, "issuer": "R11 (Let's Encrypt)", "subject": "x",
              "valid_from": NOW - timedelta(days=10), "valid_to": NOW + timedelta(days=80), "days_left": 80,
              "trusted": True}
UP = {"status": "up", "dns_ok": True, "resolved_ip": "203.0.113.7", "http_status": 200, "latency_ms": 20}
DOWN = {"status": "down", "dns_ok": True, "resolved_ip": "203.0.113.7", "error": "Connection failed"}


def _row(admin, domain_id):
    return [d for d in admin.get("/api/monitoring/domains").json()["domains"] if d["id"] == domain_id][0]


def test_mon1_failed_tls_check_is_not_shown_as_valid(admin, domain, monkeypatch):
    results = [VALID_CERT, {"status": "unknown", "https_ok": False, "error": "Port 443 is closed"}]
    monkeypatch.setattr(monitoring, "check_ssl", lambda host, th, now=None, port=443: results.pop(0))
    monkeypatch.setattr(monitoring, "check_uptime", lambda host, scheme="https": UP)
    admin.post(f"/api/monitoring/domains/{domain['id']}/recheck")
    assert _row(admin, domain["id"])["ssl_status"] == "valid"
    admin.post(f"/api/monitoring/domains/{domain['id']}/recheck")
    row = _row(admin, domain["id"])
    assert row["ssl_status"] == "unknown" and row["ssl_error"] == "Port 443 is closed"
    assert row["ssl_days_left"] is not None  # the last known certificate is still shown for information


def test_mon2_disabled_domains_are_not_checked_and_close_their_downtime(admin, domain, monkeypatch):
    calls = []
    monkeypatch.setattr(monitoring, "check_ssl", lambda host, th, now=None, port=443: VALID_CERT)
    monkeypatch.setattr(monitoring, "check_uptime", lambda host, scheme="https": calls.append(host) or DOWN)
    body = {"name": domain["name"], "environment_id": domain["environment"]["id"], "monitor_enabled": False}

    # "Check everything now" skips a domain whose monitoring is off
    assert admin.put(f"/api/domains/{domain['id']}", json=body).status_code == 200
    assert admin.post("/api/monitoring/check", json={"server_ids": []}).json()["domains"] == 0
    assert calls == []

    # Turning monitoring off while the domain is down closes its downtime on the next scheduler tick
    admin.put(f"/api/domains/{domain['id']}", json={**body, "monitor_enabled": True})
    admin.post(f"/api/monitoring/domains/{domain['id']}/recheck")
    open_events = [e for e in admin.get("/api/monitoring/downtime").json()
                   if e["domain"]["id"] == domain["id"] and e["ended_at"] is None]
    assert len(open_events) == 1
    admin.put(f"/api/domains/{domain['id']}", json=body)
    scheduler.tick()
    assert all(e["ended_at"] for e in admin.get("/api/monitoring/downtime").json() if e["domain"]["id"] == domain["id"])
    assert _row(admin, domain["id"])["down_since"] is None


def test_mon3_invalid_host_name_does_not_stop_the_checks(admin, world, monkeypatch):
    monkeypatch.setattr(monitoring, "RETRY_DELAY", 0)
    res = monitoring.check_uptime("::1")  # getaddrinfo accepts it, httpx rejects the URL
    assert res["status"] == "down" and res["error"] == "Invalid host name"

    def boom(host, port=443):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(monitoring, "fetch_certificate", boom)
    assert monitoring.check_ssl("x.example.test", [30])["status"] == "unknown"

    r = admin.post("/api/domains", json={"name": "::1", "environment_id": world["env"]["PROD"]})
    assert r.status_code == 201, r.text
    try:
        rr = admin.post(f"/api/monitoring/domains/{r.json()['id']}/recheck")
        assert rr.status_code == 200 and rr.json()["health_status"] == "critical"
    finally:
        admin.delete(f"/api/domains/{r.json()['id']}")


# ---------------------------------------------------------------- PERM-1 domain checks need monitoring.check


def test_perm1_check_now_needs_monitoring_check_for_domains(admin, world, domain, monkeypatch):
    calls = []
    monkeypatch.setattr(monitoring, "check_ssl", lambda host, th, now=None, port=443: VALID_CERT)
    monkeypatch.setattr(monitoring, "check_uptime", lambda host, scheme="https": calls.append(host) or UP)
    viewer = login_as(admin, "perm1viewer", "Viewer")
    assert viewer.post("/api/monitoring/check", json={"server_ids": [], "domain_ids": [domain["id"]]}).status_code == 403
    r = viewer.post("/api/monitoring/check", json={"server_ids": []})
    assert r.status_code == 200 and r.json()["domains"] == 0
    # the Servers page: server checks only, still allowed with servers.view
    assert viewer.post("/api/monitoring/check", json={"server_ids": [world["uat"]["id"]], "domain_ids": []}).status_code == 200
    assert calls == []

    # A user limited to UAT cannot check a PROD domain
    uat = login_as(admin, "perm1uat", "DevOps", [world["env"]["UAT"]])
    r = uat.post("/api/monitoring/check", json={"server_ids": [], "domain_ids": [domain["id"]]})
    assert r.status_code == 200 and r.json()["domains"] == 0 and calls == []

    r = admin.post("/api/monitoring/check", json={"server_ids": [], "domain_ids": [domain["id"]]})
    assert r.status_code == 200 and r.json()["domains"] == 1 and calls == [domain["name"]]
    with SessionLocal() as db:
        who = db.execute(text("SELECT triggered_by FROM ssl_checks ORDER BY id DESC LIMIT 1")).scalar()
    assert who == "admin"


def test_update_version_without_link_clears_old_link(admin, world):
    """'Update version' with no GitHub link must not show the previous release's link against the new version."""
    d = instance(admin, world, "nolink", github_url="https://github.com/acme/api/releases/tag/1.0")
    out = admin.post(f"/api/deployments/{d['id']}/version", json={"new_version": "1.1"}).json()
    assert out["current_version"] == "1.1" and out["github_url"] is None
    hist = admin.get(f"/api/version-history?deployment_id={d['id']}").json()[0]
    assert hist["new_version"] == "1.1" and hist["github_url"] is None
