"""3.0.0 release fixes, upgrade group.

- UPG-1 / UPG-6: migration 0003 survives upgrade -> downgrade -> upgrade on 2.1.0-shaped data, including a second
  client's instance of the same component on one server, and IPs typed 'management' that have a label.
- UPG-2: the permission seed never adds permissions to a custom role that has a built-in role's name.

The migration test runs alembic in a separate, throw-away database so the other tests are not disturbed.
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app import permissions
from app.db import engine as app_engine
from app.models import Role

BACKEND = Path(__file__).resolve().parents[1]
MIG_DB = f"tagid_migtest_{os.getpid()}"
OLD_KEY = "application_versions_application_id_component_server_id_env_key"


@pytest.fixture(scope="module")
def mig():
    """An empty database of its own; dropped at the end."""
    admin = app_engine.execution_options(isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{MIG_DB}"'))
            c.execute(text(f'CREATE DATABASE "{MIG_DB}"'))
    except ProgrammingError as e:  # the test user may not be allowed to create databases
        pytest.skip(f"cannot create a scratch database: {e.orig}")
    url = app_engine.url.set(database=MIG_DB)
    eng = create_engine(url)
    env = {**os.environ, "DATABASE_URL": url.render_as_string(hide_password=False)}

    def alembic(*args: str) -> str:
        r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env,
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, f"alembic {' '.join(args)} failed:\n{r.stdout}\n{r.stderr}"
        return r.stdout + r.stderr

    yield eng, alembic
    eng.dispose()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{MIG_DB}" WITH (FORCE)'))


def schema(c) -> dict[str, set]:
    """Tables, columns, constraints and indexes of the public schema."""
    q = lambda sql: {tuple(r) for r in c.execute(text(sql))}  # noqa: E731
    return {
        "tables": q("SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"),
        "columns": q("SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
                     "WHERE table_schema = 'public'"),
        "constraints": q("SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
                         "WHERE connamespace = 'public'::regnamespace"),
        "indexes": q("SELECT tablename, indexname FROM pg_indexes WHERE schemaname = 'public'"),
    }


def rows(c, sql: str, **kw) -> list[tuple]:
    return [tuple(r) for r in c.execute(text(sql), kw)]


NETWORKS_210 = [  # (server, ip_type, ip, label) as 2.1.0 stored them
    ("srv-app", "private", "10.0.0.1", None),
    ("srv-app", "network", "10.0.1.1", None),
    ("srv-app", "network", "10.0.1.2", "eth1"),
    ("srv-app", "management", "10.0.2.1", None),
    ("srv-app", "management", "10.0.2.2", "iLO"),
    ("srv-mon", "management", "10.1.0.1", "IPMI"),
    ("srv-mon", "public", "203.0.113.5", "wan"),
    ("srv-mon", "network", "10.1.1.1", "management"),  # a network IP whose label is the word 'management'
]


def nets(c) -> set[tuple]:
    return set(rows(c, "SELECT s.name, n.ip_type, host(n.ip_address), n.label FROM server_networks n "
                       "JOIN servers s ON s.id = n.server_id"))


def instances(c) -> set[tuple]:
    return set(rows(c, """
        SELECT a.name, v.component, s.name, e.name, c.name, v.current_version FROM application_versions v
        JOIN applications a ON a.id = v.application_id JOIN environments e ON e.id = v.environment_id
        LEFT JOIN servers s ON s.id = v.server_id LEFT JOIN clients c ON c.id = v.client_id"""))


def instances_210(c) -> set[tuple]:
    """Instances as 2.1.0 sees them (no client)."""
    return set(rows(c, """
        SELECT a.name, v.component, s.name, e.name, v.current_version FROM application_versions v
        JOIN applications a ON a.id = v.application_id JOIN environments e ON e.id = v.environment_id
        LEFT JOIN servers s ON s.id = v.server_id"""))


def seed_210(c) -> None:
    """2.1.0 data written straight into the 0002 schema."""
    c.execute(text("""
        INSERT INTO environments (id, name, color, sort_order, is_production) VALUES
            (1, 'PROD', '#dc2626', 10, true), (2, 'STAGING', '#d97706', 20, false);
        INSERT INTO clients (id, name, architecture_type, color) VALUES
            (1, 'Metro', 'single', '#16a34a'), (2, 'Snitch', 'single', '#db2777'), (3, 'Gone', 'single', '#000000');
        INSERT INTO servers (id, name, environment_id, server_type, status, role, client_id) VALUES
            (1, 'srv-app', 1, 'VM', 'active', 'application', 1),
            (2, 'srv-mon', 1, 'VM', 'active', 'monitoring', NULL),
            (3, 'srv-combo', 1, 'VM', 'active', 'combined', 2);
        INSERT INTO applications (id, name) VALUES (1, 'TagID');
        INSERT INTO application_versions (id, application_id, component, server_id, environment_id, current_version)
        VALUES (1, 1, 'api', 1, 1, '1.0'), (2, 1, 'web', 1, 1, '1.0'), (3, 1, 'api', 3, 1, '2.0'),
               (4, 1, 'api', NULL, 2, '3.0');
        INSERT INTO version_history (application_version_id, application_name, component, server_name,
                                     environment_name, old_version, new_version)
        VALUES (1, 'TagID', 'api', 'srv-app', 'PROD', '0.9', '1.0');
        SELECT setval(pg_get_serial_sequence(t, 'id'), 10)
        FROM unnest(ARRAY['environments', 'clients', 'servers', 'applications', 'application_versions']) t;
    """))
    ids = {"srv-app": 1, "srv-mon": 2}
    for srv, ip_type, ip, label in NETWORKS_210:
        c.execute(text("INSERT INTO server_networks (server_id, ip_type, ip_address, label) VALUES (:s, :t, :ip, :l)"),
                  {"s": ids[srv], "t": ip_type, "ip": ip, "l": label})


def test_0003_upgrade_downgrade_upgrade_keeps_data(mig):
    eng, alembic = mig
    alembic("upgrade", "0002")
    with eng.begin() as c:
        before = schema(c)
        seed_210(c)
        old_instances = instances_210(c)

    alembic("upgrade", "head")
    with eng.begin() as c:
        # UPG-6: the old type survives in the label, also when the IP already had one
        assert nets(c) == {
            ("srv-app", "private", "10.0.0.1", None),
            ("srv-app", "additional", "10.0.1.1", "network"),
            ("srv-app", "additional", "10.0.1.2", "network: eth1"),
            ("srv-app", "additional", "10.0.2.1", "management"),
            ("srv-app", "additional", "10.0.2.2", "management: iLO"),
            ("srv-mon", "additional", "10.1.0.1", "management: IPMI"),
            ("srv-mon", "public", "203.0.113.5", "wan"),
            ("srv-mon", "additional", "10.1.1.1", "network: management"),
        }
        assert {(srv, cli) for _, _, srv, _, cli, _ in instances(c)} >= {("srv-app", "Metro"), ("srv-combo", "Snitch")}
        # 3.0.0 use: Snitch also runs its own 'api' on srv-app (the main 3.0.0 feature), 'Gone' has one on srv-mon,
        # a shared 'db' on srv-app belongs to no client, and a 3.0.0 'additional' IP is added
        c.execute(text("""
            INSERT INTO client_servers (client_id, server_id) VALUES (2, 1), (3, 2);
            INSERT INTO application_versions (id, application_id, component, server_id, environment_id, client_id,
                                              current_version, container_name)
            VALUES (5, 1, 'api', 1, 1, 2, '1.1-snitch', 'snitch-api'), (6, 1, 'api', 2, 1, 3, '0.1', NULL),
                   (8, 1, 'db', 1, 1, NULL, '16', NULL);
            INSERT INTO server_networks (server_id, ip_type, ip_address, label, is_primary)
            VALUES (1, 'additional', '10.0.9.9', 'bmc', false);
        """))
        at_head = instances(c)
    assert ("TagID", "api", "srv-app", "PROD", "Snitch", "1.1-snitch") in at_head

    # --- round 1: two clients share srv-app's 'api', so 2.1.0's unique key cannot come back
    out = alembic("downgrade", "0002")
    assert "unique key" in out  # the admin is told, not only a hidden NOTICE
    with eng.begin() as c:
        after = schema(c)
        assert after["tables"] == before["tables"]
        # only application_versions.client_id is left behind (2.1.0 ignores it); no foreign key goes with it
        assert after["columns"] - before["columns"] == {("application_versions", "client_id", "integer", "YES")}
        assert before["columns"] <= after["columns"]
        extra = {x[:2] for x in after["constraints"] - before["constraints"]}
        assert extra == {("application_versions", "uq_application_instance")}
        assert {x[:2] for x in before["constraints"] - after["constraints"]} == {("application_versions", OLD_KEY)}
        assert after["indexes"] - before["indexes"] == {("application_versions", "uq_application_instance")}
        # 2.1.0 view: IP types and labels exactly as before, the 3.0.0 IP becomes 'network'
        assert nets(c) == {(s, t, ip, label) for s, t, ip, label in NETWORKS_210} | {
            ("srv-app", "network", "10.0.9.9", "bmc")}
        assert set(rows(c, "SELECT name, role, client_id FROM servers")) == {
            ("srv-app", "application", 1), ("srv-mon", "monitoring", 3), ("srv-combo", "combined", 2)}
        # 2.1.0 keeps running: a new instance (no client), and a client deleted (FK gone, the id dangles)
        c.execute(text("INSERT INTO application_versions (id, application_id, component, server_id, environment_id, "
                       "current_version) VALUES (7, 1, 'worker', 1, 1, '1.0')"))
        c.execute(text("DELETE FROM clients WHERE name = 'Gone'"))

    alembic("upgrade", "head")  # UPG-1: used to fail at 0003
    with eng.begin() as c:
        got = instances(c)
        assert ("TagID", "api", "srv-app", "PROD", "Metro", "1.0") in got
        assert ("TagID", "api", "srv-app", "PROD", "Snitch", "1.1-snitch") in got  # second client kept
        assert ("TagID", "db", "srv-app", "PROD", None, "16") in got  # shared instance is not given a client
        assert ("TagID", "worker", "srv-app", "PROD", None, "1.0") in got  # added by 2.1.0: nothing is guessed
        assert ("TagID", "api", "srv-mon", "PROD", None, "0.1") in got  # deleted client: no dangling id
        assert len(got) == 8
        assert {(srv, t, ip, label) for srv, t, ip, label in nets(c) if ip != "10.0.9.9"} == {
            ("srv-app", "private", "10.0.0.1", None),
            ("srv-app", "additional", "10.0.1.1", "network"),
            ("srv-app", "additional", "10.0.1.2", "network: eth1"),
            ("srv-app", "additional", "10.0.2.1", "management"),
            ("srv-app", "additional", "10.0.2.2", "management: iLO"),
            ("srv-mon", "additional", "10.1.0.1", "management: IPMI"),
            ("srv-mon", "public", "203.0.113.5", "wan"),
            ("srv-mon", "additional", "10.1.1.1", "network: management"),
        }
        assert rows(c, "SELECT count(*) FROM version_history") == [(1,)]
        # the unique key is back and works
        with pytest.raises(IntegrityError), c.begin_nested():
            c.execute(text("INSERT INTO application_versions (application_id, component, server_id, environment_id, "
                           "client_id, current_version) VALUES (1, 'api', 1, 1, 2, 'dup')"))
        # round 2: one client per component again, so 2.1.0's unique key comes back
        c.execute(text("DELETE FROM application_versions WHERE id IN (5, 7)"))

    alembic("downgrade", "0002")
    with eng.begin() as c:
        after = schema(c)
        assert after["constraints"] == before["constraints"]
        assert after["indexes"] == before["indexes"]
        assert after["columns"] - before["columns"] == {("application_versions", "client_id", "integer", "YES")}
        with pytest.raises(IntegrityError), c.begin_nested():  # 2.1.0's key rejects a duplicate again
            c.execute(text("INSERT INTO application_versions (application_id, component, server_id, environment_id, "
                           "current_version) VALUES (1, 'api', 1, 1, 'dup')"))
        # the 2.1.0 data is exactly what it was before the first upgrade
        assert {x for x in instances_210(c) if x[2] != "srv-mon" and x[1] != "db"} == old_instances

    alembic("upgrade", "head")
    with eng.begin() as c:
        assert rows(c, "SELECT version_num FROM alembic_version") == [("0008",)]
        assert {(comp, srv, cli) for _, comp, srv, _, cli, _ in instances(c)} == {
            ("api", "srv-app", "Metro"), ("web", "srv-app", "Metro"), ("api", "srv-combo", "Snitch"),
            ("api", None, None), ("api", "srv-mon", None), ("db", "srv-app", None)}


def test_seed_never_changes_a_custom_role_with_a_builtin_name(mig, caplog):
    """UPG-2: a 2.1.0 custom role called 'Manager' must not receive the new deployment permissions."""
    eng, alembic = mig
    alembic("upgrade", "head")
    new_in_300 = {"deployments", "monitoring"}
    codes_210 = [(m, a, d) for m, actions in permissions.CATALOG.items() if m not in new_in_300 for a, d in actions]
    with eng.begin() as c:
        c.execute(text("TRUNCATE roles, permissions, role_permissions RESTART IDENTITY CASCADE"))
        for m, a, d in codes_210:
            c.execute(text("INSERT INTO permissions (code, module, action, description) VALUES (:c, :m, :a, :d)"),
                      {"c": f"{m}.{a}", "m": m, "a": a, "d": d})
        c.execute(text("""
            INSERT INTO roles (name, description, is_system) VALUES
                ('Super Admin', 'Full access', true), ('Viewer', 'Read-only', true),
                ('Manager', 'line manager: dashboard only', false);
            INSERT INTO role_permissions (role_id, permission_id)
            SELECT r.id, p.id FROM roles r JOIN permissions p
              ON (r.name = 'Manager' AND p.code = 'dashboard.view')
              OR (r.name = 'Viewer' AND p.code IN ('dashboard.view', 'clients.view', 'servers.view', 'versions.view'))
              OR r.name = 'Super Admin';
        """))

    def role_codes(db: Session) -> dict[str, tuple[bool, set[str]]]:
        return {r.name: (r.is_system, {p.code for p in r.permissions}) for r in db.scalars(select(Role))}

    with caplog.at_level(logging.WARNING), Session(eng) as db:
        permissions.seed(db)
        db.commit()
    assert any("Manager (built-in)" in r.getMessage() for r in caplog.records)
    with Session(eng) as db:
        roles = role_codes(db)
    assert roles["Manager"] == (False, {"dashboard.view"})  # untouched
    assert roles["Manager (built-in)"] == (True, set(permissions.BUILTIN_ROLES["Manager"][1]))
    assert "monitoring.view" in roles["Viewer"][1]  # built-in roles still get the new codes
    assert roles["Super Admin"][1] == set(permissions.ALL_CODES)

    caplog.clear()  # the next start changes nothing and says nothing
    with caplog.at_level(logging.WARNING), Session(eng) as db:
        permissions.seed(db)
        db.commit()
        assert role_codes(db) == roles
    assert not [r for r in caplog.records if "Manager" in r.getMessage()]


def test_0007_email_columns_downgrade_upgrade_keeps_requests(mig):
    """3.1.0: the email columns come and go; requests and their conversation stay (existing comments = portal)."""
    eng, alembic = mig
    alembic("upgrade", "0006")
    with eng.begin() as c:
        c.execute(text("TRUNCATE deployment_requests RESTART IDENTITY CASCADE"))
        env = c.execute(text("SELECT id FROM environments ORDER BY id LIMIT 1")).scalar()
        if env is None:
            env = c.execute(text("INSERT INTO environments (name, color, sort_order, is_production) "
                                 "VALUES ('PROD', '#dc2626', 10, true) RETURNING id")).scalar()
        rid = c.execute(text("INSERT INTO deployment_requests (status, application_name, environment_id, "
                             "requested_version, requested_by_name) VALUES ('approved', 'TagID', :e, '2.0', 'dev') "
                             "RETURNING id"), {"e": env}).scalar()
        c.execute(text("INSERT INTO deployment_comments (request_id, author, kind, body) VALUES "
                       "(:r, 'dev', 'event', 'Requested'), (:r, 'nihar', 'comment', 'ok')"), {"r": rid})
    alembic("upgrade", "0007")
    with eng.begin() as c:
        assert rows(c, "SELECT author, source, email_message_id FROM deployment_comments ORDER BY id") == [
            ("dev", "portal", None), ("nihar", "portal", None)]
        c.execute(text("UPDATE deployment_requests SET email_message_id = '<a@x>', email_status = 'sent'"))
        c.execute(text("INSERT INTO deployment_comments (request_id, author, kind, body, source, email_message_id) "
                       "VALUES (:r, 'nihar', 'comment', 'by mail', 'email', '<b@x>')"), {"r": rid})
        with pytest.raises(IntegrityError), c.begin_nested():  # a reply is never stored twice
            c.execute(text("INSERT INTO deployment_comments (request_id, author, kind, body, email_message_id) "
                           "VALUES (:r, 'x', 'comment', 'dup', '<b@x>')"), {"r": rid})
    alembic("downgrade", "0006")
    with eng.begin() as c:
        assert rows(c, "SELECT status, requested_version FROM deployment_requests") == [("approved", "2.0")]
        assert rows(c, "SELECT author, body FROM deployment_comments ORDER BY id") == [
            ("dev", "Requested"), ("nihar", "ok"), ("nihar", "by mail")]
        assert not rows(c, "SELECT 1 FROM information_schema.columns WHERE table_name = 'deployment_comments' "
                           "AND column_name = 'source'")
    alembic("upgrade", "head")
    with eng.begin() as c:
        assert rows(c, "SELECT count(*), min(source) FROM deployment_comments") == [(3, "portal")]


def test_0008_simple_form_downgrade_keeps_what_the_developer_typed(mig):
    """3.2.0: existing requests become form = inventory; on downgrade a simple request stays and its Client / Server,
    date, time window and email move into the notes."""
    eng, alembic = mig
    alembic("upgrade", "0007")
    with eng.begin() as c:
        c.execute(text("TRUNCATE deployment_requests RESTART IDENTITY CASCADE"))
        env = c.execute(text("SELECT id FROM environments ORDER BY id LIMIT 1")).scalar()
        if env is None:
            env = c.execute(text("INSERT INTO environments (name, color, sort_order, is_production) "
                                 "VALUES ('PROD', '#dc2626', 10, true) RETURNING id")).scalar()
        c.execute(text("INSERT INTO deployment_requests (status, application_name, environment_id, "
                       "requested_version, requested_by_name) VALUES ('approved', 'TagID', :e, '2.0', 'dev')"),
                  {"e": env})
    alembic("upgrade", "0008")
    with eng.begin() as c:
        assert rows(c, "SELECT form, anytime, place_label FROM deployment_requests") == [("inventory", False, None)]
        c.execute(text(
            "INSERT INTO deployment_requests (status, application_name, environment_id, requested_version, "
            "requested_by_name, form, place_label, deploy_date, window_start, window_end, requester_email, notes) "
            "VALUES ('submitted', 'tagid-admin-api', :e, 'v3.33.5', 'hardik', 'simple', 'SU / su-prod (10.0.0.81)', "
            "'2026-12-23', '21:00', '23:30', 'hardik@example.com', 'Inform once done')"), {"e": env})
    alembic("downgrade", "0007")
    with eng.begin() as c:
        assert rows(c, "SELECT application_name, notes FROM deployment_requests ORDER BY id") == [
            ("TagID", None),
            ("tagid-admin-api", "Client / Server: SU / su-prod (10.0.0.81)\nDeployment date: 2026-12-23 21:00 - 23:30\n"
                                "Developer email: hardik@example.com\nInform once done")]
    alembic("upgrade", "head")
    with eng.begin() as c:
        assert rows(c, "SELECT count(*), min(form), max(form) FROM deployment_requests") == [(2, "inventory", "inventory")]
