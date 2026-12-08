"""Permission catalog, built-in roles and idempotent seed data."""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import CredentialType, Environment, Permission, Role, Tag

log = logging.getLogger("tagid")

# module -> [(action, description)]
CATALOG: dict[str, list[tuple[str, str]]] = {
    "dashboard": [("view", "View dashboard")],
    "clients": [
        ("view", "View clients, domains and architecture"),
        ("create", "Add clients and domains"),
        ("update", "Edit clients, domains and architecture diagrams"),
        ("delete", "Delete clients and domains"),
    ],
    "credentials": [
        ("view", "View credential records (password hidden)"),
        ("view_password", "Reveal / copy passwords"),
        ("view_history", "Reveal previous password versions (re-authentication required)"),
        ("create", "Add credentials"),
        ("update", "Edit credentials and change passwords"),
        ("delete", "Delete credentials"),
        ("export", "Export credential list (never includes passwords)"),
    ],
    "servers": [
        ("view", "View server inventory"),
        ("create", "Add servers"),
        ("update", "Edit servers"),
        ("delete", "Delete servers"),
    ],
    "versions": [
        ("view", "View deployed versions and history"),
        ("create", "Add applications and deployments"),
        ("update", "Record version updates"),
        ("delete", "Delete deployments / applications"),
    ],
    "users": [
        ("view", "View users and sessions"),
        ("create", "Create users"),
        ("update", "Edit users, reset passwords, revoke sessions"),
        ("delete", "Delete users"),
    ],
    "roles": [("manage", "Create and edit roles and their permissions")],
    "audit": [("view", "View audit logs")],
    "settings": [("manage", "Manage environments, tags and credential types")],
    "import": [("run", "Import data from Excel / CSV")],
    "backup": [
        ("export", "Download inventory backups (no secrets)"),
        ("export_secrets", "Create encrypted recovery bundles that include secrets"),
        ("restore", "Import / restore inventory and recovery bundles"),
    ],
    "reports": [("manage", "Configure email reports, SMTP and status checks")],
    "deployments": [
        ("request", "Submit deployment requests and follow your own"),
        ("view", "View all deployment requests"),
        ("review", "Edit, comment on, approve, reject or send back deployment requests"),
        ("deploy", "Mark approved requests as deployed or failed (updates the versions)"),
        ("manage", "Create and edit deployment groups"),
    ],
    "monitoring": [
        ("view", "View SSL, uptime, downtime and server metrics"),
        ("check", "Re-run SSL and uptime checks"),
        ("manage", "Configure SSL thresholds and Prometheus / Grafana / Uptime Kuma integrations"),
    ],
}

ALL_CODES = [f"{m}.{a}" for m, actions in CATALOG.items() for a, _ in actions]

SUPER_ADMIN = "Super Admin"

BUILTIN_ROLES: dict[str, tuple[str, list[str]]] = {
    SUPER_ADMIN: ("Full access to everything", ALL_CODES),
    "Admin": (
        "Manage servers, versions, credentials and users",
        [c for c in ALL_CODES if c != "roles.manage"],
    ),
    "DevOps": (
        "Manage servers, applications and versions; use credentials",
        [
            "dashboard.view",
            "clients.view", "clients.create", "clients.update",
            "servers.view", "servers.create", "servers.update", "servers.delete",
            "versions.view", "versions.create", "versions.update", "versions.delete",
            "credentials.view", "credentials.view_password", "credentials.create", "credentials.update",
            "import.run", "backup.export",
            "monitoring.view", "monitoring.check",
            "deployments.request", "deployments.view",
        ],
    ),
    "Developer": (
        "View servers and versions; credential list without passwords",
        ["dashboard.view", "clients.view", "servers.view", "versions.view", "credentials.view", "monitoring.view",
         "deployments.request"],
    ),
    "Auditor": (
        "Read-only access plus audit logs",
        ["dashboard.view", "clients.view", "servers.view", "versions.view", "credentials.view", "users.view",
         "audit.view", "backup.export", "monitoring.view", "deployments.view"],
    ),
    "Manager": (
        "Read-only inventory; reviews and approves deployment requests",
        ["dashboard.view", "clients.view", "servers.view", "versions.view", "monitoring.view",
         "deployments.view", "deployments.review", "deployments.deploy"],
    ),
    "Viewer": ("Read-only access to inventory and versions",
               ["dashboard.view", "clients.view", "servers.view", "versions.view", "monitoring.view"]),
}

DEFAULT_ENVIRONMENTS = [
    ("PROD", "#dc2626", 10, True),
    ("STAGING", "#d97706", 20, False),
    ("UAT", "#2563eb", 30, False),
    ("TEST", "#7c3aed", 40, False),
    ("DEV", "#059669", 50, False),
    ("SIMULATION", "#6b7280", 60, False),
]

DEFAULT_CREDENTIAL_TYPES = [
    # Since 3.0.1 the form picks a kind (SSH / Access Password / Web Login / Link) and names the service itself;
    # these types only label records (new ones get "SSH" or "Other").
    ("SSH", 22), ("Root", 22), ("Server User", 22), ("Portainer", 9443),
    ("PostgreSQL", 5432), ("Redis", 6379), ("RabbitMQ", 15672), ("MinIO", 9001), ("Application", None),
    ("API", None), ("Database", None), ("Nginx", 443), ("Other", None),
]

DEFAULT_TAGS = [
    ("DATABASE", "#0891b2"), ("APPLICATION", "#4f46e5"), ("DOCKER", "#2563eb"), ("CRITICAL", "#dc2626"),
    ("ABFRL", "#9333ea"), ("METRO", "#16a34a"), ("CC", "#ca8a04"), ("GC", "#0d9488"),
    ("SNITCH", "#db2777"), ("STYLE-UNION", "#ea580c"),
]


def seed(db: Session) -> None:
    perms = {p.code: p for p in db.scalars(select(Permission))}
    first_run = not perms
    new_codes: set[str] = set()
    for module, actions in CATALOG.items():
        for action, desc in actions:
            code = f"{module}.{action}"
            if code not in perms:
                perms[code] = Permission(code=code, module=module, action=action, description=desc)
                db.add(perms[code])
                new_codes.add(code)
            else:
                perms[code].description = desc
    db.flush()

    for key, (desc, codes) in BUILTIN_ROLES.items():
        name = key
        role = db.scalar(select(Role).where(Role.name == name))
        if role is not None and not role.is_system:
            # A custom role already has this name (e.g. "Manager" made before 3.0.0). It keeps exactly what it
            # has; the built-in role is added under another name. Custom roles never get permissions from here.
            custom, name = role.name, f"{key} (built-in)"
            role = db.scalar(select(Role).where(Role.name == name))
            if role is None:
                log.warning("A custom role is already called '%s'. It keeps its own permissions; the built-in "
                            "role is added as '%s'.", custom, name)
            elif not role.is_system:
                log.warning("Custom roles '%s' and '%s' exist: built-in role '%s' not added.", custom, name, key)
                continue
        if role is None:
            db.add(Role(name=name, description=desc, is_system=True, permissions=[perms[c] for c in codes]))
        elif key == SUPER_ADMIN:
            role.permissions = [perms[c] for c in ALL_CODES]  # always complete
        elif not first_run and new_codes:
            # Permissions introduced by an upgrade go to the built-in roles that include them by default;
            # anything an admin changed on these roles before is kept.
            have = {p.code for p in role.permissions}
            role.permissions = role.permissions + [perms[c] for c in codes if c in new_codes and c not in have]

    if db.scalar(select(Environment).limit(1)) is None:
        for name, color, order, prod in DEFAULT_ENVIRONMENTS:
            db.add(Environment(name=name, color=color, sort_order=order, is_production=prod))

    if db.scalar(select(CredentialType).limit(1)) is None:
        for name, port in DEFAULT_CREDENTIAL_TYPES:
            db.add(CredentialType(name=name, default_port=port))

    if db.scalar(select(Tag).limit(1)) is None:
        for name, color in DEFAULT_TAGS:
            db.add(Tag(name=name, color=color))

    db.flush()
