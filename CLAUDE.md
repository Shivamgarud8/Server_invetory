# TagID CloudOps (formerly TagID Infra Manager) — Agent Guide

3.0.0 = Phases 1–5 + grey theme. 3.0.1 = UI clean-up (icons, safe forms with drafts, servers by role, template
wizard, credential kinds + SSH helper, Monitoring tabs). 3.1.0 = deployment requests by email (one thread per
request, approver in CC, replies via IMAP). 3.2.0 = the developers' short request form (fields of the old Google form).
Phases 6–8 are open. Spec: `docs/SPEC.md` (§1–§24). Plan + checklist: `docs/PLAN.md`. Do one phase per session.

## Stack
- Backend: Python 3.12, FastAPI 0.115, SQLAlchemy 2.0 (sync, `Session`), Alembic, psycopg 3, Pydantic 2, httpx
- Frontend: React 18 + TypeScript + Vite 5, react-router 6, @xyflow/react (diagrams), html-to-image (export), recharts (charts). No UI kit; plain CSS in `frontend/src/styles.css`
- DB: PostgreSQL 18 (`server-db` container on :5269, or external via `DB_*`; external needs 15+: 0005 uses
  `UNIQUE NULLS NOT DISTINCT`, the uptime chart uses `date_bin`)
- Secrets: HashiCorp Vault KV v2 or local AES-256-GCM (`VAULT_PROVIDER`)
- Docker Compose: UI :3006 (nginx, proxies /api) → API :8090 → DB; `tagid-portal-scheduler` = background worker

## Structure
```
backend/app/
  main.py          app, middleware (CSRF header, CSP, trusted networks), router registration
  models.py        ALL ORM models (single file)       schemas.py  ALL Pydantic schemas (single file)
  routers/*.py     one file per module; logic lives in routers (no service/CRUD layer)
  permissions.py   permission CATALOG, built-in roles, seed data
  deps.py          get_db, current principal, require("module.action"), environment scoping
  audit.py         audit(db, action, entity...) + diff(before, after)
  security.py      argon2, sessions, TOTP, encryption       health.py  TCP/HTTPS reachability checks
  monitoring.py    domain SSL + uptime checks, downtime events, history pruning
  integrations.py  Prometheus (allow-listed PromQL) / Grafana / Uptime Kuma; settings in app_settings
  architecture.py  relation-based diagram graph
  scheduler.py     worker loop (advisory lock): email reports, checks, daily snapshots
  reports.py backup.py config.py db.py preflight.py secrets_init.py netutil.py
  deploy_mail.py   deployment-request email thread (SMTP via reports) + IMAP reply ingestion; settings in app_settings
backend/alembic/versions/   0001 … 0008 (each has downgrade(); 0003's downgrade keeps application_versions.client_id
                            so instances keep their client and upgrade can run again)
backend/tests/              end-to-end pytest against a real PostgreSQL; test_v3_fix_upgrade.py runs 0002 ↔ head
                            in its own scratch database (needs CREATEDB)
frontend/src/  main.tsx (routes + Guard perm) · components/Layout.tsx (sidebar) · pages/*.tsx · lib/api.ts, types.ts, auth.tsx
               components/monitoring.tsx (badges, links) · TimeChart.tsx (recharts, lazy-loaded)
               components/form.tsx (FormModal: Save / Save as Draft / Cancel, drafts in localStorage without secrets)
scripts/       init-env.sh, backup.sh, restore.sh, setup-db.sh
               tagid-ssh/ (one-click SSH helper for the user's own PC; redeems a one-time token)
```

## Commands
```bash
# backend (disposable DB only — never a real one)
cd backend && pip install -r requirements.txt pytest
export DB_HOST=127.0.0.1 DB_PORT=55432 DB_USER=postgres DB_PASSWORD=pw DB_NAME=tagid_dev \
  APP_SECRET_KEY=$(openssl rand -hex 32) VAULT_PROVIDER=local \
  CREDENTIAL_ENCRYPTION_KEY=$(openssl rand -base64 32) APP_ENV=development COOKIE_SECURE=false
alembic upgrade head && pytest -q
alembic downgrade -1 && alembic upgrade head      # every new migration must survive this
uvicorn app.main:app --port 8080 --reload
# frontend
cd frontend && npm install && npm run dev          # :5173, proxies /api → :8080
npm run build                                      # tsc -b + vite build: must pass
```

## Rules
1. Never break existing features or endpoints. Extend; don't rename routes or columns that are in use.
2. Migrations: one new file per phase, `down_revision` = current head, additive, with a working `downgrade()`.
   Backfill existing data (e.g. `servers.role` → `server_roles`) inside the migration. Upgrade → downgrade → upgrade
   must work on data, not only on an empty DB: extend `tests/test_v3_fix_upgrade.py` for new data moves.
3. Every new endpoint uses `require("<module>.<action>")`; add new codes to `permissions.CATALOG` and
   the built-in roles. Respect environment scoping (`deps.py`) and client scoping once it exists.
4. Every create/update/delete calls `audit(...)` with `diff(before, after)`. Never put secrets in audit, logs,
   list responses, exports or the browser's storage.
5. No fake or sample data in graphs/dashboards. If a data source isn't configured, show "not configured".
6. Outbound calls (Prometheus, Grafana, Uptime Kuma, GitHub, SMTP) go through httpx with timeouts; their
   URLs/tokens live in settings (`app_settings`, tokens encrypted).
7. The portal never executes commands on real servers and never runs deployments. It records them: people deploy
   outside the portal (CI, Portainer, by hand), then mark the request deployed (versions update) or failed.
8. Status colors: green = ok, yellow = warning, red = critical, grey = unknown/not checked.
9. Keep `models.py`/`schemas.py` single files; append new classes in a section per module.
10. Update `docs/PLAN.md` checkboxes and README module table when a phase lands. No production deploys.
