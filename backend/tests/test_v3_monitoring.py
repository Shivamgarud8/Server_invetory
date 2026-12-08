"""CloudOps 3.0 Phase 4: SSL and uptime monitoring, downtime events, thresholds, Prometheus / Grafana /
Uptime Kuma integrations. No test reaches the internet: TLS checks use a local test server, HTTP checks and
Prometheus are replaced by stubs."""

import json
import socket
import ssl
import threading
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import integrations, monitoring
from app.db import engine
from app.main import app

H = {"X-Requested-With": "TagIDPortal"}
ADMIN_PW = "Adm1n!Passw0rd#Test"
NEW_PW = "N3w!AdminPassw0rd#"
NOW = datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def admin():
    with engine.begin() as c:
        c.execute(text(
            "TRUNCATE users, user_sessions, audit_logs, servers, credentials, applications, clients, domains, "
            "application_versions, version_history, config_backups, report_runs, app_settings, databases, "
            "domain_routes, ssl_checks, uptime_checks, downtime_events RESTART IDENTITY CASCADE"))
    with TestClient(app, headers=H) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PW}).status_code == 200
        c.post("/api/auth/change-password", json={"current_password": ADMIN_PW, "new_password": NEW_PW})
        yield c


def ids(c, path):
    return {x["name"]: x["id"] for x in c.get(path).json()}


# ---------------------------------------------------------------- local TLS server


def _cert(tmp, cn: str, not_before: datetime, not_after: datetime):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Test CA")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(not_before).not_valid_after(not_after)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
            .sign(key, hashes.SHA256()))
    cp, kp = tmp / f"{cn}-{not_after:%Y%m%d}.crt", tmp / f"{cn}-{not_after:%Y%m%d}.key"
    cp.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    kp.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    return cp, kp


def _tls_server(certfile, keyfile) -> int:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile, keyfile)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)

    def serve():
        while True:
            conn, _ = srv.accept()
            try:
                with ctx.wrap_socket(conn, server_side=True) as t:
                    t.recv(1)
            except (ssl.SSLError, OSError):
                pass

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


def test_ssl_check_reads_untrusted_and_expired_certificates(tmp_path):
    th = [30, 15, 7, 3]
    port = _tls_server(*_cert(tmp_path, "localhost", NOW - timedelta(days=10), NOW + timedelta(days=200)))
    r = monitoring.check_ssl("localhost", th, port=port)
    # The reference checker would report a generic failure here; we read the certificate anyway
    assert r["status"] == "invalid" and r["trusted"] is False and r["https_ok"] is False
    assert r["issuer"] == "localhost (Test CA)" and r["subject"] == "localhost" and 198 <= r["days_left"] <= 200

    port = _tls_server(*_cert(tmp_path, "localhost", NOW - timedelta(days=100), NOW - timedelta(days=2)))
    r = monitoring.check_ssl("localhost", th, port=port)
    assert r["status"] == "expired" and r["days_left"] < 0 and r["error"] == "Certificate has expired"

    # Nothing listening: grey "unknown", not a fake date
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    free = s.getsockname()[1]
    s.close()
    r = monitoring.check_ssl("127.0.0.1", th, port=free)
    assert r["status"] == "unknown" and "valid_to" not in r


def test_classify_and_thresholds():
    th = [30, 15, 7, 3]
    assert monitoring.classify(NOW + timedelta(days=90), True, th, NOW) == ("valid", 90)
    assert monitoring.classify(NOW + timedelta(days=20, hours=1), True, th, NOW)[0] == "expiring"
    assert monitoring.classify(NOW - timedelta(hours=1), True, th, NOW)[0] == "expired"
    assert monitoring.classify(NOW + timedelta(days=90), False, th, NOW)[0] == "invalid"
    assert monitoring.classify(None, None, th, NOW) == ("unknown", None)
    assert [monitoring.threshold_reached(d, th) for d in (40, 30, 20, 7, 5, 1, -3)] == [None, 30, 30, 7, 7, 3, 3]


def test_kuma_metrics_parser():
    body = "\n".join([
        "# HELP monitor_status Monitor Status (1 = UP, 0= DOWN, 2= PENDING, 3= MAINTENANCE)",
        'monitor_status{monitor_name="Shop",monitor_type="http",monitor_url="https://shop.example.com/",'
        'monitor_hostname="null",monitor_port="null"} 1',
        'monitor_response_time{monitor_name="Shop",monitor_type="http",monitor_url="https://shop.example.com/",'
        'monitor_hostname="null",monitor_port="null"} 142',
        'monitor_status{monitor_name="DB",monitor_type="port",monitor_url="https://",monitor_hostname="10.0.0.5",'
        'monitor_port="5432"} 0',
    ])
    m = {x["name"]: x for x in integrations.parse_kuma(body)}
    assert m["Shop"] == {"name": "Shop", "type": "http", "url": "https://shop.example.com/", "hostname": None,
                         "status": "up", "response_time_ms": 142, "host": "shop.example.com"}
    assert m["DB"]["status"] == "down" and m["DB"]["host"] == "10.0.0.5" and m["DB"]["url"] is None


# ---------------------------------------------------------------- API: auto-registration, uptime, downtime, SSL


def test_domain_monitoring_flow(admin, monkeypatch):
    env = ids(admin, "/api/environments")
    c = admin.post("/api/clients", json={"name": "Snitch"}).json()
    r = admin.post("/api/domains", json={"name": "Shop.Example.COM", "client_id": c["id"], "environment_id": env["PROD"],
                                         "ssl_expires_at": "2030-01-01"})
    assert r.status_code == 201, r.text
    d = r.json()
    # Registered for monitoring automatically, due on the next scheduler tick
    assert d["monitor_enabled"] is True and d["check_interval_min"] == 10 and d["next_check_at"] is None
    with _db() as db:
        assert [x.id for x in monitoring.due_domains(db, NOW)] == [d["id"]]

    row = _mon(admin)
    assert row["ssl_source"] == "manual" and row["ssl_status"] == "unknown" and row["uptime"]["24h"] is None

    results = [
        {"status": "down", "dns_ok": True, "resolved_ip": "203.0.113.7", "error": "Timed out after 10s"},
        {"status": "up", "dns_ok": True, "resolved_ip": "203.0.113.7", "http_status": 200, "latency_ms": 85},
        {"status": "up", "dns_ok": True, "resolved_ip": "203.0.113.7", "http_status": 200, "latency_ms": 95},
    ]
    monkeypatch.setattr(monitoring, "check_uptime", lambda host, scheme="https": results.pop(0) if len(results) > 1 else results[0])
    expiry = NOW + timedelta(days=12)
    monkeypatch.setattr(monitoring, "check_ssl", lambda host, th, now=None, port=443: {
        "status": "expiring", "https_ok": True, "error": None, "issuer": "R11 (Let's Encrypt)",
        "subject": host, "valid_from": NOW - timedelta(days=78), "valid_to": expiry, "days_left": 12, "trusted": True})

    r = admin.post(f"/api/monitoring/domains/{d['id']}/recheck")
    assert r.status_code == 200 and r.json()["health_status"] == "critical"
    ev = admin.get("/api/monitoring/downtime").json()
    assert len(ev) == 1 and ev[0]["ended_at"] is None and ev[0]["cause"] == "Timed out after 10s"
    assert _mon(admin)["down_since"] is not None

    admin.post(f"/api/monitoring/domains/{d['id']}/recheck")
    admin.post(f"/api/monitoring/domains/{d['id']}/recheck")
    ev = admin.get("/api/monitoring/downtime").json()
    assert len(ev) == 1 and ev[0]["ended_at"] is not None  # closed by the first good check, not reopened

    row = _mon(admin)
    assert row["health_status"] == "healthy" and row["http_status"] == 200 and row["latency_ms"] == 95
    assert row["uptime"]["24h"] == pytest.approx(66.67) and row["avg_latency_24h"] == 90
    assert row["last_ok_at"] and row["last_fail_at"] and row["down_since"] is None
    # SSL: the certificate's real date replaced the hand-typed one; 12 days left → threshold 15
    assert row["ssl_source"] == "checked" and row["ssl_issuer"] == "R11 (Let's Encrypt)"
    assert row["ssl_expires_at"] == expiry.date().isoformat() and row["ssl_status"] == "expiring"
    assert row["ssl_threshold"] == 15 and row["ssl_next_check_at"]
    assert len(admin.get(f"/api/monitoring/domains/{d['id']}/ssl-checks").json()) == 3

    u = admin.get(f"/api/monitoring/domains/{d['id']}/uptime?range=24h").json()
    assert u["checks"] == 3 and sum(p["up"] for p in u["points"]) == 2 and u["status_codes"] == {"200": 2, "none": 1}
    assert admin.get(f"/api/monitoring/domains/{d['id']}/uptime?range=2y").status_code == 422

    # Editing the domain keeps the checked expiry; renaming forgets it and makes the domain due again
    body = {"name": "shop.example.com", "client_id": c["id"], "environment_id": env["PROD"], "ssl_expires_at": "2030-01-01",
            "check_interval_min": 5}
    assert admin.put(f"/api/domains/{d['id']}", json=body).json()["ssl_expires_at"] == expiry.date().isoformat()
    r = admin.put(f"/api/domains/{d['id']}", json={**body, "name": "www.example.com"}).json()
    assert r["ssl_expires_at"] == "2030-01-01" and r["ssl_status"] == "unknown" and r["next_check_at"] is None

    # Thresholds are configurable and re-evaluate the shown status without a new check
    assert admin.put("/api/settings/ssl", json={"thresholds": [7, 3], "check_hours": 6}).status_code == 200
    admin.post(f"/api/monitoring/domains/{d['id']}/recheck")
    row = _mon(admin)
    assert row["ssl_status"] == "valid" and row["ssl_threshold"] is None
    assert admin.put("/api/settings/ssl", json={"thresholds": [0]}).status_code == 422

    # Turning monitoring off removes the domain from the scheduler
    admin.put(f"/api/domains/{d['id']}", json={**body, "name": "www.example.com", "monitor_enabled": False})
    with _db() as db:
        assert monitoring.due_domains(db, NOW + timedelta(days=1)) == []


def _db():
    from app.db import SessionLocal
    return SessionLocal()


def _mon(c):
    return c.get("/api/monitoring/domains").json()["domains"][0]


# ---------------------------------------------------------------- integrations


class FakePrometheus:
    """Answers the allow-listed queries for one node_exporter and one cAdvisor instance; records every query."""

    def __init__(self):
        self.queries: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("query", "")
        self.queries.append(q)
        if request.url.path == "/api/v1/status/buildinfo":
            return httpx.Response(200, json={"status": "success", "data": {"version": "2.53.0"}})
        if request.url.path == "/api/v1/query_range":
            return httpx.Response(200, json={"data": {"result": [
                {"metric": {"instance": "10.0.0.5:9100"}, "values": [[1700000000, "12.5"], [1700000060, "NaN"]]}]}})
        if "container_cpu_usage" in q:
            res = [{"metric": {"name": "shop-api"}, "value": [0, "3.2"]}]
        elif "container_" in q:
            res = [{"metric": {"instance": "10.0.0.5:8080", "name": "shop-api"}, "value": [0, "7"]}]
        else:
            res = [{"metric": {"instance": "10.0.0.5:9100"}, "value": [0, "41.5"]}]
        return httpx.Response(200, json={"status": "success", "data": {"result": res}})


def test_integrations_and_server_metrics(admin, monkeypatch):
    env = ids(admin, "/api/environments")
    assert admin.get("/api/monitoring/servers").json()["prometheus"] == "not_configured"

    # Instance labels are validated: no PromQL injection through the inventory
    bad = {"name": "web-1", "environment_id": env["PROD"], "prometheus_instance": '10.0.0.5:9100"} or vector(1) #'}
    assert admin.post("/api/servers", json=bad).status_code == 422
    s = admin.post("/api/servers", json={"name": "web-1", "environment_id": env["PROD"], "roles": ["web"],
                                         "prometheus_instance": "10.0.0.5:9100", "cadvisor_instance": "10.0.0.5:8080",
                                         "grafana_url": "https://grafana.internal/d/abc", "spec": {"cpu_cores": 4}})
    assert s.status_code == 201, s.text
    s = s.json()
    admin.post("/api/servers", json={"name": "db-1", "environment_id": env["PROD"]})
    assert admin.get(f"/api/servers/{s['id']}/metrics").json()["state"] == "not_configured"

    r = admin.put("/api/integrations/prometheus", json={"enabled": True, "url": "https://prom.internal/",
                                                       "auth": "bearer", "token": "s3cret-token"})
    assert r.status_code == 200 and r.json()["token_set"] is True and "s3cret" not in r.text
    assert r.json()["url"] == "https://prom.internal"
    assert "s3cret" not in admin.get("/api/integrations").text
    assert admin.put("/api/integrations/grafana", json={"enabled": True, "url": "ftp://x"}).status_code == 422
    assert admin.put("/api/integrations/nope", json={}).status_code == 404

    fake = FakePrometheus()
    real_client = integrations._client

    def mock_client(cfg, secret, kind):
        c = real_client(cfg, secret, kind)  # keeps the "not configured" check and auth header logic
        assert c.headers.get("Authorization") == "Bearer s3cret-token"
        return httpx.Client(base_url=c.base_url, headers=c.headers, transport=httpx.MockTransport(fake.handler))

    monkeypatch.setattr(integrations, "_client", mock_client)
    assert admin.post("/api/integrations/prometheus/test").json()["detail"] == "Prometheus 2.53.0 reachable"

    rows = {x["name"]: x for x in admin.get("/api/monitoring/servers").json()["servers"]}
    assert rows["web-1"]["live_state"] == "live" and rows["web-1"]["live"]["cpu_pct"] == 41.5
    assert rows["web-1"]["live"]["containers"] == 7 and rows["web-1"]["manual"]["cpu_cores"] == 4
    assert rows["db-1"]["live_state"] == "no_instance" and rows["db-1"]["live"] is None
    assert any("instance=~`^(10\\.0\\.0\\.5:9100)$`" in q for q in fake.queries)

    m = admin.get(f"/api/servers/{s['id']}/metrics?range=6h").json()
    assert m["state"] == "live" and m["series"]["cpu_pct"] == [[1700000000, 12.5], [1700000060, None]]
    assert m["containers"][0]["name"] == "shop-api"

    # Unreachable Prometheus → "error", never numbers
    monkeypatch.setattr(integrations, "_client", lambda cfg, secret, kind: httpx.Client(
        base_url="https://prom.internal", transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    o = admin.get("/api/monitoring/servers").json()
    assert o["error"] == "HTTP 401 (check the token / credentials)"
    assert {x["live_state"] for x in o["servers"]} == {"error", "no_instance"}

    admin.put("/api/integrations/grafana", json={"enabled": True, "url": "https://monitoring.example.org",
                                                "server_link_template": "https://monitoring.example.org/d/n?var-instance={instance}"})
    links = admin.get("/api/integrations/links").json()
    assert links["grafana"]["server_link_template"].endswith("{instance}") and links["prometheus"]["enabled"] is True
    assert "token" not in json.dumps(links)

    logs = admin.get("/api/audit-logs", params={"action": "INTEGRATION_UPDATED"}).json()
    assert "s3cret" not in json.dumps(logs)


def test_monitoring_permissions(admin):
    roles = ids(admin, "/api/roles")
    admin.post("/api/users", json={"username": "viewer1", "password": "V13wer!Passw0rd#", "must_change_password": False,
                                   "role_ids": [roles["Viewer"]]})
    with TestClient(app, headers=H) as v:
        assert v.post("/api/auth/login", json={"username": "viewer1", "password": "V13wer!Passw0rd#"}).status_code == 200
        assert v.get("/api/monitoring/domains").status_code == 200
        assert v.get("/api/integrations/links").status_code == 200
        dom = v.get("/api/monitoring/domains").json()["domains"][0]["id"]
        assert v.post(f"/api/monitoring/domains/{dom}/recheck").status_code == 403
        assert v.get("/api/integrations").status_code == 403
        assert v.put("/api/settings/ssl", json={"thresholds": [30]}).status_code == 403


def test_prune_keeps_recent_history(admin):
    db = _db()
    try:
        old = datetime.now(timezone.utc) - timedelta(days=400)
        dom = db.execute(text("SELECT id FROM domains LIMIT 1")).scalar()
        db.execute(text("INSERT INTO uptime_checks (domain_id, checked_at, status) VALUES (:d, :t, 'up')"),
                   {"d": dom, "t": old})
        db.execute(text("INSERT INTO ssl_checks (domain_id, checked_at, status) VALUES (:d, :t, 'valid')"),
                   {"d": dom, "t": old})
        before = db.execute(text("SELECT count(*) FROM uptime_checks")).scalar()
        assert monitoring.prune(db, datetime.now(timezone.utc)) == {"uptime_checks": 1, "ssl_checks": 1}
        db.commit()
        assert db.execute(text("SELECT count(*) FROM uptime_checks")).scalar() == before - 1
    finally:
        db.close()


def test_manual_days_left():
    class D:
        ssl_expires_at = date(2030, 1, 11)
    assert monitoring.days_left(D(), date(2030, 1, 1)) == 10
