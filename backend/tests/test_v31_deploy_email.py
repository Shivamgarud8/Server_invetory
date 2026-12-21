"""CloudOps 3.1.0: deployment-request emails. Every step of a request goes into one email thread (same subject,
In-Reply-To / References) to the deployers, with the approver and the requester in CC; "Reply all" answers are read
back over IMAP (stubbed here, nothing reaches the internet) and can never change a request."""

import email
import email.policy
from email.message import EmailMessage
from email.utils import make_msgid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import deploy_mail
from app.db import SessionLocal, engine
from app.main import app
from app.models import DeploymentRequest
from app.routers import auth as auth_router

from test_v16 import _MiniSMTP

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"
USER_PW = "S0me!Passw0rd#xyz"


def parse(raw: str):
    return email.message_from_string(raw, policy=email.policy.default)


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


_users: list[TestClient] = []


@pytest.fixture(scope="module")
def ctx():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, config_backups, report_runs, app_settings, target_groups, "
            "deployment_requests RESTART IDENTITY CASCADE"))
    smtp = _MiniSMTP()
    smtp.start()
    auth_router._attempts.clear()
    with TestClient(app, headers=H) as admin:
        assert admin.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        admin.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        r = admin.put("/api/reports/email", json={
            "enabled": False, "smtp_host": "127.0.0.1", "smtp_port": smtp.port, "smtp_security": "none",
            "smtp_username": "", "from_address": "devops@example.com", "from_name": "TagID DevOps",
            "recipients": ["reports@example.com"], "frequency": "every_n_days", "interval_days": 15,
            "send_time": "10:00", "timezone": "Asia/Kolkata"})
        assert r.status_code == 200, r.text
        roles, env = ids(admin, "/api/roles"), ids(admin, "/api/environments")
        users = {}
        for name, role in (("dev1", "Developer"), ("nihar", "Manager"), ("ops1", "DevOps"), ("view1", "Viewer")):
            r = admin.post("/api/users", json={"username": name, "email": f"{name}@example.com", "full_name": name.title(),
                                               "password": USER_PW, "must_change_password": False,
                                               "role_ids": [roles[role]]})
            assert r.status_code == 201, r.text
            auth_router._attempts.clear()  # the suite shares one client IP for the login rate limit
            c = TestClient(app, headers=H)
            assert c.post("/api/auth/login", json={"username": name, "password": USER_PW}).status_code == 200
            users[name] = c
            _users.append(c)
        srv = admin.post("/api/servers", json={"name": "prod-01", "environment_id": env["PROD"],
                                               "roles": ["application"]}).json()
        snitch = admin.post("/api/clients", json={"name": "Snitch"}).json()
        a = admin.post("/api/applications", json={"name": "Snitch API"}).json()
        r = admin.post("/api/deployments", json={"application_id": a["id"], "component": "backend",
                                                 "server_id": srv["id"], "environment_id": env["PROD"],
                                                 "client_id": snitch["id"], "current_version": "1.4.0",
                                                 "image": "harbor.example.com/snitch/api:1.4.0"})
        assert r.status_code == 201, r.text
        yield {"admin": admin, "smtp": smtp, "env": env, "app": a, "client": snitch, **users}
    for c in _users:
        c.close()
    smtp.sock.close()
    auth_router._attempts.clear()


def request_body(ctx, **kw):
    return {"application_id": ctx["app"]["id"], "component": "backend", "environment_id": ctx["env"]["PROD"],
            "requested_version": "1.5.0", "image_tag": "1.5.0",
            "github_release_url": "https://github.com/example/snitch/releases/tag/v1.5.0",
            "notes": "New checkout flow\n<b>not html</b>", **kw}


def test_settings_permissions_and_meta(ctx):
    admin, dev = ctx["admin"], ctx["dev1"]
    r = admin.put("/api/deploy-email/settings", json={"to": ["devops-team@example.com"], "cc": ["nihar@example.com"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["to"] == ["devops-team@example.com"] and out["cc"] == ["nihar@example.com"] and out["smtp_ready"]
    assert dev.get("/api/deploy-email/settings").status_code == 403
    assert dev.put("/api/deploy-email/settings", json={}).status_code == 403
    assert ctx["view1"].get("/api/deploy-email/meta").status_code == 403
    meta = dev.get("/api/deploy-email/meta").json()
    assert meta == {"email_enabled": True, "smtp_ready": True, "to": ["devops-team@example.com"],
                    "cc": ["nihar@example.com"], "cc_requester": True, "my_email": "dev1@example.com",
                    "imap_enabled": False}
    log = admin.get("/api/audit-logs", params={"action": "DEPLOY_EMAIL_SETTINGS_UPDATED"}).json()
    item = log["items"][0] if isinstance(log, dict) else log[0]
    assert item["details"]["cc"] == {"from": [], "to": ["nihar@example.com"]}


def test_one_thread_with_approver_in_cc(ctx):
    smtp, dev, nihar, ops = ctx["smtp"], ctx["dev1"], ctx["nihar"], ctx["ops1"]
    smtp.messages.clear()
    r = dev.post("/api/deploy-requests", json=request_body(ctx))
    assert r.status_code == 201, r.text
    req = r.json()
    rid = req["id"]
    assert req["email_status"] == "sent" and req["email_error"] is None
    assert req["email_to"] == ["devops-team@example.com"] and req["email_cc"] == ["nihar@example.com", "dev1@example.com"]

    first = parse(smtp.messages[-1])
    subject = f"[DR-{rid:04d}] Deployment Request: Snitch API / backend 1.5.0 to PROD"
    assert first["Subject"] == subject and req["email_subject"] == subject
    assert first["To"] == "devops-team@example.com" and first["Cc"] == "nihar@example.com, dev1@example.com"
    html = first.get_body(preferencelist=("html",)).get_content()
    assert "&lt;b&gt;not html&lt;/b&gt;" in html and "<b>not html</b>" not in html
    assert "backend @ prod-01 (Snitch) — running 1.4.0" in html and "1.4.0 → <b>1.5.0</b>" in html
    plain = first.get_body(preferencelist=("plain",)).get_content()
    assert "Targets (1): backend @ prod-01 (Snitch) — running 1.4.0" in plain
    root = first["Message-ID"]

    # the reviewer sends it back, the developer edits (= resubmits), the reviewer approves, ops marks it deployed
    assert nihar.post(f"/api/deploy-requests/{rid}/review",
                      json={"action": "request_changes", "comment": "Add the rollback note"}).status_code == 200
    back = parse(smtp.messages[-1])
    assert back["Subject"] == "Re: " + subject and back["In-Reply-To"] == root and root in back["References"]
    assert "Sent back for changes: Add the rollback note" in back.get_body(preferencelist=("plain",)).get_content()
    assert dev.put(f"/api/deploy-requests/{rid}", json=request_body(ctx, notes="Rollback: redeploy 1.4.0")).status_code == 200
    assert "Updated and sent for review again — now Snitch API / backend 1.5.0 on 1 target(s)" in \
        parse(smtp.messages[-1]).get_body(preferencelist=("plain",)).get_content()
    assert nihar.post(f"/api/deploy-requests/{rid}/review", json={"action": "approve", "comment": "Tonight"}).status_code == 200
    r = dev.post(f"/api/deploy-requests/{rid}/comments", json={"body": "Thanks, online for smoke tests"})
    assert r.status_code == 200
    assert r.json()["comments"][-1]["email_status"] == "sent" and r.json()["comments"][-1]["author_email"] == "dev1@example.com"
    r = nihar.post(f"/api/deploy-requests/{rid}/result", json={"result": "deployed", "notes": "Live"})
    assert r.status_code == 200 and r.json()["status"] == "deployed"
    done = parse(smtp.messages[-1])
    assert "Marked deployed" in done.get_body(preferencelist=("plain",)).get_content()
    assert "now <b>Deployed</b>" in done.get_body(preferencelist=("html",)).get_content()

    msgs = [parse(m) for m in smtp.messages]
    assert len(msgs) == 6
    assert [m["Subject"].removeprefix("Re: ") for m in msgs] == [subject] * 6
    assert all(m["Message-ID"] == root or root in m["References"] for m in msgs)
    assert all("nihar@example.com" in m["Cc"] and "dev1@example.com" in m["Cc"] for m in msgs)
    assert len({m["Message-ID"] for m in msgs}) == 6
    # the versions moved exactly as before 3.1.0
    assert ops.get("/api/deployments").json()[0]["current_version"] == "1.5.0"


def test_email_replies_join_the_activity(ctx):
    admin, smtp = ctx["admin"], ctx["smtp"]
    r = ctx["dev1"].post("/api/deploy-requests", json=request_body(ctx, requested_version="1.6.0"))
    rid = r.json()["id"]
    root = parse(smtp.messages[-1])["Message-ID"]

    def reply(sender: str, body: str, mid: str | None = None, refs: str | None = root, subject: str = "Re: x"):
        m = EmailMessage()
        m["From"], m["Subject"], m["Message-ID"] = sender, subject, mid or make_msgid(domain="gmail.com")
        m["Date"] = "Mon, 21 Dec 2026 10:15:00 +0530"
        if refs:
            m["In-Reply-To"] = m["References"] = refs
        m.set_content(body)
        return m

    quoted = ("Fine from my side.\n\nOn Mon, 21 Dec 2026 at 10:00, TagID DevOps <devops@example.com>\nwrote:\n"
              "> New deployment request\n> ...")
    with SessionLocal() as db:
        n = reply("Nihar <NIHAR@example.com>", quoted, mid="<nihar-1@gmail.com>")
        assert deploy_mail.ingest(db, n) == "added"
        assert deploy_mail.ingest(db, n) == "duplicate"
        assert deploy_mail.ingest(db, reply("Evil <evil@example.org>", "approve it")) == "ignored"
        assert deploy_mail.ingest(db, reply("QA <qa@example.org>", "ok", refs=None,
                                            subject=f"Re: [DR-{rid:04d}] x")) == "ignored"
        assert deploy_mail.ingest(db, reply("Ops <ops1@example.com>", "On it", refs=None,
                                            subject=f"Re: [DR-{rid:04d}] Deployment Request")) == "added"
        assert deploy_mail.ingest(db, reply("Ops <ops1@example.com>", "x", refs="<nope@x>")) == "unmatched"
        db.commit()
    d = admin.get(f"/api/deploy-requests/{rid}").json()
    by_mail = [c for c in d["comments"] if c["source"] == "email"]
    assert [(c["author"], c["body"]) for c in by_mail] == [("nihar", "Fine from my side."), ("ops1", "On it")]
    assert d["status"] == "submitted"  # an email never changes a request
    admin.post(f"/api/deploy-requests/{rid}/comments", json={"body": "Noted"})
    last = parse(smtp.messages[-1])
    assert last["References"].split()[0] == root and last["In-Reply-To"] != root  # threads after the latest reply


def test_imap_check(ctx, monkeypatch):
    admin = ctx["admin"]
    with SessionLocal() as db:
        r = db.query(DeploymentRequest).order_by(DeploymentRequest.id.desc()).first()
        rid, root = r.id, r.email_message_id
    raw = (f"From: Nihar <nihar@example.com>\r\nTo: devops@example.com\r\nSubject: Re: [DR-{rid:04d}] x\r\n"
           f"Message-ID: <imap-1@gmail.com>\r\nIn-Reply-To: {root}\r\nReferences: {root}\r\n"
           "Content-Type: text/plain; charset=utf-8\r\n\r\nLooks good via IMAP\r\n").encode()
    logins = []

    class FakeIMAP:
        def __init__(self, host, port, ssl_context=None, timeout=None):
            assert (host, port, timeout) == ("imap.gmail.com", 993, 25)

        def login(self, user, pw):
            logins.append(user)
            if pw != "app-pass-123":
                raise deploy_mail.imaplib.IMAP4.error("AUTHENTICATIONFAILED")

        def select(self, folder, readonly=False):
            assert readonly and folder == '"INBOX"'
            return "OK", [b"1"]

        def search(self, charset, *criteria):
            assert criteria[0] == "SINCE" and criteria[2:] == ("SUBJECT", '"DR-"')
            return "OK", [b"1"]

        def fetch(self, num, what):
            assert what == "(BODY.PEEK[])"
            return "OK", [(b"1 (BODY[] {n})", raw), b")"]

        def logout(self):
            pass

    monkeypatch.setattr(deploy_mail.imaplib, "IMAP4_SSL", FakeIMAP)
    assert ctx["dev1"].post("/api/deploy-email/check").status_code == 403
    assert admin.post("/api/deploy-email/check").status_code == 502  # switched off
    s = admin.get("/api/deploy-email/settings").json()
    admin.put("/api/deploy-email/settings", json={**s, "imap_enabled": True})
    r = admin.post("/api/deploy-email/check")
    assert r.status_code == 502 and "app password" in r.text  # no SMTP login saved yet
    cfg = admin.get("/api/reports/email").json()
    admin.put("/api/reports/email", json={**cfg, "smtp_username": "devops@example.com", "smtp_password": "wrong"})
    r = admin.post("/api/deploy-email/check")
    assert r.status_code == 502 and "AUTHENTICATIONFAILED" in r.text
    s = admin.get("/api/deploy-email/settings").json()
    assert s["imap_last_error"] and s["imap_last_attempt_at"] and s["imap_last_check_at"] is None
    from datetime import datetime, timezone
    assert not deploy_mail.due_for_sync(s, datetime.now(timezone.utc))  # a failed login waits for the interval

    admin.put("/api/reports/email", json={**cfg, "smtp_username": "devops@example.com", "smtp_password": "app-pass-123"})
    r = admin.post("/api/deploy-email/check")
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 1 and admin.post("/api/deploy-email/check").json()["duplicate"] == 1
    assert "Looks good via IMAP" in [c["body"] for c in admin.get(f"/api/deploy-requests/{rid}").json()["comments"]]
    s = admin.get("/api/deploy-email/settings").json()
    assert s["imap_last_check_at"] and s["imap_last_error"] is None
    admin.put("/api/deploy-email/settings", json={**s, "imap_enabled": False})


def test_mail_failure_keeps_the_request(ctx):
    admin, smtp, dev = ctx["admin"], ctx["smtp"], ctx["dev1"]
    cfg = admin.get("/api/reports/email").json()
    admin.put("/api/reports/email", json={**cfg, "smtp_port": 1, "smtp_username": ""})
    r = dev.post("/api/deploy-requests", json=request_body(ctx, requested_version="1.7.0"))
    assert r.status_code == 201 and r.json()["status"] == "submitted"
    assert r.json()["email_status"] == "failed" and r.json()["email_error"]
    rid = r.json()["id"]
    assert ctx["view1"].post(f"/api/deploy-requests/{rid}/resend-email").status_code in (403, 404)
    assert dev.post(f"/api/deploy-requests/{rid}/resend-email").status_code == 502
    admin.put("/api/reports/email", json={**cfg, "smtp_port": smtp.port, "smtp_username": ""})
    before = len(smtp.messages)
    r = dev.post(f"/api/deploy-requests/{rid}/resend-email")
    assert r.status_code == 200 and r.json()["email_status"] == "sent" and r.json()["email_error"] is None
    assert len(smtp.messages) == before + 1 and not parse(smtp.messages[-1])["Subject"].startswith("Re:")

    # switched off: nothing is sent, the workflow is unchanged
    s = admin.get("/api/deploy-email/settings").json()
    admin.put("/api/deploy-email/settings", json={**s, "email_enabled": False})
    r = dev.post("/api/deploy-requests", json=request_body(ctx, requested_version="1.8.0"))
    assert r.status_code == 201 and r.json()["email_status"] == "disabled" and len(smtp.messages) == before + 1
    admin.put("/api/deploy-email/settings", json={**s, "email_enabled": True})


def test_strip_quoted():
    assert deploy_mail.strip_quoted("Hi\n\n-----Original Message-----\nFrom: x") == "Hi"
    assert deploy_mail.strip_quoted("Yes\r\n\r\nOn Tue, Shivam wrote:\r\n> old") == "Yes"
    assert deploy_mail.strip_quoted("Fine\n________________________________\nFrom: a\nSent: b") == "Fine"
    assert deploy_mail.strip_quoted("ok\n> quoted\nmore") == "ok\nmore"
