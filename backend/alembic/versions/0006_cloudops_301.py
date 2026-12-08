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


def downgrade() -> None:
    op.drop_constraint("ck_client_servers_usage", "client_servers", type_="check")
    op.drop_column("client_servers", "usage")
    op.drop_column("servers", "role_details")
    op.drop_column("server_specs", "extra_storage_gb")
