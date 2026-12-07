"""Non-intrusive server reachability checks (no agents, nothing installed on the servers).
Domains (uptime + SSL) are checked by `monitoring.py`.

A failed check is not proof that a server is down: a timeout is reported as "unknown"
(firewall, VPN, routing), only a clear answer changes the status.
"""

import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import monitoring
from .models import Domain, Server

PREFERRED_IPS = ("private", "vpn", "public", "additional")


def _ip(s: Server) -> str | None:
    for n in s.networks:
        if n.is_primary:
            return str(n.ip_address).split("/")[0]
    for kind in PREFERRED_IPS:
        for n in s.networks:
            if n.ip_type == kind:
                return str(n.ip_address).split("/")[0]
    return s.hostname


def check_tcp(host: str | None, port: int) -> tuple[str, str]:
    if not host:
        return "unknown", "No IP address or hostname recorded"
    try:
        with socket.create_connection((host, port), timeout=3):
            return "healthy", f"Port {port} reachable on {host}"
    except ConnectionRefusedError:
        return "warning", f"{host} answered but port {port} is closed"
    except socket.gaierror:
        return "critical", f"Cannot resolve {host}"
    except (TimeoutError, socket.timeout):
        return "unknown", f"No answer from {host}:{port} (firewall, VPN or host down?)"
    except OSError as e:
        return "unknown", f"{host}:{port} unreachable ({e.strerror or e})"


def run_checks(db: Session, server_ids: list[int] | None = None, domain_ids: list[int] | None = None,
               triggered_by: str = "scheduler", include_domains: bool = True) -> dict:
    """Server reachability (TCP to the SSH port) and, unless excluded, a full domain check (uptime + SSL).
    No domain_ids = every domain whose monitoring is on."""
    servers = list(db.scalars(select(Server)).unique())
    if server_ids is not None:
        servers = [s for s in servers if s.id in server_ids]
    now = datetime.now(timezone.utc)
    with ThreadPoolExecutor(max_workers=16) as pool:
        s_res = list(pool.map(lambda s: check_tcp(_ip(s), s.ssh_port or 22), servers))
    for s, (st, detail) in zip(servers, s_res):
        s.health_status, s.health_detail, s.health_checked_at = st, detail[:255], now
    out = {"servers": len(servers), "domains": 0}
    if include_domains:
        stmt = select(Domain).where(Domain.id.in_(domain_ids) if domain_ids is not None
                                    else Domain.monitor_enabled.is_(True))
        domains = list(db.scalars(stmt).unique())
        out.update(monitoring.monitor_domains(db, domains, force_ssl=True, triggered_by=triggered_by, now=now))
    return out
