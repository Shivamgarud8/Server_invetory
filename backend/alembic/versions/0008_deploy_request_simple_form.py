"""CloudOps 3.2.0: the developers' deployment-request form (like the Google form it replaces).

A request can now be "simple": Client / Server, deployment date, start / end time or anytime, GitHub release URL,
notes and the developer's email. Additive only: nullable columns plus form / anytime with server defaults, so every
existing request stays an "inventory" request with its data. The downgrade keeps simple requests (3.1.0 shows them as
requests with no targets) and writes their Client / Server, date and time window and developer email into the notes
before dropping the columns, so nothing typed by a developer is lost.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

FK = "deployment_requests_server_id_fkey"
IX = "ix_deployment_requests_server_id"


def upgrade() -> None:
    op.add_column("deployment_requests",
                  sa.Column("form", sa.String(16), server_default="inventory", nullable=False))
    op.add_column("deployment_requests", sa.Column("server_id", sa.Integer()))
    op.create_foreign_key(FK, "deployment_requests", "servers", ["server_id"], ["id"], ondelete="SET NULL")
    op.create_index(IX, "deployment_requests", ["server_id"])
    op.add_column("deployment_requests", sa.Column("place_label", sa.String(255)))
    op.add_column("deployment_requests", sa.Column("deploy_date", sa.Date()))
    op.add_column("deployment_requests", sa.Column("window_start", sa.Time()))
    op.add_column("deployment_requests", sa.Column("window_end", sa.Time()))
    op.add_column("deployment_requests",
                  sa.Column("anytime", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.add_column("deployment_requests", sa.Column("requester_email", sa.String(255)))


def downgrade() -> None:
    op.execute("""
        UPDATE deployment_requests SET notes = concat_ws(E'\\n',
            'Client / Server: ' || coalesce(place_label, '-'),
            'Deployment date: ' || coalesce(to_char(deploy_date, 'YYYY-MM-DD'), '-')
                || CASE WHEN anytime THEN ' (anytime)'
                        ELSE coalesce(' ' || to_char(window_start, 'HH24:MI'), '')
                             || coalesce(' - ' || to_char(window_end, 'HH24:MI'), '') END,
            'Developer email: ' || requester_email,
            nullif(notes, ''))
        WHERE form = 'simple'
    """)
    op.drop_index(IX, table_name="deployment_requests")
    op.drop_constraint(FK, "deployment_requests", type_="foreignkey")
    for col in ("requester_email", "anytime", "window_end", "window_start", "deploy_date", "place_label",
                "server_id", "form"):
        op.drop_column("deployment_requests", col)
