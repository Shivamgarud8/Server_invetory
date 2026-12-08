"""SSL / uptime monitoring views, server metrics from Prometheus, Uptime Kuma monitors and integration settings."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from .. import integrations, monitoring, reports
from ..audit import audit, diff
from ..db import get_db
from ..deps import Principal, require
from ..models import DowntimeEvent, Domain, Server, SslCheck, UptimeCheck
from ..schemas import IntegrationIn, MonitorUpdateIn, SslSettingsIn
from .clients import _domain_q
from .common import scope
from .servers import get_server_scoped

router = APIRouter(prefix="/api", tags=["monitoring"])

RANGE_RE = r"^(1h|6h|24h|7d|30d)$"
UPTIME_WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def _domain_scoped(db: Session, p: Principal, domain_id: int) -> Domain:
    d = db.get(Domain, domain_id)
    if not d or (d.environment_id is not None and not p.can_env(d.environment_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Domain not found")
    return d


def _brief(x):
    return {"id": x.id, "name": x.name, **({"color": x.color} if hasattr(x, "color") else {})} if x else None


# ---------------------------------------------------------------- domains: SSL + uptime


def _monitor_rows(db: Session, domains: list[Domain], cfg: dict, now: datetime) -> list[dict]:
    ids = [d.id for d in domains]
    stats = {w: monitoring.uptime_stats(db, ids, now - span) for w, span in UPTIME_WINDOWS.items()}
    open_events = dict(db.execute(select(DowntimeEvent.domain_id, DowntimeEvent.started_at).where(
        DowntimeEvent.domain_id.in_(ids or [-1]), DowntimeEvent.ended_at.is_(None))).all())
    out = []
    for d in domains:
        out.append({
            "id": d.id, "name": d.name, "scheme": d.scheme, "monitor_name": d.monitor_name,
            "client": _brief(d.client), "server": _brief(d.server),
            "environment": _brief(d.environment), "monitor_enabled": d.monitor_enabled,
            "check_interval_min": d.check_interval_min, "next_check_at": d.next_check_at,
            "health_status": d.health_status, "health_detail": d.health_detail, "checked_at": d.health_checked_at,
            "dns_ok": d.dns_ok, "resolved_ip": d.resolved_ip, "http_status": d.http_status, "latency_ms": d.latency_ms,
            "last_ok_at": d.last_ok_at, "last_fail_at": d.last_fail_at,
            "down_since": open_events.get(d.id),
            "uptime": {w: (stats[w].get(d.id) or {}).get("uptime_pct") for w in UPTIME_WINDOWS},
            "avg_latency_24h": (stats["24h"].get(d.id) or {}).get("avg_latency_ms"),
            "ssl_issuer": d.ssl_issuer, "ssl_subject": d.ssl_subject, "ssl_valid_from": d.ssl_valid_from,
            "ssl_expires_at": d.ssl_expires_at, "ssl_checked_at": d.ssl_checked_at, "ssl_error": d.ssl_error,
            "https_ok": d.https_ok, **monitoring.ssl_view(d, cfg, now.date()),
        })
    return out


@router.get("/monitoring/domains")
def monitored_domains(client_id: int | None = None, db: Session = Depends(get_db),
                      p: Principal = Depends(require("monitoring.view"))):
    domains = list(db.scalars(_domain_q(p, client_id, None)).unique())
    cfg = monitoring.ssl_settings(db)
    rows = _monitor_rows(db, domains, cfg, datetime.now(timezone.utc))
    return {"thresholds": cfg["thresholds"], "check_hours": cfg["check_hours"], "domains": rows}


@router.get("/monitoring/domains/{domain_id}")
def monitored_domain(domain_id: int, db: Session = Depends(get_db), p: Principal = Depends(require("monitoring.view"))):
    """One monitor, for its own page."""
    d = _domain_scoped(db, p, domain_id)
    cfg = monitoring.ssl_settings(db)
    row = _monitor_rows(db, [d], cfg, datetime.now(timezone.utc))[0]
    return {"thresholds": cfg["thresholds"], "check_hours": cfg["check_hours"], "domain": row}


@router.post("/monitoring/domains/{domain_id}/recheck")
def recheck_domain(domain_id: int, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(require("monitoring.check"))):
    d = _domain_scoped(db, p, domain_id)
    res = monitoring.monitor_domains(db, [d], force_ssl=True, triggered_by=p.user.username)
    audit(db, request, "DOMAIN_RECHECKED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name,
          details={"ssl_status": d.ssl_status, "health": d.health_status})
    db.commit()
    ssl_status = d.ssl_status if monitoring.uses_ssl(d) else monitoring.SSL_NOT_USED
    return {**res, "ssl_status": ssl_status, "health_status": d.health_status, "detail": d.health_detail}


@router.put("/monitoring/domains/{domain_id}")
def update_monitor(domain_id: int, body: MonitorUpdateIn, request: Request, db: Session = Depends(get_db),
                   p: Principal = Depends(require("monitoring.view"))):
    """Rename a monitor (blank = the next "Domain N") or pause / resume its checks."""
    if not (p.can("monitoring.manage") or p.can("clients.update")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing permission: monitoring.manage or clients.update")
    d = _domain_scoped(db, p, domain_id)
    before = {"monitor_name": d.monitor_name, "monitor_enabled": d.monitor_enabled}
    if "monitor_name" in body.model_fields_set:
        if body.monitor_name:
            d.monitor_name = body.monitor_name
        elif not monitoring.is_auto_monitor_name(d.monitor_name):
            d.monitor_name = monitoring.next_monitor_name(db)
    if body.monitor_enabled is not None and body.monitor_enabled != d.monitor_enabled:
        d.monitor_enabled = body.monitor_enabled
        if d.monitor_enabled:
            d.next_check_at = None  # resumed: checked on the next scheduler tick
    changes = diff(before, {"monitor_name": d.monitor_name, "monitor_enabled": d.monitor_enabled})
    if changes:
        audit(db, request, "MONITOR_UPDATED", p.user, entity_type="domain", entity_id=d.id, entity_label=d.name,
              details=changes)
    db.commit()
    return {"id": d.id, "monitor_name": d.monitor_name, "monitor_enabled": d.monitor_enabled}


@router.get("/monitoring/domains/{domain_id}/ssl-checks")
def ssl_history(domain_id: int, limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db),
                p: Principal = Depends(require("monitoring.view"))):
    d = _domain_scoped(db, p, domain_id)
    rows = db.scalars(select(SslCheck).where(SslCheck.domain_id == d.id).order_by(SslCheck.checked_at.desc()).limit(limit))
    return [{"checked_at": r.checked_at, "status": r.status, "issuer": r.issuer, "subject": r.subject,
             "valid_from": r.valid_from, "valid_to": r.valid_to, "days_left": r.days_left, "trusted": r.trusted,
             "error": r.error, "triggered_by": r.triggered_by} for r in rows]


@router.get("/monitoring/domains/{domain_id}/uptime")
def uptime_history(domain_id: int, rng: str = Query("24h", alias="range", pattern=RANGE_RE),
                   db: Session = Depends(get_db), p: Principal = Depends(require("monitoring.view"))):
    """Checks grouped into ~150 time buckets: share of good checks and average latency per bucket."""
    d = _domain_scoped(db, p, domain_id)
    span = integrations.RANGES[rng]
    since = datetime.now(timezone.utc) - span
    bucket = max(60, int(span.total_seconds() // 150))
    b = func.date_bin(text(f"interval '{bucket} seconds'"), UptimeCheck.checked_at,
                      text("timestamptz '2000-01-01 00:00:00+00'")).label("t")
    rows = db.execute(
        select(b, func.count(), func.sum(case((UptimeCheck.status == monitoring.UPTIME_UP, 1), else_=0)),
               func.avg(UptimeCheck.latency_ms))
        .where(UptimeCheck.domain_id == d.id, UptimeCheck.checked_at >= since).group_by(b).order_by(b)).all()
    stats = monitoring.uptime_stats(db, [d.id], since).get(d.id) or {}
    codes = dict(db.execute(select(UptimeCheck.http_status, func.count()).where(
        UptimeCheck.domain_id == d.id, UptimeCheck.checked_at >= since).group_by(UptimeCheck.http_status)).all())
    return {"range": rng, "bucket_seconds": bucket, "uptime_pct": stats.get("uptime_pct"),
            "avg_latency_ms": stats.get("avg_latency_ms"), "checks": stats.get("checks", 0),
            "status_codes": {("none" if k is None else str(k)): v for k, v in codes.items()},
            "points": [{"t": t, "checks": n, "up": int(up or 0), "latency_ms": int(avg) if avg is not None else None}
                       for t, n, up, avg in rows]}


@router.get("/monitoring/downtime")
def downtime_events(domain_id: int | None = None, days: int = Query(30, ge=1, le=365), db: Session = Depends(get_db),
                    p: Principal = Depends(require("monitoring.view"))):
    allowed = _domain_q(p, None, None).with_only_columns(Domain.id).order_by(None)
    stmt = (select(DowntimeEvent).where(DowntimeEvent.domain_id.in_(allowed),
                                        (DowntimeEvent.ended_at.is_(None))
                                        | (DowntimeEvent.started_at >= datetime.now(timezone.utc) - timedelta(days=days)))
            .order_by(DowntimeEvent.started_at.desc()).limit(500))
    if domain_id:
        stmt = stmt.where(DowntimeEvent.domain_id == domain_id)
    now = datetime.now(timezone.utc)
    return [{"id": e.id, "domain": {**_brief(e.domain), "monitor_name": e.domain.monitor_name},
             "client": _brief(e.domain.client), "started_at": e.started_at,
             "ended_at": e.ended_at, "cause": e.cause,
             "duration_s": int(((e.ended_at or now) - e.started_at).total_seconds())}
            for e in db.scalars(stmt).unique()]


# ---------------------------------------------------------------- SSL settings


@router.get("/settings/ssl")
def get_ssl_settings(db: Session = Depends(get_db), _: Principal = Depends(require("monitoring.view"))):
    return monitoring.ssl_settings(db)


@router.put("/settings/ssl")
def put_ssl_settings(body: SslSettingsIn, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require("monitoring.manage"))):
    before = monitoring.ssl_settings(db)
    reports.save(db, monitoring.SSL_KEY, body.model_dump())
    audit(db, request, "SSL_SETTINGS_UPDATED", p.user, details={"before": before, "after": body.model_dump()})
    db.commit()
    return monitoring.ssl_settings(db)


# ---------------------------------------------------------------- servers: live metrics


def _live_state(s: Server, prom_ok: bool, error: str | None, live: dict | None) -> str:
    if not prom_ok:
        return "not_configured"
    if not s.prometheus_instance and not s.cadvisor_instance:
        return "no_instance"
    if error:
        return "error"
    return "live" if live else "no_data"


@router.get("/monitoring/servers")
def server_metrics_overview(db: Session = Depends(get_db), p: Principal = Depends(require("monitoring.view"))):
    servers = sorted(db.scalars(scope(select(Server), Server.environment_id, p.env_ids())).unique(),
                     key=lambda s: s.name.lower())
    cfg, _ = integrations.load(db, integrations.PROMETHEUS)
    prom_ok = bool(cfg.get("enabled") and cfg.get("url"))
    values, error = {}, None
    if prom_ok:
        try:
            values = integrations.current_metrics(
                db, [s.prometheus_instance for s in servers if s.prometheus_instance],
                [s.cadvisor_instance for s in servers if s.cadvisor_instance])
        except Exception as e:  # noqa: BLE001 — shown to the user as "error", never as fake numbers
            error = integrations.describe_error(e)
    rows = []
    for s in servers:
        live = {**values.get(s.prometheus_instance or "\0", {}), **values.get(s.cadvisor_instance or "\0", {})} or None
        spec = s.spec
        rows.append({
            "id": s.id, "name": s.name, "environment": _brief(s.environment), "clients": [_brief(c) for c in s.clients],
            "roles": s.roles, "health_status": s.health_status, "health_detail": s.health_detail,
            "health_checked_at": s.health_checked_at,
            "prometheus_instance": s.prometheus_instance, "cadvisor_instance": s.cadvisor_instance,
            "grafana_url": s.grafana_url,
            "live_state": _live_state(s, prom_ok, error, live), "live": live,
            "manual": {"cpu_cores": spec.cpu_cores, "ram_gb": float(spec.ram_gb) if spec.ram_gb is not None else None,
                       "disk_gb": float(spec.disk_gb) if spec.disk_gb is not None else None,
                       "disk_usage_pct": float(spec.disk_usage_pct) if spec.disk_usage_pct is not None else None}
            if spec else None,
        })
    return {"prometheus": "configured" if prom_ok else "not_configured", "error": error, "servers": rows}


@router.get("/servers/{server_id}/metrics")
def server_metrics(server_id: int, rng: str = Query("1h", alias="range", pattern=RANGE_RE),
                   db: Session = Depends(get_db), p: Principal = Depends(require("monitoring.view"))):
    s = get_server_scoped(db, p, server_id)
    if not s.prometheus_instance and not s.cadvisor_instance:
        return {"state": "no_instance", "series": {}, "containers": []}
    try:
        data = integrations.metric_history(db, s.prometheus_instance, s.cadvisor_instance, rng)
    except integrations.NotConfigured:
        return {"state": "not_configured", "series": {}, "containers": []}
    except Exception as e:  # noqa: BLE001
        return {"state": "error", "error": integrations.describe_error(e), "series": {}, "containers": []}
    return {"state": "live" if data["series"] or data["containers"] else "no_data", **data}


# ---------------------------------------------------------------- Uptime Kuma


@router.get("/monitoring/uptime-kuma")
def uptime_kuma(db: Session = Depends(get_db), p: Principal = Depends(require("monitoring.view"))):
    try:
        monitors = integrations.kuma_monitors(db)
    except integrations.NotConfigured:
        return {"state": "not_configured", "monitors": []}
    except Exception as e:  # noqa: BLE001
        return {"state": "error", "error": integrations.describe_error(e), "monitors": []}
    names = {d.name: d.id for d in db.scalars(_domain_q(p, None, None)).unique()}
    for m in monitors:
        m["domain_id"] = names.get(m["host"]) if m["host"] else None
    return {"state": "live", "monitors": monitors}


# ---------------------------------------------------------------- integration settings


def _check_kind(kind: str) -> str:
    if kind not in integrations.KINDS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown integration")
    return kind


@router.get("/integrations/links")
def integration_links(db: Session = Depends(get_db), _: Principal = Depends(require("monitoring.view"))):
    """What pages need to build "open in Grafana / Uptime Kuma" links. No secrets."""
    g, _s = integrations.load(db, integrations.GRAFANA)
    k, _s = integrations.load(db, integrations.UPTIME_KUMA)
    pr, _s = integrations.load(db, integrations.PROMETHEUS)
    return {"grafana": {"enabled": g["enabled"], "url": g["url"], "server_link_template": g["server_link_template"],
                        "client_link_template": g["client_link_template"]},
            "uptime_kuma": {"enabled": k["enabled"], "url": k["url"]},
            "prometheus": {"enabled": bool(pr["enabled"] and pr["url"])}}


@router.get("/integrations")
def list_integrations(db: Session = Depends(get_db), _: Principal = Depends(require("monitoring.manage"))):
    return {k: integrations.public_view(db, k) for k in integrations.KINDS}


@router.put("/integrations/{kind}")
def save_integration(kind: str, body: IntegrationIn, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require("monitoring.manage"))):
    _check_kind(kind)
    before, _ = integrations.load(db, kind)
    data = {f: getattr(body, f) for f in integrations.DEFAULTS[kind]}
    reports.save(db, integrations.key(kind), data, {integrations.SECRET: body.token})
    changed = {f: {"from": before.get(f), "to": data[f]} for f in data if before.get(f) != data[f]}
    if body.token is not None:
        changed["token"] = "cleared" if body.token == "" else "changed"
    audit(db, request, "INTEGRATION_UPDATED", p.user, entity_type="integration", entity_label=kind, details=changed)
    db.commit()
    return integrations.public_view(db, kind)


@router.post("/integrations/{kind}/test")
def test_integration(kind: str, request: Request, db: Session = Depends(get_db),
                     p: Principal = Depends(require("monitoring.manage"))):
    _check_kind(kind)
    try:
        detail = integrations.test(db, kind)
        ok = True
    except Exception as e:  # noqa: BLE001
        detail, ok = integrations.describe_error(e), False
    audit(db, request, "INTEGRATION_TESTED", p.user, entity_type="integration", entity_label=kind,
          details={"ok": ok, "detail": detail})
    db.commit()
    if not ok:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail)
    return {"ok": True, "detail": detail}
