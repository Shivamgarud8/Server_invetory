import ipaddress
from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator, model_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _blank_to_none(v):
    if isinstance(v, str) and not v.strip():
        return None
    return v.strip() if isinstance(v, str) else v


def _http_url(v):
    v = _blank_to_none(v)
    if v is not None and not v.lower().startswith(("http://", "https://")):
        raise ValueError("Must start with http:// or https://")
    return v


PROM_INSTANCE = r"^[A-Za-z0-9._-]{1,200}(:\d{1,5})?$"


# ---------------------------------------------------------------- lookups


class EnvironmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    color: str = "#64748b"
    sort_order: int = 100
    is_production: bool = False

    @field_validator("name")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class EnvironmentOut(ORM):
    id: int
    name: str
    color: str
    sort_order: int
    is_production: bool


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    color: str = "#6366f1"

    @field_validator("name")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class TagOut(ORM):
    id: int
    name: str
    color: str


class CredentialTypeIn(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    default_port: int | None = Field(default=None, ge=1, le=65535)


class CredentialTypeOut(ORM):
    id: int
    name: str
    default_port: int | None


# ---------------------------------------------------------------- auth


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = None


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(max_length=256)


class TotpConfirmIn(BaseModel):
    code: str


class TotpDisableIn(BaseModel):
    password: str
    code: str


class MeOut(BaseModel):
    id: int
    username: str
    full_name: str
    email: str | None
    roles: list[str]
    permissions: list[str]
    all_environments: bool
    environments: list[EnvironmentOut]
    totp_enabled: bool
    must_change_password: bool
    session_idle_minutes: int
    vault_provider: str


# ---------------------------------------------------------------- users & roles


class PermissionOut(ORM):
    id: int
    code: str
    module: str
    action: str
    description: str


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    permissions: list[str] = []


class RoleOut(ORM):
    id: int
    name: str
    description: str
    is_system: bool
    permissions: list[str]
    user_count: int = 0


class OverrideIn(BaseModel):
    code: str
    granted: bool


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    email: EmailStr | None = None
    full_name: str = ""
    password: str = Field(max_length=256)
    is_active: bool = True
    must_change_password: bool = True
    role_ids: list[int] = []
    overrides: list[OverrideIn] = []
    all_environments: bool = True
    environment_ids: list[int] = []

    _e = field_validator("email", mode="before")(_blank_to_none)


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    full_name: str = ""
    is_active: bool = True
    role_ids: list[int] = []
    overrides: list[OverrideIn] = []
    all_environments: bool = True
    environment_ids: list[int] = []

    _e = field_validator("email", mode="before")(_blank_to_none)


class ResetPasswordIn(BaseModel):
    new_password: str = Field(max_length=256)
    must_change_password: bool = True


class UserOut(BaseModel):
    id: int
    username: str
    email: str | None
    full_name: str
    is_active: bool
    must_change_password: bool
    totp_enabled: bool
    locked: bool
    last_login_at: datetime | None
    last_login_ip: str | None
    created_at: datetime
    roles: list[RoleOut]
    role_ids: list[int]
    overrides: list[OverrideIn]
    all_environments: bool
    environment_ids: list[int]
    effective_permissions: list[str]


class SessionOut(BaseModel):
    id: int
    user_id: int
    username: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool = False


# ---------------------------------------------------------------- clients

ARCH_TYPES = r"^(single|two_tier|multi_server|three_tier|shared_db|shared_nginx|shared_app|custom)$"


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    code: str | None = None
    description: str | None = None
    architecture_type: str = Field(default="custom", pattern=ARCH_TYPES)
    environment_id: int | None = None
    color: str = "#6366f1"
    contact: str | None = None
    notes: str | None = None
    runbook: str | None = None
    backup_policy: str | None = None
    recovery_plan: str | None = None
    grafana_url: str | None = Field(default=None, max_length=500)

    _b = field_validator("code", "description", "contact", "notes", "runbook", "backup_policy", "recovery_plan",
                         mode="before")(_blank_to_none)
    _u = field_validator("grafana_url", mode="before")(_http_url)


class ClientBrief(ORM):
    id: int
    name: str
    color: str


class ClientOut(ORM):
    id: int
    name: str
    code: str | None
    description: str | None
    architecture_type: str
    environment: "EnvironmentOut | None" = None
    color: str
    contact: str | None
    notes: str | None
    runbook: str | None
    backup_policy: str | None
    recovery_plan: str | None
    grafana_url: str | None = None
    created_at: datetime
    updated_at: datetime
    server_count: int = 0
    service_count: int = 0
    domain_count: int = 0
    credential_count: int = 0
    database_count: int = 0
    shared_server_count: int = 0
    applications: list[str] = []
    environments: list[str] = []
    health: dict[str, int] = {}


# ---------------------------------------------------------------- servers


IP_TYPES = r"^(public|private|vpn|additional)$"


class NetworkIn(BaseModel):
    ip_type: str = Field(pattern=IP_TYPES)
    ip_address: str
    label: str | None = None
    is_primary: bool = False

    @field_validator("ip_address")
    @classmethod
    def _ip(cls, v: str) -> str:
        v = v.strip()
        ipaddress.ip_interface(v)  # accepts 10.0.0.1 or 10.0.0.1/24
        return v


class NetworkOut(ORM):
    id: int
    ip_type: str
    ip_address: str
    label: str | None
    is_primary: bool

    @field_validator("ip_address", mode="before")
    @classmethod
    def _s(cls, v):
        return str(v)


class SpecIn(ORM):
    cpu_cores: int | None = Field(default=None, ge=0, le=4096)
    ram_gb: float | None = Field(default=None, ge=0)
    disk_gb: float | None = Field(default=None, ge=0)
    disk_usage_pct: float | None = Field(default=None, ge=0, le=100)  # not shown since 3.0.1; kept
    extra_storage_gb: float | None = Field(default=None, ge=0)


# ---- per-role details of a server (3.0.1). Keys match the role groups shown in the server form.
Port = Field(default=None, ge=1, le=65535)
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class ContainerRow(BaseModel):
    name: ShortText
    port: int | None = Port


class NginxDetails(BaseModel):
    domains: list[ShortText] = Field(default=[], max_length=200)
    upstreams: list[ShortText] = Field(default=[], max_length=200)  # host:port or server name
    ports: str | None = Field(default=None, max_length=255)  # e.g. "80, 443"


class ContainerDetails(BaseModel):
    containers: list[ContainerRow] = Field(default=[], max_length=200)


class DatabaseDetails(BaseModel):
    engine: str | None = Field(default=None, max_length=32)
    port: int | None = Port
    databases: list[ShortText] = Field(default=[], max_length=500)


class RedisDetails(BaseModel):
    port: int | None = Port


class RoleDetails(BaseModel):
    """What runs on a server, by role: Nginx (proxy), Frontend / UI, API / Worker, Database, Redis (cache)."""

    nginx: NginxDetails | None = None
    frontend: ContainerDetails | None = None
    api: ContainerDetails | None = None
    database: DatabaseDetails | None = None
    redis: RedisDetails | None = None


# Which server role codes show which section (a role group appears when any of its roles is picked)
ROLE_DETAIL_SECTIONS = {
    "nginx": ("proxy",), "frontend": ("frontend",), "api": ("application", "worker"),
    "database": ("database",), "redis": ("cache",),
}


ROLE_CODE = r"^[a-z][a-z0-9_]{1,31}$"


class ServerRoleTypeIn(BaseModel):
    code: str = Field(pattern=ROLE_CODE)
    name: str = Field(min_length=1, max_length=64)
    sort_order: int = 100


class ServerRoleTypeOut(ORM):
    id: int
    code: str
    name: str
    is_system: bool
    sort_order: int


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    hostname: str | None = None
    environment_id: int
    # Several roles per server (codes from /api/server-roles); several clients per server
    roles: list[str] = []
    client_ids: list[int] = []
    server_type: str = Field(default="", max_length=64)
    ssh_user: str | None = None
    ssh_port: int | None = Field(default=None, ge=1, le=65535)
    ssh_auth_method: str | None = None
    ssh_key_ref: str | None = None
    mount_points: str | None = None
    exposed_ports: str | None = None
    firewall_notes: str | None = None
    backup_policy: str | None = None
    recovery_instructions: str | None = None
    provider: str | None = None
    location: str | None = None
    os_name: str | None = None
    os_version: str | None = None
    kernel_version: str | None = None
    architecture: str | None = None
    docker_version: str | None = None
    compose_version: str | None = None
    status: str = "Active"
    owner: str | None = None
    purpose: str | None = None
    notes: str | None = None
    prometheus_instance: str | None = Field(default=None, pattern=PROM_INSTANCE)
    cadvisor_instance: str | None = Field(default=None, pattern=PROM_INSTANCE)
    grafana_url: str | None = Field(default=None, max_length=500)
    spec: SpecIn = SpecIn()
    networks: list[NetworkIn] = []
    tag_ids: list[int] = []
    # Left out = keep what is stored (older clients and scripts do not send it)
    role_details: RoleDetails | None = None

    @field_validator("networks")
    @classmethod
    def _one_primary(cls, v: list[NetworkIn]) -> list[NetworkIn]:
        if sum(1 for n in v if n.is_primary) > 1:
            raise ValueError("Only one IP address can be the primary")
        seen = set()
        for n in v:
            key = n.ip_address.split("/")[0]
            if key in seen:
                raise ValueError(f"IP {key} is listed twice")
            seen.add(key)
        return v

    @field_validator("roles")
    @classmethod
    def _roles(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(r.strip().lower() for r in v if r.strip()))

    _b = field_validator(
        "hostname", "provider", "location", "os_name", "os_version", "kernel_version", "architecture",
        "docker_version", "compose_version", "owner", "purpose", "notes", "ssh_user", "ssh_auth_method",
        "ssh_key_ref", "mount_points", "exposed_ports", "firewall_notes", "backup_policy", "recovery_instructions",
        "prometheus_instance", "cadvisor_instance", mode="before",
    )(_blank_to_none)
    _u = field_validator("grafana_url", mode="before")(_http_url)


class ServerBrief(ORM):
    id: int
    name: str


class ServerOut(ORM):
    id: int
    name: str
    hostname: str | None
    environment: EnvironmentOut
    clients: list[ClientBrief]
    roles: list[str]
    shared: bool
    primary_ip: str | None
    server_type: str
    ssh_user: str | None
    ssh_port: int | None
    ssh_auth_method: str | None
    ssh_key_ref: str | None
    mount_points: str | None
    exposed_ports: str | None
    firewall_notes: str | None
    backup_policy: str | None
    recovery_instructions: str | None
    health_status: str
    health_detail: str | None
    health_checked_at: datetime | None
    provider: str | None
    location: str | None
    os_name: str | None
    os_version: str | None
    kernel_version: str | None
    architecture: str | None
    docker_version: str | None
    compose_version: str | None
    status: str
    owner: str | None
    purpose: str | None
    notes: str | None
    prometheus_instance: str | None = None
    cadvisor_instance: str | None = None
    grafana_url: str | None = None
    spec: SpecIn | None
    role_details: RoleDetails | None = None
    networks: list[NetworkOut]
    tags: list[TagOut]
    created_at: datetime
    updated_at: datetime
    credential_count: int = 0
    deployment_count: int = 0


# ---------------------------------------------------------------- credentials


CREDENTIAL_KINDS = ("ssh", "access", "web", "link")


class CredentialIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    # ssh | access | web | link (3.0.1). The type is set from the kind when left out.
    kind: str = Field(default="access", pattern=r"^(ssh|access|web|link)$")
    credential_type_id: int | None = None
    email: str | None = Field(default=None, max_length=255)
    auth_method: str | None = Field(default=None, pattern=r"^(password|key)$")
    category: str | None = None
    server_id: int | None = None
    client_id: int | None = None
    service_id: int | None = None
    rotation_policy: str = Field(default="static", pattern=r"^(static|periodic)$")
    rotation_interval_days: int | None = Field(default=None, ge=1, le=3650)
    next_rotation_at: date | None = None
    change_reason: str | None = Field(default=None, max_length=255)
    environment_id: int
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = None
    # None on update = keep the existing password
    password: str | None = Field(default=None, max_length=16384)  # a password, or a private key for SSH
    url: str | None = None
    service: str | None = None
    description: str | None = None
    owner: str | None = None
    status: str = "Active"
    expires_at: date | None = None
    notes: str | None = None
    tag_ids: list[int] = []

    _b = field_validator(
        "category", "host", "username", "url", "service", "description", "owner", "notes", "email", mode="before"
    )(_blank_to_none)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        # Older records may have no scheme ("portainer.local:9443"); any scheme given must be http or https
        if v and "://" in v and not v.lower().startswith(("http://", "https://")):
            raise ValueError("The URL must start with http:// or https://")
        if v and v.lower().startswith(("javascript:", "data:", "vbscript:")):
            raise ValueError("The URL must start with http:// or https://")
        return v


class ServiceBrief(BaseModel):
    id: int
    label: str


class CredentialOut(ORM):
    id: int
    name: str
    kind: str
    email: str | None = None
    auth_method: str | None = None
    credential_type: CredentialTypeOut
    category: str | None
    server: ServerBrief | None
    client: ClientBrief | None
    linked_service: ServiceBrief | None = None
    rotation_policy: str
    rotation_interval_days: int | None
    next_rotation_at: date | None
    pending_verification: bool
    last_change_reason: str | None
    history_count: int = 0

    @field_validator("linked_service", mode="before")
    @classmethod
    def _svc(cls, v):
        if v is None or isinstance(v, (dict, ServiceBrief)):
            return v
        return {"id": v.id, "label": f"{v.application.name} / {v.component}" + (f" @ {v.server.name}" if v.server else "")}
    environment: EnvironmentOut
    host: str | None
    port: int | None
    username: str | None
    url: str | None
    service: str | None
    description: str | None
    owner: str | None
    status: str
    notes: str | None
    has_secret: bool
    secret_provider: str
    password_changed_at: datetime | None
    expires_at: date | None
    tags: list[TagOut]
    created_at: datetime
    updated_at: datetime


class RevealOut(BaseModel):
    password: str


class SshTokenOut(BaseModel):
    token: str
    expires_in: int


class SshRedeemIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class SshRedeemOut(BaseModel):
    name: str
    host: str
    port: int
    username: str
    auth: str  # password | key
    secret: str


class SetSecretIn(BaseModel):
    password: str = Field(min_length=1, max_length=16384)
    reason: str = Field(min_length=1, max_length=255)


class HistoryEntryOut(BaseModel):
    id: int
    valid_from: datetime | None
    replaced_at: datetime
    replaced_by: str | None
    reason: str | None


class ReauthIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)


class RevealIn(BaseModel):
    purpose: str = Field(default="view", pattern=r"^(view|copy)$")


# ---------------------------------------------------------------- versions


class ApplicationIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    category: str | None = None
    description: str | None = None
    repository_url: str | None = None

    _b = field_validator("category", "description", "repository_url", mode="before")(_blank_to_none)


class ApplicationOut(ORM):
    id: int
    name: str
    category: str | None
    description: str | None
    repository_url: str | None
    deployment_count: int = 0


# Also the version streams of §11: ui = frontend, api = backend, worker, client_app, migration (DB migration version);
# the Docker image version is the instance's `image` tag.
SERVICE_TYPES = r"^(ui|api|worker|client_app|migration|database|cache|queue|storage|proxy|monitoring|other)$"

# A version as typed: surrounding spaces removed, then it must not be empty (a version of only spaces is refused)
Version = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class DeploymentIn(BaseModel):
    application_id: int
    component: str = Field(min_length=1, max_length=128)
    server_id: int | None = None
    environment_id: int
    current_version: Version = "-"
    image: str | None = None
    service_type: str = Field(default="other", pattern=SERVICE_TYPES)
    port: int | None = Field(default=None, ge=1, le=65535)
    protocol: str | None = None
    health_url: str | None = None
    client_id: int | None = None
    container_name: str | None = Field(default=None, max_length=128)
    domain_id: int | None = None
    deployed_at: datetime | None = None
    github_url: str | None = Field(default=None, max_length=512)
    notes: str | None = None

    _b = field_validator("image", "notes", "protocol", "health_url", "container_name", mode="before")(_blank_to_none)
    _u = field_validator("github_url", mode="before")(_http_url)


class VersionUpdateIn(BaseModel):
    new_version: Version
    deployed_at: datetime | None = None
    image: str | None = None
    github_url: str | None = Field(default=None, max_length=512)
    notes: str | None = None

    _u = field_validator("github_url", mode="before")(_http_url)


class DeploymentOut(ORM):
    id: int
    application: ApplicationOut
    component: str
    server: ServerBrief | None
    environment: EnvironmentOut
    current_version: str
    previous_version: str | None
    image: str | None
    deployed_at: datetime
    updated_by_name: str | None = None
    notes: str | None
    service_type: str
    port: int | None
    protocol: str | None
    health_url: str | None
    client: ClientBrief | None
    container_name: str | None
    domain_id: int | None
    github_url: str | None = None


class HistoryOut(ORM):
    id: int
    application_version_id: int | None
    application_name: str
    component: str
    server_name: str | None
    environment_name: str
    old_version: str | None
    new_version: str
    changed_by: str | None
    changed_at: datetime
    notes: str | None
    client_name: str | None = None
    image: str | None = None
    github_url: str | None = None
    source: str = "manual"
    deployment_request_id: int | None = None


class DependencyIn(BaseModel):
    from_service_id: int
    to_service_id: int
    protocol: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    label: str | None = None


class DependencyOut(ORM):
    id: int
    from_service_id: int
    to_service_id: int
    protocol: str | None
    port: int | None
    label: str | None


# ---------------------------------------------------------------- domains


class DomainIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    scheme: str = Field(default="https", pattern=r"^(http|https)$")
    # Empty = the next free "Domain N"
    monitor_name: str | None = Field(default=None, max_length=128)
    client_id: int | None = None
    environment_id: int | None = None
    server_id: int | None = None
    record_type: str = Field(default="A", pattern=r"^(A|AAAA|CNAME|ALIAS|MX|TXT|NS|SRV|OTHER)$")
    target: str | None = None
    dns_provider: str | None = None
    ssl_provider: str | None = None
    ssl_expires_at: date | None = None  # typed by hand; replaced by the certificate's date after the first check
    purpose: str | None = None
    notes: str | None = None
    monitor_enabled: bool = True
    check_interval_min: int = Field(default=10, ge=1, le=1440)

    _b = field_validator("target", "dns_provider", "ssl_provider", "purpose", "notes", "monitor_name",
                         mode="before")(_blank_to_none)

    @field_validator("name")
    @classmethod
    def _lower(cls, v: str) -> str:
        v = v.strip().lower()
        for prefix in ("https://", "http://"):  # pasted with the protocol: keep only the host
            if v.startswith(prefix):
                v = v[len(prefix):]
        return v.rstrip("/")


class MonitorUpdateIn(BaseModel):
    monitor_name: str | None = Field(default=None, max_length=128)
    monitor_enabled: bool | None = None

    _b = field_validator("monitor_name", mode="before")(_blank_to_none)


class RouteIn(BaseModel):
    path: str = Field(default="/", min_length=1, max_length=255)
    upstream_server_id: int | None = None
    upstream_instance_id: int | None = None
    upstream_port: int | None = Field(default=None, ge=1, le=65535)
    notes: str | None = Field(default=None, max_length=255)


class RouteOut(ORM):
    id: int
    domain_id: int
    path: str
    upstream_server: ServerBrief | None
    upstream_instance_id: int | None
    upstream_instance_label: str | None = None
    upstream_port: int | None
    notes: str | None


class DomainOut(ORM):
    id: int
    name: str
    scheme: str
    monitor_name: str | None
    client: ClientBrief | None
    environment: EnvironmentOut | None
    server: ServerBrief | None
    record_type: str
    target: str | None
    dns_provider: str | None
    ssl_provider: str | None
    ssl_expires_at: date | None
    purpose: str | None
    notes: str | None
    health_status: str
    health_detail: str | None
    health_checked_at: datetime | None
    monitor_enabled: bool = True
    check_interval_min: int = 10
    next_check_at: datetime | None = None
    last_ok_at: datetime | None = None
    last_fail_at: datetime | None = None
    dns_ok: bool | None = None
    resolved_ip: str | None = None
    http_status: int | None = None
    latency_ms: int | None = None
    ssl_status: str = "unknown"
    ssl_issuer: str | None = None
    ssl_subject: str | None = None
    ssl_valid_from: datetime | None = None
    ssl_error: str | None = None
    ssl_checked_at: datetime | None = None
    https_ok: bool | None = None
    routes: list[RouteOut] = []


# ---------------------------------------------------------------- databases

DB_ENGINES = r"^(postgresql|mysql|mariadb|mongodb|redis|mssql|oracle|other)$"


class DatabaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    engine: str = Field(default="postgresql", pattern=DB_ENGINES)
    server_id: int
    instance_id: int | None = None
    client_id: int | None = None
    environment_id: int | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    notes: str | None = None
    connection_ids: list[int] = []  # application instances that use this database

    _b = field_validator("notes", mode="before")(_blank_to_none)


class DatabaseOut(ORM):
    id: int
    name: str
    engine: str
    server: ServerBrief
    instance_id: int | None
    client: ClientBrief | None
    environment: EnvironmentOut | None
    port: int | None
    notes: str | None
    connections: list[ServiceBrief] = []
    created_at: datetime
    updated_at: datetime

    @field_validator("connections", mode="before")
    @classmethod
    def _conn(cls, v):
        return [x if isinstance(x, (dict, ServiceBrief)) else
                {"id": x.id, "label": f"{x.application.name} / {x.component}" + (f" @ {x.server.name}" if x.server else "")}
                for x in v or []]


class ClientServerIn(BaseModel):
    server_id: int
    notes: str | None = Field(default=None, max_length=255)


class ClientServerUsageIn(BaseModel):
    usage: str | None = Field(default=None, pattern=r"^(dedicated|shared)$")


# ---------------------------------------------------------------- audit


# ---------------------------------------------------------------- monitoring & integrations


class SslSettingsIn(BaseModel):
    thresholds: list[int] = Field(default=[30, 15, 7, 3], min_length=1, max_length=8)
    check_hours: int = Field(default=12, ge=1, le=168)
    history_days: int = Field(default=365, ge=30, le=1825)

    @field_validator("thresholds")
    @classmethod
    def _thresholds(cls, v: list[int]) -> list[int]:
        if any(t < 1 or t > 365 for t in v):
            raise ValueError("Thresholds must be between 1 and 365 days")
        return sorted(set(v), reverse=True)


class IntegrationIn(BaseModel):
    """One shape for all integrations; fields that do not apply to a kind are ignored."""

    enabled: bool = False
    url: str = Field(default="", max_length=500)
    verify_tls: bool = True
    token: str | None = None  # None = keep, "" = clear
    auth: str = Field(default="none", pattern=r"^(none|bearer|basic)$")  # Prometheus
    username: str = Field(default="", max_length=128)  # Prometheus basic auth
    disk_mountpoint: str = Field(default="/", pattern=r"^/[A-Za-z0-9._/-]{0,100}$")  # Prometheus
    server_link_template: str = Field(default="", max_length=500)  # Grafana
    client_link_template: str = Field(default="", max_length=500)  # Grafana

    _u = field_validator("url", "server_link_template", "client_link_template", mode="before")(
        lambda v: _http_url(v) or "")

    @field_validator("url")
    @classmethod
    def _need_url(cls, v: str, info) -> str:
        if info.data.get("enabled") and not v:
            raise ValueError("A URL is required to enable this integration")
        return v.rstrip("/")


# ---------------------------------------------------------------- release / deployment groups, requests

GROUP_KINDS = r"^(release|deployment)$"


class GroupMemberIn(BaseModel):
    server_id: int | None = None
    client_id: int | None = None
    label: str | None = Field(default=None, max_length=128)

    _b = field_validator("label", mode="before")(_blank_to_none)


class TargetGroupIn(BaseModel):
    kind: str = Field(pattern=GROUP_KINDS)
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    color: str = Field(default="#6b7280", pattern=r"^#[0-9a-fA-F]{6}$")
    environment_id: int | None = None
    members: list[GroupMemberIn] = []

    _b = field_validator("description", mode="before")(_blank_to_none)

    @field_validator("members")
    @classmethod
    def _members(cls, v: list[GroupMemberIn]) -> list[GroupMemberIn]:
        seen = set()
        for m in v:
            if m.server_id is None and m.client_id is None:
                raise ValueError("Each member needs a server, a client or both")
            if (m.server_id, m.client_id) in seen:
                raise ValueError("A member is listed twice")
            seen.add((m.server_id, m.client_id))
        return v


class GroupMemberOut(ORM):
    id: int
    server: ServerBrief | None
    client: ClientBrief | None
    label: str | None
    display: str


class TargetGroupOut(ORM):
    id: int
    kind: str
    name: str
    description: str | None
    color: str
    environment: EnvironmentOut | None
    members: list[GroupMemberOut]


# The portal records deployments, it does not run them: after approval a person marks the request deployed or failed.
DEPLOY_STATUSES = ("submitted", "changes_requested", "approved", "rejected", "cancelled", "deployed", "failed")
OPEN_STATUSES = ("submitted", "changes_requested", "approved")


class DeployRequestIn(BaseModel):
    """form=inventory: application + targets (marking deployed updates their versions).
    form=simple (3.2.0, the developers' form): Client / Server, date + time window or anytime, GitHub release URL,
    notes; the application and version are read from the GitHub link, the environment from the server."""

    form: Literal["inventory", "simple"] = "inventory"
    application_id: int | None = None
    component: str | None = Field(default=None, max_length=128)
    client_id: int | None = None
    environment_id: int | None = None
    server_id: int | None = None  # inventory: narrows auto-selected targets to one server; simple: the server
    release_group_id: int | None = None
    deployment_group_id: int | None = None
    target_ids: list[int] = []  # instances; empty = resolve from group / client / server
    requested_version: Version | None = None
    github_release_url: str | None = Field(default=None, max_length=512)
    image_tag: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=8000)
    # simple form
    place_label: str | None = Field(default=None, max_length=255)
    deploy_date: date | None = None
    window_start: time | None = None
    window_end: time | None = None
    anytime: bool = False
    requester_email: EmailStr | None = None

    _b = field_validator("component", "image_tag", "notes", "place_label", "requester_email",
                         mode="before")(_blank_to_none)
    _u = field_validator("github_release_url", mode="before")(_http_url)

    @model_validator(mode="after")
    def _check_form(self):
        if self.form == "inventory":
            missing = [k for k in ("application_id", "environment_id", "requested_version") if getattr(self, k) is None]
            if missing:
                raise ValueError(f"Missing: {', '.join(missing)}")
            return self
        if not self.github_release_url:
            raise ValueError("Add the GitHub release URL")
        if not self.server_id and not (self.place_label and self.environment_id):
            raise ValueError("Choose the client / server, or type it and pick its environment")
        if not self.deploy_date:
            raise ValueError("Choose the deployment date")
        if self.anytime:
            self.window_start = self.window_end = None
        elif not self.window_start:
            raise ValueError("Add the start time, or tick Anytime")
        return self


class ReviewIn(BaseModel):
    action: str = Field(pattern=r"^(approve|reject|request_changes)$")
    comment: str | None = Field(default=None, max_length=4000)


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class DeployResultIn(BaseModel):
    """Mark an approved request as done. deployed: every target gets the version; failed: versions stay as they are."""
    result: str = Field(pattern=r"^(deployed|failed)$")
    notes: str | None = Field(default=None, max_length=4000)

    _b = field_validator("notes", mode="before")(_blank_to_none)


class DeployTargetOut(BaseModel):
    id: int
    component: str
    client_name: str | None
    server_name: str | None
    current_version: str


class DeployCommentOut(ORM):
    id: int
    author: str
    kind: str
    body: str
    created_at: datetime
    source: str = "portal"  # portal | email (3.1.0)
    author_email: str | None = None
    email_status: str | None = None  # sent | failed | disabled | received


class DeployRequestOut(BaseModel):
    id: int
    status: str
    application_id: int | None
    application_name: str
    component: str | None
    client: ClientBrief | None
    environment: EnvironmentOut
    release_group_id: int | None
    release_group_name: str | None
    deployment_group_id: int | None
    deployment_group_name: str | None
    current_version: str | None
    requested_version: str
    github_release_url: str | None
    image_tag: str | None
    notes: str | None
    requested_by_id: int | None
    requested_by_name: str
    reviewed_by_name: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    targets: list[DeployTargetOut]
    # 3.2.0 simple form
    form: str = "inventory"
    server_id: int | None = None
    server_name: str | None = None
    place_label: str | None = None
    deploy_date: date | None = None
    window_start: time | None = None
    window_end: time | None = None
    anytime: bool = False
    requester_email: str | None = None
    actions: list[str] = []  # what the signed-in user may do next: edit, comment, review, cancel, result
    comments: list[DeployCommentOut] | None = None  # only on the detail endpoint
    # 3.1.0 email thread
    email_status: str | None = None  # sent | failed | disabled
    email_error: str | None = None
    email_subject: str | None = None  # detail view only
    email_to: list[str] = []
    email_cc: list[str] = []


class ConsistencyCell(BaseModel):
    versions: list[str]  # distinct running versions of this column for this member ([] = not deployed there)


class ConsistencyColumn(BaseModel):
    application: str
    component: str
    state: str  # same | mismatch
    expected: str | None  # the most common version (what the others should match)


class ConsistencyRow(BaseModel):
    member_id: int
    display: str
    cells: list[ConsistencyCell]


class ConsistencyOut(BaseModel):
    group_id: int
    columns: list[ConsistencyColumn]
    rows: list[ConsistencyRow]
    mismatches: int


class AuditOut(ORM):
    id: int
    created_at: datetime
    username: str | None
    action: str
    entity_type: str | None
    entity_id: int | None
    entity_label: str | None
    ip_address: str | None
    user_agent: str | None
    details: dict | None


class Page(BaseModel):
    total: int
    items: list


# ---------------------------------------------------------------- deployment-request email (3.1.0)


class DeployEmailSettingsIn(BaseModel):
    email_enabled: bool = True
    to: list[EmailStr] = Field(default=[], max_length=20)
    cc: list[EmailStr] = Field(default=[], max_length=20)
    cc_requester: bool = True
    subject_prefix: str = Field(default="Deployment Request", min_length=1, max_length=60)
    notify_events: bool = True
    notify_comments: bool = True
    imap_enabled: bool = False
    imap_host: str = Field(default="imap.gmail.com", min_length=1, max_length=255)
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_folder: str = Field(default="INBOX", min_length=1, max_length=128)
    imap_interval_minutes: int = Field(default=2, ge=1, le=1440)


class DeployPlaceOut(BaseModel):
    """One choice of the simple form's Client / Server list: a client with one of its servers, or a server alone."""
    client_id: int | None
    client_name: str | None
    server_id: int
    server_name: str
    ip: str | None
    environment: EnvironmentOut

