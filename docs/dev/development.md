# Development workflow

This page is the local setup and day-to-day loop for working on Study
Assistant: prerequisites, the three run modes, the commands you will use, the
git-worktree protocol for concurrent agent sessions, and the verification gate
every commit must pass. For what the code is made of, read
[architecture.md](architecture.md); for the test suite itself, read
[testing.md](testing.md).

## Prerequisites

- **Python 3.12+** with [uv](https://docs.astral.sh/uv/).
- **Node 26+** with pnpm (`corepack enable pnpm`).
- On Linux the desktop shell needs GTK/WebKit build headers:

```bash
sudo apt install libgirepository-2.0-dev libcairo2-dev
```

## Bootstrap

```bash
git clone https://github.com/neuronection/study-assistant.git
cd study-assistant
uv sync                                   # backend venv (repo root)
corepack enable pnpm && pnpm install      # frontend workspace
```

`uv sync` resolves the `backend` workspace member; `pnpm install` installs the
`frontend` package plus the shared `@neuronection/assistant-ui` library.

## Commit hooks and merge queue

`core.hooksPath` points at `scripts/githooks`. The pre-commit wrapper keeps the
assistant-ui dev-link guard and then runs the reviewed local hooks
(`pre-commit run --hook-stage pre-commit`): repo-pinned ruff/format/mypy on
staged backend files, frontend lint/typecheck, i18n and zh-Hans, and the commit
message check. Run `pre-commit run --all-files` after a dependency change;
there is no remote hook repository and no autoupdate.

PRs to `main` go through the merge queue. Each entry is built with the required
`backend`, `frontend` and `gitleaks` checks; do not direct-merge. The
`gitleaks` job reads its pin and config from `origin/main` on both pull request
and merge-queue runs, so a PR cannot allowlist its own finding.

## Run modes

| Mode | Command | What it does |
|---|---|---|
| Dev (hot reload) | `pnpm dev` | honcho runs uvicorn `--reload` (default port 8200) and the Vite dev server (default 3200) as one process group under `Procfile.dev`; Ctrl+C stops both |
| Desktop app | `pnpm app` | Builds the SPA if missing, then launches the pywebview window over it (`scripts/app.sh`) |
| Webapp | `pnpm webapp` | Builds the SPA, serves it from the backend, opens the browser (`scripts/webapp.sh`) |
| Docker | `scripts/run-docker.sh` | Self-hosted web stack — see [deployment.md](deployment.md) |

Ports are family-band slot 2: `SA_PORT` defaults to `8200`, `VITE_PORT` to
`3200`. The dev entrypoint accepts `--force` (kill port holders first),
`--force-stop`, `--reset` (wipe the local database and storage; `--yes` skips
the prompt, `--all` includes backups) and `--no-bootstrap`.

**Dev modes are `pnpm dev`-shaped** (identity-auth): the default
`./scripts/run-dev.sh` run is **desktop mode** — SQLite
(`<data dir>/study.sqlite3`), no login surface, the shell/exchange flow.
Add **`--web`** for **server mode**: `SA_IDENTITY_MODE=server` against
PostgreSQL 16 (`docker/docker-compose.dev-db.yml` — `neuronection_study` +
`neuronection_study_test` on 127.0.0.1:5434, auto-started when unreachable;
override with `SA_DATABASE_URL`). The SPA then shows the login/register
UI and the first registered user becomes admin. `--reset` is desktop-only
in web mode; reset by recreating the dev-db volume.

## Commands

| Command | Purpose |
|---|---|
| `pnpm dev:backend` | uvicorn `--reload` alone |
| `pnpm dev:frontend` | Vite dev server alone |
| `pnpm verify:backend` | `ruff check . && mypy . && pytest` in `backend/` |
| `pnpm verify:frontend` | `pnpm lint && pnpm typecheck && pnpm test && pnpm build && pnpm check:bundle` in `frontend/` |
| `pnpm --filter frontend check:bundle` | Deterministic gzip budget + route-chunk presence check over `dist/` |
| `pnpm api:types` | Regenerate `frontend/openapi.json` from the app and `src/lib/api-schema.d.ts` from it |
| `pnpm --filter frontend i18n` | Translation completeness check |
| `pnpm --filter frontend e2e` | Playwright end-to-end suite |

## Frontend performance budget

The app shell stays eager and every page route is `React.lazy`; the Home route
is lazy too. `frontend/scripts/check-bundle-budget.mjs` fails CI when the entry
chunk exceeds **300 kB gzip**, the initial JS (entry + modulepreloads) exceeds
**900 kB gzip**, or a required route chunk disappears. The docked chat panel is
lazy-loaded (42.4 kB gzip with its markdown/KaTeX graph loaded on demand) and
the lecture recorder dialog keeps its own 8.6 kB / 2.9 kB gzip chunk; measured
initial JS is 651.6 kB gzip (entry 215.2 kB, 36 modulepreloads) with all nine
required route chunks present.
Locale dictionaries: English is eager; German, Greek and Spanish load on demand.

Budgets and the required route-chunk prefixes live in
`frontend/bundle-budget.json` (`distDir` resolves relative to that file, not the
CWD); `pnpm check:bundle` runs the checker with that config. The checker is a **byte-identical vendored copy** of the family canonical
checker — never edit the copy in this repo. Change the
canonical and re-vendor with the family sync script
(`sync-bundle-budget.sh --project study-assistant`); drift detection is that
script's `--check` plus `verify-wiring.sh`, not a mode of the vendored runtime. Each app keeps its own budgets and opts in separately.

## The verification gate

Every commit must pass the full suite; CI mirrors it (see
[testing.md](testing.md)):

```bash
pnpm verify:backend     # ruff + mypy strict + pytest (xdist -n auto)
pnpm verify:frontend    # eslint + tsc --noEmit + vitest + vite build + bundle budget
```

If a suite is red, fix it before committing. New behavior needs tests in the
same commit. `scripts/check-changelog.sh` additionally fails a PR when
`backend/app` or `frontend/src` changed without a `CHANGELOG.md` entry.

## Generated artifacts

Two files are generated, never hand-edited, and drift-guarded in CI:

- `frontend/openapi.json` — the OpenAPI schema exported by
  `scripts/export-openapi.py`.
- `frontend/src/lib/api-schema.d.ts` — TypeScript types produced from that
  schema by `openapi-typescript`.

Add or change an endpoint, then run `pnpm api:types` and commit both. Hand-write
types only for client-side-only shapes.

## Conventions

- **Placement.** API-client functions in `frontend/src/lib/api/<domain>.ts`,
  backend services in `backend/app/services/<group>/`, models in
  `backend/app/domain/models/<domain>.py`. See [architecture.md](architecture.md).
- **Typed vocabularies.** Closed sets come from `backend/app/core/vocab.py`
  StrEnums; frontend mirrors them in `frontend/src/lib/constants.ts`.
- **No comments** unless they explain a non-obvious decision; mimic existing
  style.
- **Never commit secrets.** API keys live only in the OS keyring via
  `backend/app/core/secrets.py` — see [security.md](security.md).
- **Schema changes** are model-first with a tested downgrade and one linear
  Alembic chain — see [migrations.md](migrations.md).

## Concurrent sessions (git worktrees)

When multiple agent sessions or developers work in parallel, each works in its
own git worktree and branches merge back **fast-forward only**:

```bash
git worktree add ../study-assistant-<task> -b <task>
cd ../study-assistant-<task>
# bootstrap deps in the new worktree (uv sync && pnpm install)
```

Alembic revisions created on a later branch are renumbered onto the single
linear chain before merge (see [migrations.md](migrations.md)). Never commit
while wired to a local `assistant-ui` checkout (`link:` in
`pnpm-workspace.yaml`) — `scripts/check-dev-link.sh` guards this.

## Housekeeping

- `python -m studyassistant reset [--yes] [--all]` wipes the local database and
  storage (used by the `--reset` flags above).
- The data directory is `~/.local/share/StudyAssistant/` on Linux (see
  [architecture.md](architecture.md) for per-platform paths); `SA_DATA_DIR` and
  the working-directory setting can point elsewhere.
- The tracked `docs/` directory is the documentation surface; plans,
  roadmap, and the ADR register live outside this repository (there is no
  repo-root `dev/` directory).
