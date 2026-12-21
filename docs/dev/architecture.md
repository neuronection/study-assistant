# Architecture

One local process. The frontend talks only REST + WebSocket, which keeps the window
shell replaceable (pywebview today; browser dev mode daily; Tauri a future option)
without touching app code.

```
┌─ Desktop app (python -m studyassistant) ─────────────────────────────┐
│  pywebview window (WebKitGTK/WebView2/WKWebView)                     │
│      │ React SPA (TanStack Router/Query, Tailwind, shadcn-style UI)  │
│      ▼                                                                │
│  FastAPI (uvicorn thread, 127.0.0.1:<free port>)                     │
│      REST /api/v1/*   ·   WebSocket /ws                              │
│      ├─ services/    grouped packages (54-D): content/ (materials,    │
│      │               folders, sources, drawings, annotations —         │
│      │               capture staging, course_export/                    │
│      │               course_import/                                     │
│      │               course_validate),                                │
│      │               study/ (grading, tutor, exercise_*, patterns),   │
│      │               knowledge/ (courses, tree, concepts, context),   │
│      │               platform/ (chat, skills, backup, trash, …),      │
│      │               search/ (hybrid FTS⊕vec engine)                  │
│      ├─ pipelines/   ingest, postprocess, drawing_ocr, image_ocr,   │
│      │   quizgen, convert/                                          │
│      │               compose (AI-composed material)                  │
│      ├─ ai/          gateway (LangChain chat models behind LLMGateway),   │
│      │              providers/tasks, chat_models, types,                  │
│      │               embeddings, tools, contracts registry,          │
│      │               task runner + shared parsing helpers,           │
│      │               graphs/ (LangGraph chat-turn engine + checkpointer), │
│      │               decide/ (decision funnel, Python reference)           │
│      ├─ math/        equivalence chain, hint-leak guard              │
│      ├─ ocr/         OcrEngine interface + task-routed implementation│
│      ├─ extensions/  extension subsystem (D24): vendored contract    │
│      │               modules, registry, bundled connectors, the      │
│      │               search trio + discovery, the D19 MCP           │
│      │               instance lifecycle                              │
│      ├─ jobs/        durable runner (jobs table, worker thread)      │
│      └─ storage/     dialect-aware engine (SQLite/PG), blobs, fts    │
└──────────────────────────────────────────────────────────────────────┘
         │ (only AI calls leave the machine)
         ▼
   LLM / vision providers (Google, OpenAI-compatible, Anthropic, Ollama…)
```

## Backend layout (`backend/app/`)

| Module | Responsibility |
|---|---|
| `main.py` | App factory: runs Alembic migrations on startup, seeds default profile + task registry, wires gateway/OCR/embedder/describer/jobs |
| `shell.py` | Entrypoint `python -m studyassistant [app\|web]`: `app` sanitizes snap-polluted env (VS Code terminals), starts uvicorn thread + pywebview window with localStorage enabled; `web` runs uvicorn in the foreground (`SA_PORT`, default 8200) and opens the default browser. Launch scripts: `scripts/{webapp,dev,app}.sh` / `pnpm {webapp,dev,app}` |
| `ai/mcp_resources.py` | **MCP stdio adapter + shared resource-tool registry (plan 258 T3.1; plan 243 H1A proposals/H1B staged selections)**: `python -m studyassistant mcp` runs a binding-bound **stdio** server over `services/mcp/{bindings,service,tool_registry}.py`, requiring `SA_MCP_BINDING_TOKEN` (verified on every call; no `profile_id`/user args, no oldest-profile fallback, no per-call SQLite) and exposing the explicit registry allowlist (fifteen tools when the default-off stage flag is off; sixteen with `study_stage_selection` when enabled): the twelve read tools (`list_courses`, `get_node_overview/materials/concepts/exercises/quizzes/notes/flashcards`, `get_course_mistakes/plan/due`, `get_node_context`) requiring `study.read`, plus `study_propose_note`, `study_propose_card` and `study_get_proposal` requiring `study.propose` (Class-B `hitl_card` proposals; no direct write/approve tool), plus the flag-gated `study_stage_selection` requiring `study.stage` (default-off DB flag `mcp_stage_enabled`; forwards only that tool over the authenticated product-local loopback route `POST /api/v1/local/mcp-stage` to the running app process whose volatile `StageSelectionStore` owns the payload; no model/note/card/FSRS/course-content read; claim/save/discard is native). Pair via session management `POST /api/v1/me/mcp-clients/pair` + exact loopback bootstrap `POST /api/v1/me/mcp-clients/exchange`, manage list/rotate/revoke/audit under `/api/v1/me/mcp-clients`, and read the canonical exact-session descriptor at `GET /api/v1/mcp-server/descriptor` (`GET /api/v1/ai/mcp` is its deprecated alias; `stage_enabled` reflects the boot-snapshot flag and omitted/off stage tool). Pair/exchange accepts `study.read` + `study.propose` (including propose-only) and accepts `study.stage` only when the effective shared flag is on; native session-only `/api/v1/proposals` list/detail/approve/reject creates the note or card only after learner approval (no `FsrsState`), native `/api/v1/staged-selections` claim/consume/discard creates one receipt evidence row or nothing (plan 243 H1B), binding revoke/epoch/restore expire proposals/staged receipts and clear volatile payloads, and the plain-dict MCP proposal/stage result/error shapes remain pending family-contract alignment. The `/selections` UI and the evidence v3 external-locator/origin-chip frontend are lazy-loaded; stage payloads live only in app memory (never SQL/PostgreSQL/blobs/data-dir/backups/logs) and the `/selections` route/notification count never expose content. `get_node_context` runs the shared `ContextResolver` (FTS-only, no embeddings) filtered to the verified binding's allowed node subtree when node-limited (`scope='course'` rejected); every call writes redacted audit rows and is subject to epoch/restore fail-closed recovery. Remote MCP/OAuth stays off (`SA_MCP_REMOTE_ENABLED=false`); logs forced to stderr (stdio purity); the mcp launch path never imports `app.main`. Lives under `ai/` per (fastmcp/mcp imports are AI-layer — alignment gate R2) |
| `api/` | Routers (health, materials, blobs, search, folders, courses, **plan/genesis/nodes — domain routers**, chat, quiz, exercises, ai-settings, my_ai_settings personal `/me/ai` settings, ai context preview, extensions), `/ws` endpoint, Pydantic DTOs |
| `core/` | `Settings` (pydantic-settings, `SA_*` env), structlog logging, keyring secrets, in-process EventBus with threadsafe publish, `jsonpatch.py` (RFC-6902 apply-patch for widget state) |
| `domain/` | SQLAlchemy 2 models in a package (54-C): `models/core.py` (profiles/courses/tree), `models/content.py`, `models/study.py`, `models/chat.py`, `models/ops.py` (jobs/analytics/trash/skills) — `models/__init__` re-exports everything; single source of truth for Alembic autogen |
| `services/` | Business logic over the models, grouped by domain (54-D): `content/`, `study/`, `knowledge/`, `platform/`, `search/` (see ai.md / features.md for behavior) |
| `services/platform/chat/` | **The chat service package** — the former 1,649-line `platform/chat.py` split along its real seams: `service.py` = `ChatService` (session/message/branch CRUD + turn orchestration + thin proposal glue delegating to `proposal_actions.py`) plus the engine-shared turn vocabulary (`CHAT_TASK`, `STOP_MESSAGE`, the `MAX_*` round budgets, `TurnPrep`, `Emitter`, `proposal_out`); `turn_context.py` = the `TurnContextMixin` (quiz/exercise guards, notes preview, structure block, mention registry, `attach`); `tools.py` = the `ToolsMixin` tool seam (`_discover`/`_search_web`/`_fetch_url`, FIND/READ, `_handle_quiz_tool`, `_run_resource_tool`); `errors.py` = `ChatError`. Pure move, rules: no facade — callers import the submodules; the engine-only prompt/tool-line helpers (`flatten_prompt`, `_native_call_args`, `_tool_result_summary`) live with their sole consumer in `ai/graphs/chat_turn.py`. Proofs: empty regenerated-OpenAPI diff + test-count invariance |
| `core/vocab.py` | StrEnum vocabularies (55-A): JobStatus/JobType/MaterialKind/MaterialStatus/AttemptMode/ComposeKind/Capability/ProvenanceKind + `WsTopic` factories — closed sets never appear as bare literals; DB columns stay strings |
| `pipelines/` | Multi-step flows: ingest (PDF text / OCR / native / office-web conversion via `convert/` / AV transcription), postprocess (embed + index cards), drawing_ocr + image_ocr (background transcription of drawings and extracted document images), quizgen (blueprint → LLM → validate → repair), compose (D + 70: quality gates + async job), **url_import: parser-driven URL imports — dispatches the ordered parser registry over a link material's `source_url`, fills the extraction (html/youtube) or downloads the file into the blob store and enqueues standard ingest (direct_file)** |
| `parsers/` | **URL parser registry**: `URLParser` protocol (`matches`/`fetch` → `ParsedDocument{title, markdown, metadata, kind_hint, blob, mime}`), ordered first-match-wins — `youtube` (yt-dlp metadata + captions, manual before auto, material language → en, `[mm:ss]`-anchored transcript, honest `parse_note` when captions are missing; extractor failures name the URL and suggest updating yt-dlp), `direct_file` (extension-keyed download to the blob store with the 200 MB upload cap + HTML-content-type guard), `html` (wraps `perform_fetch` + `html2text` — the same implementation behind `import-url`). Parsers are pure fetch+convert and never execute user code; yt-dlp entry points are module-level functions so tests inject fakes (no network). This package STAYS with the content pipeline (`pipelines/url_import` + the materials API import it) — the MCP parse-contract adapter registers into it at composition time from the extension subsystem home (D24) |
| `ai/` | Model layer — see [ai.md](ai.md) |
| `math/` | Deterministic math trust layer — see [math-verification.md](math-verification.md) |
| `ocr/` | `OcrEngine` interface; `GatewayOcr` routes page images through the `ocr` task (any assigned vision model); `imaging.py` caps the long edge and re-encodes payloads (WebP q85) before any vision call |
| `extensions/` | **The extension subsystem home (Phase 7)** — one package for every extension-shaped concern: vendored family contract modules (`contract.py` envelope validator, `polite_http.py` the D5 polite runtime, `conformance.py` the authoring kit — byte-identical to `the family contract canonical/` via the sync scripts, mirrored at repo-root `contracts/`), `registry.py` (bundled manifests validated at registration against the vendored envelope schema — throws, never half-runs; declared-capability gates per D3), `errors.py` (the charter 15-code typed error model + the D4 projection from the vendored `SearchError` taxonomy), `instance_status.py` (the D21 `ok \| degraded \| failing \| stale` + `needs-config` surface, computed without a migration), `search/` (the vendored trio + the app shell `provider.py` — providers/keys/fallback in `Profile.preferences` — and `discovery.py`), `runtime/` (`mcp_parse.py`, the T3 MCP parse-contract adapter), `mcp_servers.py` (the D19 instance lifecycle over the `mcp.servers` preference rows), and `builtin/` (the bundled connectors `external-sources`, `discovery`, `mcp` — one dir each with the charter-envelope `manifest.json` plus, since, a `docs/` tree bound by the manifest `docs` pointer and validated at registration — `docs.py` is the shared validation/landing/markdown-law helper, `GET /extensions/{id}/documentation` the serve seam). Since the `external-sources` bundle also holds the **SourceAdapter family**: `providers.json` (provider catalog data), `providers.py` (registry validation), `adapters/` (WebDAV, Google Drive, Dropbox, OneDrive, Zotero, AnkiConnect behind one `list`/`changes`/`fetch`/`auth_probe` seam), and `engine.py` (the provider-agnostic reconciliation/suggestion/accept loop). The full authoring/operating surface — contracts, registration shapes, security posture, reference — is the chaptered **Extension SDK set at [docs/dev/sdk/](sdk/overview.md)**. `services/search/` (hybrid knowledge retrieval) and the external-source **scheduler** stay in `services/` — orchestration, rule 4 |
| `search/` | *(moved — see `extensions/`)*: the web-search provider trio, chat SEARCH/FETCH shell and the discovery registry live in `extensions/search/` since Phase 7; `services/search/` remains the hybrid FTS/trigram/vector retrieval engine (`GET /search`; hits annotated post-search with `nodes` placements from `material_links`) |
| `storage/` | Dialect-aware engine (SQLite WAL/foreign-key/busy-timeout pragmas + sqlite-vec load; PostgreSQL 16 + pgvector in web mode); content-addressed blob store; FTS sync; vector store |
| `jobs/` | Claim-based worker **pool** over the `jobs` table (default 4 workers) — durable, crash-safe: failed jobs are recorded + **logged** (structlog `job_failed`), the worker pool continues, **`running` jobs left by a restart are reclaimed as `failed`/interrupted on startup**, and an optional per-job timeout (`job_timeout_sec`) is available; progress via EventBus → WS. **Retry surface (2026-08-27): `api/jobs.py` exposes `GET /jobs` (`/summary`), `POST /jobs/{id}/retry` and `POST /jobs/retry-failed`; a failed job is retriable iff its type has a registered handler and isn't a chat turn — retry resets status→queued, clears error/stage, wakes the pool**. **Cancellation (54-A): `cancellation.py` + terminal `cancelled` status — cancel-on-purge, cooperative checkpoints, commit-time stale re-checks; `payloads.py` TypedDicts type every enqueue/handler payload (55-C)** |

## Frontend layout (`frontend/src/`)

| Directory | Contents |
|---|---|
| `app/` | TanStack router (all routes), providers in `main.tsx` (Query, MotionConfig with `reducedMotion="user"`) |
| `features/` | home, library (Nemo-style navigator: breadcrumbs/grid-list/context menu + material detail page), courses (tree, outline, **`NodeWorkspace` tab host + `workspace/` per-tab components since**), ai (uniform generate dialog, AI-hint card), chat (sidebar, streaming, **turn-trace timeline + `tools/` per-tool registry**), quiz (generator, runner, import/export), scores (history, mistakes), exercises (player, hints), settings (providers/models/tasks) |
| `components/` | Block renderers (text+KaTeX / math / mermaid / table / code / drawing / **chart via Plotly.js / geo via JSXGraph — both lazy-loaded**), **`widgets/` interactive-widget registry** (checklist/choice/slider/equation_input/numberline + chart/geo, `getWidgetComponent` dispatch), `MathInput` (MathLive), `DrawCanvas` (pen/eraser/pressure handwriting), ui primitives, layout shell (**`FileDock`** — the URL-driven docked right-rail file/notes panel mounted by `AppShell` between `<main>` and the chat dock) |
| `features/library/` | Nemo-style navigator, material detail, **`SplitStudyPane`** (material ⇄ note split study) |
| `lib/` | **`api/` package (54-B): the typed API client split by domain** (client core, materials, courses, chat, quiz, exercises, notes, flashcards, analytics, jobs, settings, system, ai, sources, folders) — request/response types come from **`api-schema.d.ts`, generated from `openapi.json` by `pnpm api:types` (55-B; CI drift-guards both artifacts)**; WS client; `constants.ts` (55-D: `WsTopic` builders + `storageKeys`, mirroring the backend's `core/vocab.py`); `offline/journal.ts` (the client journal — IndexedDB ops/blobs, a cross-tab lease, idempotent `client_op_id` replay and per-op failure isolation; capture is its first entity, 93/100 extend it); `dock-store.ts` (right-rail geometry owner — file + chat panel widths with per-panel persisted bounds, a deterministic squeeze policy, and the `useRailResize` handle shared by both rails); i18n (react-i18next, `en` catalog, hardcoded-string lint error), `ui-overlays` (zustand signal: full-screen overlays call `useCloseFloatings` on mount so the shared `Popover` closes any open floating panel instead of painting above the overlay) |

## Runtime behavior

- **Startup**: migrate to head → **boot integrity check** (corrupt
  `study.sqlite3` quarantined as `corrupt-<ts>.db`, newest valid backup
  restored automatically — SQLite-only repair; event recorded in
  `last-recovery.json`) → seed default profile + task
  assignment rows + purge expired trash → start job runner + scan scheduler +
  **external-source scheduler** + **backup scheduler** threads →
  serve built SPA from `frontend/dist` (or hint to build it).
- **Jobs**: upload → `ingest` job → extraction + chunks + FTS (+ `postprocess` job for
  embeddings & LLM index cards, best-effort). Chat turns and tutor hints run as jobs
  too, streaming progress over WS topics `chat:{id}` / `jobs:{id}`.
- **Automatic backups**: `BackupScheduler` writes a validated full
  archive (snapshot DB + blobs + manifest) to `backups/` shortly after startup
  and every `SA_BACKUP_INTERVAL_HOURS` (default 24); retention 14 dailies + 8
  weeklies; optional `SA_BACKUP_SYNC_DIR` copy (atomic rename) for off-machine
  redundancy; runtime overrides in `backup-settings.json`; manual download
  export + upload/stored-by-name restore stay available.
- **External web sources**: `ExternalSourceScheduler`
  polls enabled `external_sources` (RSS/Atom via feedparser over httpx,
  YouTube channel/playlist via yt-dlp flat extract, site-filtered SearXNG/
  Tavily search) on their per-source due times (min 15 min politeness); every
  new item lands as a `suggested` **suggestion** — never a material, never an
  LLM call; overlap guard prevents stacked scans of one source, feed/yt-dlp
  metadata is untrusted (HTML-stripped, http(s)-validated), errors isolate per
  source into `last_scan_error` and publish on WS `externalsource:{id}`.
- **Extension subsystem (Phase 7)**: study hosts the charter
  **connector** kind at T0/T1/T3 with the D24 home (`backend/app/extensions/`,
  vendored artifacts at repo-root `contracts/`) — three bundled connectors
  (`external-sources` declaring `sync`, `discovery` declaring `chat-tools`
  with the read-only DISCOVER tool, `mcp` declaring `secrets` for the T3
  MCP instances), capability use gated by registry-declared data (D3), the
  charter typed-error model with the D4 projection from the vendored
  SearchError taxonomy, and MCP servers surfacing as D19 instances (family
  status vocabulary + declared `discovery | parse` tool contracts, computed
  without a migration; `GET /mcp/charter` serves the T3 perimeter
  disclosure verbatim). The complete surface — instance lifecycle, tool
  contracts, keyring sealing, security posture, reference tables — is
  documented as the chaptered Extension SDK set:
  **[docs/dev/sdk/](sdk/overview.md)**. Sync orchestration (the
  external-source scheduler), persistence shapes and the AI-layer MCP client
  (`app/ai/mcp_client.py`) stay exactly where they were.
- **WebSocket**: `/ws` with subscribe/unsubscribe/publish/ping frames; the backend
  EventBus bridges worker threads to subscribers via `publish_threadsafe`.
- **Storage**: SQLite (`study.sqlite3`, WAL mode) or PostgreSQL 16 in web
  mode — one dialect-aware schema — FTS5/tsvector full-text,
  sqlite-vec/pgvector vectors (the `content` space runs on a provisioned
  `vec_<8hex>` table — pgvector/HNSW or sqlite-vec vec0 — with `chunk_vecs`
  kept as the dual-written compatibility store), originals in
  a content-addressed blob store (`blobs/ab/cd/<sha256>`) — dedup by
  content hash, never modified.
- **Data dir**: `~/.local/share/StudyAssistant/` (`study.sqlite3` on
  desktop/tests — web mode runs PostgreSQL; `blobs/`, `cache/`,
  `thumbnails/`, `backups/`, `backup-settings.json`, `last-recovery.json`). Config
  via `SA_*` env vars; API keys only in the OS keyring
  (`StudyAssistant` service; system providers use `provider:<id>`, personal
  account providers use `user:<user-id>:provider:<id>`), each value sealed under
  `SA_DATA_KEY` with the family cipher (`nx_auth.atrest`). Provider rows carry
  `scope` (`system`/`user`) and a deterministic `keyring_ref` that
  `app/ai/scope.py` validates before every secret read/write; keyring deletion
  is best-effort after commit.
- **AI configuration scopes**: Study has two AI config scopes. Personal
  `/api/v1/me/ai/*` settings are owner-implicit account settings keyed by
  `users.id` (shared across the account's profiles; preset-only, no custom/
  local endpoint, no embeddings, no personal budget). System `/api/v1/ai/*`
  administration is admin-only with `AI_CONFIG` step-up and owns shared
  embeddings plus instance defaults. Every task declares a required
  `scope_policy`: `system_only` tasks (`embeddings`, `mcp_tool_call` ledger)
  ignore all personal/course layers, stray rows and personal/course surfaces,
  while `user_overridable` tasks (the other 17 and all decision slots) resolve
  course override → course default → user task → user default → system task →
  system default → unassigned. The admin/system persona-localize route passes no
  owner (system-only) while user localization uses the account override.
  Course requests resolve the owner through `courses.profile_id →
  profiles.user_id`, validate supplied course ids against the bound profile
  (hidden 404) and reject explicit owner/course mismatches. See
  [ai.md](ai.md), [api.md](api.md) and [security.md](security.md).

## Security posture

Identity, sessions, profiles, and admin user management come from the family
auth-kit mounted at `/api/v1/auth/*`, `/api/v1/me/*`,
`/api/v1/admin/*`; the threat model (identity-auth §20) lives in
[`SECURITY.md`](../../SECURITY.md) (see also [security.md](security.md)).

- **Dual-mode exposure:** desktop binds `127.0.0.1` on a random port and opens a
  bare loopback URL with boot-bound HttpOnly SameSite=Strict shell and
  desktop-CSP-marker cookies armed from a one-time pywebview js_api code
  exchanged same-origin in a JSON body (or loopback login/refresh); web runs
  `SA_HOST=0.0.0.0` behind nginx (the shipped `nginx.conf` is HTTP-only for
  loopback/VPN/dev; `nginx-TLS.conf` + HSTS with `SA_PUBLIC_URL=https://…`
  deriving cookie `Secure` for internet-facing). `/api/v1/desktop/*` mounts only in desktop mode.
- **Auth is deny-by-default:** every `/api/` route requires a session (401)
  except the auth/health/docs/shell-exempt prefixes; cookie sessions +
  double-submit CSRF, bcrypt ≥12, lockout (5 failures ⇒ 423 for 15 min),
  per-IP (10/min) and per-email (30/min) rate limits. `X-Profile-Id` is
  ownership-bound per §15 (server: absent ⇒ 400, foreign ⇒ 403; desktop:
  last-used fallback) and out-of-ownership rows answer a hidden 404.
  Instance `auth_mode`/`demo_mode` are DB-stored, init-only facts (§4/§13);
  mode changes are admin actions with password re-verification (§4.5,
  audited); demo instances admit one fixed credential-free `demo` principal.
- API keys never touch the DB, logs, or files — keyring only, masked in every API
  response (`••••1234`). Token material is three separate per-instance keys
  (`SA_SESSION_KEY`/`SA_REFRESH_KEY`/`SA_DATA_KEY`, else 0600
  `auth_keys.json`) — never derived from each other.
- Parameterized SQL only (SQLAlchemy core/ORM); every domain query filters on
  the bound `profile_id` (ownership, not just UX).
- Upload size cap (200 MB); blob ids validated (strict sha256 pattern) before serving.
- `eval`-based chat calculator runs with an empty builtins namespace, a math-function
  allowlist, and dunder/charset guards; deterministic grading goes through the
  SymPy equivalence chain, never the model's verdict.
- Audit: identity and admin flows append to `audit_events`; no API endpoint
  edits or deletes the trail.

## Datastore adoption (2026-09-24)

Study adopted the family datastore standard: **SQLite (`study.sqlite3`) for
desktop/tests, PostgreSQL 16 for web/server**, one dialect-aware schema with
Alembic migrations verified on both dialects (raw-DDL twins where needed).
The web database is `neuronection_study` (family `neuronection_*` naming) with the two-role
split — `neuronection_study_owner` for migrations, `neuronection_study_app` as the
least-privilege runtime role — backed up via `pg_dump -Fc` (compose backup
sidecar + `scripts/backup.sh`/`scripts/restore.sh`, restore drill in
`docker/README.md`). "SQLite everywhere" clauses are superseded;
its single-`SA_DATA_DIR`-volume and desktop-deps-excluded clauses stand.
