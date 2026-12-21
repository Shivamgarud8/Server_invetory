# TagID Infra Manager

A private web portal that replaces the three infrastructure spreadsheets (`Password.xlsx`, `Server Inventory.xlsx`, `Version.xlsx`). It keeps credentials, servers and deployed versions in one place, with role-based access and a full audit trail.

```
Browser ──http──▶ :3006 tagid-portal-frontend (React UI, forwards /api) ──▶ :8090 tagid-portal-backend (FastAPI)
                                                                                 ├─▶ :5269 server-db (own PostgreSQL)
                                                                                 └─▶ HashiCorp Vault (or local AES-256-GCM)
```

## Modules

| Module | What it does |
|---|---|
| **Clients & Architecture** | One workspace per client (e.g. Snitch) with its servers, services, domains and credentials. An **interactive architecture diagram** is generated automatically from the inventory (Internet → domains → proxy → application servers with their services → databases). You can drag, resize, recolour and rename nodes, add boxes, notes and manual connections, switch between a Technical (dark) and a Professional (light) theme, save the layout per client, and export it as PNG or PDF. **Double-click** a server or service to see its IPs, SSH command, services and credentials (with Show/Copy, subject to permissions). A **template wizard** (single server / 2-tier / 3-tier / custom; the names are only titles) lists the servers of each tier. Pick a saved server by name or type its IP (name, IPs, roles, ports, environment and containers fill in), or register a new one in a pop-up without leaving the wizard. Names of instances, containers, databases and domains stay editable. Nginx is marked *dedicated* or *shared* from the number of clients that use it, and you can override it. A saved server is linked, never copied, and the diagram is built from these links. |
| **Domains & DNS** | Domains mapped to clients and servers, with record type, target, DNS/SSL provider and Nginx routes. Choose **http** or **https** when you add a domain: it is then checked automatically over that protocol (the certificate only for https). Each domain gets a monitor name, *Domain 1*, *Domain 2*… when you give none, which you can rename. |
| **SSL certificates** | Issuer, valid from/to, days left, HTTPS status, last/next check and history for every https domain (http domains show *Not used*). Expired and untrusted certificates are read and reported as such. Configurable warning thresholds (default 30/15/7/3 days); recheck on demand. |
| **Uptime** | One monitor per domain. Lists show a single signal icon coloured by the latest real check: green up, red down, yellow warning or certificate near expiry, grey no data yet or paused. Each monitor has its own page with the current status, a response-time chart, uptime % (24h/7d/30d), recent incidents, SSL expiry, the related client and server, **Check now**, **Pause / Resume** and **Rename**. Check interval per domain. Nothing is shown until a check has run. |
| **Monitoring** | Top tabs: **Monitors** (domains, server reachability, server metrics, Uptime Kuma), **Incidents**, **SSL Certificates** and **Settings** (automatic checks, SSL thresholds, Prometheus / Grafana / Uptime Kuma). Server reachability is a TCP check to the SSH port (a timeout counts as *unknown*). Live CPU, RAM, disk, network, load, uptime and containers from your existing Prometheus (node_exporter, cAdvisor) with 1h–30d charts; Grafana links per server/client; Uptime Kuma monitors. Data is labelled *live*, *manual* or *not configured*. Nothing is installed on servers. |
| **Backup & Recovery** | Inventory JSON download (no passwords) with manifest, format version and SHA-256 checksum. **Encrypted recovery bundle** with passwords (AES-256-GCM, scrypt passphrase, requires re-authentication). Daily automatic snapshots. **Restore** with validation, a preview of new / changed / unchanged records, a pre-import snapshot, and optional secret restore. Nothing is ever executed on real servers. |
| **Email & Reports** | SMTP settings (Gmail, Microsoft 365, Zoho, SES presets; app password stored encrypted). Schedules: every N days (e.g. **every 15 days at 10:00 IST**), weekly or daily. The report covers inventory, open issues, upcoming rotations and the last backup, with the inventory JSON attached (and optionally the encrypted bundle). Test email, send now, and delivery history. Sent by a background scheduler even when nobody is logged in. |
| **Dashboard** | Server counts per environment, credentials expiring or expired, passwords older than 90 days, recent version updates, failed logins, password views, and users without 2FA. Each card only appears when the user has permission for it. |
| **Password Management** | Four kinds of credential. **SSH**: a saved server or a typed IP, user, port, and a password or private key. **Access Password**: a name you type (Harbor, Portainer, Registry…), username, optional email, password, optional URL and notes. **Web Login**: an http/https URL, username, email and password. **Link**: a named link with a category. The list is grouped by kind, searchable, and each row has a quick **Connect** (SSH) or **Open** button. **Open** opens the site in a new tab and copies the password; automatic login would need a browser extension and is not included. **Connect** opens a new terminal on your Ubuntu PC and logs in, through a small [SSH helper](scripts/tagid-ssh/README.md) on your PC that fetches a one-time token: the password never appears in a link, a log or the page. Passwords are encrypted and never included in list or detail responses. **Show** and **Copy** each make a separate, audited request. Revealed passwords hide again after 20 s, and the clipboard is cleared after 30 s. CSV export never contains passwords. |
| **Password rotation & history** | Click the key icon on any credential to generate a password (keyword suggestions such as `tagid cloud` always include at least 12 random characters) and assign it with a reason. The previous password moves to an **encrypted 5-version history**: a timeline shows when, by whom and why each change happened, and revealing an old version needs re-authentication. Each credential is either *static* or *periodic* (with an interval and next-rotation date), and overdue or upcoming rotations show on the dashboard and in reports. A change is marked **awaiting verification** until someone confirms it was also changed on the real system. |
| **Server Inventory** | Servers with an editable name, multiple IPs (private, public, VPN / NetBird, additional; one marked primary), environment, status, tags and several **roles**. The form shows extra fields only for the chosen roles: Nginx (domains, upstream servers, ports), Frontend and API / Worker (containers and ports), Database (engine, port, database names) and Redis (port). Size is CPU, RAM, disk and **extra storage (GB)**. Older fields (OS, kernel, Docker, owner, backup and recovery notes…) are no longer shown but stay in the database. Each server has a detail page showing what runs on it, its credentials, its deployed apps and its change history. **Paste server facts**: you run a read-only one-liner on the server and paste its output to fill in the form. |
| **Applications & Services (installed versions)** | Records what version runs on which server and in which environment. Includes one-click **Update version**, **Rollback** to the previous version, the full version history, and an **environment comparison matrix** that highlights drift (for example PROD running an older version than STAGING). |
| **Release groups** | Name a set of clients and/or servers that should always run the same version (for example all retail clients). Each group shows one table: members × application parts. **Green** = everyone on the same version, **yellow** = this one differs from the others. Groups are never compared with each other. |
| **Deployments** | Simple request → review → record flow. Anyone with *request* asks for a new version (pick a deployment group, a client or a server; the portal shows exactly which targets it will touch). A reviewer **approves**, **rejects** or **sends it back** with a comment. Once it is deployed (outside the portal: CI, Portainer, by hand), someone marks it **deployed** — every target's version and the version history update automatically — or **failed** (nothing changes). Every step is in the request's activity list and in the audit log. The portal never runs a deployment itself. **Email (3.1.0):** a **Deployment request** button in the top bar; each request is one email thread (`[DR-0001] …`) to the deployers with the approver and the requester in CC, every later step is a reply in that thread, and "Reply all" answers are read back over IMAP into the activity (marked *via email*; an email never approves anything). Settings under **Deployments → Email**. **Developer form (3.2.0):** the same fields as the old Google form: Client / Server (from the client architecture), deployment date, start / end time or *anytime*, GitHub release URL, notes for DevOps, and the developer's email; share `/deployments?new=1` as the link. |
| **User Management** | Several logins, each with one or more roles. Per-user **allow/deny overrides** for single permissions. **Environment restriction**: a user limited to STAGING + UAT cannot see PROD servers, credentials or deployments at all. Also: reset passwords, unlock accounts, reset 2FA, and view or revoke active sessions. |
| **Roles & Permissions** | Built-in roles plus custom roles, edited through a permission grid. |
| **Password Generator** | Runs in the browser using the Web Crypto CSPRNG. Options: length, character sets, excluded characters, avoid look-alike characters, and keyword (memorable) mode. Includes a strength meter and **Use password** to fill a credential form. Open it from the top-bar button, with Ctrl+Shift+G, or by **triple-clicking the key icon**. Generated passwords are never sent to the server. |
| **Audit Logs** | Records logins and failed logins, account lockouts, every create/update/delete (with field-level diffs), and every `PASSWORD_VIEWED` and `PASSWORD_COPIED`, along with IP and user agent. Filterable and exportable to CSV. |
| **Excel Import** | Imports the three existing sheets. Column headers are matched flexibly, every import can be dry-run first, and the real import is all-or-nothing. Templates can be downloaded. |
| **Settings** | Environments (with colours), tags (ABFRL, METRO, CC, GC, SNITCH, STYLE-UNION…) and server roles. SSL thresholds and monitoring integrations are under **Monitoring → Settings**. |
| **Forms & drafts** | Forms never close on an outside click or Esc. Each has **Save**, **Save as Draft** and **Cancel** at the top right; Cancel with unsaved changes asks *Discard / Save as Draft / Keep editing*. Drafts (servers, clients, credentials, domains, template wizard) are listed under **Drafts** in the top bar and can be resumed. They stay in this browser and never contain passwords. The browser warns before a refresh or tab close with unsaved changes. |
| **Profile** | Change your own password, enroll in TOTP 2FA (QR code), and pick a theme. Shows exactly which permissions you have. |
| **Themes** | Light, Dark or System (follows the OS). The switcher is in the top bar and on the login page. The default for new users comes from `DEFAULT_THEME`. |

## Permissions

"View Password" is a **separate permission** from "View". A user can browse credentials without ever being able to reveal one.

**Manager** (new in 3.0.0) is read-only on the inventory and reviews and approves deployment requests.
If a custom role called *Manager* already existed before the upgrade, it is left unchanged and the built-in role is
added as **Manager (built-in)**.

| Permission | Super Admin | Admin | DevOps | Developer | Auditor | Manager | Viewer |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Dashboard | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Credentials: view | ✓ | ✓ | ✓ | ✓ | ✓ | | |
| Credentials: **view password** | ✓ | ✓ | ✓ | | | | |
| Credentials: add / edit | ✓ | ✓ | ✓ | | | | |
| Credentials: delete / export | ✓ | ✓ | | | | | |
| Servers: view | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Servers: add / edit / delete | ✓ | ✓ | ✓ | | | | |
| Versions: view | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Versions: add / edit / delete | ✓ | ✓ | ✓ | | | | |
| Users: view | ✓ | ✓ | | | ✓ | | |
| Users: add / edit / delete | ✓ | ✓ | | | | | |
| Roles: manage | ✓ | | | | | | |
| Audit logs | ✓ | ✓ | | | ✓ | | |
| Settings / Import | ✓ | ✓ | DevOps: import | | | | |
| Monitoring: view (SSL, uptime, metrics) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Monitoring: recheck | ✓ | ✓ | ✓ | | | | |
| Monitoring: integrations & SSL thresholds | ✓ | ✓ | | | | | |
| Deployments: request (and follow own requests) | ✓ | ✓ | ✓ | ✓ | | | |
| Deployments: view all requests | ✓ | ✓ | ✓ | | ✓ | ✓ | |
| Deployments: approve / reject / send back | ✓ | ✓ | | | | ✓ | |
| Deployments: mark deployed / failed | ✓ | ✓ | | | | ✓ | |
| Deployment groups: manage | ✓ | ✓ | | | | | |
| Release groups: view | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Release groups: add / edit (same as Versions: edit) | ✓ | ✓ | ✓ | | | | |

Rules that are always enforced:

- Nobody can grant a role or permission they do not hold themselves.
- Only a Super Admin can modify another Super Admin.
- The last active Super Admin cannot be removed.
- Disabling a user ends all of their sessions immediately.

## Deploy

**Full step-by-step guide: [INSTALL.md](INSTALL.md)**. It covers every `.env` variable, the built-in `server-db` database or an existing PostgreSQL, ports, backups, troubleshooting, and how to move the portal to another server.

Quick version:

```bash
./scripts/init-env.sh                    # writes a complete .env: all passwords/keys generated, this server's IP filled in
docker compose up -d --build             # starts server-db (:5269), API (:8090), UI (:3006)
                                         # open http://<server-ip>:3006 and log in as admin with the printed password
```

The bundled `server-db` is PostgreSQL 18. An existing PostgreSQL must be **15 or newer**.

Everything that differs between servers lives in `.env`: this server's label, URL, bind IP and ports, plus the DB host, port, name, user, password and superuser password. Moving from one server to another is a matter of copying `.env`, editing a few lines, and restoring a backup (`scripts/backup.sh` / `scripts/restore.sh`).

### Credential storage (`VAULT_PROVIDER`)

| | `hashicorp` (recommended) | `local` |
|---|---|---|
| Where passwords live | Vault KV v2 at `secret/tagid-infra-manager/credentials/<id>` (versioned by Vault) | AES-256-GCM ciphertext in PostgreSQL, bound to the credential ID |
| Key | Vault token in `.env` (scope it with a policy limited to that path) | `CREDENTIAL_ENCRYPTION_KEY` in `.env` (generated by `init-env.sh`) |
| What PostgreSQL holds | Nothing secret | Ciphertext only, useless without the key |

Minimal Vault policy:

```hcl
path "secret/data/tagid-infra-manager/*"     { capabilities = ["create", "update", "read"] }
path "secret/metadata/tagid-infra-manager/*" { capabilities = ["delete"] }
```

**With `local`: if you lose `CREDENTIAL_ENCRYPTION_KEY`, you lose every stored password.** Back it up separately from the database dumps (sealed envelope or offline password manager), and never store the two together.

## Security controls

- Argon2id password hashing and a password policy (12+ characters, mixed character classes).
- Login lockout after 5 failures (15 min), per-IP login rate limits, and constant-time handling of unknown usernames.
- Optional TOTP 2FA, with the secret encrypted at rest.
- Server-side sessions stored hashed in the DB, sent as an `HttpOnly; SameSite=Strict` cookie (`Secure` too when served over HTTPS). 30 min idle timeout (enforced on both server and client) and a 12 h absolute limit. Sessions can be revoked.
- CSRF protection via a required custom header. Strict CSP, `X-Frame-Options: DENY`, `no-store` on API responses.
- Optional `TRUSTED_NETWORKS` CIDR allow-list. API docs are disabled in production.
- Passwords never appear in logs, audit entries, exports, list responses, or browser storage.
- Containers are read-only, run as non-root, with `cap_drop: ALL` and `no-new-privileges`. The DB network is `internal`.

**Your existing `tagid-postgres` currently publishes `0.0.0.0:5432`.** Bind it to `127.0.0.1` or a private IP, or firewall it, so PostgreSQL is not reachable from outside.

## Migrating the Excel sheets

1. Go to **Excel Import → Server Inventory**, upload the file, click **Validate**, fix any errors it reports, then click **Import**.
2. Do the same for **Password Management**. Credentials link to servers by name, and passwords are encrypted on import.
3. Do the same for **Installed versions** (versions sheet). On shared servers add a **Client** column so each row updates the right client's instance. Applications are created automatically and each row is recorded in the version history.
4. Spot-check the imported data, then **securely delete `Password.xlsx`** from shared drives and laptops. Keep the other two files as read-only reference copies.

Environment names are mapped automatically: `Production`/`PRD` become PROD, `Stage`/`STG` become STAGING, and `QA` becomes TEST. Numbers such as "4 Core" or "16 GB" are parsed into numeric values. Any column the importer does not recognise is listed in the result rather than silently dropped.

## Operations

```bash
./scripts/backup.sh                                       # pg_dump (custom format) to ./backups, 30-day retention
git pull && docker compose up -d --build                 # upgrade (migrations run automatically; see INSTALL.md 9b)
docker compose exec tagid-portal-backend alembic current # migration state
```

## Development

```bash
# Backend: needs a disposable PostgreSQL
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt pytest
export DB_HOST=127.0.0.1 DB_PORT=55432 DB_USER=postgres DB_PASSWORD=pw DB_NAME=tagid_dev APP_SECRET_KEY=$(openssl rand -hex 32) \
       VAULT_PROVIDER=local CREDENTIAL_ENCRYPTION_KEY=$(openssl rand -base64 32) APP_ENV=development COOKIE_SECURE=false
alembic upgrade head && pytest -q          # end-to-end tests: RBAC, env scoping, encryption, audit, lockout, 2FA, import,
                                           # and a 2.1.0 → 3.0.0 → 2.1.0 → 3.0.0 migration round trip (own scratch DB)
uvicorn app.main:app --port 8080 --reload  # API docs at /api/docs in development

# Frontend
cd frontend && npm install && npm run dev  # http://localhost:5173, proxies /api to :8080
```

Schema changes: edit `app/models.py`, then run `alembic revision --autogenerate -m "..."` and review the generated file.

## Roadmap (not built yet)

**Backup and Recovery integration** (planned; the backup and recovery fields of servers and clients are kept for it), automatic login on web logins (needs a browser extension), automatic server and Docker version discovery (a push agent that reuses the server-facts collector), password-expiry and stale-password alerts by email or Telegram, API tokens for CI to record deployments automatically (`POST /api/deployments/{id}/version`), SSO (OIDC), secret rotation workflows, and backup verification. The open phases are listed in [docs/PLAN.md](docs/PLAN.md).

---

Designed & developed by [Shivam Garud](https://shivam-garud.vercel.app/).
