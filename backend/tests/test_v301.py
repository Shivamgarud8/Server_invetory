"""CloudOps 3.0.1: server role details and extra storage, wizard links without duplicates,
Nginx usage override, credential kinds and SSH tokens, domain protocol and monitor names."""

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
            "application_versions, version_history, app_settings, target_groups, deployment_requests, "
            "architecture_layouts, databases, domain_routes RESTART IDENTITY CASCADE"))
    auth_router._attempts.clear()
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c


@pytest.fixture(scope="module")
def env_id(admin):
    return admin.get("/api/environments").json()[0]["id"]


def server_body(env_id, name, **kw):
    return {"name": name, "environment_id": env_id, **kw}


# ---------------------------------------------------------------- C. servers


def test_role_details_saved_for_picked_roles_only(admin, env_id):
    details = {
        "nginx": {"domains": ["shop.example.com"], "upstreams": ["10.0.0.12:8080"], "ports": "80, 443"},
        "api": {"containers": [{"name": "api", "port": 8000}, {"name": "worker"}]},
        "database": {"engine": "postgresql", "port": 5432, "databases": ["shop_prod"]},
        "redis": {"port": 6379},
    }
    r = admin.post("/api/servers", json=server_body(env_id, "c-web", roles=["proxy", "application"], role_details=details,
                                                     spec={"cpu_cores": 4, "extra_storage_gb": 500}))
    assert r.status_code == 201, r.text
    s = r.json()
    # Database and Redis are dropped: the server does not have those roles
    assert {k for k, v in s["role_details"].items() if v} == {"nginx", "api"}
    assert s["role_details"]["api"]["containers"][1] == {"name": "worker", "port": None}
    assert s["spec"]["extra_storage_gb"] == 500


def test_update_without_new_fields_keeps_them(admin, env_id):
    sid = next(s["id"] for s in admin.get("/api/servers").json() if s["name"] == "c-web")
    # An older client: no role_details, spec without extra storage
    r = admin.put(f"/api/servers/{sid}", json=server_body(env_id, "c-web-renamed", roles=["proxy", "application"],
                                                          spec={"cpu_cores": 8}))
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["name"] == "c-web-renamed"
    assert s["spec"]["cpu_cores"] == 8 and s["spec"]["extra_storage_gb"] == 500
    assert s["role_details"]["nginx"]["ports"] == "80, 443"
    # Sent explicitly: replaced
    r = admin.put(f"/api/servers/{sid}", json=server_body(env_id, "c-web-renamed", roles=["proxy"], role_details={}))
    assert r.json()["role_details"] is None


def test_role_details_validation(admin, env_id):
    r = admin.post("/api/servers", json=server_body(env_id, "c-bad", roles=["cache"], role_details={"redis": {"port": 70000}}))
    assert r.status_code == 422


# ---------------------------------------------------------------- E. template wizard


@pytest.fixture(scope="module")
def two_clients(admin):
    a = admin.post("/api/clients", json={"name": "Wiz A"}).json()["id"]
    b = admin.post("/api/clients", json={"name": "Wiz B"}).json()["id"]
    return a, b


def test_wizard_links_saved_server_and_creates_new(admin, env_id, two_clients):
    a, b = two_clients
    nginx = admin.post("/api/servers", json=server_body(env_id, "wiz-nginx", roles=["proxy"], client_ids=[a],
                                                         networks=[{"ip_type": "private", "ip_address": "10.9.0.1"}])).json()
    body = {
        "template": "two_tier",
        "servers": [{"server_id": nginx["id"], "usage": "dedicated"},
                    {"name": "wiz-db", "roles": ["database"], "environment_id": env_id, "private_ip": "10.9.0.2"}],
        "services": [{"server_index": 0, "application": "Nginx", "component": "Nginx", "service_type": "proxy", "port": 443,
                      "container_name": "nginx-b"}],
        "databases": [{"server_index": 1, "name": "wiz_b_prod", "port": 5432}],
        "domains": [{"server_index": 0, "name": "B.Wiz.Example.com"}],
    }
    r = admin.post(f"/api/clients/{b}/apply-template", json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {"servers": 1, "linked": 1, "services": 1, "databases": 1, "domains": 1, "skipped_domains": []}
    names = [s["name"] for s in admin.get("/api/servers").json()]
    assert names.count("wiz-nginx") == 1 and names.count("wiz-db") == 1
    infra = admin.get(f"/api/clients/{b}/infrastructure").json()
    ng = next(s for s in infra["servers"] if s["name"] == "wiz-nginx")
    # Two clients use it, but the user marked it dedicated for B
    assert ng["usage"] == "dedicated" and ng["shared"] is False
    assert infra["domains"][0]["name"] == "b.wiz.example.com"
    # Applying again does not duplicate the service, database or domain
    r = admin.post(f"/api/clients/{b}/apply-template", json={**body, "servers": [{"server_id": nginx["id"]},
                                                                                {"server_id": next(s["id"] for s in admin.get("/api/servers").json() if s["name"] == "wiz-db")}]})
    assert r.status_code == 200, r.text
    assert r.json()["databases"] == 0 and r.json()["domains"] == 0 and r.json()["skipped_domains"] == ["b.wiz.example.com"]
    assert len([i for i in infra["instances"] if i["component"] == "Nginx"]) == 1


def test_wizard_refuses_duplicate_server_by_name_or_ip(admin, env_id, two_clients):
    a, _ = two_clients
    r = admin.post(f"/api/clients/{a}/apply-template", json={"template": "three_tier", "servers": [
        {"name": "WIZ-NGINX", "roles": ["proxy"], "environment_id": env_id}]})
    assert r.status_code == 409 and "pick it from the list" in r.json()["detail"]
    r = admin.post(f"/api/clients/{a}/apply-template", json={"template": "three_tier", "servers": [
        {"name": "fresh", "roles": ["proxy"], "environment_id": env_id, "private_ip": "10.9.0.2"}]})
    assert r.status_code == 409 and "wiz-db" in r.json()["detail"]
    assert "fresh" not in [s["name"] for s in admin.get("/api/servers").json()]


def test_usage_override_endpoint(admin, two_clients):
    a, _ = two_clients
    sid = next(s["id"] for s in admin.get("/api/servers").json() if s["name"] == "wiz-nginx")
    r = admin.put(f"/api/clients/{a}/servers/{sid}", json={"usage": "shared"})
    assert r.status_code == 200 and r.json()["shared"] is True
    r = admin.put(f"/api/clients/{a}/servers/{sid}", json={"usage": None})
    assert r.json()["usage"] is None and r.json()["shared"] is True  # automatic: two clients
    assert admin.put(f"/api/clients/{a}/servers/{sid}", json={"usage": "half"}).status_code == 422


# ---------------------------------------------------------------- F. credentials


def test_credential_kinds(admin, env_id):
    r = admin.post("/api/credentials", json={"name": "Harbor", "kind": "access", "environment_id": env_id,
                                             "username": "robot", "email": "ops@example.com", "password": "S3cret!x",
                                             "url": "https://harbor.example.com"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["kind"] == "access" and a["credential_type"]["name"] == "Other" and a["email"] == "ops@example.com"
    assert "password" not in a and "secret" not in str(a).lower().replace("has_secret", "").replace("secret_provider", "")
    r = admin.post("/api/credentials", json={"name": "Portainer link", "kind": "link", "environment_id": env_id,
                                             "url": "https://portainer.example.com", "category": "Monitoring"})
    assert r.status_code == 201 and r.json()["has_secret"] is False
    assert admin.post("/api/credentials", json={"name": "bad", "kind": "link", "environment_id": env_id,
                                                "password": "x"}).status_code == 400
    assert admin.post("/api/credentials", json={"name": "bad", "kind": "web", "environment_id": env_id,
                                                "url": "javascript:alert(1)"}).status_code == 422
    kinds = {c["name"]: c["kind"] for c in admin.get("/api/credentials", params={"kind": "link"}).json()}
    assert kinds == {"Portainer link": "link"}


@pytest.fixture(scope="module")
def ssh_cred(admin, env_id):
    r = admin.post("/api/credentials", json={"name": "db-01 ubuntu", "kind": "ssh", "environment_id": env_id,
                                             "host": "10.20.0.31", "port": 2222, "username": "ubuntu",
                                             "password": "Pa55word!ssh"})
    assert r.status_code == 201, r.text
    assert r.json()["auth_method"] == "password" and r.json()["credential_type"]["name"] == "SSH"
    return r.json()["id"]


def test_ssh_token_is_one_time_and_never_holds_the_password(admin, ssh_cred):
    r = admin.post(f"/api/credentials/{ssh_cred}/ssh-token")
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    assert "Pa55word" not in r.text and r.json()["expires_in"] == 60
    helper = TestClient(app, headers=H)  # no session cookie: the token is the only key
    r = helper.post("/api/ssh-connect/redeem", json={"token": token})
    assert r.status_code == 200, r.text
    assert r.json() == {"name": "db-01 ubuntu", "host": "10.20.0.31", "port": 2222, "username": "ubuntu",
                        "auth": "password", "secret": "Pa55word!ssh"}
    assert helper.post("/api/ssh-connect/redeem", json={"token": token}).status_code == 404  # used once
    with engine.begin() as c:
        stored = c.execute(text("SELECT token_hash FROM ssh_connect_tokens")).scalars().all()
    assert token not in stored
    actions = [e["action"] for e in admin.get("/api/audit-logs", params={"page_size": 20}).json()["items"]]
    assert "SSH_CONNECT_STARTED" in actions and "SSH_CONNECTED" in actions and "SSH_CONNECT_REFUSED" in actions


def test_ssh_token_expires(admin, ssh_cred):
    token = admin.post(f"/api/credentials/{ssh_cred}/ssh-token").json()["token"]
    with engine.begin() as c:
        c.execute(text("UPDATE ssh_connect_tokens SET expires_at = now() - interval '1 second' WHERE used_at IS NULL"))
    assert TestClient(app, headers=H).post("/api/ssh-connect/redeem", json={"token": token}).status_code == 404


def test_ssh_token_refuses_option_like_host(admin, env_id):
    cid = admin.post("/api/credentials", json={"name": "evil", "kind": "ssh", "environment_id": env_id,
                                               "host": "-oProxyCommand=touch /tmp/x", "username": "root",
                                               "password": "x"}).json()["id"]
    r = admin.post(f"/api/credentials/{cid}/ssh-token")
    assert r.status_code == 400 and "ssh cannot use" in r.json()["detail"]


def test_ssh_token_needs_view_password(admin, ssh_cred):
    auth_router._attempts.clear()
    pw = "S0me!Passw0rd#x"
    admin.post("/api/users", json={"username": "viewer301", "full_name": "v", "password": pw, "role_ids": [],
                                   "overrides": [{"code": "credentials.view", "granted": True}], "all_environments": True})
    c = TestClient(app, headers=H)
    c.post("/api/auth/login", json={"username": "viewer301", "password": pw})
    c.post("/api/auth/change-password", json={"current_password": pw, "new_password": "An0ther!Passw0rd#"})
    assert c.post(f"/api/credentials/{ssh_cred}/ssh-token").status_code == 403
