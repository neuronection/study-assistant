# Study Assistant - Docker Utilities & Cheat Sheet

This directory contains the Docker configuration files for Study Assistant.
It mirrors Health and Career Assistant's docker layout (family standard,
deployment.md): the **web stack runs PostgreSQL 16** (pgvector) —
desktop installs keep SQLite (`<data_dir>/study.sqlite3`), that convention
does not apply here.

For development on the host see `docs/` and `scripts/run-dev.sh`.

## File map

| File | Purpose |
|---|---|
| `docker-compose.dev-db.yml` | Dev infrastructure only: Postgres :5434 (`neuronection_study` + `neuronection_study_test`) for host-based development and tests (`scripts/run-dev.sh`). |
| `docker-compose.prod.yml` | Production services (db + app + backup). Proxy handled externally or via the standalone flavor. App bound to `127.0.0.1:${SA_PORT:-8200}`. Supports `STUDY_IMAGE` to deploy pre-built GHCR images. |
| `docker-compose.standalone.yml` | Canonical self-hosted single-host stack: **db + app + nginx + backup** (TLS-ready). |
| `docker-compose.demo.yml` | Demo flavor (S8): isolated compose project/network, `neuronection_study_demo`, synthetic-only data seeded by `scripts/seed-demo.py`, SPA badged "Demo — synthetic data". Never production. |
| `Dockerfile` | Multi-stage: pnpm frontend bundle → single uvicorn image serving API + SPA. Fetches the family auth-kit (git-SHA pin in the root `pyproject.toml`/`uv.lock`) via git during `uv sync`. |
| `entrypoint.sh` | Demo guard → waits for the DB → `serve` boots uvicorn (app DSN only; refuses the owner DSN) / `migrate` runs the one-shot owner-role provisioning + Alembic (`app.ops.migrations`). |
| `init-db.sh` | First-boot Postgres bootstrap: family roles (distinct passwords, the credential policy) + optional `neuronection_study_test` (mounted into `/docker-entrypoint-initdb.d`). |
| `nginx.conf` | HTTP-only reverse proxy incl. the `/ws` WebSocket endpoint (loopback / VPN). |
| `nginx-TLS.conf` | TLS-terminating variant (certbot webroot ACME + HSTS). |
| `.env.production.example` | Template for `.env` (the five guarded secrets: `SA_DB_OWNER_PASSWORD` + `SA_DB_PASSWORD`, the credential policy, plus the `SA_SESSION_KEY` / `SA_REFRESH_KEY` / `SA_DATA_KEY` key family — identity-auth §8). |

Ops scripts (repo `scripts/`): `install.sh` / `update.sh` (release-bundle
installer/updater — see below), `run-docker.sh` (first deploy from a source
checkout), `update-docker.sh` (source-checkout refresh), `lib-docker.sh`
(shared helpers), `backup.sh` / `restore.sh` (instance backup + restore, see
the restore drill below).

## Cloud object storage

A cloud profile (AWS S3, Azure Blob, or an S3-compatible gateway) uses the
object-storage overlay on top of the prod/standalone stack:

```bash
docker compose -f docker/docker-compose.prod.yml \
               -f docker/docker-compose.cloud.yml up -d
```

Put the provider values in `.env` (`SA_CLOUD_PROFILE`,
`SA_OBJECT_STORAGE_BACKEND`, bucket/container, region/endpoint, credentials
or identity, prefix). See `docs/dev/storage.md` for the full copy-paste
AWS/Azure blocks and the cloud deployment checklist; do not duplicate those
values here.

## Databases & roles

Web mode runs **PostgreSQL 16** (`pgvector/pgvector` — embeddings use pgvector).
Naming and env vars follow deployment.md:

| Item | Value |
|---|---|
| Database | `neuronection_study` (test: `neuronection_study_test`) |
| Roles | `neuronection_study_owner` (owns schema, runs migrations/DDL) + `neuronection_study_app` (runtime, CONNECT + DML only — never DDL) |
| Env vars | `SA_DB_NAME`, `SA_DB_USER`, `SA_DB_PASSWORD` (app role), `SA_DB_OWNER_PASSWORD` (owner role), `SA_DATABASE_URL` (**URL wins** when set); `SA_DB_HOST`/`SA_DB_PORT` for the non-URL form |

**Two roles, two credentials (the credential policy).** `docker/init-db.sh` creates both
roles on first boot of the data volume — each with its **own** password —
and grants the app role DML-only privileges (plus `ALTER DEFAULT
PRIVILEGES` so tables the owner creates during migrations are covered
automatically). `SA_MIGRATIONS_DATABASE_URL` (the owner DSN) is injected
**only into the one-shot `migrate` service**; the `app` service carries the
app DSN alone and `entrypoint.sh serve` refuses to boot if it ever sees the
owner DSN. Every `migrate` run bootstraps/syncs the app role (create,
password rotation, grants, default privileges, `vector`/`pg_trgm`
verification) as the owner — so rotating `SA_DB_PASSWORD` is: change it,
`docker compose up -d`. Consequence: a leaked app container cannot alter
the schema, create extensions or drop tables.

### Renaming `neuro_*` → `neuronection_*` (datastore rename, 2026-09-30)

The family datastore prefix was spelled out:
databases `neuronection_study` (+ `neuronection_study_test` /
`neuronection_study_demo`), roles `neuronection_study_owner` /
`neuronection_study_app`. **Existing installations migrate automatically**
(guarded, one-time, no-op when the names already match):

- `scripts/run-docker.sh` (first deploy) and `scripts/update-docker.sh`
  (refresh) run `migrate_legacy_db_names()` from `scripts/lib-docker.sh`
  before the stack boots: start the `db` service, probe-connect as the
  legacy bootstrap role (`neuronection_study_owner` → `neuro_study_owner` →
  `admin`), then rename a legacy `neuro_study` database (and
  `neuro_study_test` / `neuro_study_demo` if they live in the same server)
  plus the `neuro_study_owner` / `neuro_study_app` roles.
- Every rename is guarded: a database or role is renamed only when the old
  name exists **and** the new one is absent; if both exist, the script
  aborts with instructions instead of guessing (dump/restore or drop).
- A pending rename stops the stack first — `ALTER DATABASE` needs every
  client off the database and `stop` also cuts the backup sidecar's
  `pg_dump` tick — then starts `db` again for the rename; the calling
  script brings the rest straight back up.
- PostgreSQL refuses to rename the session's own user, so the owner role is
  renamed through a throwaway `sa_db_migrator` superuser (created, used and
  dropped in the same step) — you'll see it in the log.
- **Dev databases are disposable:** the dev-db flavor
  (`docker-compose.dev-db.yml`) is recreated by
  `docker compose -f docker/docker-compose.dev-db.yml down -v` followed by
  `up -d` (that is study's `reset` — `./scripts/run-dev.sh --reset` prints
  the same command for web mode). The new bootstrap user/password only take
  effect on a fresh volume.
- **Demo: rename or re-seed.** The demo stack runs its own `db` volume: run
  the manual recipe below with `-f docker/docker-compose.demo.yml` to keep
  the seeded workspace, or wipe it — `docker compose -f
  docker/docker-compose.demo.yml --profile reset down -v` then `up -d
  --build` re-seeds the synthetic demo from scratch (demo data is
  disposable).

Manual equivalent (run from the repo root; `.env` must hold
`SA_DB_PASSWORD`):

```bash
docker compose --env-file .env -f docker/docker-compose.standalone.yml up -d db
C="docker compose --env-file .env -f docker/docker-compose.standalone.yml exec -T db psql -d postgres -v ON_ERROR_STOP=1"
$C -U neuro_study_owner -c 'ALTER DATABASE neuro_study RENAME TO neuronection_study;'
$C -U neuro_study_owner -c 'ALTER DATABASE neuro_study_test RENAME TO neuronection_study_test;'   # if present
$C -U neuro_study_owner -c 'ALTER DATABASE neuro_study_demo RENAME TO neuronection_study_demo;'   # if present
$C -U neuro_study_owner -c 'ALTER ROLE neuro_study_app RENAME TO neuronection_study_app;'
$C -U neuro_study_owner -c 'CREATE ROLE sa_db_migrator LOGIN SUPERUSER;'
$C -U sa_db_migrator -c 'ALTER ROLE neuro_study_owner RENAME TO neuronection_study_owner;'
$C -U neuronection_study_owner -c 'DROP ROLE sa_db_migrator;'
```

## Dev infrastructure (host-based development)

```bash
SA_DB_PASSWORD=study_dev_pw docker compose -f docker/docker-compose.dev-db.yml up -d
# → Postgres on 127.0.0.1:5434 (neuronection_study + neuronection_study_test)
./scripts/run-dev.sh                                        # backend :8200 + frontend :3200
```

- `SA_DB_PASSWORD` is `:?`-guarded (any dev-only value); the port knob is
  `SA_DB_PORT` (default **5434** — study's dev-infra port; see the family
  dev-port bands).
- Container name `study-postgres` / project `study` are env-overridable
  (`SA_DB_CONTAINER`, `COMPOSE_PROJECT_NAME`, `SA_DB_PORT`) so git-worktree
  sessions can run side by side.
- Host-based dev connects with `SA_DB_HOST=localhost SA_DB_PORT=5434
  SA_DB_USER=neuronection_study_owner SA_DB_PASSWORD=…` (or `SA_DATABASE_URL`).

## Self-hosting (standalone flavor)

```bash
cp docker/.env.production.example .env   # set the five secrets (or run scripts/install.sh)
docker compose -f docker/docker-compose.standalone.yml up -d --build
# → http://localhost
```

- Stack: PostgreSQL 16 + app image (API + SPA same-origin) + nginx; the app
  entrypoint runs migrations automatically on every start.
- Required secrets `SA_DB_OWNER_PASSWORD`, `SA_DB_PASSWORD` (URL-safe
  characters only) and the `SA_SESSION_KEY` / `SA_REFRESH_KEY` / `SA_DATA_KEY`
  key family are `:?`-guarded — `up` fails loud and early without all five.
  `scripts/install.sh` generates them when it writes `.env`.
- Optional scheduled backups (DB dump + data volume to `docker/backups/`):
  add `--profile backup` (`BACKUP_INTERVAL_HOURS` / `BACKUP_KEEP`).
- Deploy a pre-built image instead of building:
  `STUDY_IMAGE=ghcr.io/<owner>/<repo>:<tag> docker compose ... up -d`
  (images are published by the release workflow on tags).
- First deploy / refresh from a source checkout:
  `scripts/run-docker.sh` / `scripts/update-docker.sh`.
- **Build requirement:** building the image (as opposed to deploying a
  pre-built `STUDY_IMAGE`) needs network access to GitHub — the root
  `pyproject.toml`/`uv.lock` pin the family **auth-kit** as a git-SHA
  dependency and `uv sync` clones it (the build installs `git` transiently
  and drops it before the layer is committed).

Persistent state: `db_data` volume (PostgreSQL) and `data` volume
(`SA_DATA_DIR=/data`: blobs, cache, thumbnails, import-inbox, in-app
backups). Desktop SQLite conventions (`study.sqlite3`) do not apply here.

## Self-hosting from a release bundle (source-free)

Every GitHub release attaches a **source-free compose bundle**:
`study-compose-vX.Y.Z.tar.gz` + `manifest.json` + `SHA256SUMS`. The bundle
carries `docker/` (compose files, nginx configs, env example, entrypoint,
`init-db.sh` — study's first-boot role bootstrap, backup sidecar) +
`scripts/{install,update,backup,restore,lib-docker}.sh` + `installer.json`
(the product config the self-host installer reads). No source tree, no
`.env`, no secrets; the app image is pinned by digest in `manifest.json`
and written to `STUDY_IMAGE` at install time.

One-line install (the bootstrap resolves the release, verifies the bundle
SHA-256, extracts and hands off to `scripts/install.sh`):

```bash
curl -fsSL https://neuronection.com/install/study.sh | bash
```

The cautious form — download it, read it, then run it:

```bash
curl -fsSL https://neuronection.com/install/study.sh -o study-bootstrap.sh
less study-bootstrap.sh
bash study-bootstrap.sh --dir ~/study-assistant
```

Bootstrap flags: `--dir DIR` (default `~/study-assistant`), `--ref vX.Y.Z`
(exact release instead of latest), `--dry-run` (resolve + verify + print the
hand-off, write nothing), `--offline study-compose-vX.Y.Z.tar.gz` (install
from an already-downloaded bundle, no GitHub download), `-- --http-port 8091`
(forward flags to the installer). The one-liner URL 302-redirects to the
GitHub release asset — the version-free `study-bootstrap.sh` alias of
`study-bootstrap-vX.Y.Z.sh` — so the script never comes from the website
itself. Until that route is published, run the same asset straight from the
release page.

Manual (no bootstrap — two commands, fully auditable):

```bash
# from the release assets: study-compose-vX.Y.Z.tar.gz + manifest.json + SHA256SUMS
sha256sum -c SHA256SUMS                                   # verify BEFORE extracting
mkdir -p ~/study-assistant
tar -xzf study-compose-vX.Y.Z.tar.gz -C ~/study-assistant
cp manifest.json ~/study-assistant/                       # the installer pins the image digest from it
cd ~/study-assistant
bash scripts/install.sh                                   # .env + pin + ports + up + health-wait
```

`scripts/install.sh` implements the family installer contract: refuses
root, never overwrites an existing env file (root `.env` is canonical; a
pre-migration install's legacy `docker/.env` is moved to `.env` by the next
`--upgrade`, and the old tree keeps its copy for `--rollback`),
generates the five missing secrets (`umask 077`, values never printed),
pins `STUDY_IMAGE` from `manifest.json` (priority: `--image` > `--image-tag`
> `$STUDY_IMAGE` > manifest > existing env), sets `HTTP_PORT`, pre-flights
every published port from `docker compose config` (naming the `.env` knob),
pulls, `up -d --no-build`, waits for `/api/v1/health`, prints the URL +
first-admin note + backup/update/rollback hints. Idempotent — a re-run keeps
the env file, refreshes images and re-runs `up -d --no-build`.

| Flag | Meaning |
|---|---|
| `--http-port PORT` | publish nginx on PORT (persisted as `HTTP_PORT` in the env file) |
| `--image-tag TAG` | pin images to a published release tag (`X.Y.Z` or `vX.Y.Z`) |
| `--image [KEY=]REF` | pin an explicit image ref (`--image app=ghcr.io/…@sha256:…`) — the KEY=REF form is what the bootstrap forwards; a bare REF overrides the primary image |
| `--env-only` | write the env file only, start nothing |
| `--no-pull` | reuse local images (offline hosts) |
| `--no-wait` | skip the `/api/v1/health` wait |
| `--auto-ports` | move busy ports to free ones in the env file |
| `--no-ports` | skip the port pre-flight |
| `--reset [--yes]` | delete the stack's data volumes (listed first), then reinstall |
| `--allow-root` | CI/disposable containers only (refused by default) |
| `-h`, `--help` | the readable help block |

Exit codes: `0` ok · `1` usage/prerequisite · `2` image verify/pull ·
`3` compose start or health-wait · `4` port conflict.

**Updates** — download the new release's bundle, extract it over the same
directory (the env file is not in the bundle, so your secrets survive),
copy the new `manifest.json` in, then:

```bash
bash scripts/update.sh     # bump the pin from the new manifest, pull, up -d --no-build, wait
```

The previous `STUDY_IMAGE` pin is kept (a `# previous STUDY_IMAGE` comment
in the env file + the printed rollback command). No git, no rebuild, no
destructive data operations: take a backup first (`scripts/backup.sh`), and
roll back with the previous pin + the pre-upgrade dump if `/api/v1/health`
fails — pre-1.0 schema migrations have no downgrade path. The
source-checkout equivalent remains `scripts/update-docker.sh` (git pull +
rebuild).

**Port plan.** The standalone stack publishes one host port (`HTTP_PORT`,
default 80). Running more than one Neuronection stack on the same host?
Give each a distinct port with `--http-port` (the family convention:
`8090` health · `8091` study · `8092` career) and keep the bundled nginx
HTTP-only behind your own TLS/VPN hop (`SA_PUBLIC_URL`/`SA_TLS` control the
cookie `Secure` derivation).

## TLS

The default `nginx.conf` is HTTP-only — use it only behind a VPN or on
loopback. For internet-facing deployments:

1. Mount `nginx-TLS.conf` over `nginx.conf` (uncomment the commented volumes
   in the compose file, including `443:443`).
2. Provide certs at `docker/certs/fullchain.pem` + `privkey.pem`
   (certbot webroot renewals answer on port 80 via
   `/.well-known/acme-challenge/`).
3. Set `SERVER_NAME` in the conf to your domain.

## Backup & restore drill

Backup is a service, not a ritual: the `--profile backup` sidecar writes
timestamped `db-*.dump` (`pg_dump -Fc`) + `data-*.tar.gz` archives into
`docker/backups/` every `BACKUP_INTERVAL_HOURS`, keeping `BACKUP_KEEP` of
each. Host-side one-shots (used by the drill and for off-machine copies) are
`scripts/backup.sh` → `backups/study-assistant-<stamp>.tar.gz`
(manifest + `database.dump` + `data.tar.gz`) and `scripts/restore.sh`.

**Drill (run it before you rely on it):**

```bash
# 0. Configure — TWO secrets now (the credential policy): owner + app DB passwords.
cp docker/.env.production.example .env   # set SA_DB_OWNER_PASSWORD + SA_DB_PASSWORD
#    Optional (the backup policy): an off-host target so backups leave this host —
#    e.g. SA_BACKUP_RCLONE_REMOTE=myremote:study-backups
scripts/run-docker.sh
curl -s -X POST http://localhost/api/v1/auth/register \
  -H 'Content-Type: application/json' -c /tmp/drill-jar \
  -d '{"email":"drill@example.com","password":"correct-horse-battery"}'   # → 201
CSRF="$(awk '$6=="sa_csrf" {print $7}' /tmp/drill-jar)"
PROFILE="$(curl -s -b /tmp/drill-jar http://localhost/api/v1/profiles \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')"
curl -s -X POST http://localhost/api/v1/courses -b /tmp/drill-jar \
  -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -H "X-Profile-Id: $PROFILE" \
  -d '{"title":"Restore Drill Course"}'   # → 201

# 2. Back up.
scripts/backup.sh                       # → backups/study-assistant-<stamp>.tar.gz

# 3. Destroy the data (--profile backup also stops the backup sidecar, which
#    otherwise keeps the volumes in use).
docker compose -f docker/docker-compose.standalone.yml --profile backup down -v

# 4. Restore (nothing is touched without --yes / FORCE=1). Stop the backup
#    sidecar first — otherwise its dump tick can race pg_restore and capture
#    a half-empty schema.
docker compose -f docker/docker-compose.standalone.yml stop backup
docker compose -f docker/docker-compose.standalone.yml up -d
scripts/restore.sh backups/study-assistant-<stamp>.tar.gz --yes

# 5. Verify the data is back through the API.
curl -s -X POST http://localhost/api/v1/auth/login \
  -H 'Content-Type: application/json' -c /tmp/drill-jar \
  -d '{"email":"drill@example.com","password":"correct-horse-battery"}'   # → 200
curl -s -b /tmp/drill-jar http://localhost/api/v1/courses                 # → "Restore Drill Course"
```

`scripts/restore.sh` prints exactly what it destroys (the `neuronection_study`
database + the `data` volume) and refuses to run without `--yes` (or
`FORCE=1`). It uses `pg_restore --clean --if-exists`, so restoring over a
running instance works too. After `pg_restore` it **re-grants the app role**
its DML-only set (the dump carries ownership, not runtime grants) — the
re-grant SQL mirrors `docker/init-db.sh` and `app.ops.migrations`.

Every `scripts/backup.sh` run appends a JSONL row to
`backups/backup_runs.jsonl` (`run_at`, `archive`, `bytes`, `sha256`,
`uploaded_to`, `status`) — the the backup policy run ledger. With an off-host target
set (`SA_BACKUP_RCLONE_REMOTE` / `SA_BACKUP_S3_URI` / `SA_BACKUP_AZURE_URL`)
the archive uploads and the row records it; setting
`SA_BACKUP_AGE_RECIPIENT` (family alias `BACKUP_AGE_RECIPIENT`)
age-encrypts the archive first — only the `.age` file leaves the host and
`scripts/restore.sh` decrypts it with the operator's age identity (keep the
private key offline, never on this server). `local-only` rows on a T1
deployment are a DR gap. Alert when the newest row is older than 2× your
`BACKUP_INTERVAL_HOURS` — that means the backup service stopped.

## Demo notes

The demo flavor (`docker-compose.demo.yml`) runs the real app as a public
demo instance: isolated compose project + networks, database
**`neuronection_study_demo`** (deployment.md: `neuronection_<product>_demo`, never on a
production instance), synthetic-only data, badged **"Demo — synthetic
data"** in the SPA (the banner renders before login via the public
`GET /api/v1/instance/config`).

```bash
SA_DB_PASSWORD=… docker compose -f docker/docker-compose.demo.yml up -d --build
# → http://127.0.0.1:8090  (gateway binds loopback; front with a tunnel)
```

- **Demo guards (already wired, deployment.md):** `entrypoint.sh` aborts on
  demo configuration (`SA_DEMO_MODE=true`) unless `SA_APP_ENV=demo` is set
  explicitly — a production deployment can never run with demo data. The
  app sets `instance_settings.demo_mode=true` on first boot of the demo
  database (init-only, identity-auth §13).
- **Seeding is explicit and refused elsewhere:** the one-shot `demo-seed`
  service runs `scripts/seed-demo.py` (bind-mounted; the image ships only
  the backend — it does NOT auto-seed). The seeder refuses any target that
  is not a `*_demo` database (or an explicitly named `--demo-dir` for
  SQLite) on a `demo_mode=true` instance — and `--init-demo` only
  initializes an **empty** demo database. Seeding is idempotent;
  re-running changes no counts. Demo data is synthetic-only: clearly
  fictional users/courses/materials/notes/flashcards — the demo users
  share the documented password `DemoStudy!2026`.
- **Demo principal:** on demo instances the credential-free `demo` login
  (`POST /api/v1/auth/demo`) works next to the seeded personas;
  `demo` tokens are rejected while `demo_mode=false` (kit rules).
- **Public-demo posture:** `demo-net` is `internal: true` (zero egress —
  no AI providers, no web imports), only the gateway publishes a port
  (127.0.0.1 on the non-internal `edge` network), registration is disabled
  (`SA_REGISTRATION_ENABLED=false`), and the gateway starts only after
  `demo-seed` has completed successfully.
- **Reset (optional, `--profile reset`):** `demo-reset` purges previously
  seeded demo rows (and the demo principal's) and reseeds the pristine
  workspace on every `up` — visitor changes never accumulate:

  ```bash
  SA_DB_PASSWORD=… docker compose -f docker/docker-compose.demo.yml --profile reset up -d
  ```

  Full wipe: `docker compose -f docker/docker-compose.demo.yml --profile reset down -v`.
- **Restore drill:** the demo stack is disposable — no backup service. If
  you need one anyway, `scripts/backup.sh`/`restore.sh` work against any
  running stack (see the drill above; the database there is
  `neuronection_study_demo`).

## Docker CLI cheat sheet

```bash
docker compose -f docker/docker-compose.standalone.yml exec app bash       # app shell
docker compose -f docker/docker-compose.standalone.yml logs -f app         # follow logs
docker compose -f docker/docker-compose.standalone.yml logs -f db
docker compose -f docker/docker-compose.standalone.yml exec app \
    sh -c 'SA_DATABASE_URL="$SA_MIGRATIONS_DATABASE_URL" /app/.venv/bin/alembic upgrade head'   # migrate manually (owner role)
docker compose -f docker/docker-compose.standalone.yml up -d --profile backup   # enable backups
docker compose -f docker/docker-compose.standalone.yml exec -T db \
    pg_isready -U neuronection_study_owner -d neuronection_study                         # DB health
```
