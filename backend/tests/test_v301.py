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
