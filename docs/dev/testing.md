# Testing

Study Assistant has three test layers: **pytest** for the backend, **vitest**
for the frontend, and **Playwright** for a small end-to-end smoke suite against
a real backend. A golden-eval directory covers the AI quiz generator. This page
describes how each layer is set up and the isolation rules that keep tests fast
and offline. The gate itself is listed in [development.md](development.md).

## Backend — pytest

Configuration lives in `backend/pyproject.toml`:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-n auto"
```

Tests run in parallel with `pytest-xdist`. Run them with
`pnpm verify:backend` (or `uv run --directory backend pytest`).

### Isolation guarantees (`tests/conftest.py`)

These are load-bearing — do not weaken them:

- **In-memory keyring.** `conftest.py` installs a `TestKeyring` backend before
  any test imports the app, so tests never touch the real OS keyring. New secret
  reads/writes must go through `app/core/secrets.py`, which this isolates.
- **No network.** A session-scoped autouse fixture replaces
  `socket.connect`/`create_connection` with a function that raises. Any test that
  needs HTTP must inject an `httpx` transport (a mock or `ASGITransport`); a
  real connection is a hard failure.
- **Fast migrations.** A session fixture builds a migrated SQLite template once
  (`migrated_db_template`), and an autouse fixture copies it for each fresh test
  database instead of re-running Alembic. The real migration path still runs
  when a database already exists.
- **Structlog to stdlib** at `WARNING` so test output stays readable.
- **Native-tools degradation reset** between tests (chat function-calling
  fallback state is process-global).

### Fixtures

| Fixture | Gives you |
|---|---|
| `client` | A `fastapi.testclient.TestClient` over `create_app` with a `tmp_path` data dir and no SPA — the normal way to test API endpoints |
| `db_session` | A `Session` over a fresh migrated database copied from the template — for service-level tests |
| `migrated_db_template` | The shared migrated database file (session-scoped) |

Synthetic ids are **canonical dashed UUIDs** when the code compares or
dedupes them (`conftest.dashed_uid(n)`); a digit-only 32-hex string such as
`f"{n:032x}"` accidentally satisfies numeric assumptions and hides id-format
bugs (issue #29). Never coerce an entity id to `int`.

### Layout

`backend/tests/` holds one `test_<area>.py` per feature area (chat, proposals,
courses, materials, grading, migrations, packaging assets, …), plus:

- `tests/evals/` — the golden quiz-generation eval (`test_quizgen_golden.py`
  with fixtures under `golden/`) **and the golden OCR/extraction gate**
  (`test_ocr_golden.py` + `ocr_thresholds.json`). The OCR
  eval scores per-page routing, native PDF extraction and hybrid assembly
  against recorded thresholds (block structure, math-fence integrity, numeric
  fidelity). The default run is deterministic and offline; the vision half is
  opt-in (`SA_EVAL_LIVE=1`). Until the owner's real scans land in
  `tests/fixtures/golden/`, three generated synthetic fixtures prove the gate
  mechanics. Run these when touching `pipelines/ingest`, `pipelines/pdf_pages`
  or `ocr/`.
- `tests/fixtures/` — sample documents and binaries used by ingestion tests.

Migration changes come with a round-trip test (upgrade → downgrade) — see
[migrations.md](migrations.md).

### PostgreSQL-gated checks and the DML-only fixture

PostgreSQL twins are module-gated on `SA_TEST_DATABASE_URL` pointing at a
disposable PostgreSQL 16+pgvector server: `test_migrations_postgres.py`,
`test_backup_postgres.py`, `test_evidence_trust_api.py`,
`test_vector_backends_postgres.py` and `test_search_postgres.py` skip at module
level when it is unset (a local exit-0 skip is never a pass claim; the CI
`postgres-gated` job is the required evidence). The backend hardening wave
keeps SQLite executions beside PG twins for migration `0050`
(upgrade/backfill/downgrade with >500 rows), ledger backup/restore expiry,
trash advisory-lock/lock-timeout/simulated `57014` statement-timeout/
snapshot-restore-deadlock behavior with the DML-only role fixture, the MAC
census, and the decoded `pg_dump` approval-token sentinel. The follow-up cleanup adds four
service-level PG twins alongside the SQLite suites:
`test_mac_ring_previous_version_replay_service_postgres`,
`test_mac_ring_previous_version_verifies_after_trash_snapshot_restore_postgres`,
`test_orphan_sweep_elapsed_deadline_stops_between_batches_postgres` (module-local
`_monotonic` clock seam; captured `SET LOCAL statement_timeout` values are
positive, non-increasing, ≤ the sweep budget and reduce below the original
budget after more than one batch; the mid-batch simulated `57014` rollback is
also covered by
`test_orphan_sweep_simulated_57014_mid_batch_zero_committed_deletions_postgres`)
and `test_mac_ring_previous_version_replay_after_backup_restore_postgres`.
They skip at module level locally when `SA_TEST_DATABASE_URL` is unset (a local
skip is never a PostgreSQL pass claim); CI `postgres-gated` execution is
required evidence. Trash scan limits are covered in the SQLite lifecycle tests
as the 10,000 per-snapshot cap plus the 50,000 cumulative per-profile per-sweep
budget keyed by `item_profile` (a profile-scoped sweep raises content-free
before updating the protected set or deleting; the global sweep isolates the
affected profile and logs one content-free warning).
`test_evidence_sweep_advisory_lock_runs_under_dml_only_role`
creates a unique temporary NOLOGIN role on the scratch migrated database,
grants DML (`SELECT`/`INSERT`/`UPDATE`/`DELETE` on `public` tables, `USAGE` on
schema `public`, `USAGE`/`SELECT` on sequences), lets the owner connection
`SET ROLE` to it, asserts `current_user` is the temporary role and
`has_table_privilege` is true while the role does not own `deleted_items`, and
proves the sweep and a trash writer succeed under that DML-only role; teardown
drops the role (CI connects as owner, so the fixture does not assume an app
role exists). `test_approval_token_sentinel_scan_postgres_dump` similarly
creates and drops a scratch database and needs `pg_restore` to decode the
backup dump.

MAC rotation census: `test_mac_rotation_census_queries_cover_ledger_evidence_and_trash_payloads`
executes the SQLite `json_each`/`json_extract` census query directly against
seeded ledger, evidence and active/expired/non-array/missing trash payload rows
and asserts the counts; the PG-gated twin executes the `json_array_elements`
query under `SA_TEST_DATABASE_URL`.

### Approval-token sentinel scope

`test_approval_token_sentinel_scan_sqlite_wal_shm_backup_and_logs` asserts a
synthetic sentinel and the preview's synthetic approval token are absent from
the SQLite DB plus `-wal`/`-shm` sidecars (existence and WAL journal mode are
asserted), decompressed backup archive members and `caplog` at preview, export,
profile deletion, restore and context close, with a synthetic positive-control
row proving the scans see stored text. The PG-gated twin
`test_approval_token_sentinel_scan_postgres_dump` asserts absence from
decompressed backup members and from decoded `pg_restore` plain SQL of
`database.dump` plus application logs, with its own positive control in table
row data. These are the tested surfaces only; untested sinks are PostgreSQL
on-disk data/WAL internals, OS/access logs, swap/core dumps, Desktop `.bak`,
browser storage, external copies, screenshots and clipboard. Tests use
synthetic sentinels only and make no unqualified “never in PostgreSQL/logs”
claim.

## Frontend — vitest

`pnpm --filter frontend test` runs vitest in a jsdom environment. Component and
store tests live beside their source as `*.test.ts(x)`. Shared helpers live in
`frontend/src/test/`. `pnpm verify:frontend` chains `lint`, `typecheck`, `test`
and `build`; the repo-level `pnpm verify` additionally runs `check:api-types`,
the six-locale i18n check and `check:bundle` (measured merged-hardening
baseline: 274 test files, entry 222.5/300 kB, initial 661.8/900 kB).

Two frontend checks are separate on purpose:

- **i18n:** `pnpm --filter frontend i18n` runs
  `scripts/translations/check_translations.py` and fails on missing or unused
  keys. An ESLint rule also errors on hardcoded user-facing strings.
- **Types:** `pnpm --filter frontend typecheck` runs `tsc --noEmit`; the API
  schema drift is a separate `api:types` step (see [frontend.md](frontend.md)).

## End-to-end — Playwright

`pnpm --filter frontend e2e` runs the specs under `frontend/e2e/` against a
real backend booted by the suite:

- `global-setup.ts` / `global-teardown.ts` and `run_backend.py` start and stop
  the app; `mock_provider.py` stands in for an AI provider so no external call
  is made; `state.ts` holds shared helpers.
- Specs are numbered by flow (`01-boot`, `02-chat`, `03-material`, `04-quiz`,
  `05-ask`, `06-tree-sidebar`, `07-discovery`, `08-extensions`,
  `09-personas`, plus `10-selection` — 19 tests total). They exist to catch
  real-browser regressions that jsdom cannot see — for example the unlayered-CSS
  bug where a sidebar had zero computed size in a real build while unit tests
  stayed green. The MCP spec registers an inert HTTP connector and tolerates the
  honest 502 refresh, so it never needs a live MCP handshake; the discovery spec
  asserts the link-material → Discover dialog surface (web search needs a
  provider, not the mock LLM). `10-selection.spec.ts` covers synthetic library
  selection preview/approve/send + transcript chip, deterministic FTS
  Find-theory preview/grounded `[1]` send, manual card and quote-into-note
  provenance, reference-only/redacted retention with reload masking, and
  fail-closed truth/PATCH failure + Retry with a single-link leak scan; it sets
  `use_embeddings=false` and uses a deterministic mock-provider branch keyed by
  the untrusted-evidence marker/handle. The follow-up cleanup closed the root/unassigned
  (`node_id: null`) selection path: fresh-session creation accepts and binds the
  canonical course-root session node with course-scoped pending-anchor reuse
  (one `createChatSession` across re-preview), send stays disabled until
  `treeReady && rootId !== null` (including an empty tree), mode-specific
  fresh/continue preview echoes bind the expected node, and stale/superseded
  attempts never clobber a newer preview; fixtures now use root/unassigned
  materials without the child-topic `assignMaterialToTopic` workaround
  (`frontend/e2e/selection.ts`, `10-selection.spec.ts`).
- **Fresh isolated run per invocation.** `playwright.config.ts` always creates
  a new `sa-e2e-run-*` temp root (never trusts an inherited `E2E_RUN_DIR`),
  creating 0700 data/config dirs, an empty env file (blocks `.env` walk-up) and
  a fresh SQLite DB URL; it strips inherited `SA_*` case-insensitively plus
  `PYTHON_KEYRING_BACKEND`/`E2E_RUN_DIR` and forces the null keyring. Global
  setup and `run_backend.py` enforce realpath containment under the temp root,
  a fresh non-symlink DB, matching dirs/URL, no pinned key env and
  `SA_APP_ENV=test`; `run_backend.py` runs migrations itself (no separate
  Alembic step). CI's e2e job is self-contained: the redundant `Prepare e2e
  datastore` step and its `SA_DATABASE_URL` env were removed in the follow-up cleanup
  because Playwright creates its own fresh temp SQLite DB and `run_backend.py`
  migrates. `run_backend.py` requires a non-empty `E2E_RUN_DIR` under the temp
  root (`tempfile.gettempdir()` and Node `os.tmpdir()` honor `TMPDIR`;
  Playwright always creates a fresh root) and validates lexical then realpath
  containment of `SA_DATA_DIR`, `SA_CONFIG_DIR`, `SA_ENV_FILE` and the SQLite
  DB file before any `is_file`/`is_dir`/`read_text` or content check, rejecting
  escaped or symlinked targets (including an outside `SA_ENV_FILE`, which
  fails containment before the empty-file check). `SIGKILL` can still leave a
  synthetic 0700 temp root/state logs behind because exit cleanup does not run
  on SIGKILL.
- **Artifacts and token privacy.** Tracing, screenshots and video stay `off`
  (`playwright.config.ts`); `selection.ts` fails closed if any trace/zip
  artifact appears and scans `test-results`, `.state.json` and
  `.auth-state.json` for the synthetic approval token, asserting they are
  gitignored and untracked. Browser scans cover URL, cookies,
  localStorage/sessionStorage, IndexedDB, Cache Storage, window.name,
  history.state, HTML/text, input values, attributes and the ARIA snapshot.
  Fixtures are synthetic only (no service passwords, provider secrets or
  personal data).

Add a spec when a bug can only be reproduced in a real browser (layout, CSS
cascade, real WebSocket streaming).

### Local availability and skip honesty

If Playwright Chromium is absent locally, run
`pnpm exec playwright install chromium`; an absent browser or skipped test is
reported and never counted as a pass. Local PostgreSQL is usually unavailable:
the PG-gated modules skip with `SA_TEST_DATABASE_URL` unset, and a local exit-0
skip is not a PG or E2E pass claim; CI `postgres-gated` and browser E2E jobs
are required evidence. Record measured counts/bundle kB and every local skip
explicitly.

## Coverage

Coverage is **measured report-only**: CI uploads
`pytest --cov=app` and vitest v8 coverage artifacts on every PR, and no floor
fails the build until a month of numbers exists (a floor on an invented number
is noise). Run locally:

```bash
cd backend && uv run python -m pytest --cov=app --cov-report=term-missing
cd frontend && pnpm coverage
```

## Load-immune deadlines

The suite runs on saturated machines (16 cores; concurrent agent sessions add
more load). Wait deadlines are sized for load, never to mask a race
(`testing-library` `asyncUtilTimeout` 20 s, vitest `testTimeout`/`hookTimeout`
30 s). A test that needs a longer window passes one explicitly; a test that
fails under load is diagnosed (`pytest --durations`, the vitest failure DOM),
not retried.

## What to mock

- **AI calls** — inject a fake `httpx` transport or a stub gateway; never hit a
  provider. The chat and provider contract tests use this pattern.
- **Time** — use injected clocks/`monkeypatch`, not sleeps.
- **Filesystem** — use `tmp_path` and the `client` fixture's isolated data dir.
- **Network** — always; the session fixture forbids it.

## Honesty rule

Tests assert real behavior, not intent. A test that passes only because it mocks
the thing under test is a finding. When you fix a bug, add the regression test
in the same commit — the plan and STATUS conventions call this out explicitly.
