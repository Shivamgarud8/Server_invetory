"""SSL and uptime monitoring, domain downtime events, monitoring links on servers and clients (CloudOps 3.0.0, Phase 4)

Every existing domain is registered for monitoring (monitor_enabled = true, next_check_at empty = due now).
The hand-entered domains.ssl_expires_at is kept; the first successful SSL check overwrites it with the
certificate's real expiry date.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)

DOMAIN_COLUMNS = [
    sa.Column("monitor_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    sa.Column("check_interval_min", sa.Integer(), nullable=False, server_default=sa.text("10")),
    sa.Column("next_check_at", TS),
    sa.Column("last_ok_at", TS),
    sa.Column("last_fail_at", TS),
    sa.Column("dns_ok", sa.Boolean()),
    sa.Column("resolved_ip", sa.String(64)),
    sa.Column("http_status", sa.Integer()),
    sa.Column("latency_ms", sa.Integer()),
    sa.Column("ssl_status", sa.String(16), nullable=False, server_default="unknown"),
    sa.Column("ssl_issuer", sa.String(255)),
    sa.Column("ssl_subject", sa.String(255)),
    sa.Column("ssl_valid_from", TS),
    sa.Column("ssl_error", sa.String(255)),
    sa.Column("ssl_checked_at", TS),
    sa.Column("https_ok", sa.Boolean()),
]
SERVER_COLUMNS = [
    sa.Column("prometheus_instance", sa.String(255)),
    sa.Column("cadvisor_instance", sa.String(255)),
    sa.Column("grafana_url", sa.String(500)),
]


def upgrade() -> None:
    for c in DOMAIN_COLUMNS:
        op.add_column("domains", c.copy())
    for c in SERVER_COLUMNS:
        op.add_column("servers", c.copy())
    op.add_column("clients", sa.Column("grafana_url", sa.String(500)))

    op.create_table(
        "ssl_checks",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("domains.id", ondelete="CASCADE"), nullable=False),
        sa.Column("checked_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("issuer", sa.String(255)),
        sa.Column("subject", sa.String(255)),
        sa.Column("valid_from", TS),
        sa.Column("valid_to", TS),
        sa.Column("days_left", sa.Integer()),
        sa.Column("trusted", sa.Boolean()),
        sa.Column("error", sa.String(255)),
        sa.Column("triggered_by", sa.String(64), nullable=False, server_default="scheduler"),
    )
    op.create_index("ix_ssl_checks_domain_time", "ssl_checks", ["domain_id", "checked_at"])

    op.create_table(
        "uptime_checks",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("domains.id", ondelete="CASCADE"), nullable=False),
        sa.Column("checked_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("dns_ok", sa.Boolean()),
        sa.Column("resolved_ip", sa.String(64)),
        sa.Column("http_status", sa.Integer()),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("error", sa.String(255)),
    )
    op.create_index("ix_uptime_checks_domain_time", "uptime_checks", ["domain_id", "checked_at"])

    op.create_table(
        "downtime_events",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("domains.id", ondelete="CASCADE"), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("ended_at", TS),
        sa.Column("cause", sa.String(255)),
    )
    op.create_index("ix_downtime_events_domain_id", "downtime_events", ["domain_id"])
    op.create_index("ix_downtime_events_started_at", "downtime_events", ["started_at"])

def downgrade() -> None:
    # History tables are monitoring output only; inventory data is untouched.
    op.drop_table("downtime_events")
    op.drop_table("uptime_checks")
    op.drop_table("ssl_checks")
    op.drop_column("clients", "grafana_url")
    for c in reversed(SERVER_COLUMNS):
        op.drop_column("servers", c.name)
    for c in reversed(DOMAIN_COLUMNS):
        op.drop_column("domains", c.name)
