# PROGRESS — WorkFlow MVP (as of 2026-12-30)

## Summary
- **Live:** https://workflow.tergym.com, reinstalled on 2026-12-30. One owner account, no demo data.
- **Done:** the six MVP features (Auth, Tasks, Recurring checklists, Manager dashboard,
  Notifications, Offline PWA + sync), the redesign, self-tasks, the nightly backup script, the
  calendar link, Join buttons for Zoom, Google Meet and Teams links, and setup codes on the
  manager's screen while SMS isn't connected.
- **Checks:** 552 tests and the 3 end-to-end tests pass. ruff is clean, no migrations are missing.
- **The big gap:** SMS is still in test mode. New staff can join, because their setup code is passed on
  by hand (ADR-27), but no reminders or overdue alerts go out.

## Redesign (2026-09-29, after Feature 6)
- Owner's decisions, recorded as ADR-19 (design system, Google Fonts, dark mode), ADR-20 (Lucide
  icons via `{% icon %}`) and ADR-21 (task board F1.6, people activity X.5, notification list F5.6).
- Every page restyled, the offline field app included. `/styleguide/` shows each component.
- New: `organisations.MemberActivity` (migration 0003, unsynced), `organisations/activity.py`,
  `notifications/inbox.py` + `/notifications/`, `tasks.services.board_columns`.
- 422 tests + 2 e2e pass; ruff clean; no missing migrations.
- Not yet reviewed by the owner.

## Demo and client work (2026-09-29 to 2026-10-02)
- **Public demo link:** `scripts/dev-env.sh` takes an optional `TUNNEL_HOST=<host>`, which adds the
  host to `ALLOWED_HOSTS` and sets `SITE_URL`, `CSRF_TRUSTED_ORIGINS` and
  `TRUST_PROXY_HEADERS=true`. Use it as `TUNNEL_HOST=<host> make dev` with a Cloudflare quick
  tunnel: `bin/cloudflared tunnel --url http://localhost:8000` (the binary is in `bin/`, not
  installed system-wide).
  - Quick-tunnel URLs expire and change on every restart. The API is sometimes slow, so
    retry if it times out.
  - Tested end to end: login and dashboard over the public URL.
  - **The tunnel is closed now.** It exposes a DEBUG server with demo PINs, so use it only for
    short, watched demos.
- **Client briefing deck** for the meeting with the client (how it works, strengths and
  weaknesses, pitch focus, 8-week pilot plan, six business decisions, next steps):
  https://claude.ai/artifact/XYER9Xn3zbJBamhoZ4ddaF
  - It's private: share it from its Share menu.
  - Placeholders to fill in: UGX costs, pricing, weeks before a pilot, dates, staff per pilot
    site.
- **Open with the client:**
  - The target market: he wrote "corporate", but the product is built for frontline/shift
    staff.
  - The hosting model (Q1/Q14): LAN machine or a VPS. A VPS needs an ADR, since §7 puts it out
    of MVP scope.
  - Who pays for SMS (Q3); pricing; pilot sites; ownership and roles.

## Production (reinstalled 2026-12-30)
- **Where:** `/home/workflow` on the Contabo VPS. DNS is in the Namecheap **hosting** account
  (cPanel, Zone Editor), not on the domain's Advanced DNS page.
- **How it runs:** Docker Compose for web, worker, beat, db and redis. The server's own Caddy
  handles HTTPS and forwards to 127.0.0.1:8000. `COMPOSE_FILE` in the server's `.env` turns on
  `deploy/docker-compose.host-proxy.yml`, which leaves WorkFlow's own Caddy out.
- **Shares the server with** a trading bot (forwardtest.tergym.com). Leave its Caddy entry alone.
- **To update it:** the folder is a copy, not a git checkout, so `git pull` doesn't work there. From
  this folder on the computer:
  ```bash
  git archive HEAD | ssh root@workflow.tergym.com 'tar -x -C /home/workflow'
  ssh root@workflow.tergym.com 'cd /home/workflow && docker compose build web && docker compose up -d --wait web worker beat'
  ```
  `REVISION` on the server says which commit is running. Update that too.
- **Accounts:** no demo logins. `deploy/create-owner.sh` makes the first owner on a new server.
- **Backups:** `docs/runbook-backup.md`.
- **History:** the October install, with its data, was removed from the server around 26 October. No
  backup of it existed. A second DNS record was also sending visitors to the Namecheap hosting.

## What's left
1. SMS through Africa's Talking, for reminders, overdue alerts and setup codes. Start without our
   own sender ID (Q15): their price list has it at UGX 250,000 a month on MTN, plus UGX 250,000 once
   on Airtel. Ask them first whether their default sender name works in Uganda.
2. Cross-organisation tests for the sync endpoints (`/api/sync/pull`, `push`, `photos`) in
   `tests/tenancy/`, which CLAUDE.md requires. They exist only in `tests/test_sync_*.py`.
3. Before real data: a legal check on data protection (NFR-S7).
4. The owner's review of Feature 6, the redesign, self-tasks, the calendar link and the Join
   buttons. The calendar link has not been tried in a real Google or Apple account yet.
5. The approved features, one at a time (ADR-24): email notifications, notification settings and the
   weekly team report.
6. Only if the owner wants it: creating Zoom meetings from WorkFlow (ADR-26). It needs an app in his
   Zoom account.
7. With the client: target market, pricing, pilot sites and who pays for SMS.
8. Small: on a 360 px phone the task page is 4 px too wide for people who can edit it, because "Edit
   or reassign" and "Cancel task" don't wrap.

## Key decisions (the details are in docs/03 ADRs and docs/04)
- **Conflicts: ADR-04, server-authoritative**, chosen over last-write-wins. Statuses only move
  forward. A completion after a cancel is flagged (T9). Comments and ticks are append-only.
  A second completion returns `already_done`.
- **Sync (ADR-03):**
  - One global `updated_seq` cursor.
  - The safe high-water mark is a **10 s lag**.
  - The phone does a full refresh every 6 h, and after any rejected mutation.
  - `reset` is sent only when the client's cursor is ahead of the server.
  - A new roster row brings its shift's work with it.
  - Push is idempotent through `OfflineSyncLog` (pk = `mutation_id`), written in the same savepoint as the change.
  - `retry` / `photo_not_uploaded` is not logged. The `photo_pending` field was removed (migration tasks/0003).
- **Photos:** `PUT /api/sync/photos/<uuid>` with the header `X-Photo-Parent: task:<id>|run:<id>`.
  Response 201 = new, 200 = same bytes, 409 = different bytes.
- **Service worker:** served by a Django view. Its version is a content hash of the precached files.
  Precached: shell, CSS, Alpine, Dexie, field JS. `/app/` is served from cache and refreshed in the background.
- **Logout** sends `Clear-Site-Data: "cache","storage"` (the Q7 default).
- **Client rules** (hard-won; docs/02 §4.3):
  - Dexie transaction scopes only queue writes, with no `await`.
  - The Dexie instance must not be stored on Alpine state (the Proxy breaks transactions).
  - `navigator.onLine` is not trusted; "online" means the last request reached the server.
- **Other decisions:**
  - Overdue is derived and never stored (ADR-17).
  - Host-agnostic configuration comes from env (ADR-18).
  - Tenancy fails closed through the scoped managers (ADR-05).

## Files that matter
- **Tenancy and permissions:** `organisations/{tenancy,middleware,permissions}.py`
- **State machines:** `tasks/transitions.py`, `checklists/runs.py`
- **Sync server:** `sync/{pull,push,views,serializers,exceptions}.py`
- **Field app:** `frontend/field/{db,sync,photo,app}.js`, `templates/field/app_shell.html`, `static/sw.js`, `workflow/views.py`
- **Photos and services:** `tasks/photos.py`, `tasks/services.py`
- **Calendar link and meeting links:** `tasks/calendar_link.py`, `tasks/calendar_views.py`, `tasks/meetings.py`
- **Checklist generator:** `checklists/generator.py`
- **Notifications:** `notifications/{scan,dispatch,services}.py`
- **Dashboard:** `dashboard/queries.py`
- **Tests:**
  - `tests/test_sync_{pull,push,photos}.py`
  - `tests/test_field_app.py`
  - `tests/e2e/test_field_app_offline.py`
  - `tests/tenancy/`

---

## SYSTEM STATE SUMMARY (paste into a new chat)

**Project:** WorkFlow. A multi-tenant task/checklist PWA for frontline SMB teams in Uganda
(patchy network, low-end Android). Repo root: `WORKFLOW/`. The spec is `docs/01-04` and
`CLAUDE.md`, which holds the rules: MVP scope only; never use `.unscoped` in views/serializers/sync;
never take an org id from input; a new endpoint needs a leak test in `tests/tenancy/`; only
`transitions.py` writes Task.status; only `runs.py` writes ChecklistRun.status; overdue is
derived; notifications go only through `get_backend()`; no hosts in code; i18n on all strings;
tap targets ≥44 px.

**Stack:**
- Backend: Python 3.12, Django 5.2, DRF (sync API only), PostgreSQL 16, Redis, Celery with Beat, Pillow.
- Frontend: HTMX with Alpine 3.14.8, Dexie 4.0.11 (vendored in `frontend/vendor`, pinned in VERSIONS), and the Tailwind v4 standalone CLI (no Node).
- SMS: Africa's Talking behind `NotificationBackend` (console backend in dev).
- Testing and lint: pytest-django, factory_boy, Playwright (Python; system Chrome via `--browser-channel chrome`), ruff (line length 100).
- Deployment: Docker Compose with Caddy (`tls {$CADDY_TLS}`) and Gunicorn, configured entirely from `.env`.

**Apps:** accounts, organisations (the tenancy core), tasks, checklists, notifications, dashboard,
sync. Settings are in `workflow/settings/{base,dev,prod}`.

**Code structure:**
- `organisations/tenancy.py`:
  - `current_org` ContextVar, `tenant_context(org)`.
  - `TenantScopedManager` raises `TenantNotSet` when no organisation is set.
  - `TenantModel` (UUID pk, organisation, timestamps, `objects`/`unscoped`).
  - `SyncedTenantModel` adds `updated_seq` (from a PG sequence via trigger) and `deleted_at`.
- `organisations/middleware.py`: sets `request.organisation` / `request.membership` and uses `timezone.override(org tz)`.
- `organisations/permissions.py`: `can(membership, action, obj)`, `location_scope(m)` (None = all, [] = mine, [ids]).
- Querysets:
  - `Task.objects.visible_to(m)`, `.mine(m)`, `.annotate_overdue()`.
  - ChecklistRun has the same three, plus `with_progress()`.
- `tasks/transitions.py`:
  - `apply(task, Action, actor, *, reason, note, device_time, trusted_time, time_untrusted, offline, photo_id, comment_id) -> Result(ok, code, message)`.
  - Actions: START, COMPLETE, FLAG, REJECT, RESOLVE_FLAG, CANCEL. Offline COMPLETE on done → `already_done`; on cancelled → T9.
- `checklists/runs.py`: `tick_item`, `skip_item`, `flag_run`, `resolve_run_flag`, `cancel_run`. The run finishes automatically.
- `checklists/generator.py`: generates runs 48 h ahead, idempotent through unique (rule, occurrence_start).
- `tasks/photos.py`: `store_task_photo(uploaded_by, upload, task|checklist_run, taken_at, link, photo_id)`. Re-encodes to ≤200 KB, strips EXIF, makes a thumbnail.
- `notifications`:
  - `scan` (every minute) creates Notification rows with a `dedupe_key`.
  - `dispatch` (every minute) applies quiet hours, the monthly SMS cap, opt-out, combining, lease and retry.
- `sync`:
  - `pull.build_pull(m, cursor, limit, now)` returns cursor, has_more, reset, changes{10 tables}, tombstones.
  - `push.parse` and `push.run_push`. Mutation kinds: task.start, task.complete, task.flag, run.item_tick, run.item_skip, comment.add, comment.delete. Result statuses: applied, duplicate, rejected, retry.
  - `views`: Me, Pull, Push, Photo; throttles 60/30/60 per minute.
  - `exceptions.api_exception_handler` returns `{code, detail}` bodies; 401 means not logged in.
- Field app (`/app/`, Alpine component `field`, hash routes `#/`, `#/task/<id>`, `#/run/<id>`, `#/shifts`, `#/me`, `#/problems`):
  - `db.js`: `WFDB.open(membershipId)` opens the local tables plus outbox, blobs, problems and meta.
  - `sync.js`: `WFSync.create({db, deviceId, version, onState})`. Methods: record, addPhoto, run, start. Each round uploads photos, then pushes, then pulls.
  - `photo.js`: compresses to about 200 KB.
- URLs: `/`, where staff go to `/app/` and others to `/dashboard/`. `/tasks/`, `/checklists/`, `/roster/`, `/org/`, `/calendar/`, `/ical/<token>.ics` (public), `/media/p/<id>[/t]`, `/sw.js`, `/manifest.json`, `/offline/`, `/api/sync/{me,pull,push,photos/<uuid>}`.

**Commands:**
- Dev (db and redis in Docker, Django runs natively): `make dev`, `make dev-seed`.
- Tests and lint: `make test-local`, `make e2e-local`, `make lint-local`.
- Full stack in Docker: `make up`, `make test`, `make lint`.
- Demo login (`make dev-seed`, never on the live site): staff `0700000004` / PIN `4444`, manager `0700000002` / PIN `2222`.
- Temporary public demo: `bin/cloudflared tunnel --url http://localhost:8000`, then `TUNNEL_HOST=<host> make dev`.

**Features done:**
1. Phone and PIN auth with lockout and rate limits, PIN setup/reset, invites, organisation switch.
2. Tasks: CRUD, assignment to a person, shift or location, state machine, proof photos, comments, roster.
3. Recurring checklists: templates, rules, generator, runs, ticks and skips.
4. Manager dashboard: counts by staff, shift and location, drill-downs, trend chart.
5. Notifications: SMS reminders and overdue alerts through Celery Beat, WhatsApp stub that falls back to SMS.
6. Offline PWA: service worker, Dexie outbox, sync API, online indicator and pending badge.
7. Redesign (ADR-19/20/21): design system and dark mode, Lucide icons, `/styleguide/`, task board,
   people activity cards, notification bell.
8. Self-tasks (F1.7, ADR-23): anyone can give themselves a task, once or repeating.
9. Nightly encrypted backups with a monthly restore test (ADR-25, `scripts/nightly-backup.sh`).
10. Calendar link (F1.8) and Join buttons for Zoom, Google Meet and Teams links (F1.9), both ADR-26.
11. Setup codes on the manager's screen while SMS isn't connected (X.2, ADR-27).

**Next:** see "What's left" above. No features are planned beyond ADR-24. Anything new has to be on
the MVP list; otherwise ask first.
