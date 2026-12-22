from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _ts_upd() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# ---------------------------------------------------------------- association tables

user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)

user_environments = Table(
    "user_environments",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("environment_id", ForeignKey("environments.id", ondelete="CASCADE"), primary_key=True),
)

server_tags = Table(
    "server_tags",
    Base.metadata,
    Column("server_id", ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)

server_roles = Table(
    "server_roles",
    Base.metadata,
    Column("server_id", ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True),
    Column("role_type_id", ForeignKey("server_role_types.id", ondelete="RESTRICT"), primary_key=True),
)

database_connections = Table(
    "database_connections",
    Base.metadata,
    Column("database_id", ForeignKey("databases.id", ondelete="CASCADE"), primary_key=True),
    Column("instance_id", ForeignKey("application_versions.id", ondelete="CASCADE"), primary_key=True),
)

credential_tags = Table(
    "credential_tags",
    Base.metadata,
    Column("credential_id", ForeignKey("credentials.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


# ---------------------------------------------------------------- identity & access


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    module: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(255), default="")


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _ts()
    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="selectin")


class UserPermissionOverride(Base):
    """Per-user custom permission: granted=True adds, granted=False explicitly denies."""

    __tablename__ = "user_permissions"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)
    granted: Mapped[bool] = mapped_column(Boolean)
    permission: Mapped[Permission] = relationship(lazy="joined")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    # When False the user only sees records in the environments listed in user_environments
    all_environments: Mapped[bool] = mapped_column(Boolean, default=True)
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_ip: Mapped[str | None] = mapped_column(String(64))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    roles: Mapped[list[Role]] = relationship(secondary=user_roles, lazy="selectin")
    overrides: Mapped[list[UserPermissionOverride]] = relationship(lazy="selectin", cascade="all, delete-orphan")
    environments: Mapped[list["Environment"]] = relationship(secondary=user_environments, lazy="selectin")


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _ts()
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    user: Mapped[User] = relationship(lazy="joined")


# ---------------------------------------------------------------- lookups


class Environment(Base):
    __tablename__ = "environments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    color: Mapped[str] = mapped_column(String(16), default="#64748b")
    sort_order: Mapped[int] = mapped_column(Integer, default=100)
    is_production: Mapped[bool] = mapped_column(Boolean, default=False)


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(48), unique=True)
    color: Mapped[str] = mapped_column(String(16), default="#6366f1")


class CredentialType(Base):
    __tablename__ = "credential_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(48), unique=True)
    default_port: Mapped[int | None] = mapped_column(Integer)


class ServerRoleType(Base):
    """What a server does (Nginx, API, database…). Built-in roles plus custom ones added in Settings."""

    __tablename__ = "server_role_types"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100)


# ---------------------------------------------------------------- clients


class Client(Base):
    """A customer / project workspace (e.g. Snitch) owning servers, domains, services and credentials."""

    __tablename__ = "clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    code: Mapped[str | None] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text)
    # single | multi_server | three_tier | shared_db | shared_nginx | shared_app | custom
    architecture_type: Mapped[str] = mapped_column(String(32), default="custom")
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environments.id", ondelete="SET NULL"))
    color: Mapped[str] = mapped_column(String(16), default="#6366f1")
    contact: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    runbook: Mapped[str | None] = mapped_column(Text)
    backup_policy: Mapped[str | None] = mapped_column(Text)
    recovery_plan: Mapped[str | None] = mapped_column(Text)
    grafana_url: Mapped[str | None] = mapped_column(String(500))  # overrides the Grafana client link template
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    environment: Mapped[Environment | None] = relationship(lazy="joined")


class ClientServer(Base):
    """A server used by a client. One server can serve many clients (shared) and a client many servers."""

    __tablename__ = "client_servers"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True, index=True)
    notes: Mapped[str | None] = mapped_column(String(255))
    # Nginx usage chosen by hand: dedicated | shared; NULL = automatic (count of clients on the server)
    usage: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = _ts()

    __table_args__ = (CheckConstraint("usage IN ('dedicated', 'shared')", name="ck_client_servers_usage"),)

    client: Mapped[Client] = relationship(lazy="joined")
    server: Mapped["Server"] = relationship(back_populates="client_links")


# ---------------------------------------------------------------- servers


class Server(Base):
    __tablename__ = "servers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    hostname: Mapped[str | None] = mapped_column(String(255))
    environment_id: Mapped[int] = mapped_column(ForeignKey("environments.id"), index=True)
    server_type: Mapped[str] = mapped_column(String(64), default="")
    ssh_user: Mapped[str | None] = mapped_column(String(64))
    ssh_port: Mapped[int | None] = mapped_column(Integer)
    ssh_auth_method: Mapped[str | None] = mapped_column(String(32))  # password | key | key+password
    ssh_key_ref: Mapped[str | None] = mapped_column(String(255))  # where the private key lives — never the key
    mount_points: Mapped[str | None] = mapped_column(Text)
    exposed_ports: Mapped[str | None] = mapped_column(Text)
    firewall_notes: Mapped[str | None] = mapped_column(Text)
    backup_policy: Mapped[str | None] = mapped_column(Text)
    recovery_instructions: Mapped[str | None] = mapped_column(Text)
    # Last reachability check: healthy | warning | critical | offline | unknown
    health_status: Mapped[str] = mapped_column(String(16), default="unknown")
    health_detail: Mapped[str | None] = mapped_column(String(255))
    health_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(String(64))
    location: Mapped[str | None] = mapped_column(String(128))
    os_name: Mapped[str | None] = mapped_column(String(64))
    os_version: Mapped[str | None] = mapped_column(String(64))
    kernel_version: Mapped[str | None] = mapped_column(String(64))
    architecture: Mapped[str | None] = mapped_column(String(32))
    docker_version: Mapped[str | None] = mapped_column(String(32))
    compose_version: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="Active")
    owner: Mapped[str | None] = mapped_column(String(128))
    purpose: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    # Monitoring identity: how this server is known to Prometheus (node_exporter / cAdvisor `instance` label)
    prometheus_instance: Mapped[str | None] = mapped_column(String(255))
    cadvisor_instance: Mapped[str | None] = mapped_column(String(255))
    grafana_url: Mapped[str | None] = mapped_column(String(500))  # overrides the Grafana server link template
    # Per-role details from the server form (3.0.1): {"nginx": {...}, "frontend": {...}, "api": {...},
    # "database": {...}, "redis": {...}} — see schemas.RoleDetails
    role_details: Mapped[dict | None] = mapped_column(JSONB)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    environment: Mapped[Environment] = relationship(lazy="joined")
    role_types: Mapped[list[ServerRoleType]] = relationship(
        secondary=server_roles, lazy="selectin", order_by=ServerRoleType.sort_order
    )
    client_links: Mapped[list[ClientServer]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", back_populates="server"
    )
    spec: Mapped["ServerSpec | None"] = relationship(
        lazy="joined", uselist=False, cascade="all, delete-orphan", back_populates="server"
    )
    networks: Mapped[list["ServerNetwork"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="ServerNetwork.id"
    )
    tags: Mapped[list[Tag]] = relationship(secondary=server_tags, lazy="selectin")

    @property
    def roles(self) -> list[str]:
        return [r.code for r in self.role_types]

    @property
    def clients(self) -> list[Client]:
        return sorted((link.client for link in self.client_links), key=lambda c: c.name.lower())

    @property
    def client_ids(self) -> list[int]:
        return [link.client_id for link in self.client_links]

    @property
    def shared(self) -> bool:
        """Shared = used by more than one client, or explicitly marked as shared infrastructure."""
        return len(self.client_links) > 1 or "shared" in self.roles

    @property
    def primary_ip(self) -> str | None:
        n = next((n for n in self.networks if n.is_primary), None) or (self.networks[0] if self.networks else None)
        return str(n.ip_address).split("/")[0] if n else None


class ServerSpec(Base):
    __tablename__ = "server_specs"
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True)
    cpu_cores: Mapped[int | None] = mapped_column(Integer)
    ram_gb: Mapped[float | None] = mapped_column(Numeric(10, 2))
    disk_gb: Mapped[float | None] = mapped_column(Numeric(12, 2))
    disk_usage_pct: Mapped[float | None] = mapped_column(Numeric(5, 2))  # no longer shown (3.0.1), kept
    extra_storage_gb: Mapped[float | None] = mapped_column(Numeric(12, 2))
    server: Mapped[Server] = relationship(back_populates="spec")


class ServerNetwork(Base):
    __tablename__ = "server_networks"
    __table_args__ = (
        Index("uq_server_networks_primary", "server_id", unique=True, postgresql_where=text("is_primary")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), index=True)
    ip_type: Mapped[str] = mapped_column(String(16))  # public | private | vpn (VPN / NetBird) | additional
    ip_address: Mapped[str] = mapped_column(INET, index=True)
    label: Mapped[str | None] = mapped_column(String(64))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)


class Domain(Base):
    __tablename__ = "domains"
    __table_args__ = (CheckConstraint("scheme IN ('http', 'https')", name="ck_domains_scheme"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # Protocol of the uptime check; the SSL certificate is only read for https
    scheme: Mapped[str] = mapped_column(String(5), default="https", server_default="https")
    # Shown in Monitoring; "Domain N" when no name was given
    monitor_name: Mapped[str | None] = mapped_column(String(128))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environments.id", ondelete="SET NULL"))
    server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"), index=True)
    record_type: Mapped[str] = mapped_column(String(8), default="A")
    target: Mapped[str | None] = mapped_column(String(255))
    dns_provider: Mapped[str | None] = mapped_column(String(64))
    ssl_provider: Mapped[str | None] = mapped_column(String(64))
    ssl_expires_at: Mapped[date | None] = mapped_column(Date)
    purpose: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    health_status: Mapped[str] = mapped_column(String(16), default="unknown")
    health_detail: Mapped[str | None] = mapped_column(String(255))
    health_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Automatic monitoring (every domain is registered on create; monitor_enabled turns it off)
    monitor_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    check_interval_min: Mapped[int] = mapped_column(Integer, default=10, server_default=text("10"))
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_fail_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dns_ok: Mapped[bool | None] = mapped_column(Boolean)
    resolved_ip: Mapped[str | None] = mapped_column(String(64))
    http_status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    # Latest SSL check; ssl_expires_at (above) is filled by the check, or typed by hand when never checked
    ssl_status: Mapped[str] = mapped_column(String(16), default="unknown", server_default="unknown")
    ssl_issuer: Mapped[str | None] = mapped_column(String(255))
    ssl_subject: Mapped[str | None] = mapped_column(String(255))
    ssl_valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ssl_error: Mapped[str | None] = mapped_column(String(255))
    ssl_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    https_ok: Mapped[bool | None] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    client: Mapped[Client | None] = relationship(lazy="joined")
    environment: Mapped[Environment | None] = relationship(lazy="joined")
    server: Mapped["Server | None"] = relationship(lazy="joined")
    routes: Mapped[list["DomainRoute"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="DomainRoute.path", back_populates="domain"
    )


class DomainRoute(Base):
    """Reverse-proxy routing: the domain's Nginx (domain.server) sends `path` to an upstream server/app and port."""

    __tablename__ = "domain_routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    domain_id: Mapped[int] = mapped_column(ForeignKey("domains.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(255), default="/")
    upstream_server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"), index=True)
    upstream_instance_id: Mapped[int | None] = mapped_column(
        ForeignKey("application_versions.id", ondelete="SET NULL"), index=True
    )
    upstream_port: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(String(255))

    domain: Mapped[Domain] = relationship(back_populates="routes")
    upstream_server: Mapped["Server | None"] = relationship(lazy="joined")
    upstream_instance: Mapped["ApplicationVersion | None"] = relationship(lazy="joined")

    @property
    def upstream_instance_label(self) -> str | None:
        i = self.upstream_instance
        if not i:
            return None
        who = f" [{i.client.name}]" if i.client else ""
        return f"{i.application.name} / {i.component}{who}" + (f" @ {i.server.name}" if i.server else "")


# ---------------------------------------------------------------- monitoring history


class SslCheck(Base):
    __tablename__ = "ssl_checks"
    __table_args__ = (Index("ix_ssl_checks_domain_time", "domain_id", "checked_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    domain_id: Mapped[int] = mapped_column(ForeignKey("domains.id", ondelete="CASCADE"))
    checked_at: Mapped[datetime] = _ts()
    status: Mapped[str] = mapped_column(String(16))  # valid | expiring | expired | invalid | unknown
    issuer: Mapped[str | None] = mapped_column(String(255))
    subject: Mapped[str | None] = mapped_column(String(255))
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    days_left: Mapped[int | None] = mapped_column(Integer)
    trusted: Mapped[bool | None] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(String(255))
    triggered_by: Mapped[str] = mapped_column(String(64), default="scheduler")


class UptimeCheck(Base):
    __tablename__ = "uptime_checks"
    __table_args__ = (Index("ix_uptime_checks_domain_time", "domain_id", "checked_at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    domain_id: Mapped[int] = mapped_column(ForeignKey("domains.id", ondelete="CASCADE"))
    checked_at: Mapped[datetime] = _ts()
    status: Mapped[str] = mapped_column(String(16))  # up | down
    dns_ok: Mapped[bool | None] = mapped_column(Boolean)
    resolved_ip: Mapped[str | None] = mapped_column(String(64))
    http_status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(255))


class DowntimeEvent(Base):
    """A domain outage window: opened by the first failed uptime check, closed by the next successful one."""

    __tablename__ = "downtime_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    domain_id: Mapped[int] = mapped_column(ForeignKey("domains.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cause: Mapped[str | None] = mapped_column(String(255))

    domain: Mapped["Domain"] = relationship(lazy="joined")


# ---------------------------------------------------------------- credentials


class Credential(Base):
    __tablename__ = "credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    credential_type_id: Mapped[int] = mapped_column(ForeignKey("credential_types.id"))
    # ssh | access (a named password: Harbor, Portainer…) | web (a website login) | link (no secret)
    kind: Mapped[str] = mapped_column(String(8), default="access", server_default="access", index=True)
    email: Mapped[str | None] = mapped_column(String(255))
    auth_method: Mapped[str | None] = mapped_column(String(16))  # ssh only: password | key (the key is the secret)
    category: Mapped[str | None] = mapped_column(String(64))
    server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    service_id: Mapped[int | None] = mapped_column(ForeignKey("application_versions.id", ondelete="SET NULL"), index=True)
    environment_id: Mapped[int] = mapped_column(ForeignKey("environments.id"), index=True)
    host: Mapped[str | None] = mapped_column(String(255))
    port: Mapped[int | None] = mapped_column(Integer)
    username: Mapped[str | None] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(String(512))
    service: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="Active")
    notes: Mapped[str | None] = mapped_column(Text)
    # Secret storage: ciphertext for the local provider; NULL when kept in HashiCorp Vault
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_provider: Mapped[str] = mapped_column(String(16))
    has_secret: Mapped[bool] = mapped_column(Boolean, default=False)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[date | None] = mapped_column(Date)
    # static = never rotates automatically; periodic = must rotate every rotation_interval_days
    rotation_policy: Mapped[str] = mapped_column(String(16), default="static")
    rotation_interval_days: Mapped[int | None] = mapped_column(Integer)
    next_rotation_at: Mapped[date | None] = mapped_column(Date)
    # Set when the password is changed in the portal, cleared once someone confirms it was changed on the target
    pending_verification: Mapped[bool] = mapped_column(Boolean, default=False)
    last_change_reason: Mapped[str | None] = mapped_column(String(255))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    __table_args__ = (CheckConstraint("kind IN ('ssh', 'access', 'web', 'link')", name="ck_credentials_kind"),)

    credential_type: Mapped[CredentialType] = relationship(lazy="joined")
    client: Mapped[Client | None] = relationship(lazy="joined")
    linked_service: Mapped["ApplicationVersion | None"] = relationship(lazy="joined", foreign_keys=[service_id])
    environment: Mapped[Environment] = relationship(lazy="joined")
    server: Mapped[Server | None] = relationship(lazy="joined")
    tags: Mapped[list[Tag]] = relationship(secondary=credential_tags, lazy="selectin")


class SshConnectToken(Base):
    """One-time token the local SSH helper exchanges for the login details (60 s, single use, hashed)."""

    __tablename__ = "ssh_connect_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    credential_id: Mapped[int] = mapped_column(ForeignKey("credentials.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = _ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CredentialSecretHistory(Base):
    """Previous secret versions (max 5 per credential). Encrypted with a separate key; never exported in inventory."""

    __tablename__ = "credential_secret_history"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    credential_id: Mapped[int] = mapped_column(ForeignKey("credentials.id", ondelete="CASCADE"), index=True)
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)  # local provider
    vault_version: Mapped[int | None] = mapped_column(Integer)  # hashicorp provider (KV v2 version)
    provider: Mapped[str] = mapped_column(String(16))
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_at: Mapped[datetime] = _ts()
    replaced_by: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(255))


# ---------------------------------------------------------------- versions


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    category: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    repository_url: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = _ts()


class ApplicationVersion(Base):
    """An application instance: what runs where, for which client, and at which version.

    One row per application/component/server/environment/client, so one server can host the same
    application for many clients (one container each)."""

    __tablename__ = "application_versions"
    __table_args__ = (
        UniqueConstraint("application_id", "component", "server_id", "environment_id", "client_id",
                         name="uq_application_instance"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    component: Mapped[str] = mapped_column(String(128))
    server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"), index=True)
    environment_id: Mapped[int] = mapped_column(ForeignKey("environments.id"), index=True)
    current_version: Mapped[str] = mapped_column(String(64))
    previous_version: Mapped[str | None] = mapped_column(String(64))
    image: Mapped[str | None] = mapped_column(String(255))
    # ui | api | worker | database | cache | queue | storage | proxy | monitoring | other
    service_type: Mapped[str] = mapped_column(String(16), default="other")
    port: Mapped[int | None] = mapped_column(Integer)
    protocol: Mapped[str | None] = mapped_column(String(16))
    health_url: Mapped[str | None] = mapped_column(String(512))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    container_name: Mapped[str | None] = mapped_column(String(128))
    domain_id: Mapped[int | None] = mapped_column(ForeignKey("domains.id", ondelete="SET NULL"), index=True)
    deployed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    github_url: Mapped[str | None] = mapped_column(String(512))  # GitHub release of the current version
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    application: Mapped[Application] = relationship(lazy="joined")
    server: Mapped[Server | None] = relationship(lazy="joined")
    environment: Mapped[Environment] = relationship(lazy="joined")
    updated_by: Mapped[User | None] = relationship(lazy="joined")
    client: Mapped[Client | None] = relationship(lazy="joined")
    domain: Mapped[Domain | None] = relationship(lazy="select")


class Database(Base):
    """A logical database (e.g. tagid_v4_prod) on a database server, owned by a client, used by applications."""

    __tablename__ = "databases"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    engine: Mapped[str] = mapped_column(String(32), default="postgresql")
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), index=True)
    # The database engine/container serving it (an instance with service_type database), when recorded
    instance_id: Mapped[int | None] = mapped_column(ForeignKey("application_versions.id", ondelete="SET NULL"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environments.id", ondelete="SET NULL"))
    port: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    server: Mapped[Server] = relationship(lazy="joined")
    instance: Mapped[ApplicationVersion | None] = relationship(lazy="joined", foreign_keys=[instance_id])
    client: Mapped[Client | None] = relationship(lazy="joined")
    environment: Mapped[Environment | None] = relationship(lazy="joined")
    connections: Mapped[list[ApplicationVersion]] = relationship(secondary=database_connections, lazy="selectin")


class VersionHistory(Base):
    __tablename__ = "version_history"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    application_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("application_versions.id", ondelete="SET NULL"), index=True
    )
    # Snapshot columns so history survives deletes/renames
    application_name: Mapped[str] = mapped_column(String(128))
    component: Mapped[str] = mapped_column(String(128))
    server_name: Mapped[str | None] = mapped_column(String(128))
    environment_name: Mapped[str] = mapped_column(String(32))
    old_version: Mapped[str | None] = mapped_column(String(64))
    new_version: Mapped[str] = mapped_column(String(64))
    changed_by: Mapped[str | None] = mapped_column(String(64))
    changed_at: Mapped[datetime] = _ts()
    notes: Mapped[str | None] = mapped_column(Text)
    client_name: Mapped[str | None] = mapped_column(String(128))
    image: Mapped[str | None] = mapped_column(String(255))
    github_url: Mapped[str | None] = mapped_column(String(512))
    source: Mapped[str] = mapped_column(String(16), default="manual", server_default="manual")  # manual | deployment
    deployment_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("deployment_requests.id", ondelete="SET NULL"), index=True
    )


class ServiceDependency(Base):
    """Directed connection between two services (e.g. API → PostgreSQL)."""

    __tablename__ = "service_dependencies"
    __table_args__ = (UniqueConstraint("from_service_id", "to_service_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    from_service_id: Mapped[int] = mapped_column(ForeignKey("application_versions.id", ondelete="CASCADE"), index=True)
    to_service_id: Mapped[int] = mapped_column(ForeignKey("application_versions.id", ondelete="CASCADE"), index=True)
    protocol: Mapped[str | None] = mapped_column(String(16))
    port: Mapped[int | None] = mapped_column(Integer)
    label: Mapped[str | None] = mapped_column(String(64))


class ArchitectureLayout(Base):
    """Saved diagram per client: node positions/sizes/colours/labels, manual nodes and edges (React Flow JSON)."""

    __tablename__ = "architecture_layouts"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    layout: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = _ts_upd()
    updated_by: Mapped[str | None] = mapped_column(String(64))


# ---------------------------------------------------------------- release & deployment groups, requests


class TargetGroup(Base):
    """A named set of servers and/or clients. kind=release: their versions must match (release consistency);
    kind=deployment: the saved targets a deployment request starts from. Membership never copies servers/clients."""

    __tablename__ = "target_groups"
    __table_args__ = (UniqueConstraint("kind", "name", name="uq_target_groups_kind_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # release | deployment
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    color: Mapped[str] = mapped_column(String(16), default="#6b7280")
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environments.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    environment: Mapped[Environment | None] = relationship(lazy="joined")
    members: Mapped[list["TargetGroupMember"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="TargetGroupMember.sort_order"
    )


class TargetGroupMember(Base):
    """server only = everything on that server; client only = that client everywhere; both = that client there."""

    __tablename__ = "target_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "server_id", "client_id", name="uq_target_group_member",
                         postgresql_nulls_not_distinct=True),
        CheckConstraint("server_id IS NOT NULL OR client_id IS NOT NULL", name="ck_target_group_member_target"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("target_groups.id", ondelete="CASCADE"), index=True)
    server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    label: Mapped[str | None] = mapped_column(String(128))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    server: Mapped["Server | None"] = relationship(lazy="joined")
    client: Mapped[Client | None] = relationship(lazy="joined")

    @property
    def display(self) -> str:
        if self.label:
            return self.label
        parts = [x.name for x in (self.client, self.server) if x is not None]
        return " @ ".join(parts)


deployment_request_targets = Table(
    "deployment_request_targets", Base.metadata,
    Column("request_id", ForeignKey("deployment_requests.id", ondelete="CASCADE"), primary_key=True),
    Column("instance_id", ForeignKey("application_versions.id", ondelete="CASCADE"), primary_key=True),
)


class DeploymentRequest(Base):
    __tablename__ = "deployment_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    # submitted ⇄ changes_requested → approved | rejected | cancelled; approved → deployed | failed (marked by a person)
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id", ondelete="SET NULL"), index=True)
    application_name: Mapped[str] = mapped_column(String(128))  # snapshot: the request outlives the application
    component: Mapped[str | None] = mapped_column(String(128))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"), index=True)
    environment_id: Mapped[int] = mapped_column(ForeignKey("environments.id"), index=True)
    release_group_id: Mapped[int | None] = mapped_column(ForeignKey("target_groups.id", ondelete="SET NULL"))
    deployment_group_id: Mapped[int | None] = mapped_column(ForeignKey("target_groups.id", ondelete="SET NULL"))
    current_version: Mapped[str | None] = mapped_column(String(64))
    requested_version: Mapped[str] = mapped_column(String(64))
    github_release_url: Mapped[str | None] = mapped_column(String(512))
    image_tag: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    requested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    requested_by_name: Mapped[str] = mapped_column(String(64))
    reviewed_by_name: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 3.1.0 email thread: the subject never changes; every later mail replies to the first Message-ID
    email_subject: Mapped[str | None] = mapped_column(String(300))
    email_message_id: Mapped[str | None] = mapped_column(String(255), index=True)
    email_last_message_id: Mapped[str | None] = mapped_column(String(255))
    email_status: Mapped[str | None] = mapped_column(String(16))  # sent | failed | disabled
    email_error: Mapped[str | None] = mapped_column(Text)
    # 3.2.0 simple form (the developers' form): where + when + GitHub release + notes, no tracked targets.
    # form = inventory (application + targets, marking deployed updates versions) | simple
    form: Mapped[str] = mapped_column(String(16), default="inventory", server_default="inventory")
    server_id: Mapped[int | None] = mapped_column(ForeignKey("servers.id", ondelete="SET NULL"), index=True)
    place_label: Mapped[str | None] = mapped_column(String(255))  # "Client / Server" as the developer chose it
    deploy_date: Mapped[date | None] = mapped_column(Date)
    window_start: Mapped[time | None] = mapped_column(Time)
    window_end: Mapped[time | None] = mapped_column(Time)
    anytime: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    requester_email: Mapped[str | None] = mapped_column(String(255))  # CC'd; defaults to the account's email
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts_upd()

    application: Mapped[Application | None] = relationship(lazy="joined")
    server: Mapped["Server | None"] = relationship(lazy="joined")
    client: Mapped[Client | None] = relationship(lazy="joined")
    environment: Mapped[Environment] = relationship(lazy="joined")
    release_group: Mapped[TargetGroup | None] = relationship(lazy="joined", foreign_keys=[release_group_id])
    deployment_group: Mapped[TargetGroup | None] = relationship(lazy="joined", foreign_keys=[deployment_group_id])
    targets: Mapped[list[ApplicationVersion]] = relationship(
        secondary=deployment_request_targets, lazy="selectin", order_by=ApplicationVersion.id
    )
    comments: Mapped[list["DeploymentComment"]] = relationship(
        lazy="select", cascade="all, delete-orphan", order_by="DeploymentComment.id"
    )


class DeploymentComment(Base):
    """Conversation and history of a request: kind=comment (typed by a person) or event (status change, edit)."""

    __tablename__ = "deployment_comments"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("deployment_requests.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default="comment")
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()
    # 3.1.0: portal | email (a "Reply all" read back from the mailbox)
    source: Mapped[str] = mapped_column(String(8), default="portal", server_default="portal")
    author_email: Mapped[str | None] = mapped_column(String(255))
    # The mail sent for this entry, or the received reply it came from (unique: a reply is never added twice)
    email_message_id: Mapped[str | None] = mapped_column(String(255), unique=True)
    email_status: Mapped[str | None] = mapped_column(String(16))  # sent | failed | disabled | received


# ---------------------------------------------------------------- settings, reports, backups


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = _ts_upd()


class ReportRun(Base):
    __tablename__ = "report_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = _ts()
    kind: Mapped[str] = mapped_column(String(16))  # scheduled | manual | test
    status: Mapped[str] = mapped_column(String(16))  # sent | failed
    recipients: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    triggered_by: Mapped[str | None] = mapped_column(String(64))


class ConfigBackup(Base):
    """Inventory snapshot (no secrets) taken by the scheduler or on demand."""

    __tablename__ = "config_backups"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = _ts()
    kind: Mapped[str] = mapped_column(String(16))  # scheduled | manual | pre-import
    checksum: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    summary: Mapped[dict | None] = mapped_column(JSONB)
    content: Mapped[dict] = mapped_column(JSONB)
    created_by: Mapped[str | None] = mapped_column(String(64))


# ---------------------------------------------------------------- audit


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    username: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    entity_label: Mapped[str | None] = mapped_column(String(255))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    details: Mapped[dict | None] = mapped_column(JSONB)
