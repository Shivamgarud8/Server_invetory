"""Phase 2: multi-role servers, servers shared by many clients, primary IPs, application instances per client,
databases and their connections, Nginx domain routes, SIMULATION environment.

Revision ID: 0003
Revises: 0002

Data moves (all reversed by downgrade):
- servers.role      -> server_roles (one row). The old value 'combined' has no single equivalent: those
                       servers get no role and show "pick a role" in the UI. Downgrade writes 'combined' back
                       for servers with zero or several roles.
- servers.client_id -> client_servers (one row). Downgrade restores the first linked client (lowest id).
- application_versions.client_id is backfilled from the old servers.client_id.
- server_networks.ip_type 'network' / 'management' -> 'additional' with label = old type (when no label).
  Downgrade maps 'additional' back to 'management' when that is the label, otherwise 'network'.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

ROLE_TYPES = [
    ("proxy", "Nginx / Reverse Proxy", 10), ("web", "Web Server", 20), ("frontend", "Frontend / UI", 30),
    ("application", "Application / API Server", 40), ("worker", "Background Worker", 50),
    ("database", "Database Server", 60), ("cache", "Redis / Cache Server", 70),
    ("monitoring", "Monitoring Server", 80), ("storage", "Storage Server", 90),
    ("shared", "Shared Infrastructure Server", 100), ("other", "Other", 110),
]


def upgrade() -> None:
    op.create_table(
        "server_role_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="100"),
    )
    t = sa.table("server_role_types", sa.column("code"), sa.column("name"), sa.column("is_system"),
                 sa.column("sort_order"))
    op.bulk_insert(t, [{"code": c, "name": n, "is_system": True, "sort_order": o} for c, n, o in ROLE_TYPES])

    op.create_table(
        "server_roles",
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role_type_id", sa.Integer(), sa.ForeignKey("server_role_types.id", ondelete="RESTRICT"),
                  primary_key=True),
    )
    op.execute("""
        INSERT INTO server_roles (server_id, role_type_id)
        SELECT s.id, rt.id FROM servers s JOIN server_role_types rt ON rt.code = s.role
        WHERE s.role <> 'combined'
    """)

    op.create_table(
        "client_servers",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("notes", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_client_servers_server_id", "client_servers", ["server_id"])
    op.execute("INSERT INTO client_servers (client_id, server_id) SELECT client_id, id FROM servers WHERE client_id IS NOT NULL")

    # application instances: client, container, domain
    op.add_column("application_versions", sa.Column("client_id", sa.Integer(), nullable=True))
    op.add_column("application_versions", sa.Column("container_name", sa.String(128), nullable=True))
    op.add_column("application_versions", sa.Column("domain_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_application_versions_client_id", "application_versions", "clients", ["client_id"], ["id"],
                          ondelete="SET NULL")
    op.create_foreign_key("fk_application_versions_domain_id", "application_versions", "domains", ["domain_id"], ["id"],
                          ondelete="SET NULL")
    op.create_index("ix_application_versions_client_id", "application_versions", ["client_id"])
    op.create_index("ix_application_versions_domain_id", "application_versions", ["domain_id"])
    op.execute("""
        UPDATE application_versions av SET client_id = s.client_id
        FROM servers s WHERE av.server_id = s.id AND s.client_id IS NOT NULL
    """)
    op.drop_constraint("application_versions_application_id_component_server_id_env_key", "application_versions",
                       type_="unique")
    op.create_unique_constraint("uq_application_instance", "application_versions",
                                ["application_id", "component", "server_id", "environment_id", "client_id"])

    # drop the old single-value columns (data now lives in server_roles / client_servers)
    op.drop_constraint("fk_servers_client_id", "servers", type_="foreignkey")
    op.drop_index("ix_servers_client_id", table_name="servers")
    op.drop_column("servers", "client_id")
    op.drop_column("servers", "role")

    # IPs: spec types + primary flag
    op.execute("UPDATE server_networks SET label = COALESCE(label, ip_type), ip_type = 'additional' "
               "WHERE ip_type IN ('network', 'management')")
    op.add_column("server_networks", sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("""
        UPDATE server_networks n SET is_primary = true FROM (
            SELECT DISTINCT ON (server_id) id FROM server_networks
            ORDER BY server_id,
                     CASE ip_type WHEN 'private' THEN 1 WHEN 'vpn' THEN 2 WHEN 'public' THEN 3 ELSE 4 END, id
        ) first_ip WHERE n.id = first_ip.id
    """)
    op.create_index("uq_server_networks_primary", "server_networks", ["server_id"], unique=True,
                    postgresql_where=sa.text("is_primary"))

    # clients: main environment
    op.add_column("clients", sa.Column("environment_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_clients_environment_id", "clients", "environments", ["environment_id"], ["id"],
                          ondelete="SET NULL")

    op.create_table(
        "domain_routes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("domain_id", sa.Integer(), sa.ForeignKey("domains.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.String(255), nullable=False, server_default="/"),
        sa.Column("upstream_server_id", sa.Integer(), sa.ForeignKey("servers.id", ondelete="SET NULL")),
        sa.Column("upstream_instance_id", sa.Integer(), sa.ForeignKey("application_versions.id", ondelete="SET NULL")),
        sa.Column("upstream_port", sa.Integer()),
        sa.Column("notes", sa.String(255)),
    )
    for col in ("domain_id", "upstream_server_id", "upstream_instance_id"):
        op.create_index(f"ix_domain_routes_{col}", "domain_routes", [col])

    op.create_table(
        "databases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("engine", sa.String(32), nullable=False, server_default="postgresql"),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("application_versions.id", ondelete="SET NULL")),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="SET NULL")),
        sa.Column("environment_id", sa.Integer(), sa.ForeignKey("environments.id", ondelete="SET NULL")),
        sa.Column("port", sa.Integer()),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_databases_server_id", "databases", ["server_id"])
    op.create_index("ix_databases_client_id", "databases", ["client_id"])
    op.create_table(
        "database_connections",
        sa.Column("database_id", sa.Integer(), sa.ForeignKey("databases.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("instance_id", sa.Integer(), sa.ForeignKey("application_versions.id", ondelete="CASCADE"),
                  primary_key=True),
    )

    # Spec environment list includes Simulation; added only when missing (existing names untouched)
    op.execute("""
        INSERT INTO environments (name, color, sort_order, is_production)
        SELECT 'SIMULATION', '#6b7280', 60, false
        WHERE EXISTS (SELECT 1 FROM environments)  -- fresh installs get it from the seed
          AND NOT EXISTS (SELECT 1 FROM environments WHERE upper(name) IN ('SIMULATION', 'SIM'))
    """)


def downgrade() -> None:
    # SIMULATION is removed only when nothing uses it
    op.execute("""
        DELETE FROM environments e WHERE e.name = 'SIMULATION'
        AND NOT EXISTS (SELECT 1 FROM servers WHERE environment_id = e.id)
        AND NOT EXISTS (SELECT 1 FROM credentials WHERE environment_id = e.id)
        AND NOT EXISTS (SELECT 1 FROM application_versions WHERE environment_id = e.id)
        AND NOT EXISTS (SELECT 1 FROM domains WHERE environment_id = e.id)
        AND NOT EXISTS (SELECT 1 FROM user_environments WHERE environment_id = e.id)
    """)
    op.drop_table("database_connections")
    op.drop_index("ix_databases_client_id", table_name="databases")
    op.drop_index("ix_databases_server_id", table_name="databases")
    op.drop_table("databases")
    for col in ("domain_id", "upstream_server_id", "upstream_instance_id"):
        op.drop_index(f"ix_domain_routes_{col}", table_name="domain_routes")
    op.drop_table("domain_routes")

    op.drop_constraint("fk_clients_environment_id", "clients", type_="foreignkey")
    op.drop_column("clients", "environment_id")

    op.drop_index("uq_server_networks_primary", table_name="server_networks")
    op.drop_column("server_networks", "is_primary")
    op.execute("UPDATE server_networks SET ip_type = CASE WHEN label = 'management' THEN 'management' ELSE 'network' END "
               "WHERE ip_type = 'additional'")

    op.add_column("servers", sa.Column("role", sa.String(32), nullable=False, server_default=sa.text("'combined'")))
    op.add_column("servers", sa.Column("client_id", sa.Integer(), nullable=True))
    op.create_index("ix_servers_client_id", "servers", ["client_id"])
    op.create_foreign_key("fk_servers_client_id", "servers", "clients", ["client_id"], ["id"], ondelete="SET NULL")
    old_codes = "('application','database','proxy','monitoring','storage','other')"
    op.execute(f"""
        UPDATE servers s SET role = one.code FROM (
            SELECT sr.server_id, min(rt.code) AS code FROM server_roles sr
            JOIN server_role_types rt ON rt.id = sr.role_type_id
            GROUP BY sr.server_id HAVING count(*) = 1
        ) one WHERE s.id = one.server_id AND one.code IN {old_codes}
    """)
    op.execute("""
        UPDATE servers s SET client_id = cs.client_id FROM (
            SELECT server_id, min(client_id) AS client_id FROM client_servers GROUP BY server_id
        ) cs WHERE s.id = cs.server_id
    """)

    # The old unique key cannot hold several clients' instances of the same component on one server;
    # it is recreated only when the data still fits it.
    op.drop_constraint("uq_application_instance", "application_versions", type_="unique")
    op.execute("""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM application_versions
                         GROUP BY application_id, component, server_id, environment_id HAVING count(*) > 1) THEN
            ALTER TABLE application_versions ADD CONSTRAINT application_versions_application_id_component_server_id_env_key
              UNIQUE (application_id, component, server_id, environment_id);
          ELSE
            RAISE NOTICE 'Old unique key on application_versions not restored: several clients share a component';
          END IF;
        END $$;
    """)
    op.drop_index("ix_application_versions_domain_id", table_name="application_versions")
    op.drop_index("ix_application_versions_client_id", table_name="application_versions")
    op.drop_constraint("fk_application_versions_domain_id", "application_versions", type_="foreignkey")
    op.drop_constraint("fk_application_versions_client_id", "application_versions", type_="foreignkey")
    op.drop_column("application_versions", "domain_id")
    op.drop_column("application_versions", "container_name")
    op.drop_column("application_versions", "client_id")

    op.drop_index("ix_client_servers_server_id", table_name="client_servers")
    op.drop_table("client_servers")
    op.drop_table("server_roles")
    op.drop_table("server_role_types")
