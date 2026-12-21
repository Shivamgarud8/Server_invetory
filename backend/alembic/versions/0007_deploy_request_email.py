"""CloudOps 3.1.0: deployment-request emails in one thread (approver in CC) and replies read back by email.

Additive only: nullable columns, plus deployment_comments.source with a server default, so every existing request
and comment keeps its data (existing comments become source = 'portal'). The downgrade drops only these columns.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UQ = "deployment_comments_email_message_id_key"  # PostgreSQL's default name, the one models.py produces
IX = "ix_deployment_requests_email_message_id"


def upgrade() -> None:
    op.add_column("deployment_requests", sa.Column("email_subject", sa.String(300)))
    op.add_column("deployment_requests", sa.Column("email_message_id", sa.String(255)))
    op.add_column("deployment_requests", sa.Column("email_last_message_id", sa.String(255)))
    op.add_column("deployment_requests", sa.Column("email_status", sa.String(16)))
    op.add_column("deployment_requests", sa.Column("email_error", sa.Text()))
    op.create_index(IX, "deployment_requests", ["email_message_id"])

    op.add_column("deployment_comments",
                  sa.Column("source", sa.String(8), server_default="portal", nullable=False))
    op.add_column("deployment_comments", sa.Column("author_email", sa.String(255)))
    op.add_column("deployment_comments", sa.Column("email_message_id", sa.String(255)))
    op.add_column("deployment_comments", sa.Column("email_status", sa.String(16)))
    op.create_unique_constraint(UQ, "deployment_comments", ["email_message_id"])


def downgrade() -> None:
    op.drop_constraint(UQ, "deployment_comments", type_="unique")
    for col in ("email_status", "email_message_id", "author_email", "source"):
        op.drop_column("deployment_comments", col)
    op.drop_index(IX, table_name="deployment_requests")
    for col in ("email_error", "email_status", "email_last_message_id", "email_message_id", "email_subject"):
        op.drop_column("deployment_requests", col)
