"""Release groups, deployment groups, deployment requests and comments (CloudOps 3.0.0, Phase 5)

Additive only. Existing version history rows get source 'manual' and their client name copied from the
instance they belong to (when it still exists). The portal records deployments; it does not run them.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("application_versions", sa.Column("github_url", sa.String(512)))

    op.create_table(
        "target_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("color", sa.String(16), nullable=False, server_default="#6b7280"),
        sa.Column("environment_id", sa.Integer(), sa.ForeignKey("environments.id", ondelete="SET NULL")),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("kind", "name", name="uq_target_groups_kind_name"),
    )
    op.create_table(
        "target_group_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("target_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id", ondelete="CASCADE")),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE")),
        sa.Column("label", sa.String(128)),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("group_id", "server_id", "client_id", name="uq_target_group_member",
                            postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("server_id IS NOT NULL OR client_id IS NOT NULL", name="ck_target_group_member_target"),
    )
    for col in ("group_id", "server_id", "client_id"):
        op.create_index(f"ix_target_group_members_{col}", "target_group_members", [col])

    op.create_table(
        "deployment_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="submitted"),
        sa.Column("application_id", sa.Integer(), sa.ForeignKey("applications.id", ondelete="SET NULL")),
        sa.Column("application_name", sa.String(128), nullable=False),
        sa.Column("component", sa.String(128)),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="SET NULL")),
        sa.Column("environment_id", sa.Integer(), sa.ForeignKey("environments.id"), nullable=False),
        sa.Column("release_group_id", sa.Integer(), sa.ForeignKey("target_groups.id", ondelete="SET NULL")),
        sa.Column("deployment_group_id", sa.Integer(), sa.ForeignKey("target_groups.id", ondelete="SET NULL")),
        sa.Column("current_version", sa.String(64)),
        sa.Column("requested_version", sa.String(64), nullable=False),
        sa.Column("github_release_url", sa.String(512)),
        sa.Column("image_tag", sa.String(255)),
        sa.Column("notes", sa.Text()),
        sa.Column("requested_by_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("requested_by_name", sa.String(64), nullable=False),
        sa.Column("reviewed_by_name", sa.String(64)),
        sa.Column("reviewed_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    for col in ("status", "application_id", "client_id", "environment_id", "requested_by_id"):
        op.create_index(f"ix_deployment_requests_{col}", "deployment_requests", [col])

    op.create_table(
        "deployment_request_targets",
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("deployment_requests.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("application_versions.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.create_table(
        "deployment_comments",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("request_id", sa.Integer(), sa.ForeignKey("deployment_requests.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="comment"),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
    )

    op.add_column("version_history", sa.Column("client_name", sa.String(128)))
    op.add_column("version_history", sa.Column("image", sa.String(255)))
    op.add_column("version_history", sa.Column("github_url", sa.String(512)))
    op.add_column("version_history", sa.Column("source", sa.String(16), nullable=False, server_default="manual"))
    op.add_column("version_history", sa.Column("deployment_request_id", sa.Integer()))
    op.create_foreign_key("fk_version_history_deployment_request_id", "version_history", "deployment_requests",
                          ["deployment_request_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_version_history_deployment_request_id", "version_history", ["deployment_request_id"])
    op.execute("""
        UPDATE version_history h SET client_name = c.name
        FROM application_versions v JOIN clients c ON c.id = v.client_id
        WHERE h.application_version_id = v.id AND h.client_name IS NULL
    """)


def downgrade() -> None:
    op.drop_index("ix_version_history_deployment_request_id", table_name="version_history")
    op.drop_constraint("fk_version_history_deployment_request_id", "version_history", type_="foreignkey")
    for col in ("deployment_request_id", "source", "github_url", "image", "client_name"):
        op.drop_column("version_history", col)
    op.drop_table("deployment_comments")
    op.drop_table("deployment_request_targets")
    op.drop_table("deployment_requests")
    op.drop_table("target_group_members")
    op.drop_table("target_groups")
    op.drop_column("application_versions", "github_url")
