# TagID CloudOps upgrade: plan

Baseline: `main` @ `41bf709` ("Release 2.1.0"). Spec: `docs/SPEC.md` (§ numbers below = SPEC headings §1–§24).

## Decisions
Confirmed 2026-12-05:
- [x] **Version.** The repo is already at 2.1.0, so this upgrade ships as **3.0.0** (the spec says 2.0.0).
- [x] **Roles (§15).** Rename built-in *Super Admin → Owner* (same permissions, no alias) — **deferred** (2026-12-07). Add *Manager* — done in 3.0.0.
      Keep Admin and Developer. Keep DevOps, Auditor and Viewer. A custom role already called "Manager" is never changed;
      the built-in one is then added as "Manager (built-in)".
- [x] **Naming.** The existing `/api/deployments` (= `application_versions`, "what runs where") stays.
      The UI calls it "Installed versions". The new §12 workflow is `deployment_requests` at `/api/deploy-requests`.
- [x] ~~**Executor (§12).** Runs through GitHub Actions `workflow_dispatch` plus a signed callback.~~
      **Changed 2026-12-07:** the portal records deployments, it does not run them (also the PRD non-goal
      "observes and validates; it does not deploy"). After approval a person marks the request deployed or failed.
      The portal never runs SSH commands.

Accepted 2026-12-05 ("do all"):
- [x] **Old server role `combined`.** Multi-role makes it redundant. Proposal: migrate `combined` → no role,
      list those servers once for a manual role pick. Downgrade restores `combined`.
- [x] **Old IP types `network` / `management`.** The spec has public / private / VPN (NetBird) / additional.
      Done: converted to `additional`; the label keeps the old type ("management", or "management: iLO" when the IP had a
      label), and downgrade reads it back from there.
- [x] **Chart library (Phase 4/7).** None exists today. Proposal: `recharts`.

## 1. What exists (keep working)
| Area | Today | Files |
|---|---|---|
| Servers | name, hostname, env, provider, OS/kernel, docker versions, CPU/RAM/disk (`server_specs`), multiple IPs (`server_networks`), tags, owner, purpose, status, SSH user/port/auth/key ref, notes, health; paste-facts fill | `models.Server`, `routers/servers.py`, `pages/Servers.tsx`, `ServerDetail.tsx` |
| Environments | PROD, STAGING, UAT, TEST, DEV (editable in Settings) | `permissions.DEFAULT_ENVIRONMENTS` |
| Clients | workspace, runbook, DR plan, `architecture_type` (single/three_tier/shared_db/custom), template wizard | `routers/clients.py`, `pages/Clients.tsx` |
| Domains | record type, target, DNS/SSL provider, **manual** `ssl_expires_at`, HTTPS health | `models.Domain`, `pages/Domains.tsx` |
| Diagrams | per-client xyflow diagram from inventory; drag/rename/recolour, notes, saved layout; PNG + PDF (print) | `components/Architecture.tsx`, `architecture_layouts` |
| Versions | applications; `application_versions` (component, server, env, image, service_type, port, health_url); history; update/rollback; env drift matrix; service dependencies | `routers/versions.py`, `pages/Versions.tsx` |
| Credentials | Vault/AES encrypted; audited reveal/copy; 5-version history; rotation; SSH command in detail view | `routers/credentials.py`, `pages/Credentials.tsx` |
| Access | roles + permission grid, per-user overrides, environment restriction, sessions, TOTP, lockout | `permissions.py`, `deps.py`, `routers/users.py` |
| Audit | action, entity, field diff in `details`, IP, UA; search, filter, paging, CSV; no edit/delete API | `audit.py`, `routers/audit_logs.py` |
| Email | SMTP settings (encrypted password, provider presets), scheduled report, `report_runs` | `reports.py`, `routers/reports.py` |
| Monitoring | TCP to SSH port + HTTPS reachability; latest status only | `health.py`, `scheduler.py` |
| Other | dashboard counts, Excel import, backup/restore, encrypted bundle, light/dark theme | |

## 2. Gaps vs spec
| § | Gap |
|---|---|
| 3 | No SIMULATION environment. IP types don't match the spec (no NetBird label, no `additional`). No `is_primary` on IPs. |
| 4 | `servers.role` is a single string, so no multi-role and no custom roles. `servers.client_id` is a single FK, so one server can't serve 12+ clients. No Nginx routing (domain → proxy → upstream:port). |
| 6 | No client ↔ container/instance mapping, no databases entity, no release group, no dedicated/shared flag. No server → hosted-clients view. |
| 5 | Diagram is per client only. No full view, no SVG, no explicit regenerate. Shapes come from templates, not relations. |
| 7 | SSL expiry is entered by hand. No issuer/valid_from, last/next check, thresholds, history or auto-registration. |
| 8 | No DNS check, latency, check history, downtime events, uptime % or configurable intervals per domain. |
| 9, 10, 18 | No Prometheus/Grafana/Uptime Kuma integration, no Grafana links per server/client, no charts. |
| 11 | No release groups, component kinds, GitHub link, status or group-only mismatch. Today's drift compares environments. |
| 12, 13 | No request form, approvals, comments, GitHub fetch, executor, run logs or deployment groups. |
| 14 | SSH command exists. No `ssh://` one-click, connection profiles, connection status or SSH access audit. |
| 15 | No teams, no client-scoped access, no Owner/Manager. |
| 16 | Old/new values only in `details`. No module or related server/client/deployment columns. |
| 17 | SMTP is used for the report only. No per-event rules, recipients or per-message status. No Gmail no-spaces hint. |
| 19 | Indigo palette. Sidebar collapses only on mobile. No global search or notification panel. Most lists are unpaginated. |
| 20 | Dashboard has counts only. No graphs, alerts, request feed or filters. |
| 22 | Rate limit only on login. 11 backend tests, no frontend tests. |

## 3. DB schema additions (additive; existing columns kept until all readers move)
Phases 2, 4 and 5 below are what was **built** (migrations 0003, 0004, 0005). Phase 6 is still a plan.
```
-- Phase 2 (§3, §4, §6, §21) — migration 0003
environments              + insert SIMULATION if missing
server_networks           + is_primary bool (partial unique: one per server); ip_type is public | private | vpn | additional
                            ('vpn' shown as "VPN / NetBird"; old network/management → additional, old type kept in the label)
server_role_types(id, code, name, is_system, sort_order)    -- seeded with the 11 roles of §4; custom roles allowed
server_roles(server_id, role_type_id)                        -- PK both; backfilled from servers.role (column then dropped)
client_servers(client_id, server_id, notes, created_at)      -- backfilled from servers.client_id (column then dropped)
                                                             -- dedicated / shared is computed from the links, not stored
clients                   + environment_id NULL              -- release groups use target_group_members (Phase 5)
application_versions      + client_id, container_name, domain_id; unique key (application, component, server, env, client)
databases(id, name, engine, server_id, instance_id NULL, client_id NULL, environment_id NULL, port, notes)
database_connections(database_id, instance_id)
domain_routes(id, domain_id, path, upstream_server_id, upstream_instance_id NULL, upstream_port, notes)
                                                             -- the proxy is the domain's own server (domains.server_id)
-- Phase 4 (§7–§9) — migration 0004
domains                   + monitor_enabled, check_interval_min, next_check_at, last_ok_at, last_fail_at, dns_ok, resolved_ip,
                            http_status, latency_ms, https_ok, ssl_status, ssl_issuer, ssl_subject, ssl_valid_from,
                            ssl_error, ssl_checked_at   (expiry stays in the existing ssl_expires_at)
ssl_checks(id, domain_id, checked_at, status, issuer, subject, valid_from, valid_to, days_left, trusted, error, triggered_by)
uptime_checks(id, domain_id, checked_at, status, dns_ok, resolved_ip, http_status, latency_ms, error)
downtime_events(id, domain_id, started_at, ended_at, cause) -- domains only (see Phase 4 decisions)
servers                   + prometheus_instance, cadvisor_instance, grafana_url ; clients + grafana_url
-- Phase 5 (§11–§13) — migration 0005 (no executor, see Decisions)
target_groups(id, kind release|deployment, name, description, color, environment_id NULL)   -- one table for both kinds
target_group_members(id, group_id, server_id NULL, client_id NULL, label, sort_order)
application_versions      + github_url
deployment_requests(id, status, application_id, application_name, component, client_id, environment_id, release_group_id,
                    deployment_group_id, current_version, requested_version, github_release_url, image_tag, notes,
                    requested_by_id, requested_by_name, reviewed_by_name, reviewed_at, created_at, updated_at)
deployment_request_targets(request_id, instance_id)          -- §21: one request → many components
deployment_comments(id, request_id, author, kind, body, created_at)
version_history           + client_name, image, github_url, source manual|deployment, deployment_request_id
                            Not built: component_kind, instance status, deployment_runs, deployment_logs.
-- Phase 6 (§14–§18) — planned, not built
teams(id, name) ; team_members(team_id, user_id) ; team_clients(team_id, client_id)
user_clients(user_id, client_id) + users.all_clients bool    -- same pattern as environment scoping
ssh_profiles(id, server_id, username, port, auth_method, credential_id NULL, last_status, last_checked_at)
notification_rules(id, event, recipients text[], enabled) ; notification_deliveries(id, event, recipient, status, error, sent_at)
audit_logs                + module, old_values jsonb, new_values jsonb, server_id, client_id, deployment_request_id
integrations              → app_settings keys (github, deploy); tokens in secret_enc
                            (grafana, prometheus, uptime_kuma are already there since Phase 4)
```
Request status: `submitted → changes_requested ↺ | approved | rejected | cancelled`, then `approved → deployed | failed`.

## 4. Phase checklists

### Phase 1: Analysis (§1, §2) ✅
- [x] Inspect code, data model, routes, RBAC, scheduler, UI
- [x] `CLAUDE.md`, `docs/SPEC.md` (full spec), `docs/PLAN.md`

### Phase 2: Servers & clients (§3, §4, §6, §21) ✅ (one open item: Excel import)
- [x] Migration 0003: tables/columns from the Phase 2 block above + backfills + `downgrade()` (upgrade runs again after a downgrade)
- [x] Servers: spec field list (description = existing `purpose`), optional IPs, one primary, multi/custom roles
- [x] Settings: manage server role types (custom roles)
- [x] Clients: environment, app name, linked servers (dedicated/shared), instances (container, port, domain), databases + connections, Nginx routes
- [x] Client view (all infra + IPs + versions) and server view (hosted clients with app/container/port/db/domain/version)
- [x] Keep template wizard; make it write the new relations
- Note: `servers.server_type` (free text from the spreadsheets) overlaps with roles. It is kept optional, not removed — decide later whether to drop it.
- [x] Backup export/restore cover the new tables
- [ ] Excel import: only the new IP types (vpn / additional). Server roles and client ↔ server links are not imported
      (a "role" column still goes to the free-text server type); set them in the UI
- [x] RBAC + audit on every new endpoint; tests: 12 clients on one server, shared DB
- [x] Migration test: 0002 → head → 0002 → head with 2.1.0-shaped rows (`tests/test_v3_fix_upgrade.py`, added in the 3.0.0 fixes)

### Phase 3: Diagrams (§5) ✅
- [x] Graph built only from saved relations (instances, databases, routes, dependencies). Templates are no longer used.
- [x] Client view + full infrastructure view. Nodes show name, IPs, roles, ports, domains. Directional arrows.
- [x] Shared DB/Nginx fan-in; several clients/DBs on one server
- [x] Regenerate (keeps manual notes/boxes), saved layout per view; export PNG, SVG, PDF

### Phase 4: SSL & monitoring (§7, §8, §9, §18 integrations) ✅ (one open item: Uptime Kuma links)
- [x] Review ssl-expiry-checker (findings below); cert fetch/parse adapted into `monitoring.py` (not `health.py`: that file keeps the server TCP check)
- [x] Domain create → auto SSL + uptime monitoring; scheduler runs due checks
- [x] SSL: issuer, from/to, days left, last/next check, HTTPS ok, thresholds 30/15/7/3 (settings), green/yellow/red/grey, history, recheck
- [x] Uptime: DNS, HTTP code, latency, errors, last ok/fail, downtime events, uptime %, interval per domain
- [x] Integration settings: Prometheus, Grafana, Uptime Kuma (URLs, tokens encrypted, test button)
- [x] Server metrics via Prometheus (allow-listed PromQL: CPU, RAM, disk, net, load, uptime, containers via cAdvisor); "unavailable" vs "manual" labels
- [x] Grafana links on server and client pages; Uptime Kuma monitors listed and matched to domains (Monitoring page, Uptime Kuma tab)
- [ ] Uptime Kuma links on server and client pages (today the only Uptime Kuma link is on the Monitoring page)

**ssl-expiry-checker review.** One 4.7k-line `ssl_monitor.py`: JSON files for domains/results, its own web UI, SMTP alerts,
a thread scheduler and a PID lock. Cert check = `socket` + verified `ssl` handshake → `getpeercert()['notAfter']` parsed as text →
days left → Expired/Critical/High/Warning/Healthy, 3 retries. Reused: the handshake + days-left + threshold idea. Not reused:
storage, UI, scheduler, alerts (we have PostgreSQL, the scheduler container and Phase 6 notifications). Fixed on adaptation:
a verified handshake fails on expired/untrusted certificates, so the original can never report "Expired" with a date; we
re-read the certificate with an unverified, read-only handshake and parse it with `cryptography.x509`. Note: that repo
commits `.env`, logs and results files; nothing from them was copied.

**Decisions (Phase 4).**
- `domains.ssl_expires_at` stays the single expiry field: the check fills it, a hand-typed date is shown as *manual* until then.
- Uptime results are only `up`/`down` (timeout, TLS failure, DNS failure, 5xx = down after one retry). No "unknown" value is stored.
- `downtime_events` are for domains only. The server check is a TCP probe of the SSH port whose real-outage result is a
  timeout ("unknown"), so server rows would never record real outages. Server up/down comes from Prometheus `up` instead.
- History is pruned daily (uptime 90 days, SSL 365 days; both configurable).
- New permissions `monitoring.view / check / manage`; existing endpoints keep their old permission codes.

### Phase 5: Versions & deployments (§11, §12, §13) ✅ (simplified 2026-12-07; one open item: GitHub link in the UI)
- [x] Release groups (clients and/or servers as members), notes; manual edit + history
- [ ] GitHub release link: stored on instances and history rows (set when a request is marked deployed, in the API, CSV and
      backup), but the Versions page history table shows neither the link nor the source (manual / deployment) yet
- [x] Group consistency: green if all same, yellow on mismatch; never compare across groups (`/api/groups/{id}/consistency`)
- [x] Deployment groups (one-time setup); requests resolve targets from a group, client, server and/or part, with a live preview
- [x] Request form, "my requests", edit (requester or reviewer), comments, approve / reject / send back, activity history
- [x] Mark **deployed** (all targets get the version via `apply_version`, history source = deployment) or **failed** (no change)
- [x] Version records change **only** when marked deployed; previous version kept in history
- [x] Manager role (view + review + mark result); backup/restore includes groups and the new history fields
- Dropped on purpose: GitHub Actions dispatch, callback, run logs, polling (no executor; see Decisions)

### Phase 6: Access, audit, email, SSH, settings (§14–§18)
- [ ] Owner/Manager roles, teams (users in many teams), client + module scoping in `deps.py`
- [ ] Audit: module, old/new, related server/client/deployment; filters; still read-only
- [ ] Notification rules for the 10 §17 events, multiple recipients, delivery log; TLS/SSL option; Gmail "16 chars, no spaces" hint + strip spaces
      (3.1.0: deployment-request events are emailed as one thread per request; replies read back over IMAP)
- [ ] SSH profiles, one-click `ssh://` link, connection status (TCP check), `ssh.connect` permission, audited
      (3.0.1: one-click **Connect** through the local `tagid-ssh://` helper with a one-time token, audited; it uses
      credentials.view + view_password, no separate `ssh.connect` yet)
- [ ] Central Settings with the 16 §18 sections (reuse existing pages as sections)

### Phase 7: Dashboard & UI (§10, §19, §20)
- [x] White/grey/black theme, black sidebar, green/yellow/red/grey status tokens (dark theme kept) — 3.0.0
- [ ] Collapsible sidebar, §19 navigation order, global search (`/api/search`), notification panel
      (3.0.1: collapsible sidebar, lucide icons instead of emoji, Times New Roman, safe forms with drafts)
- [ ] Server-side sort/filter/pagination on large lists; modals + confirm dialogs on destructive actions
- [ ] Dashboard: §20 cards, graphs, release-group consistency, activity, requests, alerts; filters env/client/group; 1h/6h/24h/7d/30d
- [ ] §10 graphs + client-wise reports

### Phase 8: Testing & release (§22, §23)
- [ ] Global API rate limit; validation review; error handling review
- [ ] Regression, API, permission, deploy-workflow and security tests
- [ ] Migrations: upgrade → downgrade → upgrade on a copy of real data. Automated on 2.1.0-shaped test rows
      (`tests/test_v3_fix_upgrade.py`, 0002 ↔ head); a run on a copy of a real database is still open
- [ ] Performance check (lists with 1k+ rows, dashboard queries)
- [x] Backup/restore round-trip with new tables; README/INSTALL; bump to 3.0.0


## 5. Release 3.0.0 scope (2026-12-07)
Priority now: easy features and a clear UI. Heavy backend hardening and security work is **later** (a future
"max/ultra" plan). 3.0.0 ships Phases 1–5 plus the black/white/grey theme. Phase 6 and the rest of Phases 7–8 stay open.

## 6. Later (ideas from the DevOps Control Plane PRD)
Not in 3.0.0. Kept here so nothing is lost.
- Read-only agent on servers that reports facts (OS, containers, ports, disks) instead of typing them in.
- Drift checks: what the agent sees vs what the inventory says.
- Policy checks with waivers: environment isolation, public database ports, certificate expiring, disk pressure,
  credential rotation overdue, no backup declared.
- Credential metadata only (owner, rotation due), secrets stay in a vault.
- Prometheus HTTP service discovery fed from the inventory; Alertmanager webhook → incidents.
- Maintenance windows and checklists; incidents with root-cause notes.
- The PRD's non-goals match ours: no own dashboards (link to Grafana), no alert routing, no deploying, no Kubernetes.

## 7. Release 3.0.1 scope (2026-12-08)
UI clean-up and easier forms; no heavy security work. One migration (`0006`), reversible, nothing removed.
- [x] A. Look and feel: lucide SVG icons instead of emoji, short animations (150–200 ms), Times New Roman everywhere
- [x] B. Forms never close on an outside click or Esc; Save / Save as Draft / Cancel; drafts in the browser (no
      secrets); warning before leaving with unsaved changes
- [x] C. Servers: Clients column and Owner field removed from the list and form; role sections (Nginx, Frontend,
      API / Worker, Database, Redis) shown only for the chosen roles; extra storage (GB) instead of disk usage %;
      the detail page keeps name, IPs, environment, roles, size, status and tags
- [x] D. Client page: contact, operations, runbook, backup policy, Grafana URL, recovery plan and notes hidden
      (kept in the database)
- [x] E. Template wizard: 2-tier / 3-tier titles, many servers per tier, pick saved servers by name or IP,
      register a new server in a pop-up, Nginx dedicated / shared badge with override, no duplicate servers
- [x] F. Credentials: kinds SSH, Access Password, Web Login, Link (Harbor and Docker Registry types no longer
      seeded); Connect through the local SSH helper; Open + copy password; every reveal and copy audited
- [x] G. Domains choose http or https; monitors are numbered when unnamed; Monitoring tabs (Monitors, Incidents,
      SSL Certificates, Settings); signal icon by the latest real check; one page per monitor
- [x] H. Backup and Recovery integration added below as a future phase

## 8. Future phase: Backup and Recovery integration (not built yet)
Goal: show for every server and client how it is backed up and how to recover it, and whether the last backup and
the last restore test are recent. The portal records and checks; it does not run backups.
- Show the backup tool, schedule, retention, target and last successful run per server; flag missing or old backups
  on the dashboard and in reports.
- Recovery runbook per client (steps, contacts, recovery time and point objectives) and the date of the last
  restore test.
- Read results from existing tools (e.g. a backup tool's API or Prometheus metrics), never by running commands.

Room already left in the data model (3.0.1 hides these fields from the forms but keeps, exports and restores them):
`servers.backup_policy`, `servers.recovery_instructions`, `clients.backup_policy`, `clients.recovery_plan`,
`clients.runbook`. The phase would add its own table (for example `backup_jobs`: server, client, tool, schedule,
retention, target, last run, status, last restore test) linked to servers and clients, in a new migration.

## 8. Release 3.1.0 scope (2026-12-21)
Deployment requests by email. One migration (`0007`), additive and reversible; no new permission codes.
- [x] One email thread per request: `[DR-0001] …` subject, `Message-ID` / `In-Reply-To` / `References`, sent with the
      Email & Reports SMTP account; To = deployers, CC = approver + requester on every message
- [x] Every step is a reply: comment, edit, review, cancel, deployed / failed; a mail failure never blocks the request
      (status + error on the request, **Resend email**)
- [x] "Reply all" answers read over IMAP by the scheduler (or **Check mailbox now**): only thread members / CloudOps
      users, deduplicated by Message-ID, quoted text stripped, never changes a request's status
- [x] **Deployments → Email** settings (needs `reports.manage`), audited with a diff; recipients preview in the form;
      **Deployment request** button in the top bar
- [x] Tests: `tests/test_v31_deploy_email.py`; `test_v3_fix_upgrade.py` covers 0007 down → up

## 9. Release 3.2.0 scope (2026-12-21)
The developers' deployment-request form, with the fields of the Google form it replaces. One migration (`0008`),
additive; its downgrade keeps short-form requests and moves their extra fields into the notes.
- [x] Form: Client / Server (from the client architecture, or typed + environment), date, start / end time or
      anytime, GitHub release URL (application + version read from it), notes for DevOps, developer email
- [x] `GET /api/deploy-requests/places` (environment-scoped); `form = simple | inventory` on requests
- [x] Email subject and details follow the form; To / CC start from `DEPLOY_EMAIL_TO` / `DEPLOY_EMAIL_CC`
- [x] The detailed form stays for DevOps (*Versions: update*) and for existing requests
- [x] Tests: `tests/test_v32_deploy_form.py`; `test_v3_fix_upgrade.py` covers 0008 down → up

