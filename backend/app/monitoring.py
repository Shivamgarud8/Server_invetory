"""Automatic SSL and uptime monitoring of every registered domain.

Certificate logic adapted from github.com/rupendrajangid-dev/ssl-expiry-checker (socket + TLS handshake,
read the peer certificate, compute remaining days, classify by thresholds) with two changes:
  * that checker reads the certificate only through a *verified* handshake, so an expired or untrusted
    certificate fails the handshake and is reported as a generic failure. Here a failed verification is
    followed by an unverified handshake that only reads the certificate (no data is sent), so expired and
    invalid certificates are reported as such, with their real dates;
  * the certificate is parsed with `cryptography.x509` (timezone-aware dates, issuer/subject) instead of
    parsing the `notAfter` text.

Statuses (colours per CLAUDE.md rule 8):
  SSL     valid (green) · expiring (yellow, ≤ largest threshold) · expired, invalid (red) · unknown (grey: no
          check yet, or the host could not be reached over TLS) · not_used (grey: an http domain)
  Uptime  up · down (DNS failure, connection error, timeout, TLS failure or HTTP 5xx, after one retry)

Each domain is checked over the protocol chosen for it (http or https); the certificate is only read for https.
"""

import re
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import httpx
from cryptography import x509
from cryptography.x509.oid import NameOID
from sqlalchemy import case, delete, func, select, update
from sqlalchemy.orm import Session

from . import reports
from .models import DowntimeEvent, Domain, SslCheck, UptimeCheck

SSL_KEY = "ssl"
DEFAULT_SSL = {"thresholds": [30, 15, 7, 3], "check_hours": 12, "history_days": 365}

SSL_STATUSES = ("valid", "expiring", "expired", "invalid", "unknown")
SSL_NOT_USED = "not_used"  # shown for http domains: no certificate to check
SCHEME_HTTP, SCHEME_HTTPS = "http", "https"
PORT_FOR_SCHEME = {SCHEME_HTTP: 80, SCHEME_HTTPS: 443}
MONITOR_PREFIX = "Domain "  # unnamed monitors are numbered: Domain 1, Domain 2…
_AUTO_MONITOR = re.compile(rf"^{re.escape(MONITOR_PREFIX)}(\d+)$")
UPTIME_UP, UPTIME_DOWN = "up", "down"
# Domain.health_status keeps the portal-wide health words used by servers and the dashboard
HEALTH_FOR_UPTIME = {UPTIME_UP: "healthy", UPTIME_DOWN: "critical"}

TLS_TIMEOUT = 8
HTTP_TIMEOUT = 10
RETRY_DELAY = 2


def ssl_settings(db: Session) -> dict:
    cfg, _ = reports.load(db, SSL_KEY, DEFAULT_SSL)
    return cfg


# ---------------------------------------------------------------- SSL


def _name_attr(name: x509.Name, oid) -> str | None:
    attrs = name.get_attributes_for_oid(oid)
    return str(attrs[0].value) if attrs else None


def _handshake(host: str, port: int, ctx: ssl.SSLContext) -> bytes:
    with socket.create_connection((host, port), timeout=TLS_TIMEOUT) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise ValueError("No certificate returned")
    return der


def fetch_certificate(host: str, port: int = 443) -> dict:
    """Read the certificate a host serves. Raises OSError/ssl.SSLError/ValueError when no certificate is read."""
    trusted, verify_error = True, None
    try:
        der = _handshake(host, port, ssl.create_default_context())
    except ssl.SSLCertVerificationError as e:
        trusted, verify_error = False, (e.verify_message or str(e))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # read-only second handshake, to report the certificate it serves
        der = _handshake(host, port, ctx)
    cert = x509.load_der_x509_certificate(der)
    cn = _name_attr(cert.issuer, NameOID.COMMON_NAME)
    org = _name_attr(cert.issuer, NameOID.ORGANIZATION_NAME)
    issuer = f"{cn} ({org})" if cn and org and org != cn else (cn or org or cert.issuer.rfc4514_string())
    return {"issuer": issuer[:255], "subject": (_name_attr(cert.subject, NameOID.COMMON_NAME) or "")[:255] or None,
            "valid_from": cert.not_valid_before_utc, "valid_to": cert.not_valid_after_utc,
            "trusted": trusted, "verify_error": verify_error}


def classify(valid_to: datetime | None, trusted: bool | None, thresholds: list[int], now: datetime) -> tuple[str, int | None]:
    if valid_to is None:
        return "unknown", None
    days_left = (valid_to - now).days
    if valid_to <= now:
        return "expired", days_left
    if trusted is False:
        return "invalid", days_left
    if thresholds and days_left <= max(thresholds):
        return "expiring", days_left
    return "valid", days_left


def threshold_reached(days_left: int | None, thresholds: list[int]) -> int | None:
    """The smallest configured threshold the certificate is within (e.g. 7 when 5 days are left)."""
    if days_left is None:
        return None
    hit = [t for t in thresholds if days_left <= t]
    return min(hit) if hit else None


def check_ssl(host: str, thresholds: list[int], now: datetime | None = None, port: int = 443) -> dict:
    now = now or datetime.now(timezone.utc)
    try:
        c = fetch_certificate(host, port)
    except socket.gaierror:
        return {"status": "unknown", "https_ok": False, "error": "DNS does not resolve"}
    except (TimeoutError, socket.timeout):
        return {"status": "unknown", "https_ok": False, "error": f"No answer on port 443 within {TLS_TIMEOUT}s"}
    except ConnectionRefusedError:
        return {"status": "unknown", "https_ok": False, "error": "Port 443 is closed"}
    except ssl.SSLError as e:
        return {"status": "unknown", "https_ok": False, "error": f"TLS handshake failed: {e.reason or e}"[:255]}
    except (OSError, ValueError) as e:
        return {"status": "unknown", "https_ok": False, "error": (str(e) or type(e).__name__)[:255]}
    except Exception as e:  # noqa: BLE001 — one bad name must never stop the other domains' checks
        return {"status": "unknown", "https_ok": False, "error": f"Check failed: {type(e).__name__}"}
    status, days_left = classify(c["valid_to"], c["trusted"], thresholds, now)
    error = None
    if status == "invalid":
        error = f"Not trusted: {c['verify_error']}"[:255]
    elif status == "expired":
        error = "Certificate has expired"
    return {"status": status, "https_ok": c["trusted"] and status != "expired", "error": error,
            "issuer": c["issuer"], "subject": c["subject"], "valid_from": c["valid_from"], "valid_to": c["valid_to"],
            "days_left": days_left, "trusted": c["trusted"]}


# ---------------------------------------------------------------- uptime


def uses_ssl(d: Domain) -> bool:
    return (d.scheme or SCHEME_HTTPS) == SCHEME_HTTPS


def is_auto_monitor_name(name: str | None) -> bool:
    return bool(name and _AUTO_MONITOR.match(name))


def next_monitor_name(db: Session) -> str:
    """The next free automatic monitor name (one more than the highest "Domain N")."""
    names = db.scalars(select(Domain.monitor_name).where(Domain.monitor_name.like(f"{MONITOR_PREFIX}%")))
    nums = [int(m.group(1)) for n in names if n and (m := _AUTO_MONITOR.match(n))]
    return f"{MONITOR_PREFIX}{max(nums, default=0) + 1}"


def _uptime_once(host: str, scheme: str = SCHEME_HTTPS) -> dict:
    try:
        ip = socket.getaddrinfo(host, PORT_FOR_SCHEME[scheme], proto=socket.IPPROTO_TCP)[0][4][0]
    except (socket.gaierror, UnicodeError):
        return {"status": UPTIME_DOWN, "dns_ok": False, "error": "DNS does not resolve"}
    res = {"dns_ok": True, "resolved_ip": ip[:64]}
    t0 = time.perf_counter()
    try:
        r = httpx.get(f"{scheme}://{host}/", timeout=HTTP_TIMEOUT, follow_redirects=True)
    except httpx.TimeoutException:
        return {**res, "status": UPTIME_DOWN, "error": f"Timed out after {HTTP_TIMEOUT}s"}
    except httpx.ConnectError as e:
        msg = str(e)
        if isinstance(e.__cause__, ssl.SSLError) or "SSL" in msg or "certificate" in msg:
            return {**res, "status": UPTIME_DOWN, "error": "TLS / certificate problem"}
        return {**res, "status": UPTIME_DOWN, "error": "Connection failed"}
    except httpx.InvalidURL:  # e.g. an IPv6 address as the name: it resolves, but is not a valid URL host
        return {**res, "status": UPTIME_DOWN, "error": "Invalid host name"}
    except httpx.HTTPError as e:
        return {**res, "status": UPTIME_DOWN, "error": type(e).__name__}
    except Exception as e:  # noqa: BLE001 — one bad name must never stop the other domains' checks
        return {**res, "status": UPTIME_DOWN, "error": f"Check failed: {type(e).__name__}"}
    latency = int((time.perf_counter() - t0) * 1000)
    res.update(http_status=r.status_code, latency_ms=latency)
    if r.status_code >= 500:
        return {**res, "status": UPTIME_DOWN, "error": f"HTTP {r.status_code}"}
    return {**res, "status": UPTIME_UP}


def check_uptime(host: str, scheme: str = SCHEME_HTTPS) -> dict:
    res = _uptime_once(host, scheme)
    if res["status"] == UPTIME_DOWN and res.get("dns_ok") is not False:
        time.sleep(RETRY_DELAY)  # one retry: a single dropped connection is not an outage
        res = _uptime_once(host, scheme)
    return res


# ---------------------------------------------------------------- applying results


def _apply_ssl(db: Session, d: Domain, r: dict, now: datetime, triggered_by: str) -> None:
    d.ssl_status, d.ssl_error, d.ssl_checked_at, d.https_ok = r["status"], r.get("error"), now, r.get("https_ok")
    if r.get("valid_to"):
        d.ssl_issuer, d.ssl_subject, d.ssl_valid_from = r["issuer"], r["subject"], r["valid_from"]
        d.ssl_expires_at = r["valid_to"].date()
    db.add(SslCheck(domain_id=d.id, checked_at=now, status=r["status"], issuer=r.get("issuer"),
                    subject=r.get("subject"), valid_from=r.get("valid_from"), valid_to=r.get("valid_to"),
                    days_left=r.get("days_left"), trusted=r.get("trusted"), error=r.get("error"),
                    triggered_by=triggered_by[:64]))


def _apply_uptime(db: Session, d: Domain, r: dict, now: datetime) -> None:
    up = r["status"] == UPTIME_UP
    d.dns_ok, d.resolved_ip = r.get("dns_ok"), r.get("resolved_ip")
    d.http_status, d.latency_ms = r.get("http_status"), r.get("latency_ms")
    d.health_status = HEALTH_FOR_UPTIME[r["status"]]
    proto = (d.scheme or SCHEME_HTTPS).upper()
    d.health_detail = (f"{proto} {r['http_status']} in {r['latency_ms']} ms" if up else r.get("error") or "Down")[:255]
    d.health_checked_at = now
    if up:
        d.last_ok_at = now
    else:
        d.last_fail_at = now
    db.add(UptimeCheck(domain_id=d.id, checked_at=now, status=r["status"], dns_ok=r.get("dns_ok"),
                       resolved_ip=r.get("resolved_ip"), http_status=r.get("http_status"),
                       latency_ms=r.get("latency_ms"), error=r.get("error")))
    open_event = db.scalar(select(DowntimeEvent).where(DowntimeEvent.domain_id == d.id,
                                                       DowntimeEvent.ended_at.is_(None)))
    if up and open_event:
        open_event.ended_at = now
    elif not up and not open_event and d.monitor_enabled:  # not monitored → nothing would ever close it
        db.add(DowntimeEvent(domain_id=d.id, started_at=now, cause=(r.get("error") or "Down")[:255]))


def ssl_due(d: Domain, cfg: dict, now: datetime) -> bool:
    return d.ssl_checked_at is None or now - d.ssl_checked_at >= timedelta(hours=int(cfg["check_hours"]))


def monitor_domains(db: Session, domains: list[Domain], *, force_ssl: bool = False, triggered_by: str = "scheduler",
                    now: datetime | None = None) -> dict:
    """Run uptime checks (and SSL checks when due or forced) for these domains and record the results."""
    now = now or datetime.now(timezone.utc)
    cfg = ssl_settings(db)
    thresholds = [int(t) for t in cfg["thresholds"]]
    ssl_targets = [d for d in domains if uses_ssl(d) and (force_ssl or ssl_due(d, cfg, now))]
    with ThreadPoolExecutor(max_workers=16) as pool:
        up_res = list(pool.map(lambda d: check_uptime(d.name, d.scheme or SCHEME_HTTPS), domains))
        ssl_res = list(pool.map(lambda d: check_ssl(d.name, thresholds, now), ssl_targets))
    for d, r in zip(domains, up_res):
        _apply_uptime(db, d, r, now)
        d.next_check_at = now + timedelta(minutes=d.check_interval_min or 10)
    for d, r in zip(ssl_targets, ssl_res):
        _apply_ssl(db, d, r, now, triggered_by)
    return {"domains": len(domains), "ssl_checked": len(ssl_targets),
            "down": sum(1 for r in up_res if r["status"] == UPTIME_DOWN)}


def due_domains(db: Session, now: datetime) -> list[Domain]:
    return list(db.scalars(select(Domain).where(
        Domain.monitor_enabled.is_(True),
        (Domain.next_check_at.is_(None)) | (Domain.next_check_at <= now))).unique())


def close_unmonitored_downtime(db: Session, now: datetime) -> int:
    """Close the open downtime of domains whose monitoring was turned off: they are no longer checked, so no good
    check would ever close it."""
    return db.execute(update(DowntimeEvent).where(
        DowntimeEvent.ended_at.is_(None),
        DowntimeEvent.domain_id.in_(select(Domain.id).where(Domain.monitor_enabled.is_(False)))).values(ended_at=now)
    ).rowcount


def prune(db: Session, now: datetime) -> dict:
    cfg = ssl_settings(db)
    mon, _ = reports.load(db, reports.MONITOR_KEY, reports.DEFAULT_MONITOR)
    up_days = int(mon["uptime_history_days"])
    a = db.execute(delete(UptimeCheck).where(UptimeCheck.checked_at < now - timedelta(days=up_days))).rowcount
    b = db.execute(delete(SslCheck).where(SslCheck.checked_at < now - timedelta(days=int(cfg["history_days"])))).rowcount
    return {"uptime_checks": a, "ssl_checks": b}


# ---------------------------------------------------------------- reading


def days_left(d: Domain, today: date | None = None) -> int | None:
    if d.ssl_expires_at is None:
        return None
    return (d.ssl_expires_at - (today or datetime.now(timezone.utc).date())).days


def uptime_stats(db: Session, domain_ids: list[int], since: datetime) -> dict[int, dict]:
    """Uptime % (up checks / all checks) and average latency per domain since a time. No checks → None."""
    if not domain_ids:
        return {}
    rows = db.execute(
        select(UptimeCheck.domain_id, func.count(),
               func.sum(case((UptimeCheck.status == UPTIME_UP, 1), else_=0)),
               func.avg(UptimeCheck.latency_ms))
        .where(UptimeCheck.domain_id.in_(domain_ids), UptimeCheck.checked_at >= since)
        .group_by(UptimeCheck.domain_id)).all()
    return {did: {"checks": n, "uptime_pct": round(100.0 * up / n, 2) if n else None,
                  "avg_latency_ms": int(avg) if avg is not None else None} for did, n, up, avg in rows}


def ssl_view(d: Domain, cfg: dict, today: date | None = None) -> dict:
    """SSL fields as shown to users. Days left and status are recomputed against today and the current thresholds,
    so a certificate checked as valid turns "expiring" once it crosses a threshold. A failed last check (unknown) or an
    untrusted certificate (invalid) stays as checked. source: checked | manual | none. An http domain has no
    certificate: not_used."""
    if not uses_ssl(d):
        return {"ssl_status": SSL_NOT_USED, "ssl_source": "none", "ssl_days_left": None, "ssl_threshold": None,
                "ssl_next_check_at": None}
    thresholds = [int(t) for t in cfg["thresholds"]]
    left = days_left(d, today)
    source = "checked" if d.ssl_checked_at and d.ssl_issuer else ("manual" if d.ssl_expires_at else "none")
    status = d.ssl_status
    if source == "checked" and left is not None and status in ("valid", "expiring", "expired"):
        status = "expired" if left < 0 else ("expiring" if thresholds and left <= max(thresholds) else "valid")
    next_at = (d.ssl_checked_at + timedelta(hours=int(cfg["check_hours"]))) if d.ssl_checked_at else None
    return {"ssl_status": status, "ssl_source": source, "ssl_days_left": left,
            "ssl_threshold": threshold_reached(left, thresholds), "ssl_next_check_at": next_at}
