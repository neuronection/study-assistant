# Deployment

Study Assistant ships two ways: as a **desktop app** (pywebview over the built
SPA, covered in [desktop-packaging.md](desktop-packaging.md)) and as a
**self-hosted web service** served from one Docker stack (T1 on-prem / cloud
VM; the deployment contract). This page covers the web deployment: the
release-bundle installer, the standalone compose stack, nginx and TLS, the
data volume, environment variables, upgrades and backups. The Docker file map
is also summarized in `docker/README.md`.

## Server install from a release bundle

The supported server path — no source checkout, no build toolchain on the
host. Every GitHub release attaches a **source-free bundle**:
`study-compose-vX.Y.Z.tar.gz` + `manifest.json` (image pinned by digest) +
`SHA256SUMS`. The bundle carries `docker/` (compose files, nginx configs, env
example, entrypoint, `init-db.sh`, backup sidecar) +
`scripts/{install,update,backup,restore,lib-docker}.sh` + `installer.json`
(the product config). No source tree, no `.env`, no secrets.

Prerequisites: a Linux host (Ubuntu 22.04/24.04 reference) with **Docker +
Docker Compose v2**, ≥ 4 GB RAM, ~5 GB free disk, a non-root user in the
`docker` group. The installer never runs as root, never installs packages,
never overwrites an existing env file.

[Choose a download, clone the bootstrap or use manual Compose](installation.md). The release installer verifies the archive and configures the app on port 8091. Keep the server private until the first administrator registers.

Bootstrap flags: `--dir DIR`, `--ref vX.Y.Z` (pin an exact release),
`--dry-run` (resolve + verify + print the hand-off, write nothing), `--offline
study-compose-vX.Y.Z.tar.gz` (already-downloaded bundle, no network
download), and `--` to forward installer flags — e.g.
`-- --http-port 8091`. For a website download, use the [installer redirect](installation.md#website-download).

### Manual release bundle

Download the archive, `manifest.json` and `SHA256SUMS` from the [same release](https://github.com/neuronection/study-assistant/releases) into an empty directory. From that directory, verify the files with GNU sha256sum.

```bash
sha256sum --ignore-missing -c SHA256SUMS
```

Continue only if both the archive and `manifest.json` report `OK`. Substitute the release version in the filename and stop on any error.

```bash
mkdir ~/study-assistant
tar -xzf study-compose-vX.Y.Z.tar.gz -C ~/study-assistant
cp manifest.json ~/study-assistant/
cd ~/study-assistant
bash scripts/install.sh --bind 127.0.0.1
```

What `scripts/install.sh` does (see [docker/README.md](../../docker/README.md)
for the full flag table): generates the env file from the example with the
five per-instance secrets (`SA_DB_OWNER_PASSWORD`, `SA_DB_PASSWORD`,
`SA_SESSION_KEY`, `SA_REFRESH_KEY`, `SA_DATA_KEY` — `umask 077`, never
printed, never overwritten on a re-run) → pins `STUDY_IMAGE` from the release
manifest (the bootstrap forwards `--image app=<digest>`; priority: `--image
[KEY=]REF` > `--image-tag` > `$STUDY_IMAGE` > manifest > existing env) →
sets `HTTP_PORT` → pre-flights published ports → pulls → `up -d --no-build`
→ waits for `/api/v1/health` → prints the URL and the first-admin note. Exit
codes: `0` ok · `1` usage/prereq · `2` image pull · `3` compose config/start
or health · `4` port conflict.

Port plan: the bundle publishes one host port (`HTTP_PORT`, default 8091).
Multiple Neuronection stacks on one host get distinct ports
(`--http-port 8090/8091/8092` for health/study/career).

### Updating a bundle install

Use the saved release installer to check for updates. For a Git installation, run `bash scripts/bootstrap.sh` from the installer checkout instead.

Each upgrade extracts into `<install>.new`, preserves `.env`, the compose
override, certificates and backups, swaps only after verification, and keeps
the previous tree at `<install>.old`; `--rollback` swaps it back. The install
dir/port/version are recorded under
`${XDG_STATE_HOME:-~/.local/state}/neuronection/study/`.

```bash
bash ~/.local/share/neuronection/installers/study-bootstrap.sh
```

The bootstrap reads the installed `manifest.json`, prints current → latest,
and asks before upgrading (default **No**). Answer `y`, or pass `--upgrade`
to consent up front (scripts, cron, scheduled jobs):

```bash
bash ~/.local/share/neuronection/installers/study-bootstrap.sh --upgrade
```

Either path takes a backup first (`scripts/backup.sh`; skip with
`--no-backup`), stops if the backup fails, downloads and verifies the new
bundle, extracts it over the install directory (the env file is not in the
bundle, so secrets and settings survive), places the new `manifest.json`,
and runs the new release's `scripts/update.sh`: pin move, pull,
`up -d --no-build`, health wait. The previous pin is kept for rollback and
no data volume is removed. With no terminal the bootstrap never prompts — it
prints the `--upgrade` command and re-runs the current installer instead;
declining (or re-running while current) is the repair path.

Manual equivalent, if you prefer to stage the release yourself:

1. Read the release notes; take a backup (`scripts/backup.sh` — off-host
   targets via `SA_BACKUP_RCLONE_REMOTE` / `SA_BACKUP_S3_URI` /
   `SA_BACKUP_AZURE_URL`, encryption via `SA_BACKUP_AGE_RECIPIENT`).
2. Download the new release's bundle + `manifest.json` + `SHA256SUMS`.
3. Extract over the install directory — the env file is not in the bundle,
   so secrets and settings survive; copy the new `manifest.json` in.
4. `bash scripts/update.sh` — bumps `STUDY_IMAGE` to the new manifest
   digest, pulls, `up -d --no-build`, waits for `/api/v1/health`. No git,
   no rebuild: the previous image pin is kept (a comment in the env file +
   the printed rollback command) and no destructive data operation ever
   runs.

Rollback: `bash scripts/update.sh --image <previous pin>` (recorded in the
env file), and restore the pre-upgrade dump with `scripts/restore.sh --with-env` if
the release migrated the schema — pre-1.0 there is no downgrade path, so
keep the previous bundle and a backup before every update.

## The standalone stack

`docker/docker-compose.standalone.yml` is the canonical self-hosted stack:

- **backend** — one uvicorn process serving the `/api/v1` API, the `/ws`
  WebSocket and the built SPA, built by the multi-stage `docker/Dockerfile`
  (pnpm frontend bundle → uv-managed backend image). `entrypoint.sh serve`
  boots it with the **app DSN only** — it never runs migrations or DDL.
- **migrate** — the one-shot mode: role bootstrap (app role + grants +
  default privileges + `vector`/`pg_trgm`), Alembic, checkpoint schema — all
  as the owner role, then exit (the migration sequence, the credential policy).
- **nginx** — a reverse proxy in front of the backend, including the `/ws`
  upgrade and the `/ready` probe. `nginx.conf` is HTTP-only;
  `nginx-TLS.conf` is the TLS-terminating variant.

For a source build, [prepare the production environment](installation.md#manual-compose) before running this from the checkout root.

```bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml up -d --build
# → http://127.0.0.1:8091
```

> **Recreate nginx after an app image change.** `proxy_pass http://app:…` is
> resolved when nginx starts, so a rebuilt app can leave nginx on the old
> container IP (502). Run
> `docker compose --env-file .env -f docker/docker-compose.standalone.yml up -d --force-recreate nginx`
> after the app is up — or use `scripts/update.sh` / `scripts/install.sh`,
> which do it automatically.

Deploy a pre-built image instead of building by setting
`STUDY_IMAGE=ghcr.io/<owner>/<repo>:<tag>`.

### Cloud object storage (S3/Azure)

A cloud deployment adds the object-storage overlay to the prod (or
standalone) compose file:

```bash
docker compose -f docker/docker-compose.prod.yml \
               -f docker/docker-compose.cloud.yml up -d
```

Set `SA_CLOUD_PROFILE` (`aws` / `azure`) and
`SA_OBJECT_STORAGE_BACKEND` (`s3` / `azure_blob`) plus the provider values in
`.env`. Azure deployments should prefer managed identity; an
S3-compatible gateway (for example MinIO on Azure) uses
`SA_OBJECT_STORAGE_BACKEND=s3` under the azure profile. Leave
`SA_OBJECT_STORAGE_MAX_MB` unset so study's 200 MB host
upload cap applies; the compose files intentionally pass it as empty rather
than the contract's 100 MB default. The backup sidecar still dumps
PostgreSQL, but skips its `/data` tar under object storage (provider
durability owns the blobs). See
[storage.md](storage.md#cloud-deployment-checklist) for the cloud
deployment checklist and provider examples.

### Ops scripts

| Script | Purpose |
|---|---|
| `scripts/install.sh` | Release-bundle installer (see *Server install from a release bundle*): env + secrets + pin + port pre-flight + `up -d` + health-wait |
| `scripts/update.sh` | Release-bundle updater: bump the `STUDY_IMAGE` pin (previous pin kept), pull, `up -d --no-build`, health-wait |
| `scripts/run-docker.sh` | Source checkouts, first-time deploy: build, `up -d`, wait for healthy |
| `scripts/update-docker.sh` | Source checkouts, refresh an existing install: best-effort `git pull` → rebuild (or pull `STUDY_IMAGE`) → `up -d` → health-wait. `--no-pull` / `--no-wait` |
| `scripts/lib-docker.sh` | Shared helpers sourced by the scripts above |

All of them are idempotent and never touch the `data` volume except the
explicit `install.sh --reset`.

## Databases

Web/server mode runs **PostgreSQL 16** (`pgvector/pgvector` image, database
`neuronection_study`, owner + app roles — see `docker/README.md`): the `db` service
holds all structured state and the app connects through `SA_DATABASE_URL`
(or `SA_DB_NAME`/`SA_DB_USER`/`SA_DB_PASSWORD`/`SA_DB_HOST`/`SA_DB_PORT`).
Desktop mode keeps SQLite (`<data_dir>/study.sqlite3` +
`checkpoints.sqlite3`). Blobs, cache and backups stay under
`SA_DATA_DIR=/data` (named `data` volume). Migrations run in the one-shot
`migrate` service (owner role) and are verified on both dialects in CI.

### Two roles, two credentials (the credential policy)

| Role | Credential | Used by | Privileges |
|---|---|---|---|
| `neuronection_study_owner` | `SA_DB_OWNER_PASSWORD` (`SA_MIGRATIONS_DATABASE_URL`) | the one-shot `migrate` service, the backup sidecar (`pg_dump`) | DDL: schema, extensions, checkpoint tables, grants |
| `neuronection_study_app` | `SA_DB_PASSWORD` (`SA_DATABASE_URL`) | `app` (web), workers | DML only: SELECT/INSERT/UPDATE/DELETE |

The owner DSN **never appears in the `app` service's environment** — the
entrypoint refuses to serve when it does (a serving process that carries it
would silently regain DDL rights). Migrate mode resolves the the credential policy
tri-state:

- **split** — app URL + `SA_MIGRATIONS_DATABASE_URL` + `SA_DB_SPLIT=1`
  (the shipped compose shape): supported;
- **unsplit** — neither the migrations URL nor the marker: boots with a loud
  warning; **not managed-ready**;
- **broken** — `SA_DB_SPLIT=1` without a migrations URL: refuses to boot.

Every `migrate` run (as owner) bootstraps/syncs the app role: `CREATE ROLE`
if missing, `ALTER ROLE ... PASSWORD` when `SA_DB_PASSWORD` rotated, the
DML-only grants, `ALTER DEFAULT PRIVILEGES` (so future owner objects are
usable at runtime), and verification-or-creation of the `vector` /
`pg_trgm` extensions. Rotation recipe: change `SA_DB_PASSWORD`, then
`docker compose ... up -d` — migrate applies it before the app starts.

**0.13 is a one-way datastore break.** A PostgreSQL volume from 0.12.x cannot be
upgraded: the `migrate` service preflights `alembic_version` and exits with
guidance (`docker compose down -v` destroys the volume; or stay on 0.12.1). It
never drops data automatically. Desktop SQLite quarantines the old datastore and
shows a one-time notice (the family datastore-break policy).

Legacy installs adopt the current database names automatically: both deploy
scripts run `migrate_legacy_db_names()` (`scripts/lib-docker.sh`) before the
stack boots — a guarded, idempotent `ALTER DATABASE` / `ALTER ROLE` rename of
`neuro_*` databases and roles that no-ops on fresh or already-renamed
stacks. Manual recipes (dev DBs, demo) live in `docker/README.md` →
"Renaming `neuro_*` → `neuronection_*`".

## Managed readiness (the deployment contract §5 / the credential policy)

Study is the family's **managed-DB reference** (`databaseMode=managed`,
clinic profile). What a managed provider must give the provisioning seam:

- a provider admin (`azure_pg_admin` on Azure Flexible, `rds_superuser` on
  RDS) that **allow-lists and pre-creates the `vector` and `pg_trgm`
  extensions** — the product owner cannot `CREATE EXTENSION` there, and
  migrate verifies presence first (a missing, uncreatable extension fails
  loud with the allow-list note instead of a raw privilege error);
- a product owner role the migrations URL authenticates as, owning the
  schema; migrate creates the app role from it, grants DML-only, and sets
  `ALTER DEFAULT PRIVILEGES` so objects created by later migrations stay
  usable without a manual re-grant;
- the langgraph checkpoint schema is DDL too — it is provisioned **owner-side
  in `migrate`** (`app.ops.migrations`), never at web boot;
- the dimension-independent v1 vector tables (`vec_meta`, `chunk_vec_ids`)
  are pre-created owner-side as well, so the write path's `IF NOT EXISTS`
  statements become no-ops.

#### Vector store provisioning (v1 `chunk_vecs`)

`chunk_vecs` is dimension-qualified (`vector(<dim>)`, dim = your configured
embeddings model's output size), so migrate cannot guess it on a fresh
install. Under the split the app role cannot create it — the first
semantic-search ingest fails **typed** (`VectorProvisioningError`) with the
recipe instead of a raw privilege error:

```bash
docker compose exec db psql -U neuronection_study_owner -d neuronection_study -c "
CREATE TABLE IF NOT EXISTS chunk_vecs
  (rowid BIGINT PRIMARY KEY, chunk_embedding vector(1536));
CREATE INDEX IF NOT EXISTS ix_chunk_vecs_embedding
  ON chunk_vecs USING hnsw (chunk_embedding vector_cosine_ops);"
```

(Use your model's dimension — 1536 for `text-embedding-3-small`; the full
provisioning seam that resolves it from the configured model is the deployment contract
§3.3's remaining work.) Legacy installs that already wrote vectors are
unaffected; a later model/dim change follows the designed new-space handoff
(`VectorSpaceChangeRequired`, the vector provisioning rule).

`compose-selfhosted` remains **supported**, verified with v0.13.0 (see
`docs/deployment-tiers.json`); `managed-db` is best-effort until a manual
provider deployment closes it.

## Probes

- `GET /api/v1/health` — **liveness** (compose healthcheck): 200 unless the
  DB or required storage is down.
- `GET /ready` — **readiness** (ingress/load-balancer probe): 200 only when
  the DB is reachable **and stamped at this release's migration head**,
  required object storage answers, and boot (lifespan startup) completed.
  Soft signals — Redis (study has none: in-process schedulers), optional
  storage degradation — are reported but never flip the status. Not ready →
  **503** with a per-check breakdown. Negative tests:
  `backend/tests/test_ready_endpoint.py`.

## Environment

The compose files set `SA_DEBUG=0`, `SA_PORT=8000`, `SA_HOST=0.0.0.0`,
`SA_DATA_DIR=/data`, `SA_SPA_DIST=/app/frontend/dist`, the `SA_DATABASE_URL`
of the `db` service and the five guarded secrets (`SA_DB_OWNER_PASSWORD`,
`SA_DB_PASSWORD`, `SA_SESSION_KEY`, `SA_REFRESH_KEY`, `SA_DATA_KEY`) via a
`.env` with `:?` guards. Configuration is via
`SA_*` env vars (see `backend/app/core/config.py`); **there are no AI secrets in
the environment** — API keys are entered in the app and stored in the OS keyring
of the host running the backend. Root `.env` is the canonical live file
(contract v2); an older install that still keeps its live env at `docker/.env`
is migrated to `.env` by the next `--upgrade`.

`SA_DEFAULT_CONTENT_LANGUAGE` (optional; `auto` or a base tag such as `es`)
seeds the generated-content language for **new** profiles on a server
deployment. Existing profiles are never changed, desktop ignores it, and it is
not a forced runtime override. Invalid, unsupported or RTL values fail the
boot; changing it requires a restart and affects only profiles created after.

### Evidence selection and Find-theory gates

Plan 115 S1 W2 backs selection-only turns and explicit Find-theory with a
**volatile in-memory approval store** (`evidence_approvals` on `app.state`):
tokens live for 300 s (plus a 300 s tombstone), only token hashes are held,
and there is no approval table. Synthetic sentinel tests assert the raw token
is absent from tested SQLite DB/WAL/SHM files, backup export artifacts and app
logs, and from decoded PostgreSQL backup dumps plus logs on the PG-gated twin;
untested sinks (PostgreSQL on-disk/WAL internals, OS logs, swap/core, Desktop
`.bak`, browser storage, external copies, screenshots/clipboard) are listed in
[security.md](security.md). Pending payloads are
cleared at expiry by a bounded 1 s sweeper started/stopped with the app
lifespan and by every store operation (so idle processes still purge after
the TTL). It is deliberately **single-process**. The current topology (one
uvicorn process per instance) is supported; multi-worker deployments must
disable it:

```bash
SA_EVIDENCE_APPROVAL_STORE=disabled   # volatile (default) | disabled
SA_EVIDENCE_SELECTION_ENABLED=true    # false gates preview/fresh/approval sends
SA_EVIDENCE_THEORY_ENABLED=true       # false gates Find-theory
SA_SOURCE_CODE_ENABLED=false          # default false; code source format stays off
SA_SOURCE_NOTEBOOK_ENABLED=false      # default false; .ipynb source format stays off
```

When a gate is off, `POST /api/v1/evidence/preview` and fresh/theory/approval
sends answer 503 `feature_disabled`; legacy `continue` chat and manual
`/api/v1/evidence`, notes, cards and review stay fully functional. Backups
never contain approvals; restore clears the store before the DB swap and
again before returning, profile deletion clears that profile's entries, and
logout/logout-all plus user/account deletion or admin/user token invalidation
clear the user's entries. POSIX startup disables core dumps best-effort;
swap/OS-level capture (including hibernation/VM snapshots) remains an
operator concern and no erasure from swap is claimed. The bounded,
profile-scoped orphan-evidence sweep runs on the existing periodic source
scan-scheduler maintenance cycle (same seam as retrieval alerts, started and
stopped with the app lifespan; it is idempotent and deletes only unreferenced
`study_evidence` rows in 500-row batches per transaction, logging a fixed
content-free `evidence_sweep_failed` warning on failure). Active unexpired
trash snapshots protect their referenced evidence (embedded rows and legacy
link rows) until purge/expiry; trash snapshots retain embedded evidence rows
including quote/MAC for the 7-day TTL, and restore reuses or re-inserts them,
so sweep plus restore leaves no dangling links. `DELETE /api/v1/evidence/{id}`
removes one owned evidence row and its typed links (hidden 404 for malformed,
foreign or unknown ids; `Cache-Control: no-store`) but does not scrub existing
`deleted_items` snapshots (restoring a trashed owner can reinsert the embedded
evidence row), backups, unexpired in-memory approvals, independent copies in
chat markdown/note/card text/exports, or `operation_ledger` rows — replaying an
old create `client_operation_id` after delete/sweep returns 409 conflict, not a
false success. No erasure claim is made beyond the deleted evidence row and
links. `PATCH /api/v1/evidence/{id}/retention` downgrades one owned evidence
row (`excerpt` → `reference_only` → `redacted`) by clearing the stored quote,
quote MAC/key version and verification state (plus an explicit SQL `NULL`
locator for redacted, including legacy JSON-`null` rows) in place; upgrades
are 409 `retention_upgrade_forbidden`. Data-only migration
`0049_normalize_evidence_locator` backfills pre-existing JSON-`null` locators
to SQL NULL (no schema/DDL change). The clear applies only to active stored
fields, is irreversible by design, and does not erase independent copies,
exports, backups, existing trash snapshots or `operation_ledger` rows (no
broader erasure is claimed). Retention updates and note/card creates with
`client_operation_id` record keyed request MACs in `operation_ledger`
(`evidence.retention.update`, `note.create`, `card.create`) in the same
transaction as the resource/links, replay only on matching MAC to the current
owned result, return 409 `operation_conflict` on changed request bytes and
409 `operation_unavailable` on wrong result kind/missing/cross-profile
results, and fail closed 503 `evidence_unavailable` when key
storage/version is unavailable; legacy note/card creates without an operation
id write no ledger row. Note/card create validation 422 responses remain
legacy sanitized lists with request id, no echo and `Cache-Control: no-store`.
`GET /notes/{id}/evidence` and `GET /flashcards/{id}/evidence` are
profile-scoped, no-store provenance reads (hidden 404 for
malformed/foreign/unknown owners) sharing the 4 KiB quote-preview public link
shape and never exposing MAC fields.

### Stage selection flag, topology and ops runbook (plan 243 H1B)

Study's local stage-selection surface is **default off** and single-writer
app-process only. The durable `instance_settings.mcp_stage_enabled` row
(`"0"`/`"1"`) is the single source shared by the running app and the stdio MCP
child; `SA_MCP_STAGE_ENABLED` is only a one-time bootstrap seed when the row is
absent at boot (init-only; later env changes are logged content-free and
ignored). The app snapshots `(value, updated_at, generation)` at boot where
`generation` is the `instance_settings.mcp_stage_enabled_generation` row
incremented only by the migration trigger set on an actual value change
(SQLite `trg_mcp_stage_enabled_ins`/`trg_mcp_stage_enabled_upd`; PostgreSQL
`trg_mcp_stage_enabled`/`mcp_stage_enabled_generation_bump()`). Any live DB
change (including a value-only SQL update) bumps generation and fails closed on
snapshot mismatch until restart — there is no live toggle or off→on
resurrection. **There is no admin HTTP settings route or admin UI** in H1B.
Enabling or disabling is an owner-only ops/SQL action that requires a restart:

```bash
# 1. Stop the Study app (single process; the in-memory payload store is empty
#    afterwards). Never leave the child pointing at a stale app.
# 2. SQLite:
sqlite3 "$SA_DATA_DIR/study.sqlite3" \
  "UPDATE instance_settings SET value='1', updated_at=CURRENT_TIMESTAMP WHERE key='mcp_stage_enabled';"
#    PostgreSQL:
#    UPDATE instance_settings SET value='1', updated_at=now() WHERE key='mcp_stage_enabled';
#    Read the post-trigger generation row to record the flag state, then:
# 3. Start the Study app again.
```

Turning the flag off (and restarting) rejects `study.stage` pairing, omits
`study_stage_selection`/`stage_enabled=false` from the descriptor, makes stale
stage calls `forbidden_scope`, returns `503 feature_disabled` on native claim
routes, expires staged/claimed receipts `stage_disabled`, and clears payloads.
`SA_MCP_STAGE_ENABLED=false` in `.env.example` is a sample seed only; config
drift between the app DB and child env fails closed.

Topology and limits: payloads live only in the app process's volatile
`StageSelectionStore` (10-minute draft TTL even when claimed, 24 h DB tombstone,
per-binding 10/min, 20/profile, 128 global live, 8 MiB payload cap). They are
never written to SQLite/PostgreSQL, blobs, `SA_DATA_DIR`, logs or backup
archives; backups retain only non-content receipt metadata until restore purge.
The app must be running for staging: the stdio child forwards only
`study_stage_selection` over the authenticated product-local loopback
`POST /api/v1/local/mcp-stage` route (always mounted/extracted exact machine,
hidden 404/403 before auth on server/web, same-connection per-boot capability/
HMAC discovery handshake from a 0600 runtime file outside the data dir/backups).
If the app is not running, discovery is stale/missing, the listener was
replaced, proof fails or the connection closes, the child returns
`stage_unavailable` (“Open Study Assistant to stage a selection”) and never
falls back to disk/DB or sends its bearer token without proof. Multi-worker/
hosted deployments must leave stage off until a shared backup-excluded store
exists; app-process swap/core-dump memory (core dumps disabled best-effort only),
same-OS-user discovery trust and restart payload loss are accepted residuals.

Host/platform matrix:

| Host / platform | Behavior |
|---|---|
| `SA_HOST` exact `127.0.0.1` or `::1` | App writes the per-boot discovery file (desktop random loopback port and browser loopback mode use the actual bound loopback host/port). Linux validates `/proc/<pid>/stat` start-time and `/proc/<pid>/exe`; macOS uses the capability/HMAC/loopback fallback without process-identity validation (residual); Windows is unsupported v1 (no discovery; `stage_unavailable`). |
| `SA_HOST=localhost`, `0.0.0.0`, `::`, or a LAN host | No discovery is written; local stage returns hidden/`stage_unavailable`. `localhost` is not normalized to loopback for discovery. |
| Server/web (server identity mode) / unavailable topology | Pre-auth middleware returns hidden 404/403 before auth-kit (never 401); no local-loopback forwarding/discovery. |

On child startup, a restore-marker/epoch mismatch or missing epoch row
(`row is None`) with surviving artifacts raises `McpEpochNotReady` before any
DB epoch/marker/flag/receipt mutation and the child exits `epoch_unavailable`;
read/propose and stage are unavailable until the Study app boots/resets (the
app boot performs the flag-off reset/audit). Restore deletes receipts, clears
the volatile store before swap and on failure paths, forces
`mcp_stage_enabled="0"` (inserting the row when absent) immediately after
post-swap migrations and in every post-swap failure path, refreshes the
canonical UTC snapshot (descriptor/claim routes become disabled immediately),
and records one content-free `audit_events` row with
`action=mcp.stage.restore_reset`, `actor=system`,
`resource=mcp_stage_enabled`, `outcome=ok`, string details `reason`,
`receipts_deleted` and `payloads_cleared` computed from actual pre-mutation
state (restore commits the reset then records best-effort audit; boot/epoch
audit uses a savepoint so audit failure rolls back only the audit row and the
outer reset commits). Restore never auto-re-enables; the owner must re-enable
with a restart. Migration downgrade sets the flag off (inserting absent-row
`"0"`), drops the defined trigger set/function and deletes the generation row;
re-upgrade stays off until the owner re-enables. PostgreSQL-gated twins skip
locally without `SA_TEST_DATABASE_URL` (a local skip is not a pass; CI
`postgres-gated` is required).

### Source format flags, staged rollout and rollback

Code and notebook source projection ships dark: both format flags default
**false** and independently gate upload, accepted suffixes, source-sync
creation, reingest, in-flight ingest, `/source` reads and source
selection/anchor/chat-consume paths:

```bash
SA_SOURCE_CODE_ENABLED=false          # default false; code materials stay off
SA_SOURCE_NOTEBOOK_ENABLED=false      # default false; .ipynb stays off
```

While a format flag is false, its suffixes are omitted from
`GET /api/v1/materials/accepted`; upload and reingest return 503
`feature_disabled` before storing a blob/material/revision; source-sync skips
disabled files (explicit `ingest_file` refuses) without creating a
material/revision; an in-flight ingest job exits without extraction/chunks/FTS
and leaves `status=pending` (never `failed`, retryable after enablement);
`/source`, source-selection preview/manual/chat-approval and source anchors
return 503 `feature_disabled` after hidden ownership 404 resolution; existing
stored materials remain listed with the honest disabled UI state. Ownership is
resolved first so malformed/foreign ids remain hidden 404.

Staged enablement (plan 118 §10): (1) all lanes merged with flags false — done;
(2) the plan-115 §4 privacy + accessibility review witness is recorded in
[`STATUS.md`](../STATUS.md) with linked axe/keyboard/Playwright/leak-marker
evidence **and owner re-sign remains required before any flip**; (3) enable
`SA_SOURCE_CODE_ENABLED=true` for a stage, verify post-merge gates, then enable
`SA_SOURCE_NOTEBOOK_ENABLED=true`. Each flag independently gates its format;
existing materials, notes, review and readable excerpts remain available.
Rollback in order: disable the flag(s), downgrade the UI, then run
`alembic downgrade 0050_operation_ledger_expires_at` (drops the evidence
revision FK while keeping `ix_study_evidence_revision_id`, maps `code`/
`notebook` materials to `kind='txt'`/`status='missing'`, deletes source-kind
anchors before restoring narrowed CHECKs, drops anchor MAC columns, drops
`source_units` then `source_revisions`; v2 evidence rows/quotes stay readable
but v2 locators remain unresolved; no bulk reprocess). Back up before
downgrade; restore requires matching schema/version. Backups are full
SQLite/PostgreSQL snapshots plus blobs and include `source_revisions`,
`source_units` (source-only text), anchor MAC columns and existing evidence;
material trash snapshots include the same source tables and material/anchor-
linked evidence pins (source-bearing restores create a new material instead of
content-hash dedup; legacy snapshots without source rows accept loss with pins
NULL and a new lazy revision). The whole notebook original file (including
outputs/attachments) stays in blob storage/backups and export `blobs/` by
design; only projections hide outputs. PostgreSQL source migration/trash/backup
twins are module-gated on `SA_TEST_DATABASE_URL` and skip locally (a skip is
not a pass); CI `postgres-gated` is required evidence. Notebook parsing runs in
a bounded child process with process-grade isolation only (no kernel network
deny); see [security.md](security.md).

### Evidence ledger, MAC keys and trash operations

- **`operation_ledger` operational policy.** `operation_ledger` is lifecycle
  class `operational` (policy-pruned active data, not whole-system erasure):
  `expires_at` is NOT NULL with no server default and indexed by
  `ix_operation_ledger_expires_at`. Migration
  `0050_operation_ledger_expires_at` adds the column nullable, keyset-backfills
  pre-existing rows from `created_at + 7 days`, sets NOT NULL and creates the
  index; downgrade drops the index and column. All six write sites pass the
  configured window from `SA_EVIDENCE_LEDGER_RETENTION_DAYS` (1..90, default
  7; bounds validated at boot). The existing periodic source scan-scheduler
  cycle runs a bounded active-store purge (500-row batches, 20-batch cycle cap,
  deterministic `(expires_at, id)` order, expired rows only) and logs one
  content-free `ledger_sweep_failed error_type=<class>` warning on failure. An
  expired row replays unchanged until purged; after purge the same
  `client_operation_id` starts a fresh operation. Backups/exports are full
  snapshots and can retain ledger rows past `expires_at`; restoring a backup
  does not trigger an immediate purge, so restored expired rows replay until
  the next scheduled sweep prunes them. Trash snapshots embed `study_evidence`
  rows (including quote/MAC copies), not ledger rows. Upgrade/rollback:
  deploy code and `alembic upgrade head` together (old code omits NOT NULL
  `expires_at`); to roll back, stop the app, run
  `alembic downgrade 0049_normalize_evidence_locator`, then start prior code.
  Downgrade loses expiry metadata; rows already purged are not restored, and
  restoring a backup requires matching schema/version. MAC keys are untouched.
- **MAC key rotation and rollback.** Configure
  `SA_EVIDENCE_MAC_ACTIVE_VERSION` (default `v1`) and
  `SA_EVIDENCE_MAC_PREVIOUS_VERSIONS` (comma-separated). Invalid configuration
  (malformed, duplicate, or active repeated in previous) fails boot. Keep old
  versions readable until the three active census queries in
  [security.md](security.md#rotating-evidence-mac-keys-plan-116) (ledger,
  evidence and active trash payloads) all return zero **and** the trash (7-day)
  / backup-retention / external-restore horizons have aged out, or the operator
  explicitly accepts fail-closed replay and stale approvals for restored old
  rows. Active trash snapshots embed `quote_mac`/`mac_key_version` until
  7-day TTL/purge or restore, and backup snapshots can resurrect old version
  references. Rolling configuration back to an older ring while newer-version
  rows exist fails closed (503 `evidence_unavailable` replay, quote
  verification false); keep the newer version in the readable previous list
  during config rollback.
- **Trash locks, deadline, grace and the 503 boundary.** On PostgreSQL the app
  role is DML-only (`neuronection_study_app`); the sweep and every trash
  snapshot/persist/restore/node-restore writer acquire the same
  transaction-scoped advisory lock (`pg_advisory_xact_lock`, two fixed keys)
  first — advisory xact locks need no table-owner or DDL privilege, so no new
  grant or migration is required. Each call re-acquires the lock and applies
  `SET LOCAL lock_timeout` unconditionally (2 s sweep wait, 5 s writer wait);
  no session marker persists across transactions. The sweep holds the lock
  under a 15 s elapsed deadline applied as remaining `statement_timeout` per
  statement plus a 20-batch secondary cap (≤10,000 candidate rows/cycle);
  lock/statement timeouts (`55P03`/`57014`) and SQLite `database is locked`
  roll back with zero committed deletions and surface as `TrashLockTimeout`
  (content-free `evidence_sweep_failed` warning, scheduler continues). Trash
  writers map the same driver failures to `TrashBusyError` and the app-level
  fixed retryable 503 `trash_busy` (`code`, `message`, optional `request_id`,
  `Cache-Control: no-store`, no ids/db detail); restore routes roll back and
  delete routes rely on the session-context rollback so a busy delete leaves
  the row intact. SQLite has no PostgreSQL local lock/statement timeout; it
  serializes through the database write lock and its bounded 30 s
  `PRAGMA busy_timeout`, with the same 503/`TrashLockTimeout` mapping
  (contention tests use a shortened timeout). Listing, expiry purge and
  single-item purge take no lock because they only reduce snapshot protection.
  Standalone unreferenced evidence is retained for the explicit 1-hour grace
  window (`EVIDENCE_STANDALONE_GRACE_SECONDS = 3600`) before the sweep deletes
  it; linked or trash-protected rows are never deleted. Collection enforces the
  10,000 per-snapshot scan cap plus a 50,000 cumulative per-profile per-sweep
  evidence-row budget keyed by `item_profile` (raised content-free before the
  protected set is updated or any delete runs). A profile-scoped sweep raises
  before any delete; the scheduled global sweep isolates an unreadable or
  over-budget profile, leaves that profile's evidence intact for the cycle,
  sweeps other profiles, and logs one content-free
  `evidence_sweep_failed error_type=TrashSnapshotUnreadable` warning. Valid
  node snapshots and legacy pre-embedding snapshots without `evidence_rows` do
  not abort.
- **Operator remediation for malformed or over-budget active snapshots.** A
  malformed or oversized evidence-bearing active trash snapshot (bad
  `tables`/`evidence_rows` shape, non-dict or malformed link/embedded row, wrong
  profile, invalid UUID, exceeding the 10,000-row per-snapshot evidence scan
  cap, or a profile whose active snapshots together exceed the 50,000
  cumulative per-profile per-sweep scan budget) fails closed for its profile
  until that snapshot is repaired, purged or expires. The cumulative counter is
  keyed by `item_profile` and fresh per sweep cycle, so profiles never consume
  each other's budget; a profile-scoped sweep raises before any delete, and the
  global sweep isolates the affected profile with one content-free warning and
  zero cross-profile over-deletion. Inspect, restore or purge the offending
  snapshot through the existing trash paths (or let its 7-day TTL expire) to
  reduce the profile's cumulative scan count, then confirm the next sweep
  succeeds. Logs carry only the exception class, never ids or payloads; do not
  weaken scanning to a partial pass. Monitor the warning/backlog: a large but
  valid profile can still consume the shared 15 s cycle budget and delay
  deletion for other profiles (safe retention, never over-deletion).
- **Verification limits.** PostgreSQL-specific lock/timeout/deadline, DML-only
  role, migration `0050`, backup/restore, MAC previous-version replay/restore
  and sentinel-dump tests skip locally when `SA_TEST_DATABASE_URL` is unset; a
  local skip is not a PostgreSQL pass. Plan 117 adds service-level PG twins for
  MAC previous-version replay, trash-snapshot restore MAC verification, the
  15 s elapsed-deadline sweep loop and backup-restore MAC replay alongside the
  existing SQLite suites; the CI `postgres-gated` job with disposable
  PostgreSQL 16+pgvector (and `pg_restore` for the sentinel twin) is required
  evidence before relying on those claims. See [testing.md](testing.md) for the
  temporary DML-role fixture and skip gates.

## TLS

The default `nginx.conf` is HTTP-only — use it only on loopback or behind a
VPN. For internet-facing deployments:

1. Copy `docker/docker-compose.override.example.yml` to
   `docker/docker-compose.override.yml`, uncomment the TLS ports/volumes there,
   and mount `nginx-TLS.conf` over `nginx.conf` (the scripts merge the override
   automatically; do not edit the bundled `docker-compose.standalone.yml` — an
   upgrade replaces it).
2. Provide certs at `docker/certs/fullchain.pem` + `privkey.pem` (certbot
   webroot renewals answer on port 80 via `/.well-known/acme-challenge/`).
3. Set `SERVER_NAME` in the conf to your domain.

The TLS variant sends HSTS. For why this matters beyond transport security — install, share target, microphone and Media Session all need a secure context — see [tls-and-secure-context.md](tls-and-secure-context.md).

### Cookie `Secure` is derived, never static (the deployment contract §9)

`SA_COOKIE_SECURE` is **derived from the public scheme** — declare where
public traffic terminates and the app derives the flag:

```bash
# public https:// (nginx-TLS or BYO proxy):
SA_PUBLIC_URL=https://study.example.com
# LAN/VPN plain HTTP — login keeps working (Secure would break it):
SA_PUBLIC_URL=http://192.0.2.10
# TLS terminates on another host's proxy (cloud LB):
SA_TLS=1
```

An explicit `SA_COOKIE_SECURE=true|false` still wins (rare; for unusual
setups). The compose files pass these through empty and never hard-code a
value, so LAN/VPN logins over HTTP cannot be locked out by a forgotten
flag. `SA_TRUSTED_PROXY_COUNT` (default 1 behind the shipped nginx, 0 on
the prod flavor's direct bind) says how many rightmost `X-Forwarded-For`
hops to believe for rate limiting and client IP. Proxy limits: nginx
read/send 300 s for AI/SSE, 3600 s for `/ws`; if you front study with
Cloudflare, its ~100 s proxy timeout applies to SSE streams.

## Backups

**Backup is a service, not a ritual** (deployment.md; the backup policy): the
`backup` sidecar (`--profile backup`) writes scheduled `pg_dump -Fc` files
into `docker/backups/`, and `scripts/backup.sh` / `scripts/restore.sh`
take/restore full snapshots (database dump + `data` volume). The app's own
`BackupScheduler` additionally writes validated archives into
`<SA_DATA_DIR>/backups/` (see [jobs.md](jobs.md)):

```bash
docker run --rm -v study-assistant_data:/data -v "$PWD":/backup \
  alpine tar czf /backup/study-data.tgz -C /data .
```

In-app restore (upload or stored-by-name) is available from Settings → Data.

PostgreSQL restore pre-validates every provider/user credential reference from
the archive **before any live database change** by reading the dump locally
with `pg_restore --data-only` and checking the host keyring — it needs no
database connection, no scratch database and no `CREATEDB` privilege, so the
DML-only app role can fail closed (422) while the live database remains
untouched. Before touching blobs/markers or running `pg_restore`, the restore
also verifies the connection has database-owner/superuser DDL privilege and
returns 503 (live database still untouched) when it does not. The actual live
restore (`pg_restore --clean --if-exists`) drops and recreates database objects
and therefore needs DDL/owner privileges. Under the split deployment
(`SA_DB_SPLIT=1`, DML-only app role) the in-app restore cannot perform those
DDL steps and is not a supported maintenance path; use `scripts/restore.sh`
with the owner credential/runbook, or restore through an explicitly configured
privileged operator/migration path. Never place the owner DSN in the serving
app's environment. SQLite keeps its copy-and-swap restore with pre-swap
provider validation.

### Off-host upload + run ledger (the backup policy)

A T1 backup must leave the host. `scripts/backup.sh` uploads the finished
archive to every configured target (rclone / aws s3 / azcopy) and — when the
destination is shared — encrypts it first:

The pre-upgrade snapshot taken by the bootstrap includes `.env` (mode 600),
so a restore keeps the data keys and the DB password. The first upgrade is a
caveat: it takes its snapshot with the *installed* release's `backup.sh`, so a
release that predates the env-in-archive change may not include `.env` — take a
manual backup (`scripts/backup.sh`) or verify the archive before relying on it.
Snapshots from this release do. It is local and unencrypted
by default; set `SA_BACKUP_AGE_RECIPIENT` (keep the age private key off-host) to
encrypt it. A configured off-host target requires encryption.
Set `BACKUP_KEEP=N` to prune older local archives after a successful run
(remote copies are never pruned).
New installs write snapshots to `${XDG_DATA_HOME:-~/.local/share}/neuronection/study/backups`;
an existing `<install>/backups` is kept. `BACKUP_DIR` overrides either.

```bash
SA_BACKUP_RCLONE_REMOTE=myremote:study-backups   # rclone copy
SA_BACKUP_S3_URI=s3://my-bucket/study            # aws s3 cp
SA_BACKUP_AZURE_URL=https://acct.blob.core.windows.net/cont/study?<sas>  # azcopy copy
SA_BACKUP_AGE_RECIPIENT=age1...                  # age-encrypt before upload
```

`SA_BACKUP_AGE_RECIPIENT` (family alias `BACKUP_AGE_RECIPIENT`) seals the
archive with your age public key — only the `.age` file leaves the host, and
`scripts/restore.sh` decrypts it with the operator's age identity; keep the
private key offline, never on the server.

Every run appends one JSONL row to `backups/backup_runs.jsonl`
(`run_at`, `archive`, `bytes`, `sha256`, `uploaded_to`, `status`):
`uploaded`, `local-only` (no target configured — on T1 that is a DR gap,
not a success) or `upload-failed` (the script exits non-zero). Alert on
staleness: a row older than 2× the backup interval means the service
stopped, and `backup_runs.jsonl` is the thing that tells you.

### Restore drill

Rehearse the drill before you need it (the backup policy):

1. **Throwaway target first.** Restore into a scratch database + volume,
   never over the live stack while it serves: bring a temp project up (or
   `pg_restore` into `study_drill` on the same server).
2. `scripts/restore.sh <archive> --yes` restores the DB (as owner), then
   **re-grants the app role** its DML-only set (the dump carries ownership,
   not runtime grants) and unpacks the data volume.
3. **Verify named counts + a known record**: e.g. `SELECT count(*) FROM
   courses`, plus one known row (a course title or a blob sha) compared
   against the source. A restore that satisfies neither is failed.
4. Record the drill in `backup_runs.jsonl`-adjacent notes (or your
   runbook) with date, archive, and the verified record.

## Bare metal / webapp mode

Without Docker you can serve the built SPA from the backend directly:

```bash
pnpm webapp          # build SPA + serve + open browser
```

Set `SA_HOST`/`SA_PORT` and run `python -m studyassistant web` for a headless
server. The desktop app remains the default local mode.

## Docker CLI cheat sheet

```bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml exec app bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml logs -f app
docker compose --env-file .env -f docker/docker-compose.standalone.yml exec db \
    psql -U neuronection_study_owner -d neuronection_study
```

Changes to `docker/`, the ops scripts or the dev entrypoints must update this
page, `docker/README.md`, the README quick-start and `docs/STATUS.md` in the
same commit.
