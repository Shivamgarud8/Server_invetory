export interface Environment { id: number; name: string; color: string; sort_order: number; is_production: boolean }
export interface Tag { id: number; name: string; color: string }
export interface CredentialType { id: number; name: string; default_port: number | null }

export interface Me {
  id: number;
  username: string;
  full_name: string;
  email: string | null;
  roles: string[];
  permissions: string[];
  all_environments: boolean;
  environments: Environment[];
  totp_enabled: boolean;
  must_change_password: boolean;
  session_idle_minutes: number;
  vault_provider: string;
}

export type IpType = "public" | "private" | "vpn" | "additional";
export interface Network { id?: number; ip_type: IpType; ip_address: string; label: string | null; is_primary: boolean }
export interface ServerRoleType { id: number; code: string; name: string; is_system: boolean; sort_order: number }
export type Health = "healthy" | "warning" | "critical" | "offline" | "unknown";
export interface ClientBrief { id: number; name: string; color: string }
export interface Spec { cpu_cores: number | null; ram_gb: number | null; disk_gb: number | null; disk_usage_pct: number | null; extra_storage_gb: number | null }
export interface ContainerRow { name: string; port?: number | null }
/** What runs on a server, by role group (3.0.1 server form). */
export interface RoleDetails {
  nginx?: { domains?: string[]; upstreams?: string[]; ports?: string | null } | null;
  frontend?: { containers?: ContainerRow[] } | null;
  api?: { containers?: ContainerRow[] } | null;
  database?: { engine?: string | null; port?: number | null; databases?: string[] } | null;
  redis?: { port?: number | null } | null;
}

export interface Server {
  id: number;
  name: string;
  hostname: string | null;
  environment: Environment;
  clients: ClientBrief[];
  roles: string[];
  shared: boolean;
  primary_ip: string | null;
  server_type: string;
  ssh_user: string | null;
  ssh_port: number | null;
  ssh_auth_method: string | null;
  ssh_key_ref: string | null;
  mount_points: string | null;
  exposed_ports: string | null;
  firewall_notes: string | null;
  backup_policy: string | null;
  recovery_instructions: string | null;
  health_status: Health;
  health_detail: string | null;
  health_checked_at: string | null;
  provider: string | null;
  location: string | null;
  os_name: string | null;
  os_version: string | null;
  kernel_version: string | null;
  architecture: string | null;
  docker_version: string | null;
  compose_version: string | null;
  status: string;
  owner: string | null;
  purpose: string | null;
  notes: string | null;
  prometheus_instance: string | null;
  cadvisor_instance: string | null;
  grafana_url: string | null;
  spec: Spec | null;
  role_details: RoleDetails | null;
  networks: Network[];
  tags: Tag[];
  created_at: string;
  updated_at: string;
  credential_count: number;
  deployment_count: number;
}

export interface Credential {
  id: number;
  name: string;
  /** ssh | access | web | link (3.0.1) */
  kind: "ssh" | "access" | "web" | "link";
  email: string | null;
  /** ssh only: password | key */
  auth_method: "password" | "key" | null;
  credential_type: CredentialType;
  category: string | null;
  server: { id: number; name: string } | null;
  client: ClientBrief | null;
  linked_service: { id: number; label: string } | null;
  rotation_policy: "static" | "periodic";
  rotation_interval_days: number | null;
  next_rotation_at: string | null;
  pending_verification: boolean;
  last_change_reason: string | null;
  history_count: number;
  environment: Environment;
  host: string | null;
  port: number | null;
  username: string | null;
  url: string | null;
  service: string | null;
  description: string | null;
  owner: string | null;
  status: string;
  notes: string | null;
  has_secret: boolean;
  secret_provider: string;
  password_changed_at: string | null;
  expires_at: string | null;
  tags: Tag[];
  created_at: string;
  updated_at: string;
}

export interface Application { id: number; name: string; category: string | null; description: string | null; repository_url: string | null; deployment_count: number }

export interface Deployment {
  id: number;
  application: Application;
  component: string;
  server: { id: number; name: string } | null;
  environment: Environment;
  current_version: string;
  previous_version: string | null;
  image: string | null;
  deployed_at: string;
  updated_by_name: string | null;
  notes: string | null;
  service_type: string;
  port: number | null;
  protocol: string | null;
  health_url: string | null;
  client: ClientBrief | null;
  container_name: string | null;
  domain_id: number | null;
  github_url: string | null;
}

export interface History {
  id: number;
  application_version_id: number | null;
  application_name: string;
  component: string;
  server_name: string | null;
  environment_name: string;
  old_version: string | null;
  new_version: string;
  changed_by: string | null;
  changed_at: string;
  notes: string | null;
  client_name: string | null;
  image: string | null;
  github_url: string | null;
  source: "manual" | "deployment";
  deployment_request_id: number | null;
}

export interface Permission { id: number; code: string; module: string; action: string; description: string }
export interface Role { id: number; name: string; description: string; is_system: boolean; permissions: string[]; user_count: number }
export interface Override { code: string; granted: boolean }

export interface User {
  id: number;
  username: string;
  email: string | null;
  full_name: string;
  is_active: boolean;
  must_change_password: boolean;
  totp_enabled: boolean;
  locked: boolean;
  last_login_at: string | null;
  last_login_ip: string | null;
  created_at: string;
  roles: Role[];
  role_ids: number[];
  overrides: Override[];
  all_environments: boolean;
  environment_ids: number[];
  effective_permissions: string[];
}

export interface SessionInfo { id: number; user_id: number; username: string; created_at: string; last_seen_at: string; expires_at: string; ip_address: string | null; user_agent: string | null; current: boolean }

export interface AuditEntry { id: number; created_at: string; username: string | null; action: string; entity_type: string | null; entity_id: number | null; entity_label: string | null; ip_address: string | null; user_agent: string | null; details: Record<string, unknown> | null }

export interface Client {
  id: number;
  name: string;
  code: string | null;
  description: string | null;
  architecture_type: "single" | "multi_server" | "three_tier" | "shared_db" | "shared_nginx" | "shared_app" | "custom";
  environment: Environment | null;
  color: string;
  contact: string | null;
  notes: string | null;
  runbook: string | null;
  backup_policy: string | null;
  recovery_plan: string | null;
  grafana_url: string | null;
  created_at: string;
  updated_at: string;
  server_count: number;
  service_count: number;
  domain_count: number;
  credential_count: number;
  database_count: number;
  shared_server_count: number;
  applications: string[];
  environments: string[];
  health: Record<string, number>;
}

export interface Domain {
  id: number;
  name: string;
  /** Protocol used for the uptime check; SSL is tracked for https only. */
  scheme: "http" | "https";
  /** Monitor label, e.g. "Domain 1" when no name was given. */
  monitor_name: string;
  client: ClientBrief | null;
  environment: Environment | null;
  server: { id: number; name: string } | null;
  record_type: string;
  target: string | null;
  dns_provider: string | null;
  ssl_provider: string | null;
  ssl_expires_at: string | null;
  purpose: string | null;
  notes: string | null;
  health_status: Health;
  health_detail: string | null;
  health_checked_at: string | null;
  monitor_enabled: boolean;
  check_interval_min: number;
  next_check_at: string | null;
  ssl_status: SslStatus;
  ssl_issuer: string | null;
  ssl_checked_at: string | null;
  https_ok: boolean | null;
  routes: Route[];
}

// ---------------------------------------------------------------- monitoring (Phase 4)

/** not_used: an http domain, which has no certificate. */
export type SslStatus = "valid" | "expiring" | "expired" | "invalid" | "unknown" | "not_used";
export type MetricRange = "1h" | "6h" | "24h" | "7d" | "30d";
type Brief = { id: number; name: string; color?: string } | null;

export interface MonitoredDomain {
  id: number;
  name: string;
  scheme: "http" | "https";
  monitor_name: string | null;
  client: Brief;
  server: Brief;
  environment: Brief;
  monitor_enabled: boolean;
  check_interval_min: number;
  next_check_at: string | null;
  health_status: Health;
  health_detail: string | null;
  checked_at: string | null;
  dns_ok: boolean | null;
  resolved_ip: string | null;
  http_status: number | null;
  latency_ms: number | null;
  last_ok_at: string | null;
  last_fail_at: string | null;
  down_since: string | null;
  uptime: { "24h": number | null; "7d": number | null; "30d": number | null };
  avg_latency_24h: number | null;
  ssl_status: SslStatus;
  ssl_source: "checked" | "manual" | "none";
  ssl_issuer: string | null;
  ssl_subject: string | null;
  ssl_valid_from: string | null;
  ssl_expires_at: string | null;
  ssl_days_left: number | null;
  ssl_threshold: number | null;
  ssl_checked_at: string | null;
  ssl_next_check_at: string | null;
  ssl_error: string | null;
  https_ok: boolean | null;
}

export interface MonitorOne { thresholds: number[]; check_hours: number; domain: MonitoredDomain }

export interface SslCheckRow {
  checked_at: string; status: SslStatus; issuer: string | null; subject: string | null; valid_from: string | null;
  valid_to: string | null; days_left: number | null; trusted: boolean | null; error: string | null; triggered_by: string;
}

export interface UptimeHistory {
  range: MetricRange; bucket_seconds: number; uptime_pct: number | null; avg_latency_ms: number | null; checks: number;
  status_codes: Record<string, number>;
  points: { t: string; checks: number; up: number; latency_ms: number | null }[];
}

export interface DowntimeEvent {
  id: number; domain: { id: number; name: string; monitor_name: string | null } | null; client: Brief;
  started_at: string; ended_at: string | null; cause: string | null; duration_s: number;
}

export type LiveState = "live" | "no_data" | "no_instance" | "not_configured" | "error";
export interface LiveMetrics {
  up?: number | null; cpu_pct?: number | null; ram_pct?: number | null; disk_pct?: number | null; net_in_bps?: number | null;
  net_out_bps?: number | null; load1?: number | null; uptime_s?: number | null; containers?: number | null;
}
export interface ServerMetricsRow {
  id: number; name: string; environment: Brief; clients: Brief[]; roles: string[]; health_status: Health;
  health_detail: string | null; health_checked_at: string | null; prometheus_instance: string | null;
  cadvisor_instance: string | null; grafana_url: string | null; live_state: LiveState; live: LiveMetrics | null;
  manual: { cpu_cores: number | null; ram_gb: number | null; disk_gb: number | null; disk_usage_pct: number | null } | null;
}
export interface ServerMetricHistory {
  state: LiveState; error?: string; range?: MetricRange; step?: number;
  series: Partial<Record<keyof LiveMetrics, [number, number | null][]>>;
  containers: { name: string; cpu_pct?: number | null; mem_bytes?: number | null; last_seen_s?: number | null }[];
}

export interface KumaMonitor {
  name: string | null; type: string | null; url: string | null; hostname: string | null; host: string | null;
  status: "up" | "down" | "pending" | "maintenance" | "unknown" | null; response_time_ms: number | null; domain_id: number | null;
}

export interface IntegrationLinks {
  grafana: { enabled: boolean; url: string; server_link_template: string; client_link_template: string };
  uptime_kuma: { enabled: boolean; url: string };
  prometheus: { enabled: boolean };
}

export interface Route {
  id: number;
  domain_id: number;
  path: string;
  upstream_server: { id: number; name: string } | null;
  upstream_instance_id: number | null;
  upstream_instance_label: string | null;
  upstream_port: number | null;
  notes: string | null;
}

export interface Database {
  id: number;
  name: string;
  engine: string;
  server: { id: number; name: string };
  instance_id: number | null;
  client: ClientBrief | null;
  environment: Environment | null;
  port: number | null;
  notes: string | null;
  connections: { id: number; label: string }[];
  created_at: string;
  updated_at: string;
}

export interface Dependency { id: number; from_service_id: number; to_service_id: number; protocol: string | null; port: number | null; label: string | null }
export interface PasswordHistoryEntry { id: number; valid_from: string | null; replaced_at: string; replaced_by: string | null; reason: string | null }

// ---------------------------------------------------------------- releases & deployments (3.0)
export type GroupKind = "release" | "deployment";
export interface GroupMember { id: number; server: { id: number; name: string } | null; client: ClientBrief | null; label: string | null; display: string }
export interface TargetGroup { id: number; kind: GroupKind; name: string; description: string | null; color: string; environment: Environment | null; members: GroupMember[] }
export interface Consistency {
  group_id: number;
  columns: { application: string; component: string; state: "same" | "mismatch"; expected: string | null }[];
  rows: { member_id: number; display: string; cells: { versions: string[] }[] }[];
  mismatches: number;
}
export type DeployStatus = "submitted" | "changes_requested" | "approved" | "rejected" | "cancelled" | "deployed" | "failed";
export type DeployAction = "comment" | "edit" | "review" | "cancel" | "result";
export interface DeployRequest {
  id: number; status: DeployStatus;
  application_id: number | null; application_name: string; component: string | null;
  client: ClientBrief | null; environment: Environment;
  release_group_id: number | null; release_group_name: string | null;
  deployment_group_id: number | null; deployment_group_name: string | null;
  current_version: string | null; requested_version: string;
  github_release_url: string | null; image_tag: string | null; notes: string | null;
  requested_by_id: number | null; requested_by_name: string;
  reviewed_by_name: string | null; reviewed_at: string | null;
  created_at: string; updated_at: string;
  targets: { id: number; component: string; client_name: string | null; server_name: string | null; current_version: string }[];
  actions: DeployAction[];
  comments: DeployComment[] | null;
  // 3.1.0 email thread
  email_status: "sent" | "failed" | "disabled" | null;
  email_error: string | null;
  email_subject?: string | null; // detail only
  email_to: string[];
  email_cc: string[];
  // 3.2.0 simple form (the developers' form)
  form: "inventory" | "simple";
  server_id: number | null; server_name: string | null; place_label: string | null;
  deploy_date: string | null; window_start: string | null; window_end: string | null; anytime: boolean;
  requester_email: string | null;
}
export interface DeployPlace { client_id: number | null; client_name: string | null; server_id: number; server_name: string; ip: string | null; environment: Environment }
export interface DeployComment {
  id: number; author: string; kind: "comment" | "event"; body: string; created_at: string;
  source: "portal" | "email"; author_email: string | null; email_status: "sent" | "failed" | "disabled" | "received" | null;
}
export interface DeployEmailMeta { email_enabled: boolean; smtp_ready: boolean; to: string[]; cc: string[]; cc_requester: boolean; my_email: string | null; imap_enabled: boolean }
