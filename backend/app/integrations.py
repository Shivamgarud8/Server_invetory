"""Connections to existing monitoring tools: Prometheus (node_exporter + cAdvisor), Grafana and Uptime Kuma.

Nothing is installed on servers. URLs and tokens are configured in Settings (app_settings; tokens encrypted).
Prometheus is only asked fixed, allow-listed PromQL built here; the only value taken from the inventory is a
server's `prometheus_instance` / `cadvisor_instance`, which is validated on save and escaped again here.
"""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from . import reports

PROMETHEUS, GRAFANA, UPTIME_KUMA = "prometheus", "grafana", "uptime_kuma"
KINDS = (PROMETHEUS, GRAFANA, UPTIME_KUMA)
SECRET = "token"  # bearer token / basic-auth password / API key, one per integration

DEFAULTS: dict[str, dict] = {
    PROMETHEUS: {"enabled": False, "url": "", "auth": "none", "username": "", "verify_tls": True,
                 "disk_mountpoint": "/"},
    GRAFANA: {"enabled": False, "url": "", "server_link_template": "", "client_link_template": "", "verify_tls": True},
    UPTIME_KUMA: {"enabled": False, "url": "", "verify_tls": True},
}
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
INSTANCE_RE = re.compile(r"^[A-Za-z0-9._-]{1,200}(:\d{1,5})?$")


class NotConfigured(Exception):
    pass


def key(kind: str) -> str:
    return f"integration.{kind}"


def load(db: Session, kind: str) -> tuple[dict, str | None]:
    cfg, row = reports.load(db, key(kind), DEFAULTS[kind])
    return cfg, reports.read_secrets(row, key(kind)).get(SECRET)


def public_view(db: Session, kind: str) -> dict:
    cfg, secret = load(db, kind)
    return {**cfg, "token_set": bool(secret)}


def _client(cfg: dict, secret: str | None, kind: str) -> httpx.Client:
    if not cfg.get("enabled") or not cfg.get("url"):
        raise NotConfigured(f"{kind.replace('_', ' ').title()} is not configured")
    headers, auth = {}, None
    if kind == PROMETHEUS and cfg.get("auth") == "bearer" and secret:
        headers["Authorization"] = f"Bearer {secret}"
    elif kind == PROMETHEUS and cfg.get("auth") == "basic":
        auth = (cfg.get("username") or "", secret or "")
    elif kind == GRAFANA and secret:
        headers["Authorization"] = f"Bearer {secret}"
    elif kind == UPTIME_KUMA and secret:
        auth = ("", secret)  # Uptime Kuma API keys use basic auth with an empty user name
    return httpx.Client(base_url=cfg["url"].rstrip("/"), headers=headers, auth=auth, timeout=TIMEOUT,
                        verify=bool(cfg.get("verify_tls", True)), follow_redirects=True)


def test(db: Session, kind: str) -> str:
    cfg, secret = load(db, kind)
    with _client(cfg, secret, kind) as c:
        if kind == PROMETHEUS:
            r = c.get("/api/v1/status/buildinfo")
            r.raise_for_status()
            return f"Prometheus {r.json().get('data', {}).get('version', '?')} reachable"
        if kind == GRAFANA:
            r = c.get("/api/health")
            r.raise_for_status()
            return f"Grafana {r.json().get('version', '?')} reachable (database {r.json().get('database', '?')})"
        r = c.get("/metrics")
        r.raise_for_status()
        return f"Uptime Kuma reachable, {len(parse_kuma(r.text))} monitors"


def describe_error(e: Exception) -> str:
    if isinstance(e, NotConfigured):
        return str(e)
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return f"HTTP {code}" + (" (check the token / credentials)" if code in (401, 403) else "")
    if isinstance(e, httpx.TimeoutException):
        return "Timed out"
    if isinstance(e, httpx.HTTPError):
        return f"Connection failed ({type(e).__name__})"
    return type(e).__name__


# ---------------------------------------------------------------- Prometheus


def _instances_regex(instances: list[str]) -> str:
    safe = [re.escape(i) for i in instances if i and INSTANCE_RE.match(i)]
    if not safe:
        raise ValueError("No valid instance")
    return "`^(" + "|".join(safe) + ")$`"  # raw (backtick) PromQL string: no escape processing


NET_EXCLUDE = '`^(lo|veth.*|docker.*|br-.*|virbr.*|cali.*|flannel.*|cni.*)$`'


def node_queries(inst: str, mount: str, window: str) -> dict[str, str]:
    """Allow-listed node_exporter queries; every one returns a series per `instance`."""
    i = f"instance=~{inst}"
    fs = f'{i},mountpoint="{mount}",fstype!~"tmpfs|overlay|squashfs"'
    return {
        "up": f"max by (instance) (up{{{i}}})",
        "cpu_pct": f'100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{{{i},mode="idle"}}[{window}])))',
        "ram_pct": f"100 * (1 - max by (instance) (node_memory_MemAvailable_bytes{{{i}}})"
                   f" / max by (instance) (node_memory_MemTotal_bytes{{{i}}}))",
        "disk_pct": f"100 * (1 - max by (instance) (node_filesystem_avail_bytes{{{fs}}})"
                    f" / max by (instance) (node_filesystem_size_bytes{{{fs}}}))",
        "net_in_bps": f"sum by (instance) (rate(node_network_receive_bytes_total{{{i},device!~{NET_EXCLUDE}}}[{window}]))",
        "net_out_bps": f"sum by (instance) (rate(node_network_transmit_bytes_total{{{i},device!~{NET_EXCLUDE}}}[{window}]))",
        "load1": f"max by (instance) (node_load1{{{i}}})",
        "uptime_s": f"max by (instance) (time() - node_boot_time_seconds{{{i}}})",
    }


def cadvisor_queries(inst: str, window: str) -> dict[str, str]:
    i = f'instance=~{inst},name!=""'
    return {"containers": f"count by (instance) (time() - container_last_seen{{{i}}} < 120)"}


def container_queries(inst: str) -> dict[str, str]:
    i = f'instance=~{inst},name!=""'
    return {
        "cpu_pct": f"100 * sum by (name) (rate(container_cpu_usage_seconds_total{{{i}}}[5m]))",
        "mem_bytes": f"max by (name) (container_memory_working_set_bytes{{{i}}})",
        "last_seen_s": f"min by (name) (time() - container_last_seen{{{i}}})",
    }


def _query(c: httpx.Client, promql: str) -> list[dict]:
    r = c.get("/api/v1/query", params={"query": promql})
    r.raise_for_status()
    return r.json().get("data", {}).get("result", [])


def _range(c: httpx.Client, promql: str, start: datetime, end: datetime, step: int) -> list[dict]:
    r = c.get("/api/v1/query_range", params={"query": promql, "start": start.timestamp(), "end": end.timestamp(),
                                             "step": step})
    r.raise_for_status()
    return r.json().get("data", {}).get("result", [])


def _num(v: str) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f or f in (float("inf"), float("-inf")) else round(f, 3)


def current_metrics(db: Session, node_instances: list[str], cadvisor_instances: list[str]) -> dict[str, dict]:
    """Latest values per instance label: {instance: {metric: value}}. One query per metric for all servers."""
    cfg, secret = load(db, PROMETHEUS)
    out: dict[str, dict] = {}
    with _client(cfg, secret, PROMETHEUS) as c:
        if node_instances:
            inst = _instances_regex(node_instances)
            for metric, q in node_queries(inst, cfg.get("disk_mountpoint") or "/", "5m").items():
                for row in _query(c, q):
                    out.setdefault(row["metric"].get("instance", ""), {})[metric] = _num(row["value"][1])
        if cadvisor_instances:
            inst = _instances_regex(cadvisor_instances)
            for metric, q in cadvisor_queries(inst, "5m").items():
                for row in _query(c, q):
                    out.setdefault(row["metric"].get("instance", ""), {})[metric] = _num(row["value"][1])
    return out


RANGES = {"1h": timedelta(hours=1), "6h": timedelta(hours=6), "24h": timedelta(hours=24),
          "7d": timedelta(days=7), "30d": timedelta(days=30)}


def metric_history(db: Session, instance: str | None, cadvisor_instance: str | None, rng: str) -> dict:
    cfg, secret = load(db, PROMETHEUS)
    span = RANGES[rng]
    end = datetime.now(timezone.utc)
    start = end - span
    step = max(15, int(span.total_seconds() // 240))
    window = f"{max(300, step * 2)}s"
    series: dict[str, list[list]] = {}
    containers: list[dict] = []
    with _client(cfg, secret, PROMETHEUS) as c:
        if instance:
            inst = _instances_regex([instance])
            for metric, q in node_queries(inst, cfg.get("disk_mountpoint") or "/", window).items():
                rows = _range(c, q, start, end, step)
                if rows:
                    series[metric] = [[int(float(t)), _num(v)] for t, v in rows[0]["values"]]
        if cadvisor_instance:
            inst = _instances_regex([cadvisor_instance])
            for metric, q in cadvisor_queries(inst, window).items():
                rows = _range(c, q, start, end, step)
                if rows:
                    series[metric] = [[int(float(t)), _num(v)] for t, v in rows[0]["values"]]
            by_name: dict[str, dict] = {}
            for metric, q in container_queries(inst).items():
                for row in _query(c, q):
                    name = row["metric"].get("name", "")
                    by_name.setdefault(name, {"name": name})[metric] = _num(row["value"][1])
            containers = sorted(by_name.values(), key=lambda x: x["name"])
    return {"range": rng, "step": step, "series": series, "containers": containers}


# ---------------------------------------------------------------- Uptime Kuma

_LINE = re.compile(r'^(monitor_status|monitor_response_time)\{(.*)\}\s+(\S+)$')
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
KUMA_STATUS = {0: "down", 1: "up", 2: "pending", 3: "maintenance"}


def parse_kuma(text: str) -> list[dict]:
    monitors: dict[tuple, dict] = {}
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        labels = dict(_LABEL.findall(m.group(2)))
        k = (labels.get("monitor_name"), labels.get("monitor_url"), labels.get("monitor_hostname"))
        mon = monitors.setdefault(k, {
            "name": labels.get("monitor_name"), "type": labels.get("monitor_type"),
            "url": None if labels.get("monitor_url") in (None, "null", "https://") else labels.get("monitor_url"),
            "hostname": None if labels.get("monitor_hostname") in (None, "null") else labels.get("monitor_hostname"),
            "status": None, "response_time_ms": None})
        v = _num(m.group(3))
        if m.group(1) == "monitor_status" and v is not None:
            mon["status"] = KUMA_STATUS.get(int(v), "unknown")
        elif v is not None and v >= 0:
            mon["response_time_ms"] = int(v)
    for mon in monitors.values():
        host = urlparse(mon["url"]).hostname if mon["url"] else mon["hostname"]
        mon["host"] = host.lower() if host else None
    return sorted(monitors.values(), key=lambda x: (x["name"] or "").lower())


def kuma_monitors(db: Session) -> list[dict]:
    cfg, secret = load(db, UPTIME_KUMA)
    with _client(cfg, secret, UPTIME_KUMA) as c:
        r = c.get("/metrics")
        r.raise_for_status()
        return parse_kuma(r.text)
