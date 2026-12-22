"""CloudOps 3.2.0: the developers' deployment-request form, the same fields as the Google form it replaces:
Client / Server (from the client architecture), deployment date, start / end time or anytime, GitHub release URL,
notes for DevOps, submitted by + developer email. It still goes into one email thread with the approver in CC."""

import email
import email.policy

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import AppSetting
from app.routers import auth as auth_router

from test_v31_deploy_email import ctx  # noqa: F401  (module fixture: users, SMTP sink, PROD server, Snitch API)

H = {"X-Requested-With": "TagIDPortal"}
USER_PW = "S0me!Passw0rd#xyz"
GH = "https://github.com/iam-rnd/tagid-admin-api/releases/tag/v3.33.5.beta.8"


def parse(raw: str):
    return email.message_from_string(raw, policy=email.policy.default)


@pytest.fixture(scope="module")
def place(ctx):  # noqa: F811
    """Client SU on server su-prod-v4 (PROD, 10.129.0.81) and a UAT server without a client."""
    admin, env = ctx["admin"], ctx["env"]
    su = admin.post("/api/clients", json={"name": "SU"}).json()
    srv = admin.post("/api/servers", json={
        "name": "su-prod-v4", "environment_id": env["PROD"], "client_ids": [su["id"]], "roles": ["application"],
        "networks": [{"ip_type": "private", "ip_address": "10.129.0.81", "is_primary": True}]})
    assert srv.status_code == 201, srv.text
    uat = admin.post("/api/servers", json={"name": "uat-box", "environment_id": env["UAT"], "roles": ["application"]})
    assert uat.status_code == 201, uat.text
    return {"client": su, "server": srv.json(), "uat": uat.json()}


def simple(place, **kw):
    return {"form": "simple", "client_id": place["client"]["id"], "server_id": place["server"]["id"],
            "deploy_date": "2026-12-23", "window_start": "21:00", "window_end": "23:30",
            "github_release_url": GH, "notes": "Inform once it is done", **kw}


def test_places_come_from_the_client_architecture(ctx, place):  # noqa: F811
    rows = ctx["dev1"].get("/api/deploy-requests/places").json()
    names = [(r["client_name"], r["server_name"], r["environment"]["name"]) for r in rows]
    assert ("SU", "su-prod-v4", "PROD") in names
    assert names.index(("SU", "su-prod-v4", "PROD")) < names.index((None, "uat-box", "UAT"))  # clients first
    su = next(r for r in rows if r["client_name"] == "SU")
    assert su["ip"] == "10.129.0.81"
    assert ctx["view1"].get("/api/deploy-requests/places").status_code == 403  # Viewer: no deployment permission

    # a user limited to UAT only sees UAT servers, and cannot send a request for a PROD server
    admin, env = ctx["admin"], ctx["env"]
    roles = {x["name"]: x["id"] for x in admin.get("/api/roles").json()}
    assert admin.post("/api/users", json={
        "username": "devuat", "email": "devuat@example.com", "password": USER_PW, "must_change_password": False,
        "role_ids": [roles["Developer"]], "all_environments": False, "environment_ids": [env["UAT"]]}).status_code == 201
    auth_router._attempts.clear()
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "devuat", "password": USER_PW}).status_code == 200
        assert {r["server_name"] for r in c.get("/api/deploy-requests/places").json()} == {"uat-box"}
        assert c.post("/api/deploy-requests", json=simple(place)).status_code == 400
        r = c.post("/api/deploy-requests", json=simple(place, client_id=None, server_id=None,
                                                         place_label="SU", environment_id=env["PROD"]))
        assert r.status_code == 403, r.text


def test_simple_form_validation(ctx, place):  # noqa: F811
    dev = ctx["dev1"]
    for bad, why in ((simple(place, github_release_url=""), "GitHub"),
                     (simple(place, window_start=None), "start time"),
                     (simple(place, deploy_date=None), "date"),
                     (simple(place, server_id=None), "client / server"),
                     (simple(place, github_release_url="ftp://x"), "http")):
        r = dev.post("/api/deploy-requests", json=bad)
        assert r.status_code == 422 and why in r.text, (why, r.text)
    # the old form still needs its application, environment and version
    assert dev.post("/api/deploy-requests", json={"requested_version": "1.0"}).status_code == 422


def test_simple_request_email_thread_and_flow(ctx, place, monkeypatch):  # noqa: F811
    smtp, dev, nihar, admin = ctx["smtp"], ctx["dev1"], ctx["nihar"], ctx["admin"]
    # To / CC from .env until someone saves Deployments → Email
    with SessionLocal() as db:  # settings never saved (the v3.1 module saved them in this shared database)
        row = db.get(AppSetting, "deploy_requests")
        if row:
            db.delete(row)
            db.commit()
    monkeypatch.setattr(get_settings(), "deploy_email_to", "devops@example.com")
    monkeypatch.setattr(get_settings(), "deploy_email_cc", "nihar.z@example.org, ")
    s = admin.get("/api/deploy-email/settings").json()
    assert (s["to"], s["cc"]) == (["devops@example.com"], ["nihar.z@example.org"])

    versions_before = sorted((x["id"], x["current_version"]) for x in admin.get("/api/deployments").json())
    before = len(smtp.messages)
    r = dev.post("/api/deploy-requests", json=simple(place))
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["form"], d["application_name"], d["requested_version"]) == ("simple", "tagid-admin-api", "v3.33.5.beta.8")
    assert d["place_label"] == "SU / su-prod-v4 (10.129.0.81)" and d["environment"]["name"] == "PROD"
    assert (d["deploy_date"], d["window_start"], d["window_end"], d["anytime"]) == ("2026-12-23", "21:00:00", "23:30:00", False)
    assert d["targets"] == [] and d["requester_email"] == "dev1@example.com" and d["email_status"] == "sent"
    assert d["comments"][0]["body"].startswith("Requested tagid-admin-api v3.33.5.beta.8 on SU / su-prod-v4")

    first = parse(smtp.messages[before])
    subject = str(first["Subject"])
    assert subject == f"[DR-{d['id']:04d}] Deployment Request: tagid-admin-api v3.33.5.beta.8 to SU / su-prod-v4 " \
                      "(10.129.0.81) on 23 Dec 2026"
    assert str(first["To"]) == "devops@example.com"
    assert str(first["Cc"]) == "nihar.z@example.org, dev1@example.com"
    html = first.get_body(preferencelist=("html",)).get_content()
    for part in ("Client / Server", "SU / su-prod-v4 (10.129.0.81)", "Wednesday, 23 Dec 2026", "<b>21:00</b> to <b>23:30</b>",
                 GH, "Inform once it is done", "Notes for DevOps"):
        assert part in html, part
    assert "Targets" not in html

    # edit: anytime, another email typed by the developer; still one thread
    r = dev.put(f"/api/deploy-requests/{d['id']}", json=simple(place, anytime=True, requester_email="hardik@example.com"))
    assert r.status_code == 200, r.text
    e = r.json()
    assert (e["anytime"], e["window_start"], e["window_end"]) == (True, None, None)
    assert e["comments"][-1]["body"].endswith("on SU / su-prod-v4 (10.129.0.81) — 23 Dec 2026, anytime")
    upd = parse(smtp.messages[-1])
    assert str(upd["Subject"]) == "Re: " + subject and "hardik@example.com" in str(upd["Cc"])

    # approve + mark deployed: no tracked versions change
    assert nihar.post(f"/api/deploy-requests/{d['id']}/review", json={"action": "approve"}).status_code == 200
    r = nihar.post(f"/api/deploy-requests/{d['id']}/result", json={"result": "deployed"})
    assert r.status_code == 200, r.text
    assert r.json()["comments"][-1]["body"] == \
        "Marked deployed — tagid-admin-api v3.33.5.beta.8 on SU / su-prod-v4 (10.129.0.81)"
    assert sorted((x["id"], x["current_version"]) for x in admin.get("/api/deployments").json()) == versions_before
    thread = [parse(m) for m in smtp.messages[before:]]
    assert len(thread) == 4 and all(str(m["Subject"]) == "Re: " + subject for m in thread[1:])
    assert all("nihar.z@example.org" in str(m["Cc"]) for m in thread)

    # typed place (not in CloudOps yet) with its environment
    r = dev.post("/api/deploy-requests", json=simple(place, client_id=None, server_id=None, place_label="New client box",
                                                       environment_id=ctx["env"]["UAT"], anytime=True,
                                                       github_release_url="https://github.com/iam-rnd/tagid-ui/tree/hotfix/login"))
    assert r.status_code == 201, r.text
    t = r.json()
    assert (t["place_label"], t["environment"]["name"], t["application_name"], t["requested_version"]) == \
        ("New client box", "UAT", "tagid-ui", "hotfix/login")
