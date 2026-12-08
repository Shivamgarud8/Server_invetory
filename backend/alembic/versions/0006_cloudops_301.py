"""CloudOps 3.0.1: server role details and extra storage, Nginx usage override, credential kinds,
one-time SSH connect tokens, domain protocol and monitor names.

Additive only; every existing row keeps its data. Columns the 3.0.1 screens no longer show
(server OS / Docker / firewall / backup fields, owner, client runbook / DR fields) are kept as they are.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # --- Servers: storage added on top of the main disk, and the per-role details from the server form
    op.add_column("server_specs", sa.Column("extra_storage_gb", sa.Numeric(12, 2)))
    op.add_column("servers", sa.Column("role_details", postgresql.JSONB()))

    # --- Client ↔ server link: Nginx "dedicated" / "shared" chosen by hand (NULL = counted automatically)
    op.add_column("client_servers", sa.Column("usage", sa.String(16)))
    op.create_check_constraint("ck_client_servers_usage", "client_servers", "usage IN ('dedicated', 'shared')")

    # --- Credentials: four kinds. Existing SSH-style types (port 22) become "ssh", everything else
    # (Harbor, Docker Registry, Portainer, databases…) an "access" password; the type row is kept.
    op.add_column("credentials", sa.Column("kind", sa.String(8), nullable=False, server_default="access"))
    op.add_column("credentials", sa.Column("email", sa.String(255)))
    op.add_column("credentials", sa.Column("auth_method", sa.String(16)))  # ssh: password | key
    op.create_check_constraint("ck_credentials_kind", "credentials", "kind IN ('ssh', 'access', 'web', 'link')")
    op.execute("""
        UPDATE credentials c SET kind = 'ssh', auth_method = 'password'
        FROM credential_types t
        WHERE t.id = c.credential_type_id AND (t.default_port = 22 OR lower(t.name) IN ('ssh', 'root', 'server user'))
    """)
    op.create_index("ix_credentials_kind", "credentials", ["kind"])

    # --- Domains: protocol for the uptime check (SSL only for https) and a monitor name ("Domain 1", "Domain 2"…)
    op.add_column("domains", sa.Column("scheme", sa.String(5), nullable=False, server_default="https"))
    op.create_check_constraint("ck_domains_scheme", "domains", "scheme IN ('http', 'https')")
    op.add_column("domains", sa.Column("monitor_name", sa.String(128)))
    op.execute("""
        UPDATE domains d SET monitor_name = 'Domain ' || x.n
        FROM (SELECT id, row_number() OVER (ORDER BY id) AS n FROM domains) x WHERE x.id = d.id
    """)

    # One-time tokens for the local SSH helper (tagid-ssh://): stored hashed, valid 60 s, used once
    op.create_table(
        "ssh_connect_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("credential_id", sa.Integer(), sa.ForeignKey("credentials.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("used_at", TS),
    )


def downgrade() -> None:
    op.drop_column("domains", "monitor_name")
    op.drop_constraint("ck_domains_scheme", "domains", type_="check")
    op.drop_column("domains", "scheme")
    op.drop_table("ssh_connect_tokens")
    op.drop_index("ix_credentials_kind", table_name="credentials")
    op.drop_constraint("ck_credentials_kind", "credentials", type_="check")
    op.drop_column("credentials", "auth_method")
    op.drop_column("credentials", "email")
    op.drop_column("credentials", "kind")
    op.drop_constraint("ck_client_servers_usage", "client_servers", type_="check")
    op.drop_column("client_servers", "usage")
    op.drop_column("servers", "role_details")
    op.drop_column("server_specs", "extra_storage_gb")
