# Changelog

All notable changes to **Study Assistant** are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Release history from before the public launch lives in the
[git tags](https://github.com/neuronection/study-assistant/tags) and
[GitHub Releases](https://github.com/neuronection/study-assistant/releases).

## [Unreleased]

### Added

- **Account session surface and avatar-erasure coverage align with the auth kit (plan 86d).** Study's Settings → Account session list now renders each family's IP, device/user agent and last-seen time from auth-kit device facts (introduced in auth-kit 0.8.0; this slice pins the merged auth-kit PR #18 commit `b9c5c777`, which is after v0.9.0 on main and also carries the H0 commits), alongside created/expiry and the current-session marker, and offers a confirmed **Sign out other sessions** action that calls `POST /api/v1/me/sessions/revoke-others`, keeps the current session signed in, refetches the list, announces success/error with focus management, disables while pending, and ships copy in en/de/el/es/fr/zh-Hans. Profile timezone now renders a stored `UTC` as UTC while an unset timezone renders “Not set” and saves as `null` without silently persisting UTC. Adopts auth-kit PR #18 behavior: `GET /api/v1/me/sessions` responses carry `Cache-Control: private, no-store`/`Pragma: no-cache`, and expired-unrevoked session device facts (`ip`, `user_agent`, `last_seen_at`) are lazily cleared and persisted while active rows keep their facts and revoked rows retain documented `last_seen_at` semantics. Adds wrapper/type updates, frontend tests and updated docs; backend tests and docs record account-deletion avatar-byte erasure through Study's product-owned post-commit media hook (called once, owner-scoped so reference stripping only touches the erased user's own personas/drafts and shared avatar/tag bytes referenced by another owner's persona, draft, system persona, profile or material survive; reclaim failures stay sweep-discoverable), with no auth-kit `on_user_delete` callback or release/tag bump required (the pin bump to merged PR #18 is recorded). No remote, flag or admin scope change.
- **Study staged-selection UI, evidence v3/provenance and docs (plan 243 H1B T3, frontend + backend descriptor field + docs).** Adds the lazy `/selections` route and `features/selections/` (Pending/All filters, cursor pagination **Load more**, metadata-only rows, `?receipt=<id>` deep link, claim preview with an in-memory one-time claim nonce, focus-trapped save/discard confirmations with focus management on preview/result/error/expired transitions, inert plain-text selection preview with no active HTML/Markdown/links/images, external/unresolved v3 locator details, display-only target hints “Suggested by client — choose target yourself”, exact memory-only/backup disclosure, retention choices Excerpt/Reference only/Redacted with Redacted-by-client marker and excerpt disabled/default reference-only for redacted or empty text, result evidence id and View evidence, and explicit empty/loading/offline/network/session-expired/session-unavailable/wrong-profile/forbidden/hidden-not-found/expired/unavailable/revoked/already-claimed/conflict/feature-disabled/store-unavailable/restart-required/platform-unsupported/rate-limited/validation/error states with live-region announcements for claim/save/discard/expire/conflict; no content or nonce in URL/storage/analytics and only the opaque receipt id in query). Adds typed no-store `lib/api/stagedSelections.ts` wrappers, separate `pending_staged_selections` notification bell/`/notifications` count and link to `/selections`, and Settings → Connected clients `study.stage` scope offered only when the canonical descriptor confirms both `stage_enabled=true` from the boot snapshot and `stage_platform_supported=true` (fail-closed backend descriptor field; Linux/macOS supported, Windows v1 unsupported with localized platform-unsupported status; never while loading/error/off, with the “no model calls, no notes/cards” disclosure and updated scope/audit-label copy; no admin settings UI/route). `/selections` applies the same fail-closed descriptor gate with distinct localized checking, unavailable and unsupported states and issues no list/detail/claim requests until confirmed supported. Evidence v3/provenance: `sourceLocator.ts` treats schema-v3 locators as external/unresolved (never legacy v1/source) with version-aware legacy detection and localized locator summaries passed through consumers, `EvidenceInspector` labels v3 “External selection — not verified against Study source” and never queries source summary/relink/jump, unknown/future schema versions are not labelled v1, `EvidenceOut.client_binding_id` drives a shared origin chip resolving the binding label (including revoked bindings) else `created_via`/“Client unavailable” (never a raw token), and evidence caches keep v3 fail-closed retention behavior. Adds complete copy in en/de/el/es/fr/zh-Hans, axe/keyboard/focus tests, API/page/notification/settings/sourceLocator/provenance/evidenceCache tests, and regenerates `frontend/openapi.json` + generated `api-schema.d.ts` from the backend OpenAPI. `lib/i18n.ts` now loads the English catalog as a lazy chunk awaited before the first render (other locales remain lazy) with a regression guard test so the new copy stays inside the bundle budget. Docs: root `SECURITY.md`, `docs/user/{chat,privacy-and-security,backup,settings}.md`, `docs/dev/{security,api,data-model,architecture,ai,deployment}.md`, `backend/.env.example` bootstrap-seed comment (default-off DB flag, owner-only ops/SQL runbook + mandatory restart, no admin route/UI), platform matrix (Linux `/proc`; macOS capability/HMAC fallback; Windows unsupported v1) and host matrix (`SA_HOST=localhost`/`0.0.0.0`/`::`/LAN disables discovery/`stage_unavailable`; browser mode uses actual loopback bind host), child startup restore-marker/row-None exits `epoch_unavailable` (read/propose unavailable until app boots), restore forces flag off and audits `mcp.stage.restore_reset`, `docs/STATUS.md` and this entry. No flag enablement; the only backend product change is the fail-closed `stage_platform_supported` descriptor field (with regenerated OpenAPI/types); no remote MCP/OAuth/Cloudflare/Desktop/real-harness claim; residuals (app memory swap/core-dump, same-OS-user discovery trust, app-must-be-running, single process, refresh-only logout 401, deferred admin surface, PG CI-only twins) documented.
- **Study staged-selection receipt/claim/evidence backend (plan 243 H1B T2b checkpoint).** Adds the app-owned volatile bounded `StageSelectionStore` (10-minute draft TTL, 24-hour tombstone, per-receipt/global/per-profile/byte caps, per-binding 10/min sliding rate limit, keyed/versioned claim session-family and local-boot indices, redacted repr, sweeper, clear/reserve/commit/rollback ordering) and the shared stage service: closed `study_stage_selection` shape/canonicalization/65,536-byte cap, UUIDv4-only `client_operation_id`, strict non-null optional fields, raw supplied `approved_until` MAC with 30-second past skew and 5-minute server cap, omitted-optional MAC canonicalization, duplicate-unique idempotent replay/operation conflict/tombstone ordering, readable-previous/unknown-fail-closed MAC verification, target-hint ownership/allowlist/display-only validation, shared evidence text/label/question validation, exact allowlisted `local_ipc` audit details, and no model/note/card/FSRS/course-content reads. Adds the session-only `/api/v1/staged-selections` list/detail/claim-preview/consume/discard API (4 KiB body caps, CSRF/machine/anonymous refusals, hidden 404 foreign/malformed receipts, claim nonce/session lease and discard policy, 10-minute expiry, lazy expiry/payload-unavailable sweeps, no-store responses) whose consume creates one canonical `study_evidence` row (`evidence_kind=receipt`, `created_via=external_harness`, `client_binding_id`, stored retention, excerpt-only quote/quote_mac, external v3 locator `coordinate_space=external` with revision/unit key, `verification_state=unverified`, repeat-consumed/tombstone branch before payload presence and evidence-deleted result without re-creation). Extends evidence serialization/`EvidenceOut.client_binding_id`, v3 locator non-source handling in `locate.py`/`evidence_turns.py`, binding revoke/epoch receipt expiry+payload clear, profile-delete/logout/logout-all/per-session/revoke-others logout observer purge (full pre-app principal fallback, exact `revoke-others` path distinction, refresh-only logout 401 residual tested), user-invalidation callback purge, notifications pending staged-selection count with lazy expiry, boot store clear/payload-unavailable and flag-off stage-disabled expiry, `ScanScheduler` bounded content-free stage-receipt sweep, and restore/boot/epoch tests for flag-off/audit-once/savepoint-failure/generation/absent-row/downgrade/re-upgrade/snapshot setter equality plus sentinel scans across SQLite/WAL/SHM/backup/data-dir/logs (PostgreSQL twins authored CI-gated; local PG skip is not a pass). No T3 frontend/docs, no remote/OAuth/Cloudflare/admin settings route/UI, no flag enablement, no push/PR/merge.
- **Study local-harness stage-selection IPC/auth/platform primitive (plan 243 H1B T2a checkpoint).** Adds migration `0055_study_stage_receipts` with the durable `context_receipts` operational metadata table (closed status/intent/selection-kind/retention/expire-reason vocabularies, portable SQLite UUIDv4 CHECK and PostgreSQL regex twin, composite `(binding_id, profile_id)` ownership FK, receipt/claim/retention/tombstone CHECKs and indexes, no payload/content columns), `study_evidence.client_binding_id` provenance column, `mcp_audit.created_via='local_ipc'`, composite ownership unique indexes on `mcp_bindings`/`courses`, and the DB-authoritative `instance_settings.mcp_stage_enabled` flag with trigger-only generation row (`mcp_stage_enabled_generation`): SQLite exact two-trigger set (`trg_mcp_stage_enabled_ins`/`trg_mcp_stage_enabled_upd`) and PostgreSQL one trigger `trg_mcp_stage_enabled` over `mcp_stage_enabled_generation_bump()` with function-side INSERT/UPDATE actual-value-change guard (runtime verification checks owner-installed `pg_proc`/`pg_trigger` definitions before any DDL so DML-only app roles perform zero DDL when migration objects match; missing/wrong objects repair or fail closed content-free); downgrade sets the flag off (inserting absent-row `"0"`), drops the defined trigger set/function and deletes generation before dropping the new schema, re-upgrade stays off. Adds `stage_flag` shared boot snapshot `(value, updated_at, generation)`/effective-flag fail-closed helpers, env bootstrap seed only when the row is absent (default off), `force_stage_flag_off` reset helper (upserts absent row, canonical UTC persisted tuple + snapshot setter callback, deletes receipts, clears stage store, audits once through `audit_events` with typed `AuditDetails` keys and per-caller savepoint/commit-then-audit strategies), restore reset wiring (clears the in-memory stage store before DB swap, forces the flag off with commit-then-audit reset/snapshot refresh immediately after post-swap migrations and on every post-swap failure path including cache/blob preparation, with guarded content-free cleanup preserving the original restore error), `ContextReceipt` model, typed `McpAuditDetails` stage keys, and stage tool/capability registry entries gated dynamically by the effective flag (descriptor omitted/`stage_enabled=false` when off; direct child execution blocked before DB/audit). Adds the always-mounted/extracted product-local exact `machine` route `POST /api/v1/local/mcp-stage` (hidden 404/403 on server/web/unavailable topology before auth-kit, loopback peer/Host, 66,560-byte body cap, `ProfileBindingMiddleware` machine skip, `LocalStagePreAuthMiddleware` canonical path/method/query rejection and duplicate Host handling before auth-kit, capability and HMAC handshake probe 401 with proof headers, bounded single-use nonce cache, same-connection client proof verification and post-proof handler marker, effective boot-snapshot `study.stage` binding gate, lazy T2b stage-service barrier) and canonical per-user 0600 discovery file (atomic write, own-data-dir boot-mismatch stale cleanup preserving other live instances, explicit linux/darwin platform allowlist, Linux `/proc` process identity, macOS capability and HMAC fallback, Windows unsupported), plus the same-connection send-time stdio child forwarding client accepting `Connection: close` responses, explicit `epoch_unavailable` child startup fail-closed and `ensure_epoch_ready(manage_stage_flag=False/True)` owner-reset boundary, `api-surface` exception/extracted route, schema inventory/lifecycle/schema-contract docs, and T2a IPC/migration/registry/flag tests with PostgreSQL-gated twins. Staged claim/consume service + native API/UI, evidence v3/provenance, session/logout/revocation integration and the stage store/sweeper remain T2b; no remote MCP/OAuth/Cloudflare/Desktop support, admin HTTP settings route/UI or admin-surface/settings-map change is added; all flags remain default-off.
- **Personal AI account overrides and Instance AI admin scope (plan 243 T1–T3/T5).** Study now has two AI configuration scopes: each authenticated account gets a personal **AI** tab (`/settings?tab=ai`) backed by owner-implicit `/api/v1/me/ai/*` routes, and admins get a separate **Instance AI** tab (`/settings?tab=ai-admin`) for system `/api/v1/ai/*` settings. Migration `0054_study_ai_user_scope` adds `providers.scope`/`user_id` with owner/scope consistency CHECKs and partial unique names, account-scoped `user_task_assignments` and `user_default_task_assignments` (embeddings forbidden), deterministic keyring refs `provider:<id>` vs `user:<uid>:provider:<id>`, and retires/forbids course-level embeddings rows. Resolution order is system capability default → system task → user capability default → user task → course capability default → course task, with embeddings system-only; personal settings are keyed by `users.id` (shared across profiles), course work resolves the owner via `courses.profile_id → profiles.user_id`, request `course_id`s are validated against the bound profile (hidden 404), and explicit owner/course mismatches are rejected. Personal `/api/v1/me/ai` routes require only an authenticated session (no admin or step-up), are preset-only with no custom/local/base-url endpoint in v1, reject/omit embeddings and system labels, ride the AI rate-limit bucket with a 64 KiB body cap, and hide system cost/budget views; budgets and interactions remain system-global with no per-user cost attribution. System `/api/v1/ai/*` administration stays admin-only with fresh `AI_CONFIG` step-up (including `PUT /providers/{id}/set-default` after the system-row 404 check), and system routes cannot address personal rows (foreign/user rows hidden-404, including admins on `/me/ai`). Provider errors are bounded and sanitized (URL userinfo/query/fragment, bearer/API-key headers/shapes and live key removed; Google model, transcribe, embeddings and LangChain chat calls use `x-goog-api-key` or the bearer header, never a query parameter) across API responses, job/lecture/editor persistence, chat/streaming/ledger logs, retrieval logs, `ai_interactions` and backup exports; the decision resolver cache is key-free, bounded LRU (256), resolves the effective scope before revision checks so explicit owner/course mismatches return `UnconfiguredResolution` instead of leaking `ScopeMismatchError`, and is invalidated on provider/model/task/user flushes and restore; OCR owner threading covers quiz/solve recognize. `0054_study_ai_user_scope` downgrade clears surviving model refs and deletes user-scoped models before providers on SQLite and PostgreSQL, does not delete keyring entries (operator runbook in `docs/dev/security.md`; best-effort post-commit provider key deletion is an accepted residual), and its PostgreSQL twin is authored CI-gated only; PostgreSQL backup restore pre-validates provider references by reading the dump locally with `pg_restore --data-only` (no scratch database or `CREATEDB` from the DML-only app role), then checks database-owner DDL privilege before touching blobs/markers or the live database (503 under the split deployment, runbook restores via `scripts/restore.sh`), and restore never restores API keys. Frontend adds the scoped personal AI tab and admin Instance AI tab (direct admin URL blocked for non-admins), preset-only personal setup with inherited personal/instance labels, hidden personal embeddings note, course overrides without embeddings and redacted non-owner-admin labels, personal onboarding for all accounts (optional when instance AI exists), and six-locale copy; bundle budget green. Course task/default responses now carry authoritative `is_owner`, `has_override`, `model_scope`/`fallback_scope` (own override) and `global_model_scope`/`global_fallback_model_scope` (inherited resolution) metadata so an admin who owns the course can select personal models/defaults and the UI can label inherited personal vs instance models without guessing from `is_admin`; foreign admins receive no owner personal model labels or IDs (`model_id`/`fallback_model_id`/labels/scopes null, hidden override still marked by `has_override`), and owner personal inherited labels/scopes are hidden in global fields too. The course settings UI consumes these authoritative fields instead of an `is_admin`/label-matching heuristic: an admin who owns the course can select personal models/defaults and sees personal inherited labels, while foreign-admin primary, mixed and fallback-only hidden overrides show a disabled neutral **Owner's personal model (hidden)** option plus the hidden-model hint without leaking the owner's model identity. Docs (`ai`, `api`, `data-model`, `schema-contract`, `security`, `architecture`, `frontend`, user settings/courses/privacy/usage/local-ai/getting-started), `capabilities.json` and `STATUS.md` updated. The dev ADR-0069 amendment is recorded; a Property/shared-family audit of the owner-only `ai.tasks` predicate remains pending.
- **Study MCP proposal hardening: atomic decisions, full-content review, restore gating (plan 243 H1A follow-up).** Proposal approve/reject now acquire a SQLite write transaction before reading and use PostgreSQL row locks (`SELECT ... FOR UPDATE` on the proposal, then the course row for card approvals) plus conditional `UPDATE ... WHERE status='pending'` row-count checks, rolling back any side-effect savepoint on a lost claim and serializing duplicate-card checks per profile/course so concurrent double-approve returns the same result, approve/reject races end atomically, and identical-content card proposals create one card. Proposal routes fail closed `503` while `mcp_store_ready` is false after a failed restore and create nothing. List responses retain the bounded 4,000-char preview with truncation flags; detail/decision responses return the complete note body or card front/back. Proposal note tags reject over-60-char items and control/bidi/surrogate characters before digest/storage (no truncation), `study.propose` scope/grant active checks expire pending proposals on revoked/expired grants, note proposals reject internal `sa-drawing://`/`sa-image://` embedded references at parsing and validate drawing blocks before creating notes (tampered drawings mark the proposal stale), and notifications lazily expire pending proposals before counting. Duplicate-card scope is pinned to the same profile/course/node/kind. Terminal proposal payloads are not purged on decision: they remain until the proposal/profile/course is deleted or a backup replaces the store, while linked evidence rows cascade with evidence deletion (accepted residual, no terminal purge/redaction). No schema migration addition; focused concurrency, restore, full-detail, tag/drawing/grant, notifications and MCP tests added.
- **Study MCP Class-B proposals with native HITL approval (plan 243 H1A backend).** Adds `study_propose_note`, `study_propose_card` and `study_get_proposal` to the published MCP capability registry/tool allowlist and stdio adapter while keeping the plain-dict result/error shape (`{proposal_id, kind, status, expires_at, approval_path}`; `{proposal_id, kind, status, expires_at, result_kind?, result_id?}`; `{error: code}`) and redacting all proposal content from audit rows/logs (ids, enums, counts, lengths and digests only). Migration `0053_study_proposals` creates `study_proposals` and `study_proposal_evidence` with closed vocabularies, a binding-scoped idempotency key (`binding_id`, `client_operation_id`) with canonical request digests, retention-snapshotted evidence links, 7-day expiry and a registry entry so orphan-evidence sweeps protect referenced evidence. Pair/exchange enables `study.read` + `study.propose` and still rejects `study.stage`; read tools keep `study.read`, propose/get tools require `study.propose`, allowlists/profile ownership hide foreign resources, and binding revoke/epoch bump/restore expire pending proposals. Native session-only `/api/v1/proposals` routes (list with filters/cursor/limit, detail, approve, reject) enforce profile ownership, CSRF, bearer/anonymous refusals, hidden foreign 404s and structured no-store responses; approval atomically creates the native note/card and evidence links (no `FsrsState`), is idempotent on repeat, marks stale on missing/retention-changed evidence, invalid target or exact duplicate card (`duplicate_card`), and reject is idempotent/conflict-checked. Notifications count pending client proposals; route extraction, schema inventory, OpenAPI and generated frontend types are regenerated. Stage selection (`study_stage_selection`) remains deferred to H1B; no remote MCP/OAuth/DPoP/Cloudflare/Desktop support, approve/write/stage tool or flag change is added (all flags unchanged/default-off).
- **Native client-proposal review UI and Study Connected clients propose scope (plan 243 H1A frontend).** Adds the lazy `/proposals` page (`?proposal=<id>` deep link) with pending/all-status filters, safe inert markdown previews (no Mermaid, raw HTML, remote images or clickable links), shared evidence chips/inspector, client/course/topic origin and lifecycle metadata, focus-trapped approve/reject confirmation dialogs, result links (note editor/review), and explicit loading, empty, offline, network, session-expired, wrong-profile, forbidden, hidden not-found, stale, expired, rejected, conflict, store-unavailable, validation and retryable states. Approval is only sent after confirmation, revalidates server-side, and creates nothing for expired/stale/rejected items; the copy states that no AI model runs and approving a card does not change the review schedule. The notification bell and `/notifications` now show one combined pending count with separate links to chat tutor suggestions and `/proposals` for client proposals; proposal queries remain profile-scoped. Settings → Tools → Connected clients pairing lets the user select **Read study data** (`study.read`) and/or **Propose notes and cards for approval** (`study.propose`) — at least one scope required, propose-only allowed — while **Stage study plan** stays disabled and is never offered; the copy explains that propose only creates pending note/card proposals approved in Study and nothing is written before approval. Adds complete proposal/notification/scope copy in en/de/el/es/fr/zh-Hans, `min-h-11` targets, bidi-isolated identifiers and axe/a11y/unit coverage (`ProposalsPage.test.tsx`, `api.proposals.test.ts`, `ConnectedClientsSection.test.tsx`, `connectedClients.test.ts`, `NotificationBell.test.tsx`, `NotificationsPage.test.tsx`, `router.test.tsx`). No backend, remote MCP/OAuth/DPoP/Cloudflare, Desktop or flag changes; `study_stage_selection` remains deferred to H1B and all flags remain unchanged/default-off. Frontend `pnpm verify` green (API-types, i18n, tests and bundle-budget checks; bundle entry remains inside the 300 kB cap).
- **Study product capability registry with audience projection (plan 243 H0 local slice).** Adds `backend/app/services/mcp/capability_registry.py` as the single source for the existing published read capabilities with explicit `internal|desktop|harness` audiences (Desktop and harness receive the same published catalog) plus internal-only chat capabilities including the quiz-me tool (default audience internal-only; HITL prompt-only capability placeholders and skills/personas are never registered or projected as tools, and internal-risk capabilities are guarded against Desktop and harness audiences). The read-only `tool_registry` allowlist, input schemas, MCP descriptors and live stdio `tools/list` schemas now derive from the registry while preserving the existing 12 MCP tool names and H0 read-only contract. No stage/propose/write/approve/inference/budget tool, remote MCP mount, OAuth route or Cloudflare setup is added; remote remains default-off.
- **Study Settings → Tools → Connected clients UI for local MCP bindings (plan 258 T3.3s).** Adds the user-scoped `tools.mcp-server` settings section at `/settings?tab=tools&section=mcp-server` (single page, no second config page) and `frontend/src/lib/api/mcp-clients.ts` typed against generated `McpBindingOut`/`McpPairIn`/`McpPairOut`/`McpTokenOut`/`McpAuditOut`/`McpDescriptorOut` schemas: lists bindings with client kind/id, profile, closed scopes, course/node limits, expiry, last use, active/expired/revoked/stale status and legacy local-only badge; creates one-time pairing codes through `POST /api/v1/me/mcp-clients/pair` with read-only H0 scope and disabled H1 stage/propose controls, client-side ID/label/allowlist validation and loopback exchange guidance (the browser never calls `POST /api/v1/me/mcp-clients/exchange` and no exchange call is exported); rotates and revokes behind confirmation and reveals the pairing code or rotated token once with copy and an explicit one-time warning, dropping it from state/DOM on close/dismiss and never putting it in URLs, storage, logs, cookies or fetch calls; renders only the redacted audit columns (tool, outcome, time, client label) and never audit `details`, hashes or raw args. Dedicated states cover loading, empty, offline, network, error with request id and retry for retriable kinds, expired session, wrong-profile (`forbidden_profile`/profile-not-allowed), forward-compatible admin-disabled structured codes, forbidden, unsupported (404/405/501), store-unavailable (503/`epoch_unavailable`) and validation errors; remote MCP is shown as disabled (`SA_MCP_REMOTE_ENABLED=false`) with a disabled remote tab and honest no-hosted-OAuth copy. Adds 44px `min-h-11` targets, logical-direction classes, `<bdi>`/`dir="ltr"` isolation for identifiers/secrets, accessible tabs/dialogs/focus/escape handling, axe checks, settings-map pending-section honesty (`tools.mcp-server` home `tools`/`mcp-server`; vendored contract untouched pending T3.5 sync), and complete `settings.connectedClients` + `settings.tabs.mcp-server` copy in en/de/el/es/fr/zh-Hans. Co-located tests cover API wrapper shapes/no-exchange, helper classification/validation, section states/actions/secret cleanup/redaction, SettingsPage route integration and accessibility; no backend or shell client/auth shell files changed. Frontend `pnpm verify` green (291 files, 2301 tests; entry 296.2/300 kB, initial 737.6/900 kB).
- **Study MCP bound stdio service, local pairing/exchange, canonical descriptor and schema-2 route classes (plan 258 T3.1).** Adds product-owned migration `0052_mcp_bindings` (`mcp_bindings`, `mcp_grants`, `mcp_pairing_codes`, `mcp_epochs`, `mcp_replay`, `mcp_revocations`, `mcp_receipts`, `mcp_payloads`, `mcp_audit`) with server-derived user/profile scope, closed `study.read|study.stage|study.propose` grants (H0 exposes `study.read` only), hashed pairing codes/binding tokens at rest, course/node allowlists, expiry/epoch/revocation, unique `(binding_id, jti)` replay and strictly redacted audit details; `services/mcp` adds `ensure_epoch_ready()` (fail-closed store/uninitialized/restore-marker/expected-epoch checks; bumps epoch, revokes bindings/grants, clears replay/pairing and records epoch/binding/family/receipt/payload revocations before app lifespan or stdio serves; backup restore forces the recovery bump), pairing/exchange TTL/rotation/revocation and closed read-only `tool_registry`. `POST /api/v1/me/mcp-clients/pair` (management) issues a single-use hashed code <=5 min bound to profile/scopes/client; exact loopback `POST /api/v1/me/mcp-clients/exchange` (`bootstrap` `exchange`: loopback peer/Host, same-origin loopback Origin, JSON body, no session authority) returns an opaque 48-byte per-binding token in JSON only; list/rotate/revoke/audit management routes check ownership and reject device tokens. `ai/mcp_resources.py` is a thin stdio adapter requiring `SA_MCP_BINDING_TOKEN` (no profile argument, no oldest-profile fallback, no per-call SQLite), verifies the binding on every call, audits created_via/binding/tool/outcome with ids/enums/digests only and exposes exactly the 12 read resources (`tools/list`/resources/prompts tests pin the allowlist; no stage/propose/write/approve/inference/budget tools). `_get_course_mistakes` now returns only active system `ErrorPattern` rows matching the course's `course_type_id`, closing a cross-profile leak; two-profile tests cover answers/notes/patterns/context. Exact session `GET /api/v1/mcp-server/descriptor` and deprecated `GET /api/v1/ai/mcp` alias headers/telemetry; no hosted OAuth/remote MCP mounts (`SA_MCP_REMOTE_ENABLED=true` fails boot). Pins `neuronection-auth-kit` to merged SHA `484f7855`, wires explicit Study route classes (exact `/api/v1/instance/config` public, exact `/api/v1/instance/update-check` session and auth exemption list kept empty so route-class rules are the sole exact authority, `/api/docs`/`/openapi.json`/`/health`/`/ready` public, shell exchange/desktop exchange bootstrap exchange, exact refresh bootstrap refresh, `/me/mcp-clients*` management except exchange, navigation `shell_exempt` blobs/personas media, conditional SPA `/` build/no-build shapes, `/api` catch-all, configured `SA_PUBLIC_URL` fallback `SA_APP_URL` public origin, readiness-gated fail-closed machine verifier seam) and makes the extractor schema 2 over the byte-identical vendored `contracts/api-route-classes.json`; OpenAPI and generated frontend types regenerated. Security hardening: node-limited bindings reject `scope=course`, filter every context material/chunk/note/concept/hint/related-node/breadcrumb to the allowed subtree, hide other courses from course listing, and require an explicit course allowlist for course-scoped aggregate tools; restore/epoch bumps also invalidate restored auth sessions/refresh families (revoked families + token-version bump), clear pairing/replay/receipt/payload artifacts and keep MCP verifier plus every `/api/v1/me/mcp-clients*` route fail-closed if recovery fails after the DB swap while durably invalidating the on-disk restore marker so the next boot bumps/revokes even if the restored row matches; pairing exchange adds the auth-kit per-identity rate guard plus redacted, retention-pruned/capped/coalesced denial audit, grant/profile/token-rotation checks are rechecked at tool use, unexpected tool errors log only a fixed tool label + exception class (raw unknown names hash to `mcp.unknown`), and missing epoch rows revoke pre-existing epoch bindings before re-initializing.
- **Notebook v4 source projector, isolated worker and flag-gated `.ipynb` activation (plan 118 S2-N-BE).** `.ipynb` is registered unconditionally in `KIND_BY_SUFFIX`/`detect()`/upload routing and linked-folder globs while acceptance stays filtered by `SA_SOURCE_NOTEBOOK_ENABLED`/`source_format_enabled`: with the default-false flag `.ipynb` is detected then refused `503 feature_disabled` before blob/material/revision creation (never `422 unsupported_type`), omitted from `/materials/accepted`, refused on reingest, and an in-flight ingest job leaves `status=pending` with no extraction/chunks/FTS; enabled uploads return the generic `UploadWarningOut.code="notebook_whole_file_upload"` whole-file disclosure and ingest stores bounded `extractor="source"` cell-source-only extraction (`"\n\n"`-joined cell source text) or stores no extraction/chunks/FTS on typed refusal while keeping `status=ready` (never `failed`); `notebook` joins `REINGESTABLE_KINDS`. The strict stdlib notebook v4 projector validates pre-parse file size, an iterative/no-copy nesting-depth pre-scan (`SOURCE_JSON_MAX_DEPTH`), duplicate JSON keys via `object_pairs_hook`, nonfinite constants, top-level object/`nbformat == 4`, ≤500 cells, allowed `code|markdown|raw` cell types, string or string-list `source` joined with `""` preserving CRLF/LF/CR, per-cell ≤256 KiB and projected ≤1 MiB caps, and deterministic character classes (NUL → `binary_or_undecodable`; other Cc/bidi/invisible/lone surrogates → `unsafe_text`; UTF-8 BOM accepted/stripped, UTF-16/UTF-32 BOM rejected); outputs, attachments, metadata, `execution_count` and preserved cell ids are ignored and never emitted. The embedded `NOTEBOOK_WORKER_SOURCE` is executed with `sys.executable -I -B -c` (no child script path; packaging test), explicit stdin/stdout/stderr pipes, `text=False`, scrubbed env allowlist, temp cwd, `close_fds`, `start_new_session` where available, no parent `preexec_fn`; the child sets its own POSIX `RLIMIT_AS`/`RLIMIT_CPU` at startup where available, stdin carries only bounded source bytes, stdout is read with a `NOTEBOOK_WORKER_STDOUT_MAX_BYTES` (+1) bounded loop and strict UTF-8, stderr is bounded/discarded never logged, timeout/over-cap/exception/cancellation kills and reaps the process group (`SIGKILL` + `proc.kill` fallback), and a shared projection gate bounds lazy route and ingest notebook worker spawns global 2/per-profile 1 (busy ingest defers to `status=pending` without extraction/chunks/FTS; async task cancellation sets a worker cancellation event, holds the gate until the child is killed/reaped, and never persists a partial/refused revision). The worker returns only compact UTF-8 JSON unit cell source (`ensure_ascii=False`) with a defensive encoded-size check (`projected_too_large`) and parent recomputes/verifies digests, byte lengths, line starts/counts and safe text, persists `source_units.text` in one transaction with an expected cell-count manifest in bounded `enrichment` metadata, and uses snapshot-local deterministic unit keys `cell-{ordinal:04d}` (never preserved notebook ids; literal `cell-0001`/duplicate/missing ids collide-free; empty cells one unit); `/source` serves notebook capabilities (`outputs_hidden=true`, `symbols=false`), slices/locators reconstruct from stored cell text (no raw-JSON math), malformed/refused revisions surface typed `projection_status=refused` summary codes, unit-key validation returns hidden 404 before flag checks, and projected units carry an expected cell-count manifest so missing/tampered units (including deleted trailing cells) lazily re-project byte-identically; manifest-less legacy units are trusted contiguously on summary reads and repaired lazily when a missing valid-pattern unit is requested via slice or selection (restoring manifest metadata); out-of-range notebook unit keys proven absent by the manifest return hidden 404 without spawning, while in-range missing slices/selections force lazy re-projection before resolution or typed refusal; valid zero-cell notebooks keep one projection while the count cache is warm and require one bounded confirmation after cache reset/restart before remaining stable. Tests cover validation/caps/goldens/leak markers, isolation/timeout/stdout cap (including worker defensive cap)/real asyncio cancellation/rlimits/no-preexec/stdin-env/log sentinels, max-size and 500-cell framing timing, flag gating, concurrent ingest+route gate bounds, and leak scans of extraction/chunks/FTS/search/preview/`source_units.text`/course-export metadata/database dump; the original whole notebook file (including outputs/attachments) remains in blob storage, backups and course-export `blobs/` by design and is disclosed by the whole-file warning.
- **Source-selection evidence, source anchors and material trash/backup integration (plan 118 S2-BE-b).** `EvidenceInput` gains strict `source_selection` (`kind`, `material_id`, `revision_id`, `unit_key`, `start_byte`, `end_byte`; `extra="forbid"`, never accepting client quote/label/locator/digest/path): preview, manual `POST /api/v1/evidence` (either `text` or `source_selection`, exactly one) and chat approval send re-resolve the owned material/revision, lazily project pending/missing units under the bounded gate, enforce format flags, current revision (`409 source_revision_stale`), unit/range UTF-8/CRLF boundaries (`422 invalid_source_range`), the 65,536-byte cap (`413 evidence_too_large`), `validate_evidence_text`, unit-level `source_digest`, v2 locator, deterministic `filename:line` / `filename#unit_key` bounded safe label and keyed selection `quote_mac`/`mac_key_version`; preview DTO widens `source` and exposes `locator`/`source_digest`/`revision_key`, manual/chat persist `study_evidence` with revision/format/locator v2 and canonical selection-field ledger bytes (retention keeps locator/MAC only for excerpt, clears quote/MAC for reference-only, clears all for redacted), and chat send creates the evidence row, links `sel`, detects snapshot mismatch (`409 approval_stale`) and validates v2 source selections without requiring `chunk_id`. `POST /api/v1/materials/{id}/anchors` accepts dedicated strict `SourceAnchorCreateIn` `code_range`/`cell_range` selections resolved server-side (ownership hidden 404, flag, current revision, range/text validation, v2 payload + unit digest, keyed `quote_mac`/`mac_key_version` columns, no anchor label field/validator, no `find_quote`); `PATCH` keeps source payload immutable (`422 anchor_payload_immutable`) with color/note-only updates and rejects rewritten selection/revision/quote fields; list/get/patch responses hide MAC columns, are `no-store`, and fail closed (`409 anchor_integrity_invalid`) unless the source anchor's keyed MAC/version verifies (active/previous ring; unknown/unreadable/missing fails closed) and its revision/unit/range/payload/material ownership binding revalidates; legacy non-source anchor kinds keep nullable MACs unchanged. Turn execution requires the keyed MAC/version and current revision/range binding for v2 source selections (legacy v1 NULL-MAC rows unchanged); error envelopes carry `Pragma: no-cache` alongside `Cache-Control: no-store`. Material trash snapshots now include `source_revisions`, `source_units` (text/line starts/enrichment), `document_anchors` (with MAC columns) and material/anchor-linked `study_evidence` (deduped with link rows), restore re-attaches existing evidence pins without touching quote/locator/MAC, reinserts missing rows, rejects cross-profile rows, bypasses content-hash dedup/merge for source-bearing snapshots and otherwise documents accepted loss for legacy snapshots without source tables (pins stay NULL, no silent re-pin); backups remain full DB snapshots covering both new tables and anchor MACs, with restored/tampered/missing units lazily re-projected identically and source-only unit marker scans. OpenAPI and generated frontend types regenerated; tests cover preview/manual/chat/retention/range/stale/busy/refused/unsafe/label negatives, source anchors/MAC rotation/immutability, trash/legacy-loss/dedup and backup/restore/lazy-reprojection.
- **Source revisions, code projector and bounded `/source` API foundation (plan 118 S2-BE-a).** Migration `0051_source_revisions` adds immutable `source_revisions` (`record`) and deterministic `source_units` (`operational`, canonical source-only `text`, `byte_length`, `source_digest`, `line_starts`, `line_count`, bounded `enrichment`), `materials UNIQUE (id, profile_id)`, the `study_evidence.revision_id` `SET NULL` FK preserving `ix_study_evidence_revision_id`, nullable `document_anchors.quote_mac`/`mac_key_version`, source anchor kinds `code_range`/`cell_range` with widened payload validation, and the widened `MaterialKind` enum/CHECK (`code`, `notebook`); the lossy downgrade maps source materials to `txt`/`missing`, deletes source anchors, drops anchor MAC columns and the new tables in FK order, leaves v2 evidence locators unresolved, and round-trips SQLite (plus a PostgreSQL-gated twin). `services/source` adds strict UTF-8 code projection (single UTF-8 BOM stripped, CRLF/CR/LF preserved, NUL/UTF-16/undecodable/unsafe-text refusals, bounded file/line-index/projected limits, parse-only Python AST symbols capped at 500), unit-relative byte/UTF-16/line coordinate helpers (half-open `line_end`, `column_end` on `line_end - 1`, CRLF boundary rejection), `LegacyLocatorAdapter` for v1 locators, typed errors and lazy revision projection/integrity re-projection behind a retryable route-only `projection_busy` gate. Default-off `SA_SOURCE_CODE_ENABLED`/`SA_SOURCE_NOTEBOOK_ENABLED` flags coherently gate upload/accepted suffixes/source-sync/reingest/ingest and `/source` routes (`503 feature_disabled`, hidden ownership 404 first, no blob/material on refused upload); `.ipynb` remains unsupported (422) until the notebook lane. The code ingest branch stores bounded `extractor="source"` extraction for ready inputs, keeps source refusals/oversize pre-load checks non-`failed` with no extraction/chunks/FTS, adds `code` to `REINGESTABLE_KINDS` (`auto|text` modes) and records revision hooks on upload/version/reingest/lazy reads. `GET /api/v1/materials/{id}/source` and `/source/units/{key}` return no-store bounded summaries/slices with cursor/limit/range validation, empty EOF slices (`locator: null`), capabilities (`outputs_hidden`, `symbols`) and v2 locator payloads; OpenAPI and generated frontend types are regenerated. Security follow-up: source-kind anchors (`code_range`/`cell_range`) are rejected at creation with typed 503 `feature_disabled` after hidden material ownership resolution and any PATCH payload rewrite is rejected with typed 422 `anchor_payload_immutable` until S2-BE-b supplies server resolution and keyed MAC storage; lazy projection commits its metadata/pending-revision transaction before untrusted blob reads or projector CPU work and persists the result in a fresh transaction; `ScanScheduler` receives the app's `Settings`; material trash snapshot/restore coverage of `source_revisions`, `source_units`, `document_anchors` and material-linked `study_evidence` pins remains a hard S2-BE-b requirement before source flags are enabled.
- **Read-only code source viewer, source-aware selection/composer and locator chips (plan 118 S2-FE).** Adds `lib/api/source.ts` (`getSourceSummary`, `getSourceSlice`, `SourceSummaryOut`/`SourceSliceOut` types), extends `lib/api/{evidence,index,chat}.ts` with `source_selection` preview/send/manual payload types (including retry-snapshot preservation and `source_revision_stale`/`invalid_source_range` normalization), and adds pure helpers `lib/sourceOffsets.ts` (UTF-16 DOM offsets to UTF-8 byte ranges, line/column half-open mapping with CRLF-boundary rejection, emoji/combining/BOM/tabs goldens) and `lib/sourceLocator.ts` (v2 `filename:line@revision` / `notebook#cell-NNNN` formatting, legacy v1 wording unchanged, payload builder). `features/source/` adds lazy-loaded `SourceView`/`CodeSourceView` (plain preformatted line-numbered text with synchronized `aria-hidden` gutter, bounded slice walking, loading/unsupported/large/refused/disabled/offline/hidden-404/pending states, `role=region` + read-only summary), `SourceKeyboardSelectionDialog` (focus-trapped line-range and unique-substring selection with bounds/focus restore/live range summary), `SourceSelectionSurface` (reusing existing toolbar/action menu/store/composer/manual/quote dialogs; 65,536-byte cap; CRLF rejection; keyboard and pointer selection) and `sourceState.ts`. Tab routing adds `isSourceMaterial`/`defaultMaterialTab` and `SOURCE_TABS=['source']`: code/notebook materials open on `source` in material page, drawer and split pane regardless of incoming parent tab, hide extraction entirely (with or without an extraction row), render lazy `SourceView` in `OriginalView` before any `/blobs/{sha}` fetch, show the **Read-only · Study view** badge and disabled local-only **Open in VS Code**/**Open in Jupyter** actions. Source selection context extends the selection store; both preview and send builders emit only `{kind:'source_selection', material_id, revision_id, unit_key, start_byte, end_byte}` (never client quote/label), manual card/quote evidence posts `source_selection`, approval invalidates on range/revision changes, preview shows the server-resolved quote/label/locator/budget, and stale revisions show **Source changed** with a reload/current-source action. Locator chips format v2 locators, mark legacy v1 locators unresolved without auto-relinking, and derive stale/missing state from the source summary or hidden 404. Adds source/code keys in all six locales (en/de/el/es/fr/zh-Hans), co-located unit tests, and keeps the lazy chunk within the bundle budget. Notebook viewer, upload warning UI, notebook locale keys and Playwright source spec remain S2-N-FE.
- **Notebook read-only viewer, outputs-hidden disclosure, whole-file upload warning and source Playwright coverage (plan 118 S2-N-FE).** Adds `NotebookSourceView` wired into the lazy `SourceView` notebook branch: cells render by snapshot-local ordinal unit key (`cell-NNNN`) with localized cell-type labels and plain React-escaped source text only (never `dangerouslySetInnerHTML`/Markdown/HTML/SVG/remote loads), line-numbered per-cell selection via the existing `sourceOffsets`/`SourceSelectionSurface`/composer/manual/quote flows with `unit_key: cell-NNNN` and per-cell byte ranges, empty cells localized and non-selectable, cross-cell selections rejected with a localized notice, paginated summary units merged with revision/unit/material validation, a bounded concurrency cap for per-cell slice fetches, and loading/empty/refused/disabled/offline/hidden-404/large/error states. Shows exact English copy **“Outputs are hidden for privacy. Output selection is not available in this preview.”** with translations in all six locales plus a polite live region announcing outputs-hidden after mount and cell selection; outputs/attachments/execution_count/metadata/preserved notebook IDs are never requested or rendered, and synthetic marker/active-content scans cover DOM/ARIA/artifacts. The shared upload controller and `MaterialUploadFeedback` host enforce the notebook whole-file confirmation modal (whole file including outputs/attachments stored, cell source only displayed, outputs hidden/not selectable, no local stripping claim) and render backend `notebook_whole_file_upload` warnings/typed `feature_disabled` errors across the Dropzone, UploadButton, create-material menu, MaterialPickerDialog, LibraryPage/MaterialsTab and window-drop entry points; Cancel stops upload and Continue proceeds, accepted-types lookups are fetched fresh and fail closed when unavailable, and when the flag is disabled `.ipynb` is absent from the accepted list, no confirmation opens and the typed 503 error surfaces. Adds notebook/upload locale keys in en/de/el/es/fr/zh-Hans (including corrected post-upload warning copy), unit/a11y/axe/focus tests, a flag-enabled e2e backend for `e2e/11-source.spec.ts` (code and notebook upload via browser buffers, viewer/selection/preview/send/manual provenance, stale source replacement, disabled editor actions, no `/blobs/{sha}` requests, marker scans) and a separate flag-disabled backend assertion (accepted suffixes omit source formats, uploads refuse 503 `feature_disabled` before confirmation, no material stored). No backend product files changed; both source flags remain default `false` in production.
- **Source-aware Study S2/S2-N documentation, capabilities and review-witness closeout (plan 118 D-S2).** Consolidates all five S2 lane `[Unreleased]` entries above without dropping any lane entry and records the merged-tree documentation truth: default-false `SA_SOURCE_CODE_ENABLED`/`SA_SOURCE_NOTEBOOK_ENABLED` samples and coherent upload/accepted-suffix/source-sync/reingest/ingest/`/source`/selection/anchor gating with staged enablement and lossy `0051_source_revisions` rollback; source revision/unit schema, nullable anchor MAC columns, locator schema v2 with the legacy v1 adapter, unit-relative byte/UTF-16/line coordinate rules (half-open `line_end`, `column_end` on `line_end-1`, CRLF rule), source evidence/anchor retention and keyed verification, hidden-404/no-store/no-path-log and snapshot-local `cell-NNNN` rules; cell-source-only notebook extraction and leak guarantees with the retained whole-file notebook blob/backup disclosure; process-grade notebook worker isolation (child rlimits, no parent `preexec_fn`, bounded stdio, kill/reap, shared gate; no kernel network-deny claim); material trash/restore source-table and evidence-pin preservation plus explicit legacy-snapshot accepted loss; full-snapshot backup inclusion with restored-unit validation/lazy re-projection; and the plan-115 §4 privacy + accessibility review witness record (agent/independent-review evidence with owner re-sign pending before any flag is enabled). Product code and the generated schema inventory are unchanged by this docs closeout.
- **Published docs: glossary, FAQ, contributing, API and backup clarity.** Adds per-product `docs/user/glossary.md`, `docs/user/faq.md` and `docs/dev/contributing.md` (summarising the public root `CONTRIBUTING.md`), with docs-tree entries, descriptions and README links. Keeps the `user/backup.md` slug and `backup` docs-tree id while clarifying the in-app backup title/description, cross-links it with the self-host `backup-and-migration.md` guide, and updates affected link labels. Adds See-also links to the Extension SDK overview and the `/en/extensions/study/` hub route from the extension user guides and SDK pages. Adds an absolute link to the committed `frontend/openapi.json` plus a short hand-written authentication/conventions paragraph in `docs/dev/api.md`, expands the off-host backup timer guide in place with unit setup, prerequisites, verification and failure modes, tags every unlabelled fenced block across `docs/`, and cleans planning-code leftovers from `docs/dev/ai.md` and `docs/dev/data-model.md`. No runtime or API behavior change.

### Changed

- **Installer artifacts re-synced from the family contract.** The generated bootstrap, `installer.json` docs link (`/en/docs/study/`), release workflow checkout pin (v7.0.1), checksum manifest and installer self-test expectations now match the canonical installer contract.

- **Generated schema inventory is Markdown-only without raw HTML (plan 261).** `backend/app/domain/schema_inventory.py` now joins foreign keys, indexes, CHECKs, closed-set/JSON-column cells and the `CHECKs:` structural assembly with the plain-text `; ` separator instead of `<br>`; the regenerated block in `docs/dev/schema-contract.md` keeps one table row per model table, deterministic ordering, pipe escaping and the inventory markers, and `backend/tests/test_schema_contract.py` now fails if the rendered inventory contains any raw HTML tag token. No model, schema, migration or runtime change.

- **Published docs content cleanup.** Rewrote the user features page as a concise task-oriented feature overview linking the existing user guides, moved the old build-status ledger into `docs/STATUS.md`, removed internal planning identifiers from published docs and fixed the self-hosted operations page's product documentation link and backup copy.

- **Explicit task scope policy across Study AI tasks (plan 260 T5).** Every `TaskDef` now requires `scope_policy` (`system_only` | `user_overridable`): `embeddings` and the registered `mcp_tool_call` MCP-client audit ledger row are `system_only`; the other 17 tasks (`ocr`, `notes_ocr`, `description`, `outline`, `quizgen`, `exgen`, `concepts`, `tutor`, `grade`, `chat`, `flashcards`, `material_compose`, `material_translate`, `persona_localize`, `editor_transform`, `transcribe`, `tts`) and all decision default/kind slots are `user_overridable`. Resolution ignores every personal/course layer and stray user/course rows for `system_only` tasks, personal `/me/ai` and course task/default lists omit them, and personal/course writes (task/default overrides, provider set-default, provider setup/default binding, personal model capability/catalog filters) reject them with policy lookup; `user_overridable` keeps course override > course default > user task > user default > system task > system default. `persona_localize` is dual-context: user localization/bootstrap uses the account override while admin system persona localization passes no owner so personal overrides cannot affect system persona metadata. `mcp_tool_call` is declared with explicit `system_only` policy and used via the shared constant; MCP server/local proposals and remote-MCP default-off behavior are unchanged. No schema migration or vector-space change; new `test_ai_task_scope.py` and persona-localize dual-context tests pin policy, stray-row ignore, personal/course omission/rejection, precedence, embeddings behavior, MCP ledger registration and admin persona isolation.

- **H0 T3.5 final contract alignment for Connected clients.** Syncs the vendored family contracts so Study's `tools.mcp-server` adoption is aligned with the shipped Connected clients settings section (`tools → mcp-server`) and conformance tests; declares the live exact session descriptor route `GET /api/v1/mcp-server/descriptor` in the admin route manifest as owned Study review debt (admin surface n/a), and updates contract conformance tests. No runtime behavior change; remote MCP remains disabled by default and no remote/OAuth/hosted claim is made.

- **Study desktop shell bootstrap retired URL/header/storage secrets (plan 258 T3.4s, H0; final train with T3.1 + T3.3s).** Removes the query shell secret, legacy shell header and frontend `sessionStorage` shell token from `backend/app/shell.py`, `backend/app/auth/install.py`, `frontend/src/lib/api/client.ts` and `frontend/src/lib/auth-session.ts`; no secret/code is placed in URL/query/history/storage/logs/Referer. Study's `DesktopBridge` js_api exposes a fresh one-time high-entropy exchange code from the auth-kit process-memory `ShellBootstrapStore` (single-use, short TTL, boot-bound); the SPA fetches the code only from pywebview and POSTs it same-origin as JSON `{code}` to `/api/v1/auth/desktop/exchange`, and after an open-desktop restart with a still-valid access cookie (exchange 403) fetches a fresh bridge code and re-arms via `/api/v1/shell/exchange` (session + CSRF echo) before re-verifying `/auth/me`; missing bridges and wrong/expired codes fall back to the login gate. Browser/dev entrypoints (`pnpm webapp`, `pnpm dev`, `studyassistant web`) have no bridge: fresh profiles initialize authenticated desktop login/register (first user admin) and an existing open desktop profile is refused clearly with instructions to open the desktop app or reset; the refusal is a read-only preflight before migrations, startup seeds, boot-integrity writes, directory creation or instance initialization (observable seed/trash/marker/file state hash-verified unchanged; explicit fresh `SA_AUTH_MODE=open` refused with no data dir created) (safe top-level loopback navigation only arms shell/marker cookies, no session, and is not an auth path). Auth-kit cookie gate: boot-bound HttpOnly SameSite=Strict `sa_shell` + `sa_desktop_csp` marker cookies (never session authority), CSP eval variant only for a valid live-boot/live-session marker (missing/stale markers stay strict web CSP); open desktop exchange mints session+shell+marker atomically; server/web and authenticated desktop answer 404 before any cookie/credential/CSRF check; open desktop with valid session/refresh cookie answers 403 (valid cookies untouched, stale/invalid auth cookies cleared/ignored); wrong/expired/replayed codes 401/403; login/register/demo/refresh loopback responses arm shell+marker, logout/logout-all clear all cookies, restart/expiry invalidates boot markers and clears stale ones on the next response, authenticated `/api/v1/shell/exchange` re-arm requires code + valid session + CSRF echo + same-origin loopback and never mints/changes a session (cookie-only/CSRF-missing refused). Refresh keeps the exact `/api/v1/auth/refresh` bootstrap-kind refresh carve-out: refresh cookie/Bearer refresh only (access/session cookie never authority), empty/non-JSON body accepted, server/web `Origin` matched against resolved `SA_PUBLIC_URL` fallback `SA_APP_URL` configured public origin (non-loopback accepted, not loopback/Host bound), cross-origin/`null` rejected, desktop loopback accepted; explicit Study route rules keep navigation `shell_exempt` `/api/v1/blobs` and `/api/v1/personas/media/` session/owner-scoped and machine/MCP routes unchanged. Adds `backend/tests/test_shell_bootstrap.py` positive/negative matrix and updates shell/security/identity/blobs/frontend auth-client tests; docs (`SECURITY.md`, `docs/dev/{security,architecture}.md`, `docs/user/desktop-app.md`, `docs/user/getting-started.md`, `docs/user/troubleshooting.md`, `docs/STATUS.md`) updated; the T3.3s local-only badge key/copy was renamed for the strict D7 data-model gate. Security follow-up: the general limiter + baseline security headers now wrap auth-kit route-class/shell-gate/CSRF/session refusals (RequestId stays outermost; refusals carry baseline headers and are rate-accounted); `StudySessionStore.rotate_if_current` conditional-UPDATE CAS closes the concurrent refresh reuse race; duplicate broad `shell_exempt_prefixes` were removed for a classifier-driven GET/HEAD-only shell-exempt guard with negative tests; desktop-bridge guards missing/partial pywebview objects. No remote MCP/OAuth/hosted claim. Measured evidence: backend targeted 123 passed (15 files incl. shell/security/blobs/auth-store/contract-drift/config suites); ruff/format/mypy clean; data-model strict/schema inventory/extractor clean; full backend 3,610 passed / 1 failed (known pre-existing `test_asset_backup_restore_and_profile_erasure` flake) / 12 skipped locally on SQLite; isolated rerun of the failed test passed (`tests/test_persona_media_upload.py` 16 passed; PostgreSQL-gated tests skip without `SA_TEST_DATABASE_URL` — a local skip is not a PostgreSQL pass); frontend `pnpm lint && pnpm typecheck && pnpm verify` exit 0 (292 files / 2,316 tests; bundle entry 296.2/300 kB, initial 737.7/900 kB); targeted vitest 79 passed (7 files); Playwright full suite 24/24 passed (2.3m) including `e2e/12-auth-shell.spec.ts`; negative grep clean; changelog gates clean.

### Fixed

- **Mobile account-menu header on non-settings routes (plan 86c).** Narrow viewports (≤767px) now render a sticky header above non-settings content carrying the logo and the shared account menu, so profile, settings, notifications, language, theme and sign-out are reachable at 360px with no desktop layout change; the logo is nowrap/non-shrinking and the menu wrapper/trigger shrink and truncate without horizontal overflow, including the settings header. Adds an `AppShell` test stubbing `matchMedia` for `max-width: 767px` and opening the mobile account menu. The Account sessions listing failure is now an accessible `role="alert"` block with a localized Retry action (busy/disabled while refetching) that stays distinct from the session list and never shows raw server detail.
- **Plan 85/86 account-profile correction wave (study backend).** `PATCH /api/v1/me/profile` enforces the family timezone contract (`UTC` or `Area/City`; aliases `GMT`/`EST`/`CET` and offsets return 422) and serialization maps legacy stored invalid/alias values to `null` so the envelope remains schema-valid; avatar `GET` derives `Content-Type` from the stored image's sniffed bytes rather than the shared content-addressed `Blob.mime` (ETag/cache/inline/nosniff headers unchanged); avatar upload maps Pillow decompression-bomb errors/warnings to a typed 422 `InvalidAvatar` instead of 500; `DELETE /api/v1/me/profile/avatar` CSRF is covered; account deletion now reclaims `user_profiles.avatar_sha` bytes through the reference-aware reclaim helper, which deletes bytes before committing the `Blob` row deletion, treats a missing object as already deleted, keeps the row discoverable for retry/the orphan sweep on storage failure, leaves no undiscoverable orphan bytes after a failed DB commit, and preserves blobs still referenced by another profile/material. Tests also pin header/account-scope compatibility (`/me/profile` and `/me/ai/*` ignore `X-Profile-Id`; personal AI is shared across profiles), deleting a study workspace leaves `user_profiles` and account AI intact, default `details` stay within the 16-key schema cap, and docs (`api.md`, `storage.md`, `sources-and-profiles.md`, `privacy-and-security.md`, `STATUS.md`) record the rules.
- **Desktop AI settings visibility and web-only admin tab gating (plan 260 / ADR-0069).** In the Study desktop app the class-D implicit local owner/admin now sees both personal `/settings/ai` and system `/settings/ai-admin` (including direct `?tab=` URLs), while the web-only admin tabs `users` and `personas-admin` are filtered out of the settings nav and URL resolution (falling back to General) alongside the Developer storage section; web admin retains every tab and non-admins remain blocked from `ai-admin`, `users` and `personas-admin`. `SettingsPage` uses an exported `allowedSettingsTabs(isAdmin, isDesktop)` predicate; tests cover desktop owner both AI tabs/direct URLs, hidden web-only tabs + safe fallback, storage still hidden, web admin all tabs, and non-admin blocking; docs (`frontend`, `security`, user `settings`) and `STATUS.md` updated.
- **Proposal review pagination and evidence-cache scrubbing (plan 243 H1A frontend follow-up).** The `/proposals` page now uses cursor pagination (`useInfiniteQuery` over `limit=50` and `next_cursor`) with **Load more** / **Loading more…**, busy/disabled state, a load-more error panel with Retry, and preserved filter and `?proposal=<id>` deep links; opening or deciding a proposal renders the complete note body or card front/back from detail/decision responses in bounded `max-h-[70vh]` scroll containers for review before approval, while list rows keep the server's 4,000-char preview and truncation flags. Proposal list-page and detail caches now apply fail-closed evidence overrides and are rewritten/purged through the shared evidence cache on retention downgrade or unconfirmed truth fetches, cancelling and invalidating `['study-proposals']`/`['study-proposal']` queries so offline or remounted views cannot serve cleared quotes/locators while unrelated evidence links are preserved. Adds six-locale `loadMore`/`loadingMore` copy and tests for next-cursor pagination, complete detail/front/back review, downgrade scrubbing across offline remount and failed refetch, and resilience. No backend, remote MCP/OAuth/DPoP/Cloudflare/Desktop or flag changes; `study_stage_selection` remains deferred to H1B (no exact bundle numbers pinned; covered by `ProposalsPage.test.tsx`/`evidenceCache.test.ts`).
- **H0 T3.3s review and security follow-up (plan 258 T3.3s).** Scopes the Connected clients bindings/audit query keys and invalidations by signed-in user id + active profile id and removes that scoped cache on unmount so a shared root QueryClient cannot render the previous account's client metadata while the next account refetches (regression tests seed account A's cache, mount as account B with a pending B request and assert only B's data renders, plus unmount cleanup); Greek `settings.connectedClients.auditHint`/`auditTableLabel` now say `Επεξεργασμένο ίχνος` (redacted trace) instead of the opposite “decrypted trace”; the stale binding row has a component test (Stale badge, stale epoch hint, disabled Rotate, focusable/enabled Revoke); remote copy in the panel and pair dialog shows neutral checking/error copy until the canonical descriptor resolves and only then claims `SA_MCP_REMOTE_ENABLED=false`; rotate/revoke confirmations are product-owned dialogs with 44px `min-h-11` actions and all three connected-client dialogs give the shared modal close control a 44px hit area (`[&>button[aria-label]]:min-h-11/min-w-11` + `index.css` fallback), covered by dialog control tests; the legacy Connectors resource-server card/query is replaced by a pointer card linking to Connected clients (no `/api/v1/ai/mcp` UI call; `listMcpInfo` helper now targets the canonical `/api/v1/mcp-server/descriptor`, old `settings.mcp*` keys removed and `connectedClients.open` added in all six locales). No backend or shell client files changed.
- **Root/unassigned selection previews, sends and full-quote privacy stay fail-closed (plan 117 S1.1 cleanup).** Root/unassigned (`node_id: null`) materials now preview, approve and send: fresh sessions bind the canonical server-resolved course-root `node_id` with a course-scoped pending anchor reused across re-preview (one `createChatSession`), explicit-root normalization no longer strands `previewing`, stale/superseded attempts never clobber a newer preview, wrong child/course creation and preview echoes reject `validation_error`, and send stays disabled until the tree resolves to the matching root (including an empty tree). The full-quote `['evidence', id]` query applies the shared fail-closed override sanitizer to mounted and late/refetched responses (recorded minor residual: response id mismatch is not rejected by the queryFn). E2E selection fixtures now exercise root/unassigned flows without the child-topic workaround.

- **Idempotent evidence retention replay returns the committed row.** Replaying `client_operation_id` for `PATCH /api/v1/evidence/{id}/retention` now refreshes the session identity-map row (`populate_existing`) so concurrent same-operation requests return the final `reference_only`/`redacted` state instead of a stale pre-update snapshot; a deterministic stale-loaded-row regression test covers the interleaving.

- **AI provider/model conflicts and embeddings assignment report typed errors.** Duplicate provider names and conflicting model display labels return typed `409` details; matching the same wire model id remains the documented idempotent re-enable/revive path. The embeddings default slot requires `embeddings` (not `text`), multimodal embeddings models stay slot-exclusive, and the frontend surfaces well-defined API error details for delete/set-default failures.

### Added

- **AI-assisted persona metadata localization (ADR-0087 / plan 250).** Adds the opt-in `persona_localize` text task (default unassigned, `language_policy=none`; startup seeds keep it unassigned) behind the default-off instance flag `ai.personas_localize_enabled`. Stateless `POST /api/v1/personas/localize` and admin `POST /api/v1/admin/personas/localize` (admin route requires `require_admin` + `persona_admin` step-up and resolves hidden-404 persona visibility first) accept a strict closed request (`source_locale`, `source {name, description, language_notes}`, 1–5 distinct target locales different from the source, optional `phi_attestation`/`persona_id`) and return exact requested locales with server-stamped `source:"machine"` results; no persona, locale or version rows are written. Source metadata is validated for contract lengths and plain text (no HTML/`<`/`>`/control or format chars), passed as JSON data in a code-owned prompt, and structured output is validated for locale membership, lengths, plain text and no extra fields with at most one repair retry. Typed errors: `localize_disabled`/`localize_unassigned`/`localize_in_progress` (409), `localize_rate_limited`/`localize_budget_exceeded` (429, per-user AI bucket + conservative local window), `localize_provider_error` (502), `localize_invalid_output`/`localize_invalid_request` (422); provider payloads/prompt text never appear in errors, logs or audit. Gateway accounting records task/usage/cost normally and the product audit action `persona.localize` stores only request id, source/target locale codes, target count, optional persona id/model label and outcome. `GET /personas/bootstrap` now reports `localize_available`/`localize_disabled_reason` (`disabled|unassigned|null`). Locale DTOs now accept explicit `source:"machine"` only (authored/review/hash fields stay server-controlled) so the editor can save generated drafts with provenance and review/stale state; the editor adds **Generate from `<source language>`**, a multi-select target-locale dialog (excluding source, max 5, active preselected, overwrite confirmation for existing non-empty rows), sequential per-locale progress/error/retry, draft-only machine rows marked **AI-generated — review** with no auto-save/publish, six-locale strings, and a publish-dialog acknowledgement checkbox for unreviewed machine locales. Task labels and the task registry admin route manifest include the new task; OpenAPI/types and route manifests regenerated; changelog/docs updated.

- **Personas can upload avatar and tag images as server-mediated media assets.** `POST /api/v1/personas/media` accepts multipart `file` plus `kind=avatar|tag` under a 5 MiB raw body cap (declared and chunked), per-user rate limit, magic/MIME/dimension/pixel/animation validation (rejecting SVG, GIF/animated images and decompression bombs), EXIF/GPS stripping by canonical re-encode, downscale to the contract caps (avatar ≤512 px/96 KiB decoded, tag ≤128 px/32 KiB, aggregate ≤350 KiB) and bounded thumbnails (avatar ≤128 px, tag ≤64 px). New migration `0046_persona_media_assets` stores owner-scoped content-addressed canonical bytes plus thumbnails in the shared blob store with RESTRICT blob references. `GET /api/v1/personas/media/{asset_id}` and `/thumb` require a session, allow only the owner or a caller who can see a persona/draft referencing the asset (admins also see system-draft-only assets; non-admin/cross-user hidden 404), are profile-binding exempt for GET/HEAD only so browser `<img>` loads work while uploads stay profile-bound and shell-gated, and serve the stored image type with `Cache-Control: private, max-age=31536000, immutable`, ETag/304 and `nosniff`. Persona create/update/admin/draft/duplicate DTOs accept avatar `{asset_id, url?}` and tag `asset_id`/`url` alongside `data_url`/`image_url`, verify asset existence and kind in caller scope, normalize the same-origin media path, return full URLs for detail/editor and `/thumb` URLs for list/bootstrap with no embedded base64 for asset refs, and preserve asset references across draft/publish/version snapshots. Replace, delete, archive, draft discard/publish and profile/account erasure reclaim unreferenced assets and reference-aware blobs; failed upload transactions reclaim blobs created by that attempt, a boot sweep removes unreferenced abandoned uploads older than 7 days, duplicate shares assets safely, and backup/export/restore include them. The operator rollback switch `instance_settings.ai.personas_media_upload_enabled` (default true) disables uploads and new asset refs with typed 503 `media_upload_disabled` while existing asset reads and inline `data_url` writes keep working.

- **Evidence hardening: ledger expiry/purge, MAC key ring and fail-closed trash sweeps (plan 116 S1 hardening).** Migration `0050_operation_ledger_expires_at` adds NOT NULL indexed `operation_ledger.expires_at` (nullable, keyset-backfilled from `created_at + 7 days` for pre-existing rows, then NOT NULL and indexed) and moves the table to lifecycle class `operational`; `SA_EVIDENCE_LEDGER_RETENTION_DAYS` (1..90, default 7) drives all six ledger write sites and the periodic scheduler purges expired rows by expiry only in deterministic `(expires_at, id)` order (500-row batches, 20-batch cycle cap, content-free `ledger_sweep_failed` warning). Expired rows replay unchanged until purged; after purge the same `client_operation_id` starts a fresh operation. Backups/exports/restored copies retain ledger rows past expiry and restore does not purge immediately (restored expired rows prune on the next sweep); this is active-store operational retention, not whole-system erasure. MAC keys gain a validated version ring (`SA_EVIDENCE_MAC_ACTIVE_VERSION`, `SA_EVIDENCE_MAC_PREVIOUS_VERSIONS`; malformed, duplicate or active-repeated config fails boot), per-version caches, read-only row-version verification that never creates or overwrites a slot, and fail-closed unknown/unreadable versions; executable ledger/evidence/active-trash census queries, the trash/backup horizon rule and fail-closed config rollback are documented in `docs/dev/security.md` and `docs/dev/deployment.md`. Trash/lifecycle sweeps collect active snapshot references fail-closed per profile (valid node and legacy pre-embedding snapshots accepted; malformed or oversized evidence-bearing snapshots raise `TrashSnapshotUnreadable` with zero deletions for a profile-scoped sweep and per-profile isolation plus one content-free warning on the scheduled global cycle), acquire a transaction-scoped PostgreSQL advisory lock re-acquired on every transaction under the DML-only app role (no new grant or table), hold it under a 15 s elapsed statement-timeout deadline with a 20-batch cap (2 s sweep / 5 s writer lock waits), map PostgreSQL `55P03`/`57014` and SQLite `database is locked` (30 s busy timeout) through the app-level fixed retryable 503 `trash_busy` (request id only, no ids or DB detail), validate `grace_seconds`, and retain fresh standalone unreferenced evidence for a 1-hour grace window (`EVIDENCE_STANDALONE_GRACE_SECONDS = 3600`).

### Security

- **Account-scoped AI overrides follow-up (plan 243 security/review fixes).** `PUT /api/v1/providers/{id}/set-default` now requires a fresh `AI_CONFIG` step-up proof after the system-row 404 check (non-admin/foreign-row refusals unchanged, no assignment mutation on refusal). Personal `/api/v1/me/ai/tasks` omits the embeddings task and every embeddings-requiring task (no system embedding labels); decision-kind personal defaults derive inherited scope/model from the actual selected layer (`user` vs `system`). `/quiz/recognize` and `/solve/recognize` pass the bound profile owner into OCR so personal `notes_ocr` overrides resolve with no system assignment. Every request-supplied `course_id` on direct AI endpoints is validated against the bound profile before AI resolution (hidden 404 for foreign/missing courses) and `resolution.effective_scope` rejects an explicit owner that conflicts with the course owner (gateway turns it into unattached/course mismatch rejection). Provider error handling gained a shared sanitizer (URL userinfo/query/fragment stripped, bearer/API-key headers and known key shapes redacted, live key removed, bounded) used across system/personal setup, test, discovery, remote-model, status persistence, decision probe and discovery responses; Google remote-model listing sends `x-goog-api-key` in a header instead of a query parameter. The decision resolution cache is now key-free and bounded (LRU 256), revalidates/resolves credentials per call, and invalidates on provider/model/task/user flushes plus restore; provider create/update/delete and setup invalidate explicitly. Personal `/api/v1/me/ai` routes now ride the AI rate-limit bucket and carry a 64 KiB request body cap. PostgreSQL backup restore pre-validates provider references locally with `pg_restore --data-only` (no scratch database or `CREATEDB`) and checks database-owner DDL privilege before touching blobs/markers or the live database (503 under the split DML-only role; runbook restores via `scripts/restore.sh`; SQLite keeps pre-swap validation), `0054_study_ai_user_scope` downgrade explicitly clears surviving model references and deletes user-scoped models before providers on SQLite and PostgreSQL while documenting that keyring entries are not deleted by Alembic (operator runbook + accepted best-effort delete residual in `docs/dev/security.md`). Study's vendored `contracts/admin-surface.json` `ai.tasks` personal predicate is owner-only (`user_id = actor.id`; system routes stay admin+step-up). Added/updated targeted tests for set-default proof/404 ordering, embeddings exclusion, OCR owner threading, foreign-course rejection, provider error redaction/backup scans/Google header, decision cache rotation/invalidation/LRU, decision-kind inherited scope, rate-limit bucket/body cap, PostgreSQL restore prevalidation and migration downgrade cleanup; docs (`security`, `ai`, `api`, `data-model`) updated. The dev ADR-0069 amendment is recorded and Study's vendored `contracts/admin-surface.json` carries the owner-only `scope_predicate`; a Property/shared-family audit remains pending. Backend targeted suites and full `pytest` green (3,707 passed / 12 skipped on SQLite; PostgreSQL-gated tests authored and skipped locally without `SA_TEST_DATABASE_URL` — a local skip is not a PostgreSQL pass); ruff check/format, mypy, extract-api-routes, schema inventory, data-model and AI-alignment checks green. No new migration revision (0054 modified in place for the downgrade cleanup only).
- **Persona drafts, media and locale provenance are hardened.** A per-persona `ai_persona_drafts` record (migration `0045_persona_drafts_and_limits`) stages admin identity/media/content/locales; user pickers/lists/bootstrap read published rows only while admin detail reads the draft. Publish is one atomic compare-and-swap (diff hash + optional draft revision checked under the row lock) that promotes only the draft's staged version, clears the draft and writes the audit row in the same transaction; discarding a draft removes its unpublished working versions so later publishes cannot promote discarded content (draft-less publish rejects orphaned versions with 409 `no_draft`), restore publishes a new version immediately (version-only identity rule), and admin duplicate copies all fields with a `≤40`-character unique name and fork link in one transaction. Admin PATCH and publish also check `expected_revision` inside the locked service transaction for both system drafts and user versions; admin preview reads the admin working/draft version. Locale edits create immutable draft/version child rows; `source`/`source_hash`/`reviewed_by`/`reviewed_at` are server-controlled (clients cannot submit `source`, `reviewed_by` or `reviewed_at`; unchanged content preserves stored machine provenance) with an audited review action. Media validation rejects before decode (avatar ≤96 KiB decoded, tag image ≤32 KiB, aggregate ≤350 KiB, streaming 512 KiB request body cap including chunked bodies), verifies exact MIME/magic, dimensions/pixels, animation/SVG/remote URLs, strips EXIF/GPS by canonical re-encode and rejects over-cap output. List/bootstrap/admin list responses use compact 128/64 px media thumbnails and bounded `limit`/`offset` pagination; `ai.personas_media_enabled` is a media kill switch (hidden `null`/`[]` media placeholders in an unrelated save preserve stored media) and `ai.personas_enabled` gates the picker/turn; restore and move-to-draft also clear prior staged working versions. Audit rows carry ids/keys/hashes only and validation errors carry codes/fields only — study has no PHI detector/attestation workflow, so the recorded conclusion is data-minimization + redaction + media hardening. Admin list reports the real effective default/locked/inherited state (inherited only for the effective default), default precedence falls through PersonaDefault → config default → built-in, archive/delete clear or reassign dangling defaults (blocked `default_locked` when locked), and every instance-persona admin mutation requires `persona_admin` step-up with same-transaction audit rollback.
- **Persona contract limits and API correctness are aligned.** Name/description/notes are 40/120/500, locale code ≤35 with the contract pattern, locale name/description 40/120, prompt ≤8192, generation `max_tokens` ≤65536 and stop items 1–64; migration `0045` truncates over-long legacy rows with scoped-name collision suffixes and resets invalid legacy icons/accents. Tool rules round-trip `inherit|allow|deny` (never `ask`) and the editor changes only explicitly toggled tools without rewriting untouched `inherit` rules; whitespace names return typed 422 `name_invalid` with deterministic keys, manual skill activation is preserved on save and pinned skill versions must be published system-scope packs, user-scope version diff has its own route/authz, admin editor reloads the newest working draft, publish-current with the current hash is an idempotent no-op while stale hashes are 409 `diff_changed`, and the `source`/reviewed output fields are in OpenAPI. Existing route aliases remain in the compatibility window.
- **Save-sheet retention controls and note/card provenance UI (plan 115 S1 W3-OPS-FE-SAVE-SHEET).** Adds typed API wrappers `updateEvidenceRetention` (`PATCH /api/v1/evidence/{id}/retention`, body-only retention/optional `client_operation_id`), `getNoteEvidence` and `getCardEvidence` with normalized `ApiError` code/request-id mapping (retention upgrades, operation conflicts/unavailable, unavailable evidence, hidden 404s). `EvidenceInspector` offers only explicit irreversible downgrade actions (`Keep as reference only`, `Redact source` for excerpt; `Redact source` for reference-only; never upgrades) behind a focus-trapped confirmation alert dialog with target-specific copy: reference-only clears stored quote, quote MAC and verification data while keeping source label, locator and target links; redacted additionally clears the locator while keeping label/target links; both state that backups, exports, trash snapshots, independent copies, OS screenshots/recording and clipboard capture are not erased or prevented, and the redacted retention help copy states no quote or locator is stored. It uses plain local state/promises (no mutation cache), crypto `client_operation_id` reused only for retryable exact retries and never logged/rendered/in URLs, optional `AbortSignal` with a mounted/generation guard that ignores late state/callback updates after unmount while still syncing caches, pending/disabled states, localized error with request id and Retry (`unauthorized`/`forbidden`/`payload_too_large` mapped), a Refresh evidence action for definitive `retention_upgrade_forbidden`, immediate masked-result replacement, hidden excerpt controls and a polite live-region announcement; transcript chips share the updated evidence. On a server-confirmed success a shared cache helper cancels in-flight evidence/link queries, writes masked evidence into `['evidence', id]`, rewrites matching links in `['note-evidence']`, `['card-evidence']` and `['chat-messages']` caches, and invalidates those link families so remounts/offline views cannot serve the cleared quote/locator or stale full quote. Aborted or ambiguous (network/server/unconfirmed) PATCH outcomes independently fetch server truth via `GET /evidence/{id}` (even after unmount) and apply the same masked sync on success; if truth cannot be confirmed the client fails closed by removing `['evidence', id]` and purging matching note/card/chat cache links while preserving unrelated transcript fields, so offline remounts cannot render the old quote/locator/full quote; chip overrides reconcile by retention rank so local state cannot shadow a fresher downgrade. `NoteEditor` and the current review card render shared provenance chips/inspector from id-scoped server-state queries (`['note-evidence', id]`, `['card-evidence', id]`; no draft content in keys) with a loading placeholder, hidden empty/hidden-404 fallback, cached masked rendering on failed background refetch, discreet retry on other errors, no MAC fields, copy-reference only (Make card hidden), full quote via existing `GET /evidence/{id}`, and provenance invalidation after quote/link or card creation. Adds six-locale strings (en/de/el/es/fr/zh-Hans), API/privacy/XSS/a11y/cache-remount/note/card provenance tests, and reconciled docs; backups/exports/trash snapshots/independent copies/OS capture and the `operation_ledger` purge window remain outside the erasure claim.
- **Save-sheet backend: retention downgrade, provenance reads and note/card write idempotency (plan 115 S1 W3-OPS-SAVE-SHEET).** `PATCH /api/v1/evidence/{evidence_id}/retention` is a session/profile/CSRF-protected, owner-only downgrade endpoint (`excerpt|reference_only|redacted`, optional `client_operation_id` 1–120, extra fields forbidden) using the W2 structured error envelope and request id, `Cache-Control: no-store` on success/errors, the shared 512 KiB declared/chunked body cap, and hidden 404 `evidence_not_found` for malformed/foreign/unknown ids. Same retention is an unchanged 200; `excerpt → reference_only` clears `quote`, `quote_mac`, `mac_key_version`, and `verification_state` while keeping `safe_label`, locator, locator schema version, targets and links; `excerpt/reference_only → redacted` also clears the locator to SQL NULL while keeping label/targets/links; upgrades return 409 `retention_upgrade_forbidden`. Locator clearing writes an explicit SQL `locator = NULL` update so pre-existing JSON-`null` legacy locators (loaded as Python `None`) are normalized even when ORM change detection would skip the column, and data-only migration `0049_normalize_evidence_locator` backfills existing JSON-`null` locators to SQL NULL on SQLite/PostgreSQL (no DDL change). Responses reuse public `EvidenceOut` (quote only for excerpt, never MAC fields); clearing is irreversible for active stored fields only — backups, exports, trash snapshots, independent copies and ledger rows are not erased. Optional operation ids record `evidence.retention.update` in `operation_ledger` with keyed HMAC over canonical `{evidence_id,target_retention}`, `result_kind=evidence`/`result_id`, savepoint race rollback/re-read, exact replay returning the current owned row (even after later downgrades), changed request bytes 409 `operation_conflict`, wrong result kind/missing/cross-profile result 409 `operation_unavailable`, and key-store/unavailable-key-version 503 `evidence_unavailable` fail-closed. `GET /api/v1/notes/{note_id}/evidence` and `GET /api/v1/flashcards/{card_id}/evidence` return `{links:[{handle,ordinal,evidence}]}` ordered by ordinal/handle for owned entities (empty list when unlinked), with no-store success/error responses, request-id error envelopes, hidden 404 `note_not_found`/`card_not_found`, and the shared public link serializer (4 KiB quote preview/`quote_truncated`/`quote_bytes`, retention masking, no MAC fields; full allowed quote via `GET /evidence/{id}`); one registry-driven owner-link helper reuses `EVIDENCE_LINK_TABLES` for future typed link tables. Note/card creates accept optional `client_operation_id` (1–120) with `note.create`/`card.create` actions, keyed MAC over canonical create fields including ordered `evidence_ids` and tags, result kind `note`/`card`, and one savepoint-backed transaction covering resource + evidence links + ledger (link failures roll back all rows). Exact replay returns the existing DTO with 201 and no duplicate rows/versions/links; changed request bytes return 409 `operation_conflict`, result-kind/missing/cross-profile results return 409 `operation_unavailable`, key failure returns 503 `evidence_unavailable`; same operation id across different actions/profiles is allowed; legacy callers without a client id are unchanged and write no ledger row. Note/card create validation 422s keep the legacy sanitized list shape with a top-level `request_id`, no input echo and `Cache-Control: no-store`. OpenAPI and generated frontend types regenerated. The W3-OPS save-sheet UI retention controls and note/card provenance chips are described in the preceding entry.
- **Evidence lifecycle: trash-safe snapshots, orphan sweep and explicit delete surface (plan 115 S1 W2-OPS).** Note/exercise/chat trash snapshots embed every referenced `study_evidence` row (including quote/MAC until the 7-day TTL/purge) in `payload["evidence_rows"]`; restore reuses an existing same-profile evidence row, reinserts a missing row with its original id and fields (quote/label/retention/quote MAC/locator/profile), rejects cross-profile snapshot or existing-id mismatches with `TrashError`, preserves link handles/order/ordinals, validates link evidence ids, and keeps legacy snapshots lacking embedded rows working. The deterministic bounded idempotent profile-scoped orphan sweep (`purge_orphan_evidence`, 500-row batches, caller-owned transaction, wired to the periodic scan-scheduler seam via `run_orphan_evidence_sweep`) protects evidence referenced by active unexpired trash snapshots (embedded and legacy link rows, bounded malformed-safe scanning; purge/expiry releases), locks candidates (`FOR UPDATE` on PostgreSQL; SQLite write-lock serialization), re-checks the registry `NOT EXISTS` predicate under lock, and coordinates link writes (`FOR KEY SHARE`/SQLite serialization) so concurrent link/restore commits are seen or fail cleanly rather than cascade-deleted; sweep failures log a fixed content-free `evidence_sweep_failed` warning. One typed link-table registry drives reference checks; a future link table additionally needs a migration with a profile-scoped composite CASCADE FK and trash `_spec`/`_TABLE_REGISTRY` snapshot coverage. `DELETE /api/v1/evidence/{id}` is owner-only under session/profile/CSRF, returns hidden 404 `evidence_not_found` for malformed/foreign/unknown ids, `Cache-Control: no-store` on errors and 204 success, and removes the evidence row with DB-cascaded typed links (including future cascade tables). Deletion removes stored evidence/links only; independent copies in chat markdown, note/card text, exports, backups, unexpired approval memory and existing `deleted_items` snapshots are not erased (restore can reinsert embedded rows), and `operation_ledger` rows remain so replaying an old create op id after delete/sweep returns 409 conflict rather than false success. No schema migration; OpenAPI and generated frontend types regenerated.
- **Selection/composer, Find-theory preview and manual note/card/review UI (plan 115 S1 W3-FE-S1).** Lifts one app-wide `StudyChatProvider` to `AppShell` around the Outlet and optional chat panel (`ChatPage` consumes it; chats work from Library with chat closed), adds memory-only `pendingTurns` with WS/poll recovery, and extends the selection surface with mouse/keyboard capture, focusable `[data-selection-surface]`, exact-substring read-only `KeyboardSelectionDialog` (bounded 262,144 UTF-8 bytes, 65,536-byte selection cap), `Menu`/`Shift+F10`/right-click action matrix, roving toolbar/menu, shared `selectionActions` registry consumed by toolbar/context menu/CommandPalette with route/unmount/collapse/dialog-close lifecycle, honest Copy reference and Open-in-editor availability. `SelectionComposer` previews then sends via the provider-owned non-abortable `sendSelectionTurn` with pinned excerpt, optional question, ask/explain/quiz/theory intents, explicit target course/node (`TargetNodeSelect`), fresh lazy "Selection chat" session vs continue-active-chat matching, abortable preview with late-response guard, approval invalidation on every bound edit, provider/budget/history/retention disclosures, Find-theory passage list with concept/node chips or honest “No linked concept”, exclusions (cap 32, remove/restore re-preview), omission/degraded/empty/unavailable states and manual fallbacks. The W2/W3-BE/legacy error matrix maps definitive, transient (429/503 `evidence_unavailable`, Retry-After hints) and ambiguous outcomes (exact-payload retry with the same `client_operation_id`, Retry/Abandon, edit-abandon warning, provider-owned in-memory retry records max 4/TTL 300 s cleared on success/definitive/Abandon/TTL/profile/logout) and supports provider-surfaced notices after composer unmount. Manual no-provider flows: `ManualCardDialog` (front/back 2000 chars, selection 65,536 UTF-8 bytes, evidence-first `client_operation_id`, partial-failure evidence reuse, evidence-create fallback + provenance retry, ambiguous-card Review warning, cards/cards-due invalidation) and quote into note (`createEvidence` → `POST /notes/{id}/evidence` via `linkNoteEvidence` → blockquote insertion; evidence/link failure fallbacks with retry only the failed step; standalone single-target create-note form with ambiguous-create Notes warning). Transcripts render `MessageOut.evidence` chips/inspector (plain preview with truncation marker, locator, retention, copy reference, Make card, full-quote fetch with 404 fallback), optional citation handle/evidence_id and localized warning alerts; answer markdown keeps the sanitized renderer with external images inert. Adds `ApiError` code/requestId/Retry-After parsing, wrappers (`evidence.ts`, `linkNoteEvidence`, extended `sendChatMessage`/`createNote`/`createFlashcard`), shared selection label/limits helpers, six-locale strings, and privacy/XSS/a11y/service-worker/export tests. OS screenshots/clipboard and device-level capture are outside app control.
- **Note evidence linking for manual quote provenance (plan 115 S1 W3-BE).** `POST /api/v1/notes/{note_id}/evidence` links owned study evidence to an owned note in one atomic transaction with request `{evidence_ids}` bounded to 1–10 ids (max 64 chars each; over-length items, normalized duplicates, list-shape violations and unknown fields are rejected with the no-store W2 422 `validation_error` envelope without input echo) and a 512 KiB pre-parse declared/chunked body cap. Missing links append after `max(ordinal)+1` with deterministic `e{ordinal}` handles while existing links/order/handles are preserved; the per-note cap is `NOTE_EVIDENCE_MAX_LINKS = 50` (409 `note_evidence_limit`, all-already-linked requests remain 200 `created=0` even at the cap). New links return 201 `{note_id, created, links}` with requested links sorted by ordinal; repeat/concurrent duplicates return 200 `created=0`. Note ownership/existence is checked before evidence normalization so malformed/foreign notes return hidden 404 `note_not_found` even with malformed evidence ids; malformed UUIDs within the 64-char bound and missing/foreign evidence return hidden 404 `evidence_not_found`. Structured API errors (404/409 and 413 body-cap) carry the keyed `{code,message,request_id}` envelope with `Cache-Control: no-store`; session/profile/CSRF protections and the default rate bucket apply. PostgreSQL locks the note row with `SELECT … FOR UPDATE`; SQLite appends retry once on unique `IntegrityError` after rollback, re-reading links so concurrent duplicate requests are idempotent and ordinals/handles never collide. No schema change or migration; OpenAPI and generated frontend types regenerated.
- **Selection-only turns, evidence preview/approval and Find-theory backend land (plan 115 S1 W2).** Migration `0048_turn_metadata_and_ledger` adds nullable `chat_messages.turn_mode`/`intent` (closed CHECK vocabularies) and `approved_provider_digest`, plus `operation_ledger.result_job_id`. `POST /api/v1/evidence/preview` resolves text/existing excerpt selection input, runs the shared 4 KiB-item/32 KiB-aggregate prompt planner with truncation/omission disclosure, reports provider availability/chain digest and continue-mode history disclosure/digest over the actual history slice plus the last three earlier user messages' excerpt evidence, and returns a one-time volatile approval token without chat completion or chat/evidence/approval DB writes. `POST /api/v1/chat/sessions/{id}/messages` accepts `mode=fresh|continue`, `intent=ask|explain|quiz|theory`, `input`, `retention`, `approval_token` and `client_operation_id`; fresh/theory/approval turns bind every canonical field, provider/history/theory-source state and existing evidence rows (including keyed quote MAC), consume the approval atomically only after validation, and persist the user message with turn metadata, evidence rows/links (`sel`/`p1..`), job and keyed-MAC operation ledger in one transaction (`MessageOut.evidence` truncates quote previews at 4 KiB; `CitationOut` carries optional `handle`/`evidence_id`). Explicit Find-theory retrieval uses the existing scoped course/node hybrid stack (profile-level embeddings preference, query ≤500 code points, ≤6 numbered budget-included passages, exclusions, existing material→node→concept links, honest empty/unavailable diagnostics, no web call) and binds the exact passage set/digest. Fresh/theory prompts suppress inherited history (fresh), implicit retrieval/tools/embeddings/notes/registry/structure/exercise/quiz/proposals and tool execution while retaining persona/skill/language, render evidence in canonical escaped untrusted markers with fixed rules and numbered passages once, and flag out-of-range/zero-passage citations with visible warnings. Regenerate/edit recheck persisted provider digest/evidence; edit of approval-bound/fresh/theory messages returns 409 `approval_required`. Settings gates `evidence_selection_enabled`, `evidence_theory_enabled` and `evidence_approval_store=volatile|disabled` gate the new flows (503 `feature_disabled`) while legacy continue/manual paths still work.
- **Source-aware study evidence foundation lands (plan 115 S1).** Migration `0047_study_evidence` adds the canonical `study_evidence` record (paste evidence with bounded 65,536-byte UTF-8 validation, safe labels, retention `excerpt|reference_only|redacted` consistency checks including redacted quote/quote_mac NULL, optional nullable keyed-MAC columns, typed locator and audit vocabulary), the typed `chat_message_evidence`, `note_evidence` and `card_evidence` link tables with deterministic per-owner `handle`s and composite profile-scoped FKs to their owner and evidence parents, and the profile-scoped `operation_ledger`. Parent tables (`study_evidence`, `notes`, `exercises`, `chat_sessions`, `chat_messages`) gain `UNIQUE (id, profile_id)`; `chat_messages.profile_id` is nullable for legacy/direct rows, backfilled from its session and populated on message create/branch, with a composite `(session_id, profile_id) → chat_sessions(id, profile_id)` FK rejecting non-null mismatches. Trash snapshot/restore for notes, cards and chats now carries `note_evidence`/`card_evidence`/`chat_message_evidence` rows so handles/order/profile/evidence references survive delete+restore within the owning profile, with the referenced evidence rows now carried by trash snapshots and the orphan sweep/delete lifecycle added in W2-OPS. `POST /api/v1/evidence` creates pasted evidence with a keyed HMAC-SHA256 `client_operation_id` request MAC under a per-instance sealed key (`request_mac_version` recorded, unavailable/unknown key versions fail closed), race-safe savepoint replay (409 on changed request bytes, no orphan rows), bounded Pydantic fields, a 512 KiB pre-parse declared/chunked body cap returning JSON 413 without input echo (bounded bytearray/chunk-count, optional `request_id` detail passthrough, registered under the kit limiter and security headers so 413s are accounted and hardened), and client responses that omit internal MAC fields and mask quote outside `retention=excerpt`. `GET /api/v1/evidence/{id}` resolves owned evidence only (foreign/unknown 404). Chat messages, notes and cards accept optional `evidence_ids` (maximum 10, profile-owned, linked in the same transaction); chat evidence links carry across edit branches and follow-up active-path turns, render inside explicit untrusted-data delimiters under a fixed server instruction with marker sequences neutralized in quote/label/handle and label/handle metadata inside the delimited block, sanitized labels and documented per-item/aggregate byte budgets (truncation/omission markers), and exclude redacted/reference-only, other-profile and off-branch content. Existing chat, note and card payloads remain backward compatible; orphan cleanup and the explicit delete surface are implemented in W2-OPS, and the ledger expiry/purge window is implemented by the plan 116 hardening entry above.

- **Evidence/trust hardening residuals (plan 116 S1 hardening).** Exercise-context prompt blocks now pass through the same untrusted-text sanitizer seam as notes/registry sources; marker-run neutralization covers contiguous and whitespace/Cf-separated three-plus angle runs after Cf stripping, while `escape_prompt_angles` escapes every `<`, with frontend label sanitizer parity fixtures. `validate_evidence_targets` normalizes malformed UUIDs and rejects foreign, missing or malformed material, note and anchor targets with hidden `EvidenceNotFound` without target echo; `create_material_excerpt_evidence` calls it and retains course ownership, and foreign or malformed `evidence_ids` on non-approval send map to hidden 404 `evidence_not_found` with no message/job. Job-level tests prove the approved provider chain reaches the real `ChatTurnEngine` despite a later chain swap and that credential failure between approval check and model call fails the job closed with sanitized `api_key=***`, no provider call and no credential sentinel in job/state/logs. Refresh-only logout remains a documented residual: with an expired access token and valid refresh cookie, logout returns 401 and leaves the refresh family and pending approvals live (an approval-consuming send with only the refresh cookie returns 401 without consuming); any future auth-kit refresh-only logout semantics must resolve that principal and clear approvals before activation. Approval-token sentinel tests use synthetic tokens and now cover SQLite DB plus `-wal`/`-shm` sidecars, decompressed backup archive members and application logs, and the PostgreSQL-gated twin decodes the `database.dump` custom-format backup via `pg_restore` and scans decoded SQL plus logs, each with a synthetic positive control; untested sinks (PostgreSQL on-disk/WAL internals, OS/access logs, swap/core dumps, Desktop `.bak`, browser storage, external copies, screenshots/clipboard) are documented and no unqualified "never in PostgreSQL/logs" claim is made. Raw-byte canonical operation bytes keep UUID case/hyphen and NFC/NFD variants distinct (409) while omitted optional fields and explicit null/empty lists replay identically.

### Security

- **W2 evidence review hardening.** Untrusted prompt escaping (`<`→`\u003c` plus Cc/Cs/Cf/bidi stripping) now covers every evidence path, including non-isolated continue/approval evidence, historical evidence, legacy evidence blocks, numbered retrieval sources, notes and attached mentions; isolated keeps citation validation even when a custom `chat.answer` skill disables it. Validation errors map to fixed generic messages with no input echo and `Cache-Control: no-store` on preview/send, malformed/overlong IDs return hidden 404s, and manual `/evidence` errors are sanitized too. Remote provider credentials fail closed (`provider_unavailable` at preview/send/job) while explicitly local/keyless providers still resolve; quote/request MAC key creation distinguishes missing from unreadable (fail-closed without overwrite) and preview/send ensure the quote key before issuing/consuming; the resolved provider chain is pinned into the job's model call. Expired approval payloads purge via a bounded lifespan sweeper and every store operation, approvals clear on logout/logout-all/user deletion/account deletion/admin invalidation in addition to profile delete/restore, and `ApprovalRecord` repr omits payloads. Theory retrieval refills valid passages after stale candidates and material excerpts validate chunk/extraction/course ownership and quote/verification state before persistence.

- **Evidence selection approvals and turns are bounded, single-process and content-minimal (plan 115 S1 W2).** Preview approval tokens are `secrets.token_urlsafe(32)` values returned once in a no-store body; only SHA-256 hashes live in a volatile per-app in-memory store (300 s TTL + 300 s tombstones, global/per-profile/byte/entry caps without evicting live entries, preview 20/60 s per profile and 2 concurrent, thread-safe validate-before-consume), never in DB/backups/logs/URLs/errors. Dedicated sealed keyed MACs cover request payloads (`evidence:request-mac:v1`) and quote verification (`evidence:quote-mac:v1`, hidden from API), failing closed on key-store/version errors. Preview/send evidence input is validated against ownership/retention/65,536-byte UTF-8 bounds; fresh/theory/approval send rejects attachments and `evidence_ids`; theory requires an owned course and revalidates passage chunk/material/text/label before consumption; send revalidates canonical input/question/session/mode/intent/provider/history/theory digest so any change is 409 `approval_stale` without consumption. `RequestIdMiddleware` is outermost (safe incoming id echoed or fresh uuid4, `X-Request-ID` on every response including 413/429/auth errors), new errors use `{code,message,request_id}`, validation errors add top-level `request_id` without input echo, pre-parse 512 KiB body caps cover preview/chat message sends (declared + chunked), pages/payloads are no-store, and `POST /evidence/preview` joins the AI rate bucket. Isolated prompts replace raw evidence rendering with canonical `<`→`\u003c` escaping inside the W1 markers, JSON-escaped headers + byte-length prefixes and fixed rules; tool docs/execution, proposals and implicit retrieval are suppressed even if the model emits tool-like lines. Restore clears approvals before DB swap and before return, profile delete clears that profile's approvals, POSIX core dumps are disabled best-effort (swap/OS capture documented), and sentinel tests scan DB/backup/logs. Multi-worker deployments must set `SA_EVIDENCE_APPROVAL_STORE=disabled`. The bounded orphan sweep and explicit delete surface ship in W2-OPS (see the Unreleased Added entry); deletions remove stored rows and links only, not independent copies, backups, approval memory or existing trash snapshots.
- **Evidence request commitments, links and prompts are hardened (plan 115 S1 follow-up).** Operation-ledger request digests are keyed HMAC-SHA256 under a dedicated per-instance key sealed via the app secret store (`evidence:request-mac:v1`, version persisted in `operation_ledger.request_mac_version`), not a plain hash of pasted text; missing/unknown key versions fail closed. Typed evidence links enforce composite profile ownership at the database (parents gain `UNIQUE (id, profile_id)` and link tables use composite CASCADE FKs to owner and evidence), `chat_messages.profile_id` is tied to its session through `chat_sessions UNIQUE (id, profile_id)` and a composite session/profile FK, target ownership is checked in the link services, and redacted rows cannot retain a quote or quote MAC. Evidence prompt rendering is bounded (4 KiB per item, 32 KiB aggregate, truncation/omission markers) with untrusted-data delimiters whose triple-angle marker sequences are neutralized in quote/label/handle and label/handle metadata inside the delimited block, a fixed server-authored instruction and read-boundary label sanitation; the route-scoped 512 KiB body cap is registered inside the kit limiter/security headers with bounded bytearray/chunk-event handling, and internal MAC fields are omitted from API responses.
- **Persona drafts, media and locale provenance are hardened (plans 244 §B / 246 §1).** A per-persona `ai_persona_drafts` record (migration `0045_persona_drafts_and_limits`) stages admin identity/media/content/locales; user pickers/lists/bootstrap read published rows only while admin detail reads the draft. Publish is one atomic compare-and-swap (diff hash + optional draft revision) that promotes identity/media/version/locales, clears the draft and writes the audit row in the same transaction; discard clears the draft, restore creates a new published version (version-only identity rule), and admin duplicate copies all fields with a `≤40`-character unique name and fork link in one transaction. Locale edits create immutable draft/version child rows; `source`/`source_hash`/`reviewed_by`/`reviewed_at` are server-controlled with an audited review action (clients cannot forge review fields). Media validation now rejects before decode (avatar ≤96 KiB decoded, tag image ≤32 KiB, aggregate ≤350 KiB, 512 KiB request body cap), verifies exact MIME/magic, dimensions/pixels, animation/SVG/remote URLs, strips EXIF/GPS by canonical re-encode and rejects over-cap output. Audit rows and validation errors carry ids/hashes only — study has no PHI detector/attestation workflow, so the recorded conclusion is data-minimization + redaction + media hardening. Admin list reports the real effective default/locked/inherited state, default precedence falls through PersonaDefault → config default → built-in, archive/delete clear or reassign dangling defaults (blocked `default_locked` when locked), and duplicate/delete/discard/locale-review admin actions require `persona_admin` step-up.
- **Persona contract limits and API correctness are aligned.** Name/description/notes are 40/120/500, locale code ≤35 with the contract pattern, locale name/description 40/120, prompt ≤8192, generation `max_tokens` ≤65536 and stop items 1–64; migration `0045` truncates over-long legacy rows with scoped-name collision suffixes and resets invalid legacy icons/accents. Tool rules round-trip `inherit|allow|deny` (never `ask`), whitespace names return typed 422 `name_invalid` with deterministic keys, manual skill activation is accepted and pinned skill versions must be published system-scope packs, user-scope version diff has its own route/authz, admin editor reloads the newest working draft, publish-current with the current hash is an idempotent no-op while stale hashes are 409 `diff_changed`, and the new `source`/reviewed fields are in OpenAPI. Existing route aliases remain in the compatibility window.

### Changed

- **Evidence trash scanning and CI/E2E runner hardening (plan 117 S1.1 cleanup).** Active trash snapshot scanning now enforces a 50,000 cumulative per-profile per-sweep evidence scan budget keyed by `item_profile` in addition to the 10,000 per-snapshot cap, raising content-free `TrashSnapshotUnreadable` before protected-set updates or deletes and isolating a blocked profile during the global sweep; four PostgreSQL-gated service twins cover MAC previous-version replay, trash-snapshot restore verification, the elapsed-deadline sweep loop and backup-restore MAC replay (CI `postgres-gated` required; local skips are not passes). CI's Playwright e2e job drops the redundant `Prepare e2e datastore` step and `SA_DATABASE_URL` env (Playwright creates a fresh temp SQLite DB and `run_backend.py` migrates it), and standalone `frontend/e2e/run_backend.py` now requires a non-empty `E2E_RUN_DIR` under the temp root and validates lexical/realpath containment of data/config/env/DB paths before reading them (symlink and escape rejection). S1 status/testing/deployment/security/schema-contract narrative docs record the merged plan-116 baseline and plan-117 evidence.

- **The approved Neuronection brand-kit matte 3D PNG renders replace the legacy indigo logo assets.** Public brand exposure uses the approved matte PNG renders and raster derivatives only; no SVG logo or favicon files ship in `assets/` or `frontend/public/` (SVG sources stay in the private dev kit), and the legacy `#6366f1`/`#8b5cf6` gradient tile is gone. Canonical `assets/` rasters are exact copies from the approved study-assistant kit (`icon-512.png` ← `study-512.png`, plus `study-1280.png`, `icon-32.png`, `icon-16.png`, `favicon.ico`, `apple-touch-icon.png`) plus deterministic `icon-192.png` (LANCZOS from the approved 512). `scripts/sync-brand.sh` copies the runtime rasters into `frontend/public/` and `scripts/gen-brand-pwa.py` deterministically derives `assets/icon-192.png` and the opaque maskable `icon-maskable-512.png` (approved mark at 0.64 centered on the approved study navy `#172f44`), requiring Python 3 with Pillow; `--check` verifies copied bytes and regenerated outputs without rewriting. `frontend/index.html` links `/icon-32.png`, `/icon-16.png`, `/favicon.ico` and a 180 px `/apple-touch-icon.png` and sets `theme-color` to the approved study teal `#2f8d84`; the web manifest uses `#2f8d84` / `#172f44`, the service-worker shell caches `/icon-512.png`, and Linux packages install the 512 px PNG icon. README hub branding moves to `study.png?v=4`; `brand-assets.test.ts` guards canonical/derived hashes, dimensions, modes, byte-equality, manifest/HTML links and the absence of SVG logo files.
- **Persona media uploads and editor polish land on the 0.99.3 UI kit.** `@neuronection/assistant-ui` moves to `^0.99.3`. `PersonaAvatarPicker` and `PersonaTagEditor` now upload through `POST /api/v1/personas/media?kind=avatar|tag` (multipart, progress, typed `ApiError`/detail-code notices, 5 MiB pre-check), map the returned `{asset_id,url,thumb_url}` asset references into the editor draft and save the contract `{asset_id,url}` / tag `asset_id`+`url` fields; only unavailable-transport/degradation failures (network status 0, 404/405/501 endpoint, or 503 with typed `media_upload_disabled`/`media_disabled`) fall back to local `data_url` encoding, while generic 503s, non-API failures, validation (403/413/415/422), rate-limit (429) and other server errors surface without replacing the draft. Existing `data_url`/`image_url` rows still load and save. Lists, cards, tag chips and the chat picker render lazy asset/tag thumbnails with deterministic fallback and reject remote URLs. The persona editor is reorganized into one quiet page: identity block with avatar tile, large name, read-only key/ID, description counter and source/custom/reset indicator, inline tag editor; a read-only “uses your configured chat model/task assignment” context row with AI settings link plus scope/status/default/locked/copyable badges and permitted quick actions; prominent instructions with unsaved state and **Compare revision** inline diff against the saved version; compact expandable Languages & locales / Tools / Tool rules / Skills / Generation rows (`aria-expanded`/keyboard, `+N` overflow, stable section ids, scroll-to-hash on mount/hashchange/popstate and hash sync on toggle preserving path/search); a collapsed **Preview JSON** row showing a schema version 1 `persona-pack` contract preview (`schema_version`/`kind`/`persona`/`version`, deterministic draft key and server-field placeholders, template-derived allowlist variables, `restricted` engine, contract generation defaults and `content_hash` using the backend canonical algorithm over the displayed contract-projected payload; study runtime tool keys are deterministically lowercased for the closed schema so the preview hash may differ from the stored runtime version hash when tool rules exist, and template-derived variables can differ from the backend's submitted-schema persistence until aligned) with Show/Hide, Copy and copy announcement; and a sticky footer with **Save & Create** / **Save** / **Publish**, reset confirmation, reload-on-conflict and disabled-state explanations. User-authored fields use automatic direction/`bdi` isolation where interpolated. All prior locale/source-language, provenance/review, CAS/publish/diff/restore, dirty-guard and preserved-skills disclosure behaviour is preserved; new copy ships in all six locales.
- **Persona settings and the chat picker adopt the shared 0.99 UI kit.** `@neuronection/assistant-ui` moves to `^0.99.2`. The persona list is now a responsive card grid with avatars/icons/tags, search, scope/status/tag filters, per-page pagination (page state clamps when the filtered set shrinks), draft-pending badges, deep links and read-only View rows for instance personas (Edit/Delete hidden where the caller cannot mutate). The editor uses the shared avatar/tag/icon/accent/response-language fields, the full contract icon vocabulary, a dropdown localized-versions editor with 40/120/500 limits, editable source language (`default_locale`) wired to the API, contract-valid locale codes outside the six interface locales, contract snake_case mapping (`avatar.data_url` / `tags[].image_url`), review provenance/actions, shared `TextDiffView` version compare + restore (confirmation states that restore publishes immediately), shared publish dialog with diff/change-note/dirty guard/stale-hash handling, draft discard, send-bar save with stable baseline that keeps the editor open with a Saved state, accurate inherit/allow/deny tool-rule handling, and hides the dead v1 skills section while preserving stored values including `manual`. The chat picker renders avatars/tags with tag filtering, removes the redundant pending status strip (the trigger's pending identity + Pending badge is the D1 state), keeps actionable blocked/error strips in the local `PersonaStatusStrip` (aligned with the family patterns, not a library fork), and localizes the pending trigger name. Settings routes now render one focused settings shell with product logo/account menu, a history-aware **Back to app** (previous non-settings route + query), focus move/restore, and the primary app navigation/mobile drawer unmounted while settings is active. All new copy ships in the six locales.
- **Initial JS stays well within the 900 kB gzip budget.** The lecture recorder dialog and the docked chat panel (42.4 kB gzip, with the shared markdown/KaTeX graph) are lazy-loaded out of the shell; measured initial JS is 651.6 kB gzip (entry 215.2 kB, 36 modulepreloads) with all nine route chunks present, leaving headroom for the 0.99.3 persona UI additions.
- **Retired route aliases now record traffic for the compatibility-window zero-traffic soak.** Every old-path request emits one `alias_route_hit product=study alias=… canonical=… method=…` record (path and method only — no query, headers, body or ids), so the compatibility aliases can be removed on evidence after the sunset rather than by guess.

### Security

- **AI configuration and instance personas now require a password step-up.** The auth-kit pin moves to v0.9.0 (`aa2922c`), whose closed action set adds `ai_config` and `persona_admin`. Every admin mutation mapped to `ai.tasks` (provider/model create/update/delete, preset setup, set-default, task assignments/defaults/budgets) and every `/api/v1/admin/personas` mutation (create, update, duplicate, delete, publish, archive, move-to-draft, discard-draft, restore, locales, locale review, default, lock) refuses a missing, expired, wrong-action or other-family proof with `403 step_up_required` and leaves no state change. Authorization and hidden-404 scope resolution run before the challenge, so non-admins still see the ordinary refusal; admin preview reads, personal `/personas` routes and the web-search provider routes stay un-gated. `ai.tasks` and `tools.personas` flip to the mechanism in the vendored admin-surface contract, proven by `backend/tests/test_step_up_admin_surfaces.py`.

### Fixed

- **Save-sheet fail-closed, provenance and selection-flow hardening (plan 116 S1 hardening).** The independent truth `GET /evidence/{id}` uses a 10 s timeout cleared only in `finally` after settlement and deliberately not tied to unmount, so a hung truth fetch still purges caches after unmount; refresh GET failures/timeouts and mounted aborts fail closed. Frontend retention reconciliation uses explicit `excerpt=0 / reference_only=1 / redacted=2` ranks and syncs caches/state only on an id-matching truth whose rank is at least the requested target; older or unconfirmed truth fails closed. Fail-closed purge registers a per-QueryClient sanitized override before cancelling/purging caches (stripping quote, truncation/bytes, locator and verification state) and applies it to note/card/chat-message refetch payloads; `EvidenceChips` keeps the active dialog mounted over a sanitized retained snapshot with a persistent inline alert and Retry even on the single-link path when the link list becomes empty, and `ProvenanceBody` shows unavailable+Retry for non-hidden errors with empty links. No raw server detail, `client_operation_id`, quote or locator appears in DOM/ARIA (request id only in disclosure); legacy void handler props are gone and callers typecheck. `ManualCardDialog` initializes from the source course and guards the cached-first-course fallback, fixing the source-course default race seen by the browser suite. H2-B adds `frontend/e2e/10-selection.spec.ts` covering library selection preview/approve/send, deterministic FTS Find-theory, manual card plus quote-into-note provenance, retention masking/reload and fail-closed truth/PATCH Retry with token/artifact privacy assertions; Playwright now always creates a fresh unique temp root/DB, strips inherited `SA_*`/keyring/env-file/run-dir settings, enforces realpath/fresh-DB checks, disables trace/screenshot/video and fails closed on trace artifacts, with the known root/unassigned fresh-session node-id echo mismatch left as a documented follow-up (fixtures assign a child topic). Measured merged hardening gate: backend 3,394 passed / 12 skipped on local SQLite (PG-gated twins skipped locally; CI required), frontend `pnpm verify` exit 0 (274 files; entry 222.5/300 kB, initial 661.8/900 kB), full Playwright 19/19 passed in 1.8 min.

- **Persona media QA follow-up fixes.** Media GETs are exempt from `X-Profile-Id` for GET/HEAD only (uploads stay profile-bound in web mode and shell-token gated on desktop; header-less upload returns 400 and foreign headers 403). Second-admin and non-admin draft-only asset visibility matches draft validation (admins can open/save shared system drafts, non-admins keep hidden 404s). Upload fallback is limited strictly to deliberate degradation (status 0, 404/405/501, or 503 with typed `media_upload_disabled`/`media_disabled`); generic 503s, non-API failures and 403/413/415/422/429/other 5xx show typed notices and leave the draft untouched, while a 401 upload refreshes/rotates the session and retries once like `apiFetch`. Failed uploads reclaim created blobs and a boot sweep removes unreferenced uploads older than 7 days; owner-filtered reclamation no longer falls back to other owners' rows. Editor section deep links expose ids, scroll into view on mount/hashchange/popstate and sync history on toggle; Preview JSON is now a schema-v1 `persona-pack` validated against the vendored schema, preserves real uppercase study tool rules as deterministic lowercase contract-projected keys and hashes the displayed contract-projected payload with the backend canonical algorithm (caveated against the stored runtime version hash when tool rules exist; template-derived `variables_schema` is documented against backend persisted-schema behavior); skills docs and RTL/bidi copy match the rendered disclosure and directed inputs; upload errors and locale copy are truthful across six locales.

- **Gemini TTS audio treats the response container as authoritative.** A complete WAV from Google TTS — RIFF header and trailing metadata chunks included — now passes through untouched; re-wrapping it was the few-millisecond noise burst heard right before spoken audio ended. Headerless `audio/L16`/`audio/pcm` is wrapped at the declared rate clamped to 8–96 kHz (24 kHz default), an `audio/wav` label without the RIFF magic is treated as PCM, and any other audio format fails closed with `google TTS returned unsupported audio format` instead of playing noise. The key now travels in the `x-goog-api-key` header rather than the `?key=` query parameter, matching the family header-only posture.

## [v0.18.0-rc.4] - 2026-12-13

### Fixed

- **Release packaging verifies the bootstrap pair on the draft release.** The deploy-bundle check now lists the releases and selects the tag (drafts included) instead of the tag endpoint, which returns 404 for drafts, so the compose/bootstrap assets publish with the release.

## [v0.18.0-rc.3] - 2026-12-13

### Security

- **Persona drafts and replay snapshots are hardened (plan 87b T3 review).** Non-admin list/detail/bootstrap/tools/locales/skills/preview serialization for a published system persona exposes only its published pointer, never an admin draft version. Regenerate/HITL replay reuses the turn's frozen variable snapshot (persisted on `trace.persona`, and on the proposal for HITL) so a replay renders the same prompt hash instead of re-reading the clock or session context. Tool saves reject internal/always-on/non-selectable registry rows, admin create always starts in draft (publishing requires the diff-confirmed publish route), and duplicates always use the restricted engine.
- **Skill templates are no longer executed as Jinja (SSTI/RCE).** `SkillService` renders only the restricted, allowlisted `{{variable}}` dialect (no expressions, loops, includes, filters or attribute traversal; 8 KiB template / 16 KiB rendered caps), validates strictly at save, and never falls back to the raw template. All code-owned seeds were rewritten to plain text; a boot scan re-validates active versions, only deactivates an invalid row when a valid same-scope replacement exists, and writes a restore map to `skill-template-scan.json`.
- **Skill authoring is scope-gated.** `system` and `course_type` create/update/activate/restore/import are admin-only; `course` is owner-or-admin resolved from `Course.profile_id → Profile.user_id` (never a raw header), and foreign course/version ids answer hidden-404. Read paths (`versions`, `diff`, `resolution`) apply the same filter, and skill changes now append `skill.*` audit rows.
- **Instance AI configuration is admin-only.** Provider/model/task writes, provider list/detail, preset setup, set-default, budgets, connection tests, local detect and remote-model discovery answer `403 admin access required` to non-admins; user-safe `/tasks`, `/tasks/defaults`, `/models` and `/providers/presets` reads remain. Course task overrides stay course-owner-or-admin. This amends ADR-0069 §4 for study: the setup wizard's provider/model/default steps are now admin surfaces.
- **The anonymous first-admin window fails closed.** On a server, a fresh instance refuses tokenless remote `/auth/register`; the first claim needs an expiring one-time `SA_SETUP_TOKEN` (a token without `SA_SETUP_TOKEN_EXPIRES_AT` fails closed) or a loopback caller. After one user exists the window closes (`SA_REGISTRATION_CLOSED_AFTER_SETUP=true`). The bootstrap claim is an atomic `instance_settings` row, so concurrent first creates yield exactly one admin. `/api/v1/instance/config` exposes `registration_open` plus a typed `registration_closed` reason, and the login overlay hides the sign-up link when closed. `SA_REGISTRATION_ENABLED=false` still refuses everything.
- **AI config mutations are audited.** Provider/model/task/preset/budget/default changes append an `admin.ai.*` audit row in the same transaction, using IDs and task names only (never key material).
- **Course bundles cannot inject templates.** Bundle skill overrides are validated through the restricted skill-template validator and invalid entries are skipped.
- **Skill read/scan boundaries are tighter.** Non-admin resolution exposes only the caller's course leg; the boot scan only replaces an invalid row within the same `(skill_id, scope_type, scope_ref)` and never promotes a system version into a course slot.
- **Onboarding state/sample is profile-scoped**, and non-admins no longer see local skill import/export controls. The unused `jinja2` dependency was removed.
- **User administration adopts the auth-kit password step-up (plan 89).** The kit is pinned to the v0.8.0 release (`794490f`) and study installs `step_up_mode="mechanism"` with a product-owned SQL proof store (`step_up_proofs`, migration `0043_auth_step_up_proofs`). `POST /api/v1/auth/step-up` verifies the caller's current password and registers a 10-minute proof bound to the session family and one action; the kit's role/activation, admin-password-reset and force-logout routes now refuse a missing, expired, wrong-action or other-family proof with `403 step_up_required` (familyless local-boot sessions fail closed with `step_up_unavailable`). The frontend adds a global password re-auth modal and retries the gated request once; cancelling leaves the action untouched. `app.users` declares the mechanism in the admin-surface contract, other study resources keep their dated delta, and the gate refuses an expired delta or a mechanism without a proof test.
- **The auth-kit admin seam is adopted.** `StudyUserStore.apply_user_mutation` and `StudyAuditSink.record_in_session` make role/activation, password-reset and force-logout mutations atomic with their required audit row; the last-active-admin guard is race-safe, and `audit_events.details` carries bounded non-secret display fields. The initial `install(step_up_mode="delta")` dated ADR-0082 delta is replaced by the password mechanism above. Admin user routes no longer return 500 under the new kit.

### Added

- **Personas can carry an optional avatar and authored tags.** `ai_personas` gains nullable `avatar` and JSON `tags` (migration `0044_persona_media_tags`), and the persona create/update/detail/list/bootstrap/duplicate/admin DTOs carry them through. Avatars are png/jpeg/webp data URLs with matching magic bytes and a decoded 96 KiB cap; tags are up to 8 trimmed, case-insensitively unique labels (1–32 chars) with an optional 16-char icon or png/jpeg/webp logo data URL (decoded 32 KiB cap). Omitted PATCH fields leave values intact, `avatar: null` clears the avatar, and `tags` replaces the list; built-ins keep no avatar and no tags.
- **Instance personas can move back to draft, and the persona picker has capture scenes (plan 87b follow-up).** `POST /api/v1/admin/personas/{id}/draft` copies the current published/archived version into a new immutable draft, clears the published pointer, sets the persona to `draft`, and audits `persona.draft` in the same transaction. New conversations fall back to the next scope, existing pinned conversations keep resolving the last published version, and no historical version or row is mutated. The admin editor adds a confirmed **Move to draft** action; hidden-404 and admin-gate behaviour match the other admin routes. `scripts/ui-capture/scenes.mjs` gains page and docked-sidebar persona scenes in light and dark theme, at desktop and 320 px rail widths; a repo-owned `evaluate` scene step applies the theme deterministically.
- **Personas have settings pages, a full-page editor and an instance surface (plan 87b T5).** `Settings → Tools → Personas` lists the caller's personal personas plus published instance rows with search, scope/status badges and default/duplicate/delete actions; the full-page editor owns the restricted instructions field (no `jinja_sandboxed`, 8 KiB hard/4,000 soft caps), the read-only risk tool matrix (narrow-only; `ask_user`/`load_skill` are never offered), `always|off` skills, localized name/description/notes, preview, dirty guard + Ctrl/Cmd+S, and publish/archive/duplicate/delete. The admin-gated `?tab=personas-admin` tab publishes system personas, requires a diff hash + change note, and sets/locks the instance default. `tools.personas` is declared in the settings map; the route manifest now classifies the 12 admin persona APIs and the `/settings?tab=personas-admin` query home. Non-admins cannot reach the tab by direct URL. The editor is keyboard-labelled, fieldset-grouped, 320 px-safe and axe-clean; every new string ships in all six locales.
- **The persona service resolves, composes and narrows tools (plan 87b T2).** A new `services/platform/personas.py` resolves one immutable per-turn snapshot (`profile user default → system default → built-in seed`), resolves the current version and locale metadata with same-persona last-good fallback, and freezes runtime variables before composition. The vendored family `render.py`/`policy.py` are committed byte-identically; the persona overlay uses the restricted `{{variable}}` dialect with the version schema intersected with the code allowlist (`conversation.title` and `page.route` are excluded). `template_engine` is server-assigned — `restricted` only, with no request path to the sandbox — and every save/import gate runs the real byte/substitution/syntax/unknown-variable validator. Tool access is the vendored resolver's intersection with the runtime entitlement; the native binder and both degraded prompt-line executors re-check the frozen set and audit a typed denial with ids only. No-persona/full-set composition is byte-identical to today; a proper subset generates the capability docs behind an explicit prompt-version seam.
- **Personas are wired into the chat turn and exposed through the API (plan 87b T3).** The chat service resolves one frozen persona snapshot per turn, composes the restricted overlay into the existing single system message (the language directive stays the second system message), filters the native binder and both degraded executors to the frozen tool set, and records persona id/version/locale, prompt hash, skill version ids, bound tools, tool-policy hash and model on `ai_interactions` plus `chat_messages.trace.persona`. Conversations pin a persona through `POST /chat/sessions/{id}/persona` (applies next message; pending HITL and tombstoned personas are `409`), and regenerate replays the original turn's immutable persona version/locale. The profile-scoped `/personas` API covers bootstrap/list/create/get/patch/delete/duplicate/locales/tools/skills/preview/defaults, while `/admin/personas` covers system create/get/patch/publish/archive/versions/diff/restore/defaults/lock behind the admin gate with hidden-404 for private rows. Every create/update/duplicate/restore path runs the server-assigned engine and `validate_persona_save` gate; admin mutations append their `persona.*` audit row in the same transaction. Flag off keeps the pre-persona composition byte-identical.
- **Persona schema and built-in seeds land ahead of the feature (plan 87b T1).** New `ai_personas`, `ai_persona_versions`, `ai_persona_locales`, `ai_persona_tool_rules`, `ai_persona_skill_defaults` and `ai_persona_defaults` tables carry scoped, immutable persona content; `chat_sessions`, `chat_proposals` and `ai_interactions` gain additive persona attribution columns, and `skill_versions`/`skill_version_locales` gain the additive skill-locale and activation fields. Migrations `0041_personas` and `0042_persona_builtins` seed the idempotent `study-tutor`, `study-exam-coach` and `study-notes-editor` system personas plus the system default without overwriting an edited row. Existing prompts, skill instructions and conversation rows are untouched; no service, API or chat integration is wired by this schema-only change.
- **The admin surface is declared and gated (plan 88c).** `contracts/admin-surface.json` is vendored byte-identically from the family `dev` canonical, and `contracts/admin-routes.source.json` enumerates the real admin routes — Users, storage, retrieval, backup, instance auth-mode, AI providers/models/tasks and skill administration. `contracts/admin-routes.json` is generated from that source with the family generator. `frontend/src/features/settings/adminSurface.test.ts` proves every manifest route maps to a declared study resource or a dated `manual_review`, rejects an undeclared admin route, and records the query-grammar homes `/settings?tab=users` and `/settings?tab=ai` exactly. Routes the contract does not declare yet (backup, retrieval, AI providers/models, instance auth-mode, skill administration) are explicit study-owned debt with target phase 4 and a `2027-02-01` expiry; no real admin route is dropped.
- **Notifications have a full-page view.** The bell links to `/notifications`, which shows the same computed study-state sections (alerts, due reviews, plan, proposals, imports, exams). Opening the page does not mark the total seen; only the bell popover updates the device-local marker. The account menu links there; notification preferences remain a recorded gap until a persisted preference model exists.
- **The account profile is editable at `/profile`.** The family envelope (`GET/PATCH /api/v1/me/profile`) carries the display name, bio, IANA timezone and ordered links; `Settings → Account` owns sessions, password and deletion. The existing AI workspaces are relabelled "Study profiles" so they are not confused with the account profile.
- **The account profile has an avatar and an editable full name.** `GET/PUT/DELETE /api/v1/me/profile/avatar` serves and stores a normalized 1024 px PNG/JPEG/WebP (2 MB cap, EXIF/GPS stripped, reference-aware blob deletion), and `PATCH /api/v1/me/profile` accepts `fullName` (0–200 after trim) in the same transaction as the profile row.
- **Sessions show their device facts and can sign out other devices.** `GET /api/v1/me/sessions` now returns each family's IP, user agent and last-seen time, and `POST /api/v1/me/sessions/revoke-others` ends every other family while keeping the current device signed in. The auth kit captures the facts at sign-in, throttles the activity stamp, and clears IP/user agent on revoke.

### Changed

- **The common API resources now use the family canonical paths (plan 89-2).** AI configuration moved to `/api/v1/ai/{providers,models,tasks}` (subpaths included), the web-search provider surface to `/api/v1/tools/web-search`, MCP to `/api/v1/tools/connectors`, skill management to `/api/v1/tools/skills`, the tool catalog to `/api/v1/tools/catalog`, and persona defaults to `/api/v1/personas/default` and `/api/v1/admin/personas/default`. The old root paths (`/providers`, `/models`, `/tasks`, `/search-providers`, `/mcp`, `/skills`, `/ai/tools`, `/persona-defaults`, `/admin/persona-defaults`) remain mounted as duplicate-route aliases with `Deprecation`/`Sunset` headers and OpenAPI `deprecated: true` for one compatibility window; the frontend, generated OpenAPI/types and admin route manifest use the canonical paths. The extractor (`scripts/extract-api-routes.py`) and API-surface conformance test land with the change.

- **The last remaining admin cannot delete their own account.** `DELETE /api/v1/me` refuses with `403` (and an audited denial) when the caller is the instance's only administrator, so an instance never loses its last admin through self-deletion.

### Changed

- **English is the default interface language when no saved choice exists.** Browser language is no longer used to pick the UI locale; a stored choice still wins.

### Fixed

- **Boot integrity recovery repairs FTS5 indexes before quarantining a datastore.** A malformed `material_fts`/`material_fts_trigram` index no longer moves the whole healthy database aside; if the database is genuinely corrupt and no matching backup exists, startup now fails with a clear restore/migrate message instead of a misleading `no such table` traceback.
- **`SA_DATA_DIR` is honored by `Settings.data_dir`.** Worktrees and test instances can use an isolated SQLite database/blobs/backups tree instead of sharing the primary app's data directory.

### Added

- **Login and registration now use the shared AuthShell.** The sign-in surface carries the Study Assistant mark, interface-language selection, a link back to Neuronection, the app version and a small footer.

### Changed

- **The account-menu language rows show the English name and a complete accessible name.** The family language label contract now renders the faint secondary line and `English — native` name; the visible label stays flag + native.

### Added

- **The account menu is the single interface-language quick switch.** The
  sidebar-footer picker was removed; Settings → General and onboarding keep the
  shared picker. Choosing a language updates i18next, `html lang` and the
  stored locale.

### Fixed

- **Shutdown no longer closes the event loop under an in-flight chat turn.**
  The lifespan joins the job workers off the event loop, so a turn blocked on
  its own graph coroutine can finish before the checkpointer and loop close
  (previously the loop stalled for the join timeout, then the aiosqlite worker
  posted to a closed loop).
- **The published `study-bootstrap.sh` alias is the versioned bootstrap, byte
  for byte.** The release rendered `study-bootstrap-v<tag>.sh` with its tag
  pinned but copied the unpinned `scripts/bootstrap.sh` to the stable alias,
  so the two published assets differed and the post-release install smoke
  (G4) failed on v0.18.0-rc.2. The deploy-bundle job now renders the pinned
  script once, copies it to the alias, and verifies on the release that both
  assets share one digest — a re-run or a later step cannot replace one
  without the other.

## [v0.18.0-rc.2] - 2026-12-06

### Changed

- **Release tags are created by CI after the release PR merges.** A new
  `Tag release` workflow tags the squash-merged `main` commit and starts
  `release.yml`, so a tag can no longer point at a pre-merge branch commit or
  stay unpushed.

### Fixed

- **Exact-tag installs install the tag they name.** The
  `study-bootstrap-v<tag>.sh` asset now carries its release in the script
  (`REF_DEFAULT`), so `curl … /install/study/v0.18.0-rc.2.sh | bash` installs
  v0.18.0-rc.2 instead of falling back to the latest stable — a piped script
  has no filename for the old heuristic to read. The stable alias still
  resolves the latest stable release.

## [v0.18.0-rc.1] - 2026-12-06

### Changed

- The README now lists the six interface languages from one generated block, and the vendored family language catalog is updated to v3 (`zh-Hans` → `简体中文`). The user language doc no longer says four languages.

- **Imported extension archives may carry a pack's notices.** The source
  archive now admits `NOTICE*`/`LICENSE*` and `notices/**`, so a pack's
  pinned third-party notices travel with it.

## [v0.17.1] - 2026-12-03

### Fixed

- **Piped one-line upgrades no longer stop after the pre-upgrade backup.** The installer runs the backup with `/dev/null` stdin, so a Docker Compose exec cannot consume the rest of the `curl | bash` script; the upgrade now continues through extraction, update, migrations and health.

## [v0.17.0] - 2026-12-03

### Added

- **A fresh install waits for `/ready`, not only `/health`.** That is the
  migration gate; the installer no longer reports success while the app is
  still booting.

- **Restore places the archived env, and upgrades share one lock.** `restore.sh --with-env` writes `docker/.env.restored` (mode 600, key-level diff, never over the live file) and decrypts `.age` archives. One `<install>.installer.lock` now serialises install/update/backup/restore. Releases attach to a draft and publish only after the N-1 smoke; `latest` never moves backwards.

- **Updating a study instance is the same command.** Re-running the install
  one-liner prints the installed and latest releases, offers the upgrade
  (default No), backs up first and keeps the previous image pin for rollback;
  `--upgrade` performs it non-interactively. With no terminal it prints the
  command instead of prompting, and re-running a current install still just
  repairs it.

- **The pre-upgrade snapshot includes the environment file.** The resolved
  `.env` (mode 600) is archived with the database and uploads, so a rollback
  keeps the data keys and the DB password. It is local and unencrypted by
  default; set the age recipient to encrypt it, and note that an off-host
  destination requires encryption.

- **One shared language control.** Settings, onboarding and the shell now use
  the same searchable picker built on the family `localeOptions`/`localeLabel`
  contract. `zh-Hans` displays 🇨🇳 简体中文 with `Chinese (Simplified)`, flags are
  decorative, and accessible names come from the helper. First visit resolves
  `navigator.languages` in preference order, per candidate through
  case-insensitive BCP-47 truncation and then H14 Chinese routing, falling back
  to English; an explicit choice persists and always wins.
- **French and Simplified Chinese interface locales.** The interface now ships
  six catalogs (en/el/de/es/fr/zh-Hans). French carries the full CLDR plural set
  (`_one`/`_many`/`_other`); zh-Hans uses `_other` only, and the completeness
  audit treats an absent `_one` as correct rather than missing.
- **French and Chinese AI output profiles.** Fixed-language generation for `fr`
  and `zh` now carries the same 23-term mathematics glossary, register, prose
  number/date and script conventions as de/el/es; the UI locale `zh-Hans`
  resolves to the `zh` AI tag.
- **Generated content language is now a user setting.** Settings → Tools →
  Language stores a profile default (`Automatic` or an explicit language) in
  `profiles.preferences.ai_language`; Settings → General shows a summary link.
  Quiz, exercise, flashcard, compose and note dialogs share one transient
  content-language control (profile default, forced Automatic, or a fixed
  language) sent as `output_language`; composed materials persist the language
  and `{language, source}` provenance, and audit metadata records the resolved
  language/source.
- **Language profiles for generated content.** Fixed-language output now follows
  a per-language profile: a 23-term mathematics glossary, one consistent
  register, prose decimal/date conventions and script notes, with
  machine-checked numbers kept dot-decimal.
- **Searchable language pickers everywhere.** The generation dialog, course
  settings and translate dialog now use the same searchable picker as Settings,
  with the language's flag where the catalog provides one.
- **Review a translation.** A translated document carries a "Needs review"
  badge; **Mark reviewed** in the document's ⋯ menu records the review and
  clears it.
- **Translate an existing document.** Any text material can be translated into a
  supported language from its ⋯ menu. The translation becomes a new extraction
  version marked for review, with `translated_from` provenance; the original
  stays in version history.
- **Tenant default for new profiles.** A server deployment can set
  `SA_DEFAULT_CONTENT_LANGUAGE` so newly created profiles start with that
  generated-content language; existing profiles are untouched and desktop
  ignores it.
- **Course-level content language.** Each course can now inherit your profile
  default, force automatic (match the material), or pin a language. The course
  setting sits in Course → Settings → General and is included in `sa-course/v2`
  bundles.
- **Generated study content now follows the language of your material and
  messages by default.** One gateway-level output-language policy covers
  quizzes, exercises, flashcards, lessons, summaries, tutor hints, notes and
  chat prose; it mirrors the source/request language instead of defaulting to
  English, preserves JSON keys/enums/identifiers/code/LaTeX and keeps OCR,
  transcription and TTS in their source language. Mixed content follows the
  request language on a tie, and an explicit target (e.g. the editor translate
  preset) wins. A deterministic task policy and audit metadata record what was
  applied.
- **Spanish interface.** The UI now ships four locales — English, Ελληνικά, Deutsch and Español — with a reviewed Spanish catalog, locale-aware formatting, and `pnpm i18n` enforced in CI and `verify`.

- **Server-origin copy is localized.** Notification kinds, job type/status labels, settings task descriptions, Problem Desk step titles and calendar status labels now render through stable-code frontend keys in en/de/el/es. Unknown or future server values fall back to the original text; raw API error details remain English.
### Fixed

- **Generation is scoped to the active profile.** Course resolution in the tree
  and context seams now rejects a course owned by another profile, and a
  flashcard material source is ownership-checked, closing a cross-profile read.
- **New users get the configured language seed.** The kit's user-creation path
  (not just profile creation) now writes `profiles.preferences.ai_language`
  from `SA_DEFAULT_CONTENT_LANGUAGE`.
- **Search reads only the current extraction.** FTS and chunk lookups constrain
  both SQLite and PostgreSQL queries to the latest extraction version, so a
  translated or edited document cannot surface stale chunks.
- **Translation integrity guards.** Documents over 60k characters are refused,
  truncated-looking output and dropped drawing/image references are rejected,
  a concurrent edit returns 409, budget exhaustion returns 429, and a
  code-only document keeps its fences.
- **Course bundles omit translation lineage.** Export drops `translated_from`
  rather than shipping a reference to a source version that is not bundled.
- **Translations re-index correctly.** A translated document now queues the
  postprocess job that drops the replaced chunk vectors and embeds the new
  text, reanchors annotations, and returns a clear 422 when the model breaks a
  drawing reference instead of failing with a 500.
- **Solve step labels localize again.** The step-kind key namespace collided with
  the existing "Verified steps" heading in `en.json`; JSON parsing silently kept
  the string, so every locale fell back to the server's English titles. The
  namespace is now `solve.stepKinds` with all 14 operations in en/de/el/es, and
  `pnpm i18n` rejects duplicate JSON keys in any catalog.

- **Per-generation and repair paths carry the language.** Repair rounds repeat
  the effective language directive, streaming passes the selection explicitly
  instead of holding a context variable across yields, and every generation
  endpoint validates `output_language` with the same 422 rule.

- **Validation errors no longer echo input.** 422 responses return only
  `type`, `loc` and `msg`; a rejected `output_language` value is not reflected
  back to the client.

- **Preferences require a bound profile.** `/profiles/preferences` keeps the
  desktop headerless fallback and web's 400, and now rejects a malformed or
  foreign `X-Profile-Id` with 403 instead of silently using the default
  profile.

- **Quiz failures leave no orphan.** An unexpected generator failure deletes
  the pre-created activity before returning 500.

- **Dates follow the interface language.** Calendar sync and cost timestamps
  format through the shared `Intl` helper instead of the OS locale.

- **Language-policy hardening.** Profile-scoped preferences keep desktop's
  headerless fallback while web still requires the active profile; output
  language overrides are validated at the API edge (422, no orphan quiz);
  fixed-language selections are recorded correctly in the audit ledger;
  untrusted user content can no longer suppress the language directive; and
  flashcards, exercises and composed notes follow the profile's generated
  content language.
- **Quiz generation no longer fails when the diversified second retrieval round
  runs.** Chunk ids are UUID strings, but the second-round dedupe coerced them
  with `int()`, raising `ValueError` and returning HTTP 500 whenever a scope had
  at least eight materials and first-round coverage below 50%. The pass now
  dedupes the opaque `str(chunk_id)` value, preserves first-round order and the
  `max_chunks × 2` cap, and the regression fixtures use canonical dashed UUIDs
  (digit-only ids had been hiding the bug). FTS/vector chunk ids are now
  asserted to round-trip through `uuid.UUID`.
- **Exam paper assembly now draws from a stable bank order.** The blueprint
  query had no `ORDER BY`, so the seeded shuffle depended on whatever row order
  the database returned (guaranteed on neither SQLite nor PostgreSQL after
  maintenance). Papers are now assembled from the bank's `created_at` order —
  the same order the question list, answer key, and course export already use —
  so the same blueprint and seed reproduce the same paper. The determinism test
  also stopped asserting that a custom seed always reorders the draw (with a
  bank exactly the size of the paper that only holds ~99.2% of the time).

## [v0.16.0] - 2026-11-24

### Changed

- **Chat adopted the family Airy surfaces.** Assistant replies render as flat
  prose beside a small identity orb, the transcript groups consecutive turns,
  the empty state is the shared glowing welcome kit with suggestion cards, and
  an unconfigured dictation model now shows a quiet muted mic whose popover
  explains the setting instead of a persistent notice above the composer.

## [v0.15.0] - 2026-11-22

### Changed

- **AI setup now ends on task assignments.** The provider wizard asks for
  the provider, then the defaults, then — only if no default could be set —
  for models, and its primary action opens Settings → AI → Tasks. Per-task
  overrides (decision kinds and specialist tasks) are a collapsed
  **Advanced** disclosure under the visible default models.

### Fixed

- **The "Dictation unavailable" notice no longer squeezes the chat
  composer.** It renders as a full-width, dismissible strip above the input
  row instead of a prose row inside the toolbar; the input keeps a minimum
  width at narrow panel sizes. The notice stays dismissed per profile until
  speech-to-text is configured again.

## [0.14.3] - 2026-11-20

### Changed

- **Per-app cookie names (auth-kit 0.7):** session cookies are now
  `sa_access` / `sa_refresh` / `sa_csrf` (previously the shared family
  `nx_*` names). Cookies are scoped by hostname — ports are ignored —
  so co-located Neuronection apps on one host no longer shadow each
  other's sessions or CSRF jars. **You are logged out once on
  upgrade**; stale `nx_*` cookies are cleared automatically on your
  first request.

### Changed (installer)

- **Default port is now 8091** (was 80) — the per-product family default
  (health 8090 / study 8091 / career 8092), so several Neuronection
  apps coexist on one host with no flags. Existing installs keep their
  persisted port; an install whose `docker/.env` predates persisted
  ports stays on 80 with a loud note instead of silently moving.
- **`--public-url URL`** persists `SA_PUBLIC_URL` (drives Secure
  cookies, CORS and OAuth redirects; `http://` keeps LAN logins
  working). The summary now prints the configured public URL as the
  app URL when one is set.
- **`--bind ADDR`** (default `0.0.0.0`) publishes on a chosen interface
  — `127.0.0.1` when you front the app with your own reverse proxy.
- **`scripts/uninstall.sh`**: clean removal that keeps data by default
  (`--purge` deletes only this project's volumes; `--remove-dir`
  explicit; label-based teardown works without a readable `.env`).
- `backup.sh` and `restore.sh` gained `-h|--help` like the other
  scripts.

## [Unreleased]

## [0.14.2] - 2026-11-20

### Fixed (installer)
- **Fresh installs generate a usable Fernet data key.** `SA_DATA_KEY` was
  generated with `secrets.token_urlsafe(32)` — 43 characters with the base64
  padding stripped — and the backend refused to boot with
  `SA_DATA_KEY must be usable Fernet material`. The installer now uses a
  dedicated stdlib Fernet generator (32 random bytes, urlsafe base64 with
  padding). An existing install with the invalid key should replace just that
  line in `docker/.env` before first boot; do not delete the env file, because
  the database roles are already initialized with its passwords.

## [0.14.1] - 2026-11-20

### Fixed (installer)
- **One-line installs survive GitHub's release asset redirect.** GitHub now
  serves `/releases/download/...` assets from
  `release-assets.githubusercontent.com`; the bootstrap host allowlist only
  accepted `github.com` and `objects.githubusercontent.com`, so a fresh
  install aborted before extracting anything. The allowlist now includes the
  new host, and the release bootstrap is rebuilt from this commit.

### Fixed (release tooling)
- **The OpenAPI schema version is propagated with the app version.** A patch
  or minor bump no longer leaves `frontend/openapi.json` one release behind
  and trips the CI drift guard; the schema's `info.version` now updates in
  the same release commit.

## [0.14.0] - 2026-11-20

### Added
- **Self-host installer and source-free release bundle (plan 69).** A fresh
  Docker host can install Study Assistant from the published release with
  `scripts/install.sh` or the generated one-line `scripts/bootstrap.sh`.
  `installer.json` is the product contract; the bundle carries
  `manifest.json` and `SHA256SUMS`, and `scripts/update.sh` provides the
  idempotent upgrade path. Install flags include `--no-pull`, `--no-wait`,
  `--auto-ports`, `--no-ports`, `--http-port`, `--env-only`, `--reset`,
  `--yes` and `--image-tag`. Release CI now publishes
  `study-compose-v0.14.0.tar.gz`, `study-bootstrap.sh` and
  `study-bootstrap-v0.14.0.sh`; `install-scripts.yml` and
  `release-smoke.yml` exercise the installer and the published assets.

### Changed
- **Deployment conformance (plan 64 W1-C: ADR-0062 v7 §3-§5, ADR-0063,
  ADR-0064).** Two DB roles, two credentials: the owner DSN
  (`SA_MIGRATIONS_DATABASE_URL` / `SA_DB_OWNER_PASSWORD`) now lives only in
  the one-shot `migrate` service — the `app` service carries the app DSN
  alone, and `entrypoint.sh serve` refuses a boot that carries the owner
  DSN. Every `migrate` run bootstraps/syncs the app role as owner (create,
  password rotation, DML-only grants, `ALTER DEFAULT PRIVILEGES`,
  `vector`/`pg_trgm` verification with a managed allow-list note) and
  provisions the checkpoint schema; migrate mode resolves the ADR-0064
  tri-state (split / legacy warning / `SA_DB_SPLIT=1` without a URL
  refuses to boot). New `GET /ready` ingress probe (DB at migration head,
  required storage, boot complete; 503 otherwise; soft signals — Redis is
  `none` — never flip the status) beside the unchanged
  `GET /api/v1/health`. Cookie `Secure` is now **derived from the public
  scheme** (`SA_PUBLIC_URL` or `SA_TLS=1`; explicit `SA_COOKIE_SECURE`
  still wins) so LAN/VPN logins over HTTP keep working;
  `SA_TRUSTED_PROXY_COUNT` is wired in both compose flavors. Backups:
  `scripts/backup.sh` uploads off-host (rclone / aws s3 / azcopy via env),
  appends a `backup_runs.jsonl` ledger row per run, and `restore.sh`
  re-grants the app role after `pg_restore`; the restore drill is
  documented in `docs/dev/deployment.md`. Desktop (`python -m
  studyassistant`) is unchanged; the macOS packaging gap stays documented.
- **Read-only storage status card and `app.storage` settings domain (plan 55
  P4b2).** Admins get Settings → Developer → Storage, a read-only card fed by
  `GET /api/v1/admin/storage/status`: backend, bucket/container, prefix,
  region/endpoint host, SSE, per-object cap, presign TTL and the cached live
  health row, with a **Test connection** action (`?refresh=true` forces a
  fresh probe). There is no credential form, provider tile or backend switch —
  changing backends stays a verified migration. Non-admins receive 403 and
  cannot deep-link the section; desktop renders nothing. The response redacts
  credentials, connection strings, presigned URLs and the full endpoint URL.
  The family `app.storage` settings-map domain (scope `instance (admin)`,
  secrets `none`) is declared and vendored; the conformance test pins study's
  developer sections. Tests: `test_storage_status.py` (admin/non-admin,
  redaction, cache/refresh) and `StorageStatusCard.test.tsx`
  (render/refresh/error, non-admin/desktop).
- **Storage health is on `/api/v1/health` and boots log a redacted storage
  line.** The health row reports the backend, `ok`/`degraded`/`unavailable`
  and whether storage is required; the probe is cached for 30 s and bounded
  to 5 s (a slow provider cannot outlive the healthcheck), a transient
  provider failure or probe timeout degrades open (200), and the endpoint
  returns 503 only when storage is required or the failure is sustained. A
  missing bucket is still a boot error. The manual `Cloud storage smoke`
  workflow runs the AWS and Azure provider tests on demand; normal PRs stay
  local-only.
- **Adopted the family object-storage contract (plan 55 P1 / ADR-0057).**
  `BlobStore` is now a thin wrapper over the vendored
  `app/storage/object_storage.py`: the legacy `<aa>/<bb>/<sha>` layout and
  `put/get/has/known_shas` are unchanged, writes are atomic through the
  contract, and new `stream`/`materialize`/`delete` methods replace durable
  path use. Every direct `blobs_dir` seam was re-seamed (sources, course
  export/import/duplicate, scan scheduler, lecture purge, blob streaming),
  `SA_*` storage settings bootstrap `app.state.objects`, and the web image
  installs the optional `object-storage-s3` extra. The effective storage cap
  tracks the host's 200 MB upload ceiling (oversized uploads return 413, not
  500), and blob downloads use `attachment` + `no-store` + `nosniff` by
  default (inline only for images). The library's PDF original view fetches
  the bytes and renders a revocable `blob:` URL, so the download policy stays
  intact without breaking in-app preview. Backup/restore/reset stay
  desktop/local-only: an object backend returns 409 instead of archiving an
  empty `blobs/` tree, and the compose backup sidecar skips its `/data` tar
  under a cloud profile. Desktop behavior and data directories are unchanged.
  New contract/migration tests plus an env-gated MinIO/S3 smoke test are
  documented in `docs/dev/storage.md`.
- **Retired compatibility paths removed (no users exist).** The
  `price_source='legacy'` marker is gone from the enum/CHECK (migration
  `0035_drop_legacy_price_source` maps any residue to `unknown`), and the
  pre-scope global audio-cache purge (`purgeLegacyAudioCache` and its
  localStorage key) is deleted. New installs carry no migration state.

## [0.13.1] - 2026-11-18

### Fixed
- **Corrected the source-free deploy bundle.** The v0.13.0
  `study-compose-v0.13.0.tar.gz` omitted `docker/init-db.sh`; the bundle
  builder now includes it. The bundle also pins the compose base images
  (pgvector `0.8.7-pg16`, nginx `1.31.8-alpine`) and widens the DB
  healthcheck start period. No application behavior change — the app image
  is unchanged apart from the version metadata.

## [0.13.0] - 2026-11-13

### Changed
- **Revoked account rows use the library sign-out flag (plan 60 Phase 4 follow-up).**
  `@neuronection/assistant-ui` moves to `^0.88.0` and Settings → Account marks
  already-revoked sessions with the row's `revoked` flag instead of an app-side
  chip: the library renders its **Signed out** badge (`labels.revoked` stays the
  localized `settings.account.sessionRevoked`) and no **Sign out** action, so
  `revoked_at` sessions are read-only content rather than a no-op button. Active
  rows keep the confirm-then-revoke flow, the current-session sign-out warning
  and the per-row busy state; a successful revoke now returns focus to the
  sessions heading and the result line is announced (`role="status"`). This
  supersedes the 0.86.0 note above (revoked rows carried the action then).
- **Onboarding provider setup uses the shared provider grid (plan 113 C/D).**
  The wizard's provider step now reuses the same `ProviderSetupTiles` +
  `ProviderSetupForm` flow as Settings, including capability chips, guided key
  checklists and the local-engine companion tile. Preset setup hides the
  auto-derived connection name, hosting and country; the Custom path keeps the
  fields it needs. Local-engine adds route through the preset setup when the
  detected engine is a known preset, and the legacy
  `useProviderCreate`/`ProviderCreateFields` path is deleted. The standalone
  local-engine block in the Providers empty state is replaced by the grid tile.
  The wizard's **Pick default models** step now uses the same library
  `TaskAssignmentPicker` as Settings → AI → Tasks and auto-fills missing
  capabilities from enabled models; wizard provider setup binds curated
  defaults instead of passing all `bind_*: false`.
- **Onboarding data location is desktop-only and explicit (plan 113 A/B).** The
  first-run wizard hides the working-directory step on server identity, and the
  welcome copy no longer claims local-only storage there. The shared
  `WorkingDirEditor` now shows the current path read-only until **Change
  folder…** is chosen; the desktop shell opens the system folder picker through
  a dedicated `pick_data_dir` bridge that does not register the data directory
  as an upload root, while browser development falls back to manual editing.
  Settings → Data hides the same card on server identity, and the config routes
  return 404 there. The restart-pending banner no longer prints the current
  path as if it were the pending one.
- **Account sessions render through the shared library list (plan 60 Phase 4).**
  `@neuronection/assistant-ui` moves to `^0.86.0` and Settings → Account uses
  the library `AccountSessionList` (new `components/ui/account-session-list`
  shim): the local session-row markup is gone, rows keep the signed-in/expiry
  line, the current-session badge and the "Signed out" chip, and a revoke in
  flight disables only that row's button until the request settles. Revoked
  rows now also carry the library sign-out control (the shared row has no hide
  action; the server DELETE is idempotent), as career documents. The
  confirmation dialog, error banner and password/account-deletion flows are
  unchanged.
- **The canonical extension source grammar is vendored** as
  `backend/app/extensions/extension_sources.py` (byte-identical to the family
  contract, synced by `scripts/sync-extension-contract.sh`). Nothing consumes
  it yet — it is the one parser for extension-source URL / ref / subpath /
  commit-sha / archive-entry grammar, so no behaviour changes.

### Added
- **Data & Cost (plan 58 P1).** AI calls now record integer micro-USD cost plus
  provenance at call time (`usage_source`, `estimate_method`, `price_source`,
  `price_version`); the old float `cost_usd` and per-model `cost_in/cost_out`
  are migrated once to exact `ai_price_overrides` rows and dropped. The Data
  tab shows month/task totals, recent calls, built-in list prices and custom
  overrides (`/api/v1/ai/prices`), with the standard/uncached/non-batch
  disclaimer. Existing money caps are stored as `monthly_cap_micros`.
- **Capture inbox (plan 90-A).** The New menu's **Take photo…** action stages
  camera/file photos first: a capture inbox lists them with status, size and a
  preview, and only **Add** commits one into the open course/topic through the
  normal upload + OCR path. Staged captures expire after 7 days by status only
  (no blob deletion); a profile-scoped `client_op_id` makes offline replays
  idempotent. Backend: `capture_staging` + `capture_tokens` (migration 0020),
  `/api/v1/capture` stage/list/commit/discard, and a device-credential token
  service for the upcoming share target/clipper.
- **Text highlights (plan 90-B).** Select a passage in a material and choose
  **Highlight**; the mark stores the extraction version, quote and occurrence,
  keeps an optional note and one of four colors, and appears in the reading
  header's Highlights panel. Extraction edits and re-ingest re-locate a highlight by quote or
  mark it **source changed**; highlights are excluded from course bundles.
  Backend: `document_anchors` (migration 0021), the `AnchorPayload` validator
  and `/api/v1/materials/{id}/anchors` + `/api/v1/anchors/{id}`.
- **Offline capture journal (plan 90-E).** Photos taken without a connection
  wait in the capture inbox as **Waiting for connection**, saved in IndexedDB
  (session-only where durable storage is unavailable), and drain
  automatically on reconnect through the same staging endpoint with an
  idempotent client op id. Retry / Retry all / Remove per item; one failed
  capture never blocks the others. No schema change.
- **Secure-connection report (plan 92-G).** Settings → General → Connection
  shows whether the current origin can install the app, accept a phone share,
  use the microphone and show notifications, with an honest **Plain HTTP**
  state and a "what needs HTTPS" note instead of controls that silently
  vanish. Adds `lib/secure-context.ts`, a `docs/dev/tls-and-secure-context.md`
  guide (bundled nginx TLS, Caddy, local CA) and a TLS section link; desktop
  reports **Desktop app** separately. No schema change.
- **Installable web app + mobile shell (plan 92-A).** The web build now ships
  a manifest with maskable icons and a small app-shell service worker
  (production, secure origins only; `/api` and `/ws` stay network-only), an
  install action in Settings → General → Connection, and a mobile bottom bar
  (**Home · Courses · Review · Capture · More**, with search in More). The
  shell uses `100dvh`/safe-area insets and leaves room for the bar; Capture
  enqueues through the offline journal, so a photo can be taken and filed
  from any page. **Offline review ratings** are queued in the same journal,
  replayed with their original review time (`reviewed_at`), with a
  **rating saved offline / Sync now** pill; the review endpoint accepts
  `reviewed_at` inside a 30-day, no-future window. No schema change.
- **Multi-page scans (plan 92-B).** When more than one photo is staged, the
  capture inbox shows a page filmstrip: reorder, rotate in 90° steps, remove a
  page, name the scan, and **Combine into PDF**. The server assembles the pages
  with PyMuPDF into one staged PDF, discards the source image rows and commits
  through the normal upload/OCR path. Tests: `test_capture_api.py`,
  `ScanPages.test.tsx`.
- **Study pace settings (plan 99-A).** Settings → General → Study pace adds
  Light / Standard / Intense presets plus retention target, maximum interval,
  daily new/review caps, leech threshold, sibling burying and load balancing.
  FSRS parameters resolve course → profile → defaults, so existing profiles
  keep today's 90%/365-day behaviour until they opt in; per-course overrides
  are available through `/api/v1/study/courses/{id}/fsrs`. Schema: migration
  0022 (`fsrs_settings`, `course_fsrs_overrides`). Tests:
  `test_fsrs_settings.py`, `FsrsSettingsCard.test.tsx`.
- **Review filters, preview mode and daily cap (plan 99-B).** The review page
  gains Due today / Ahead N days filters, saved profile-scoped filters, a
  **Preview** chip with **Reschedule as reviewed**, and a daily-cap banner.
  Preview ratings log `review_log.source=cram_preview` without touching FSRS;
  real reviews stay `review`. `GET /review/due` accepts filter/course/node/
  window/order/limit, returns `preview`/`capped`/`remaining_today`, and honors
  the profile's reviews-per-day cap. Schema: migration 0023 (`review_filters`,
  `review_log.source`). Tests: `test_review_api.py` (filters, preview, cap),
  `ReviewPage.test.tsx` (preview path).
- **Retention & workload analytics (plan 99-D).** Scores gains a **Retention**
  tab: true recall over the last 90 days vs the target, young/mature interval
  buckets, review/lapse counts, and a 30-day workload chart with new-card
  availability and the peak day. New endpoints `GET /analytics/retention` and
  `/analytics/workload` are honest about empty samples. No schema change.
  Tests: `test_analytics_retention.py`, `RetentionTab.test.tsx`.
- **Adaptive weekly plan (plan 99-C).** Home gains **Plan my week**: a
  deterministic cross-course draft paced by exam proximity, weak concepts, due
  cards, untouched topics and daily capacity, with per-day minutes, evidence
  lines, manual items preserved and an honest overflow count. **Add to plan**
  writes `origin=generated` rows (replaced as a block on the next commit).
  Capacity (7 weekday minutes, light week, blackout dates) is editable in the
  dialog. Migration 0024 widens `plan_items.origin` with `generated`. Tests:
  `test_adaptive_plan.py`, `WeekPlanDialog.test.tsx`.
- **Speech-to-text capability gate (plan 94-F).** When no STT task has a model,
  the chat composer shows an **Assign a speech-to-text model** link instead of a
  mic that would fail after recording. Tests: dictation panel test.
- **First-run funnel events (plan 101-F).** Onboarding completion, first review,
  first finished quiz and first capture are recorded once per browser via a
  local `sa-first-event.*` dedupe; failed writes retry on the next action.
  Tests: `activation-events.test.ts`.
- **One-time contextual tips (plan 101-G).** Library, Review and Practice each
  show one dismissible first-use tip, persisted as `sa-tip.<id>` and recorded
  through the local-only counters. No modal tour. Tests: `OneTimeTip.test.tsx`.
- **Voice settings polish (plan 94-F).** Voice & audio adds a persisted speaking
  speed used by browser read-aloud and the test phrase, plus an honest audio-
  input count hint (labels need microphone permission). Tests:
  `VoiceAudioCard.test.tsx`, `ReadAloudButton.test.tsx`.
- **Offline audio downloads (plan 94-C).** The global player can cache the
  current track in the browser Cache API and remove it again; cached audio is
  served from the cache when the browser is offline. Tests:
  `AudioPlayerBar.test.tsx`.
- **Browser voice picker (plan 94-F).** Settings → General → Voice & audio
  lists the browser voices and persists the choice (`sa-browser-voice`);
  read-aloud and the test phrase use it. Tests: `VoiceAudioCard.test.tsx`.
- **Searchable feature map (plan 101-G).** The `?` shortcuts dialog now has a
  **Find a feature** search over Capture · Read · Practise · Review · Organise ·
  Configure, with deep links and quick-capture/import actions. Tests:
  `ShortcutsDialog.test.tsx`.
- **Frontend performance budget and route splitting (plan 101-D).** Every page
  route (including Home) is lazy; the shell and chat dock stay eager. German
  and Greek locale dictionaries load on demand. A deterministic gzip budget
  (`pnpm --filter frontend check:bundle`) fails CI if the 300 kB entry or
  900 kB initial JS grows, or a route chunk disappears. Entry went from
  ~563 kB to ~223 kB gzip. Tests: route-chunk presence + budget script in CI.
- **Study coach strip (plan 101-G first cut).** Home shows up to two
  deterministic next-step cards in a fixed priority (first file, due review,
  exam practice, practise, AI provider), each with one deep-linked CTA and
  per-rule dismissal persisted locally. Clicks and dismissals feed the
  first-party counters; no AI call or new data source. Tests:
  `StudyCoachStrip.test.tsx`.
- **Activation counters (plan 101-F first cut).** Migration 0034 adds
  profile-scoped `activation_events` with a closed event vocabulary; Settings →
  General → Usage insights shows the recorded counts, exports JSON and clears
  them, with deployment-aware disclosure. Solve completion and
  moment→card are instrumented. No third-party telemetry or content capture. Tests:
  `test_activation.py`, `UsageInsightsCard.test.tsx`.
- **Spoken tutor replies + audio/voice polish (plan 94-E/C/F residuals).**
  Settings → General adds **Speak tutor replies aloud**; the newest completed
  assistant message auto-plays through the existing read-aloud engine, and
  starting dictation cancels speech for barge-in. The global player gains a
  sleep timer, Voice & audio gains **Test voice**, and transcript search jumps
  to the first match on Enter. Full voice quiz-me, offline audio downloads and
  device/voice pickers remain. Tests: read-aloud auto-play, MediaPlayer search.
- **Global audio player (plan 94-C first cut).** Audio materials now play
  through one app-shell provider: the recording keeps playing across route
  changes, a mini-player exposes title/progress/seek/speed/close, track and
  position persist across reloads, and Media Session metadata is set where
  supported. Video stays inline. Offline downloads and sleep timer remain.
  Tests: `AudioPlayerBar.test.tsx`, `MediaPlayer.test.tsx`.
- **Scheduled daily audio brief (plan 94-D first cut).** Settings → General
  stores an enabled flag, local time and 5/10/20-minute length. The scan
  scheduler creates one review-aware audio brief per profile per day for the
  newest non-scratch course, skips duplicates and reports honestly when there
  is no course. Home gains a Daily brief card that opens the rendered material
  or creates today’s brief. Notification delivery and the study-state
  fingerprint remain. Tests: `test_daily_brief.py`, `DailyBriefCard.test.tsx`.
- **Voice & audio settings (plan 94-F first cut).** Settings → General now
  shows the assigned speech-to-text and text-to-speech models, the device-voice
  fallback, browser speech-synthesis availability and microphone availability,
  with a direct link to AI task assignments. Device/voice pickers and the test
  diagnostic remain. Tests: `VoiceAudioCard.test.tsx`.
- **Artifact browser voice (plan 94-B first cut).** Audio brief specs now carry
  chapter titles and scripts. When no TTS model is assigned the artifact
  records `renderer=browser`, and the narration dialog plays the script and
  each chapter through `speechSynthesis`, with stop, a device-voice badge and
  an honest unsupported state. Provider audio caching/chapters and the global
  player remain. Tests: `NarrateDialog.test.tsx`, `test_artifacts.py`.
- **Lecture STT + text-only retention (plan 93-B/F first cut).** Finalized
  lectures now run one `lecture_transcribe` job: provider timestamped segments
  become `media_segments`, missing provider timestamps fall back to proportional
  sentence windows, and the derived extraction is re-indexed. No assigned STT
  model leaves the audio ready with an honest error. Text-only sessions carry a
  7-day audio expiry and are purged lazily once the transcript exists and no
  other reference needs the blob; the transcript survives and the player hides
  the expired audio. Migration 0032 widens the job CHECK and adds
  `audio_purged_at`. Tests: `test_lecture_transcribe.py`, purge in
  `test_lectures.py`.
- **Crash-resume and safe lecture containers (plan 93-A).** Recorded parts are
  written to the shared offline journal before upload, and a saved lecture
  draft is surfaced by a global **Unfinished lecture recording** banner and
  offers **Resume upload** after a relaunch: pending parts replay
  idempotently, then finalize. Finalize now validates the WebM/EBML, Ogg or
  MP4 box structure and refuses to publish an unplayable file, leaving a failed
  session with the parts intact. Tests: `test_container.py`, resume case in
  `LectureRecorderDialog.test.tsx`.
- **Lecture recording session (plan 93-A first cut).** Materials → New →
  **Record lecture** starts a consent-gated `MediaRecorder` session with
  pause/resume, ordered sha-checked chunk upload, idempotent sequence replay,
  gap checks, and a part/size quota. Stop concatenates the ordered parts into a
  normal audio material and queues ingest. `lecture_sessions`/`lecture_chunks`
  arrive in migration 0031. Crash-journal resume, container-box concat
  validation, text-only purge and live transcription remain. Tests:
  `test_lectures.py`, `LectureRecorderDialog.test.tsx`.
- **Study this lecture (plan 93-E first cut).** The media player opens the
  existing compose builder scoped to the lecture material with a
  timestamp-preserving instruction, so summaries and study guides use the
  normal compose pipeline. One-click summary/cards/quiz presets and coverage
  accounting remain.
- **Bulk moment cards (plan 93-D residual).** Moments can be selected with
  checkboxes and turned into a batch of basic cards in one action. Tests:
  `MediaPlayer.test.tsx`.
- **Speaker relabel and moment actions (plan 93-D residual).** Transcript edits
  now carry a speaker label; lecture moments can become a basic flashcard, be
  quoted into a course note, or be added to today’s plan through the existing
  APIs. Tests: `MediaPlayer.test.tsx`.
- **Transcript split/merge (plan 93-C residual).** The media player can split
  the active segment at the current timestamp and merge a segment with its
  next neighbour; both rebuild the derived extraction and re-index it. Tests:
  `test_media.py`, `MediaPlayer.test.tsx`.
- **Transcript editing + deep links (plan 93-C first cut).** Media transcript
  segments can be edited inline; an edit rebuilds a new `media_transcript`
  extraction from the ordered segments and enqueues postprocess for
  re-chunk/re-embed. Clicking a segment or opening `?t=` seeks the player, and
  an explicit rebuild endpoint is available. Merge/split UI and speaker
  relabel remain. Tests: `test_media.py`, `MediaPlayer.test.tsx`.
- **Review-aware narration (plan 94-A first cut).** The deterministic audio
  brief now opens with the due-card count and up to two weak concept×skill
  cells from recent answers before the material and next-step sections. Tests:
  `test_artifacts.py`.
- **Lecture moments (plan 93-D first cut).** The media player can mark the
  current timestamp with a one-line note and the active transcript quote.
  Moments are `time_range` document anchors (the same contract as text
  highlights), list below the player, seek back on click and are deletable.
  No schema change. Lecture recording, incremental STT, full transcript
  editing and card/quote actions remain. Tests: `MediaPlayer.test.tsx`.
- **Media player and transcript timeline (plan 90-C first cut).** Audio and
  video materials now open with a player and a timestamped transcript list:
  click a line to seek, search the transcript, follow the active segment and
  change speed. `media_segments` (migration 0030) stores ordered windows;
  segment create/patch/delete APIs are live, and the existing extraction seeds
  one full-duration segment when no timestamped transcript exists yet.
  Incremental timestamped STT, merge/split, extraction re-chunking and the
  global player remain. Tests: `test_media.py`, `MediaPlayer.test.tsx`.
- **Artifact registry + Narrate this topic (plan 90-D first cut).** A typed
  `artifacts` registry (migration 0029) records rendered outputs with status,
  spec version, output material and job/model/voice, and the new
  `artifact_render` job renders an `audio_brief`. A node Overview **Narrate
  this topic** builds a deterministic script from the node and its indexed
  material summaries, renders through the TTS gateway, and falls back to a
  browser-voice script material when no model is assigned. One live brief per
  node, regenerate in place, retry/delete; output lands as a normal material.
  Review-aware selection, chapters/player, daily brief and voice tutoring
  remain. Tests: `test_artifacts.py`, `NarrateDialog.test.tsx`.
- **Studio slide decks and handouts (plan 98-D/E first cut).** A new `/studio`
  surface (sidebar and palette) turns a course material with extracted text
  into a deterministic slide deck or handout: headings become sections,
  paragraphs become short bullets, and the typed spec prints through the normal
  print path at 16:9 or A4. The generated markdown is saved back to the course
  library as a normal material; deleting the artifact keeps that material.
  Migration 0028 adds `studio_artifacts`. Research briefs/sessions (98-A/B/C),
  rich layout editing, templates and bundle export remain. Tests:
  `test_studio.py`, `StudioPage.test.tsx`.
- **Problem Desk (plan 97-A/B/C/E/F first cut).** A new `/solve` surface
  (sidebar **Solve**, Home card, palette, mobile More) accepts typed MathLive,
  pasted or photographed math. A deterministic SymPy classifier picks
  simplify/evaluate/solve/differentiate/integrate/factor/expand; every displayed
  step is machine-checked (equivalence, derivative, antiderivative,
  substitution) and unverifiable results are withheld rather than narrated. A
  verified solve can generate three similar problems checked server-side or be
  kept as a scratchpad note; history is profile-scoped. Migration 0027 adds
  `solve_entries` with a typed result document. Handwriting, crop rectangles,
  graphing/exploration and limits/systems remain. Tests: `test_solve.py`,
  `SolvePage.test.tsx`.
- **Exam papers (plan 96-A/B/C/D/E first cut).** Practice → **Exam papers**
  assembles a multi-section paper from the course question bank with a live
  marks total, difficulty filters and a seeded, deterministic draw. Each
  question is copied into a paper activity snapshot, so later bank edits never
  change a paper already sat. Sit it through the existing attempts engine in
  exam mode (deadline, no hints, feedback deferred until submission), then read
  a marked report with per-section marks, grade bands and the topics that lost
  the most marks. Print paper/key through the existing print surface. Migration
  0026 adds `exam_papers`. Document-backed past papers, self-marking,
  predicted-grade calibration and the full palette/flag review screen remain.
  Tests: `test_exam_room.py`, `PapersPanel.test.tsx`, exam-deferred
  `QuizRunner` case.
- **Diagram-label questions (plan 95-A/B/C first cut).** A new
  `diagram_label` exercise kind: pick an image material, drag labelled regions
  on it, and save a question; the player shows the image with numbered hotspots
  and a shuffled label bank, graded deterministically by label→hotspot
  matching. Payload validation covers bounds, duplicate labels and label-bank
  completeness. Migration 0025 widens `exercises.kind`. Image occlusion,
  AI label proposals, Anki IO import and quiz-surface support remain.
  Tests: `test_diagram_label.py`, `DiagramLabelInput.test.tsx`.

### Changed
- **One secret store and one opaque credential core — family auth-kit 0.6.0
  (plan 60 Phase 2B).** `app/core/secrets.py` is now a thin adapter over
  `nx_auth.secrets`: the keyring service (`StudyAssistant`), sealed
  `secrets.json` shape, `enc::` values and `SA_DATA_KEY` sealing are
  unchanged, with keyring → sealed-file precedence and a round-trip probe.
  Capture device tokens mint and verify through `nx_auth.opaque` with the
  same `token_urlsafe(32)` plaintext and SHA-256 digest-only lookup. No
  schema or API change. Deltas: a stored empty secret now reads as `None`
  (was `""`), and deleting a secret fails closed when no writable backend
  can perform the revocation.
- **Command surfaces and the dictation gate use the family library (plan 59
  Phases 2–4).** `@neuronection/assistant-ui` 0.85.0 replaces the hand-rolled
  `?` shortcut sheet and Ctrl/Cmd+K palette shells: the shortcuts dialog is one
  library `Modal` composing `ShortcutList` and a `CommandList` feature map
  (every group/keycap, quick capture/import, `?`, Escape/backdrop close and
  focus return preserved), and the global palette is the library
  `CommandPalette` with the app's catalog, async `?`-prefixed content search,
  recents, course-tree search and actions kept app-side. The chat composer's
  missing speech-to-text state renders the library `DictationUnavailable`
  with the existing settings action. New `components/ui` shims:
  `command-list`, `command-palette`, `shortcut-list`; `dictation` now exports
  `DictationUnavailable`. Tests: `ShortcutsDialog.test.tsx`,
  `CommandPalette.test.tsx`, `StudyChatPanel.dictation.test.tsx`.

### Fixed
- **The e2e boot harness now runs migrations and boots in test mode.**
  `frontend/e2e/run_backend.py` applies the Alembic chain to its fresh
  datastore before `create_app` and pins `app_env=test` so the production boot
  guard does not reject the harness; the boot spec now matches the provider
  step by heading. `pnpm e2e` passes 12/12.
- **Library CSS no longer overrides app responsive utilities.** The prebuilt
  `@neuronection/assistant-ui/styles.css` is now imported into a dedicated
  `assistant-ui` cascade layer before app utilities, instead of as unlayered
  CSS. This fixes the desktop chrome: the sidebar is visible and the mobile
  bottom bar is hidden at ≥48rem, while the compact layout still uses the
  bottom bar. It also prevents the library's unlayered `.flex`/`.hidden` rules
  from beating every app `md:*` variant.
- **The mobile More sheet renders above the app chrome.** The More menu is now
  portaled to the document, raised above the bottom bar and overlays, and
  closes on outside pointerdown, Escape, or a route change; it also exposes
  `aria-haspopup`/`aria-controls`. This prevents the menu from being clipped or
  hidden behind other fixed surfaces on small screens.
- **Onboarding welcome title and language flags.** The wizard's welcome step
  now resolves `onboarding.welcomeTitle` in every shipped locale, and the
  language picker (used by onboarding and Settings) shows the shared language
  catalog's country flag beside each endonym. The i18n audit now covers the
  `onboarding` surface.
- **Offline audio and activation state are scoped per user/profile (plan 59
  1.1/1.2).** The audio cache is now `sa-audio-offline-v1:<scope>` and the
  player state is stored per scope, where the scope is
  `u:<user-id>:p:<profile-id>`; nothing is read before the scope resolves.
  Downloads use the authenticated `apiFetch` path and `cache.put` instead of
  `cache.add`, logout/401/account deletion purge the scope, and a profile
  switch stops playback but keeps the previous profile's explicit downloads.
  The pre-scope global cache and unscoped `sa-audio-state` key are deleted on
  first boot; Settings → Developer gains cache diagnostics/clear. Activation
  props are now a closed `ActivationStep`/`ActivationSurface` vocabulary with
  a bounded numeric `value` (unknown/extra props and out-of-vocabulary values
  are 422), the first-event marker is keyed by `(user, profile)`, and clearing
  the counters also removes those client markers. The Usage insights disclosure is
  deployment-aware instead of claiming everything stays on the device.
  Tests: `test_activation.py`, `audio-offline.test.ts`,
  `audio-player.test.tsx`, `AudioPlayerBar.test.tsx`,
  `activation-events.test.ts`, `activation-vocab.test.ts`,
  `UsageInsightsCard.test.tsx`, `AccountCard.test.tsx`.
- **Secret reads are lazy about key material again (plan 60 Phase 2B).** A
  missing or pre-adoption plaintext secret resolves without constructing the
  at-rest cipher, so a host with no (or unwritable) key material keeps
  answering those reads instead of failing on the lookup; an `enc::` value on
  such a host fails closed with `None`, and sealing still refuses without a
  resolvable key ring. The empty-ref semantics from the adoption stand:
  `set_secret("")` / `delete_secret("")` raise `ValueError`. No schema, API or
  stored-format change. Tests: `test_secrets.py`.

## [v0.13.0-rc.6] - 2026-11-10

### Fixed
- **One startup flow for the datastore break.** The kept-data notice is now the first screen and
  the first-run wizard is suppressed until it is acknowledged, so an upgrade no longer opens two
  modals at once (rc.5 had the quarantine and notice, but not the sequencing). No backend or data
  change.

## [v0.13.0-rc.5] - 2026-11-09

### 0.13 highlights

_rc.5 supersedes rc.4: a 0.12.x datastore is moved aside automatically on first launch (nothing deleted) with a one-time notice; PostgreSQL volumes are preflighted. No other product change._
- **Token-aware retrieval** — offline tokenizer with real token accounting; a v2 token-window
  chunker that builds beside the v1 space, backfills, passes coverage/quality and cuts over;
  bounded live indexing progress, retrieval operations/alerts and a read-only observation surface.
- **Cloud calendars** — Google, Microsoft 365, Nextcloud, iCloud, Fastmail, CalDAV and ICS; exam,
  deadline and milestone dates project as all-day events; two-way sync is opt-in; credentials stay
  in the OS keyring.
- **Connected sources & academic ingest** — arXiv/OpenAlex/Crossref discovery, `.bib`/`.ris`,
  `.ics`, markdown vaults, WebDAV/Drive/Dropbox/OneDrive/Zotero/Anki; imports land as suggestions.
- **Extension host** — validated manifests, bundled connectors and MCP instances; family contracts
  and extension data now ship in the frozen bundle and the Docker image.
- **PostgreSQL 16 web mode**, profiles/identity, and the 0.13 hardening round (restore safety, typed
  schema-break refusal, packaging completeness, CSP/OAuth callback, calendar sync safety).

### Known limitations (rc)
- CalDAV recurring events can appear as a single item at the series start; in-window expansion is a
  follow-up in the 0.13 line.
- Google/Microsoft calendar OAuth needs `SA_*_CLIENT_ID`; CalDAV/ICS work out of the box.
- The update badge activates once the website version API is deployed.
- Windows is built and smoke-tested by this tag's CI (first verification of this bundle).

### Breaking changes — 0.13 schema baseline (clean install required)
- **The datastore schema was rebuilt.** The Alembic chain was squashed into
  `0001_baseline` (ADR-196) and the content identity moved to UUIDs; there is
  **no migration path** from 0.12.x databases. A 0.12.x datastore is refused at
  boot with an actionable message (and `STARTUP-ERROR.txt` in the data
  directory) instead of an opaque Alembic error. To keep working, move the old
  data directory aside (or run `python -m studyassistant reset --all`) and start
  fresh.
- **Backups from 0.12.x are refused.** The archive manifest now records the
  schema revision; a restore whose schema does not match this release is
  rejected **before** anything is swapped (HTTP 422 on the API). Backups made
  by 0.13 restore normally.
- **No legacy shims.** The `ca-*` compatibility vocabulary, the hand-rolled
  `app/core/oauth.py` flow, the update banner and the pre-0.13 backup reader
  are gone; nothing reads the old formats.

### Added (bounded live indexing progress + read-only parity — plan 52 T5c)
- **Live detail**: migration `0019_job_progress_detail` adds nullable
  `jobs.progress_detail`. The Study retrieval pipeline folds one bounded
  counters document into its existing per-document progress UPDATE — phase,
  exact scan-start `total_documents`, cumulative/estimated chunks,
  embedded/skipped/failed documents and chunks, local-tokenizer tokens,
  embed calls and the exactness flag — with no second write, no source ids
  and no document text. The v1 character path labels chunks exact; the v2
  window path labels them estimated.
- **Continuation + pruning**: a limited pass exposes its counters as
  `progress_carry`; a retry seeds the new run from the stored detail so the
  bar resumes instead of resetting. The detail is pruned when the final
  `result` commits — the result stays authoritative.
- **Read surface**: `GET /admin/retrieval/runs` (and the composed overview)
  carries the optional `progress_detail` additively; a malformed row reads
  as absent. Run/space DTOs keep `token_aware` and now expose the persisted
  tokenizer `source` beside kind/identifier/exactness.
- **UI**: Settings → Indexing and the read-only observation run drawer render
  an accessible `role=progressbar` bar with processed/total documents,
  pending and estimated chunks, embedded/skipped/failed, approximate-token
  and embed-call counters, and a token-aware/legacy + exact/approximate
  label. Compact rows keep mobile width; the observation surface adds no
  action controls.
- **Not in this slice**: rollout docs/publication (T5d) and any token-aware
  write/cutover change.

### Added (token-aware writes + v2 cutover — plan 52 T5b2)
- **Profile + identity**: `services/retrieval/chunk_profile.py` resolves one
  effective tokenizer/chunk pair (explicit admin pair → curated OpenAI exact
  `cl100k_base` → labelled heuristic fallback) with separate per-item
  (`max_input_tokens`) and per-request (`batch_max_items`/`batch_max_tokens`)
  limits. `lifecycle.build_space` persists the pair, forces
  `chunker_version='2'`, validates the budget and computes `space_key_v2`;
  v1 builds stay on the character path. The ORM `space_key` default computes
  v2 from a complete pair and still refuses a half pair; `ContentSpace`
  reconstructs the pair and stored key.
- **Token chunking**: `pipelines/chunking.py` adds `chunk_tokens` using
  `encode_with_offsets` — exact char/token offsets, token overlap, a hard
  `max_chars` ceiling, no truncation and a typed `input_too_long` failure.
  `chunk_markdown` is unchanged. Ingest, trash restore, material edits and
  course import use the active v2 profile through `chunk_texts_for_space`;
  legacy chunks are preserved.
- **Writes + cutover**: `StudyVectorStore.store_specs` writes one
  `vector_records` row per token window with the vendored `IndexRecord` token
  columns; reindex skips unchanged windows, batches by items and token sum,
  and reports `input_too_long` once per chunk. Migration
  `0018_vector_record_token_windows` widens record uniqueness to
  `(space, chunk, window)`, so a source chunk can own several windows while
  v1 rows keep one/NULL. A v2 space builds beside v1, backfills, passes the
  coverage/quality gate, activates with the retired stored key and retains
  v1; space/run read DTOs expose `token_aware`, tokenizer/exactness and chunk
  config.
- **Not in this slice**: bounded `progress_detail`, Tools/Audit progress UI
  and rollout docs. Those are T5c; see
  [dev/retrieval-ops.md](docs/dev/retrieval-ops.md).

### Added (stored space key + tokenizer/chunk schema — plan 52 T5b1)
- **Stored space identity**: migration `0016_vector_space_stored_key` adds
  non-null `vector_spaces.space_key` and stamps every existing row once with
  the frozen v1 pre-image before enforcing NOT NULL. `ContentSpace`,
  `space_key_for`, build idempotency, activation (`previous_space_key`),
  status/DTO reads and `load_store` use the stored value instead of
  recomputing it; new spaces persist the v1 key. (T5b2 later replaced the
  explicit-key refusal with the v2 default.)
- **Schema for T5b2**: migration `0017_vector_token_schema` adds nullable
  tokenizer/chunk identity columns to `vector_spaces` and nullable
  `token_count`/`token_start`/`token_end` to `vector_records`, with
  all-or-none, kind/provenance/bounds, `chunker_version='2'` and
  ordered/consistent-token CHECKs. Downgrade drops the token columns but keeps
  `space_key`.
- **Not in this slice**: token-aware chunking/writes, v2 builds or cutover,
  progress detail or UI. Character chunking, token counts and write behavior
  are unchanged; the T5b2 handoff is in
  [dev/retrieval-ops.md](docs/dev/retrieval-ops.md).

### Added (offline tokenizer + real token accounting — plan 52 T5a)
- **Family contracts synced byte-identically**: `tokenizer_contract.py` +
  fixtures, the token-aware `vector_contract.py` (stored space key, v2 space
  identity, `IndexRecord` token fields) and the token-aware
  `retrieval_ops.py` DTOs (space/run tokenizer + chunk, bounded run progress
  detail). Vendored copies stay canonical; the dev ledgers record study.
- **Real offline tokenizer**: `app/ai/tokenizers/` bundles
  `cl100k_base.tiktoken.gz` with gzip + BPE SHA-256 verification and builds
  the encoding directly — no `tiktoken.get_encoding`, no `tiktoken_ext`, no
  network, no `sentencepiece`/HF download. Bounded LRU, `count`/`encode`/
  `decode`/`encode_with_offsets`, and a visibly labelled heuristic fallback.
- **One accounting seam**: `app/ai/tokenizers/accounting.py` resolves the
  effective tokenizer for the assigned embedding model (curated OpenAI
  embeddings → exact `cl100k_base`; anything else → `exact=False` heuristic,
  no model-name guessing). Ingest, trash restore, material edit/course
  import, chat context/trace, tutor/quiz help, note actions and the gateway
  ledger now use real local counts; the `len//4` estimate is gone. The
  exact/approximate label travels on `TokenCount` and the interaction
  metadata (same `ai_interactions` row).
- **Not in this slice**: token-aware chunk writes/offsets, `space_key` v2
  stamping, cutover, progress emission or UI (T5b/T5c). `Chunk.token_count`
  counts the existing character chunks only.

### Fixed (calendar identity + delta safety — ADR-0052 / E9 / M4)
- **A calendar link's `uid` is now the LOCAL uid**, with the provider's handle
  in `remote_id`. Providers may mint their own (Graph's `iCalUId` is
  server-generated), and uid-matching split one event into `unlink` +
  `create-remote` — a duplicate on every sync.
- **Orphan repair**: an unlinked plan item with a matching unlinked remote
  event is attached (`LINK_EXISTING`), never duplicated. This closes the
  crash window even on providers with no idempotency key.
- **Delta cursors are a fast path, never the remote view**: when the provider
  reports no changes the reconcile is skipped; any change falls through to the
  full window. The bind form is rendered entirely from the catalog's
  `setupFields`, so a new provider needs no UI change.
### Added (retrieval observation inside Tools → Indexing — plan 51 Q3c3b)
- **Admin-only read-only observation card.** The existing Tools → Indexing
  section now hosts a second, read-only surface without adding a settings
  domain or audit route. It is URL-synced on the same `/settings` route:
  `?tab=tools&section=indexing&obs=overview|spaces|runs|quality|query-health|failures|usage`,
  with the pinned `&detail=<id>` opening run (`<run_id>`), space
  (`space:<space_id>`) and quality (`quality:<space_id>`) drawers. Alert
  manage URLs that already carry a run id keep working.
- **Composed from the shipped read DTOs only** (`overview`, `spaces`, `runs`,
  `quality`, `query-health`, `usage`); the card imports no action client and
  renders no reindex/cutover/maintenance/compare/cancel/retry control. It
  links to the management controls above, and a test pins the read-only
  source guard. Overview shows the active space/backend/model/dim, honest
  coverage (never a fabricated percentage), p50/p95, degraded and zero-result
  rates and embed calls/tokens; runs include result counters and a drawer
  with stage/progress and bounded failed ids; quality includes set version,
  recall/precision vs floor, gate state and bad-match ids/scores only;
  query health shows latency, candidates, degraded reasons, per-view hits and
  an honest "not sampled" ANN state; usage shows calls/tokens by day, space
  and kind with `tokens_available=false` and the no-budget gap intact.
- **Failures are structured, never raw.** There is no `/failures` endpoint and
  no failures table: the card groups failed runs, space failed-document
  counts, a below-floor quality gate and query-health degraded reasons into
  reason-code groups with ids/counts. `run.error`, space `last_error` and all
  document/query text are never rendered.
- **No backend change.** Tests: `RetrievalObservationPanel.test.tsx`
  (cold/degraded, URL section switching, run/space/quality drawers,
  structured failures, usage gaps, admin-only and read-only/no-raw-text
  guards), updated `IndexingSection.test.tsx`, translations for en/de/el.
  Q5 (family closeout) remains.

### Added (retrieval alerts, generation tagging & canonical adoption — plan 51 Q3c3a)
- **Ten retrieval alerts through the existing notification funnel.**
  Migration `0015_retrieval_alerts` adds the boot-seeded
  `notification_kinds` registry and deduped `notifications` event rows.
  `services/platform/notifications.py` is the only emit seam and
  `services/retrieval/alerts.py` evaluates coverage_low, reindex_failed,
  reindex_stalled, quality_gate (fed by the real Q3c2b2 compare), query_slo,
  degraded_rate, provider_unassigned, index_missing and space_drop_pending
  on the existing `ScanScheduler` periodic seam — never the request path.
  Dedup keys are released when a condition clears so recovery is honest;
  admin fanout is bounded, daily caps come from the family `ALERT_DEFAULTS`,
  payloads pass `assert_no_raw_text`, and every manage URL points at the
  shipped Tools → Indexing (run detail included) or the AI task assignment.
  `retrieval.budget_exhausted` reports `unavailable` rather than inventing a
  token budget study does not have. The latency histogram writer now counts
  overflow only above the largest finite bound (it double-counted every sample
  before, so p95 was always 10000 ms and query_slo could never recover). `GET /notifications` carries the active
  recipient-scoped alerts and the bell renders them.
- **Generation-ledger tagging and an honest usage read.** Study's ledger is
  `ai_interactions`; migration `0015` adds `metadata` + `metadata_schema_version`
  and the caller supplies `space_id`/`kind`/`view`/`chunk_index` through
  `GatewayEmbedder.embed`/`record_usage` (indexing, reindex, live search and
  golden-query compares). `GET /admin/retrieval/usage` exposes calls/tokens by
  day/space/kind with `reindex_calls`; it never selects `prompt`, reports
  `errors_available=false` (the ledger has no status column) and `budget=null`
  (no token budget), and marks untagged rows `unattributed` instead of guessing.
- **Canonical settings-map/ledger adoption.** The `/dev` canonical settings map
  marks career and study `tools.retrieval` aligned, study hosts it in the
  `indexing` section, and the study vendored copy + `settingsMap.test.ts` match
  it. `dev-vector-p0/contracts/retrieval-ops.sync.json` records study's bytes
  with the branch note; the parity runner now reports only
  `adoption:study-main` until `/study-assistant` main carries the same bytes.
- Tests: `test_retrieval_alerts.py` (one per kind, dedup/recovery, fanout,
  caps, manage URLs, no raw text, empty/cold/quality fail),
  `test_generation_tags.py`, the 0015 SQLite/PG migration round-trips,
  `test_retrieval_ops_family_parity.py`, `NotificationBell.test.tsx` and
  `settingsMap.test.ts`. Audit → Retrieval (Q3c3b) and the Q5 closeout remain.

### Added (golden-query quality compare & gate — plan 51 Q3c2b2)
- **Versioned admin golden-query sets.** `services/retrieval/quality.py`
  loads `backend/app/data/retrieval/golden_queries.json` (empty by default —
  no fabricated pass), selects the newest set by space id then name,
  normalizes UUID-shaped expected ids, and validates every set through the
  family contract. Query text stays fixture-only; every read DTO carries
  query ids, document ids, scores and miss lists.
- **Bounded real-backend compare.** `POST /admin/retrieval/quality/compare`
  embeds each golden query once, searches the active and candidate space
  through `StudyVectorStore.search_scored`, maps chunk hits to material
  document ids, and returns the contract `QualityCompareDTO` plus a
  deterministic (distance, chunk id) bad-match detail: chunk/document ids,
  view, distance and score, never document or query text. The compare is
  persisted on the `VECTOR_CUTOVER` job result with same-key idempotent
  replay; `GET /admin/retrieval/quality` reports the newest evidence as
  `no_golden_set` / `not_sampled` / `sampled` / `stale_compare`.
- **The quality activation/cutover gate is real.** Activation verifies
  physical health, coverage (`0.995`) and the golden-query compare;
  `VECTOR_CUTOVER` backfills, enforces coverage, runs the compare and refuses
  below the floor. Refusals are structured (`quality_gate_failed`) and persist
  `quality`, `quality_state`, `bad_matches` and `activation_gate` on the failed
  job. The old `quality="not_sampled"` success path is gone: only a missing or
  blocked setup reports `not_sampled`/`blocked`, and never a pass. Repeating
  an activation/cutover on an already-active space is an explicit
  `already_active` no-op (no re-compare, no quality pass claimed).
- **Tools → Indexing quality surface.** The card lists each space's quality
  gate state, shows the set version/k, recall/precision vs floor, pass/fail,
  the gate and a bad-match drawer; it can run the compare against the active
  space, and activation/cutover refusals render the gate reasons. No Audit →
  Retrieval tab yet (Q3c3).
- **Cross-repo family parity runner.** `services/retrieval/parity.py` +
  `tests/test_retrieval_ops_family_parity.py` compare the study/career
  contract and fixture bytes, run every shared quality case through the
  vendored scorer, pin the DTO shapes and record the sha plus sync-gate
  status. It deliberately does not claim the family `--strict` gate while the
  canonical ledger and settings map still record study as pending.
- Tests: `test_retrieval_quality.py` (SQLite), the PG quality/gate twins in
  `test_vector_backends_postgres.py`, the updated lifecycle/action/parity
  walls, and the frontend card/panel tests. Alerts, generation tagging and
  the canonical sync landed in plan 51 Q3c3a.

### Added (vector backend & provisioning — plan 51 Q3c2a)
- **The content space now runs on a real family vector backend.**
  `storage/vector_backends.py` implements the vendored `VectorBackend`
  protocol: pgvector + HNSW cosine with the scope joined before the ANN
  scan (and an exact scan at or below the scoped threshold), sqlite-vec
  `vec0` keyed by the `vector_records.rowid` map with bounded over-fetch /
  post-filter, and an exact `LinearBackend` fallback that publishes
  `ann=False`.
- **Physical provisioning is one seam, off the request path.**
  `storage/vector_provisioning.py` creates `vec_<8hex>` (pgvector
  `vector(dim)` + HNSW, or sqlite-vec `float[dim]`) and writes
  `vector_spaces.index_table` in the same transaction as the DDL.
  `storage/vector_schema.py` owns the `vec_[0-9a-f]{8}` name guard and the
  Alembic autogenerate exemption.
- **Migration `0013_vector_space_provisioning` moves the legacy vectors.**
  It provisions `vec_dfbcce9b`, copies `chunk_vecs` through
  `chunk_vec_ids` into the metadata records, verifies the copied row count
  and only then switches `index_table`. `chunk_vecs` is left intact and
  stays the dual-written compatibility fallback; downgrade drops the new
  table and resets the pointer.
- **Search routes through the backend without changing fusion.**
  `StudyVectorStore.search()` now scopes the vector query by
  `course_id`/`material_ids`/`profile_id` before the ANN scan, falls back
  to the legacy search when the backend is unavailable, and returns the
  unchanged `(chunk id, distance)` shape; `retrieve_chunks_hybrid` and the
  FTS/RRF weights are untouched.
- **Status tells the truth.** `health()` / `space_status()` report the
  active table, HNSW/vec0 presence, row count and partial/missing states
  through the overview notes and `last_error`; `records` is the active
  backend count, not the legacy one.
- Tests: `test_vector_backends.py` (SQLite parity, scope, rowid map,
  linear fallback, partial/missing health), `test_vector_backends_postgres.py`
  (pgvector HNSW, exact vs ANN, scope, legacy fallback),
  `test_search_vector_backend.py` (FTS/RRF regression and fallback), and
  migrated SQLite/PostgreSQL 0013 round-trips.

### Added (vector space lifecycle & cutover — plan 51 Q3c2b1)
- **Real embedding-space lifecycle.** `services/retrieval/lifecycle.py`
  builds a `building` space with real model/dim/prefix metadata, provisions
  its `vec_<8hex>` backend, backfills it through the ordinary reindex writer,
  activates it only when physical health and coverage pass, retires every
  previous active row in one transaction, and supports typed retire/drop with
  the 7-day grace period. The active space can never be dropped.
- **Real cutover.** `VECTOR_CUTOVER` backfills the candidate, refuses a
  non-`pass` coverage gate, activates it, retires the previous space and
  reports `quality="not_sampled"` — no fake quality pass. `chunk_vecs` stays
  as the compatibility store until the retired legacy space is explicitly
  dropped.
- **Two spaces coexist.** Migration `0014_vector_record_chunk_id` adds
  `vector_records.chunk_id`; records use a deterministic per-space id and the
  sqlite-vec rowid rule, while search hydrates back to the chunk id. Rollups,
  coverage snapshots, run DTOs and query health follow the active real space
  id.
- **Management surface.** `POST /admin/retrieval/spaces`,
  `/spaces/{id}/{activate,retire,drop}` and `/cutover` are wired to the
  existing idempotency/lock/audit seam; Tools → Indexing lists spaces and
  exposes build/cutover/retire/drop with typed confirmations and an explicit
  quality-not-sampled note. `quality/compare` remains an honest Q3c2b2
  refusal.
- Tests: `test_vector_space_lifecycle.py` (build/backfill/activate/retire/
  drop, coverage refusal, one-active pointer, cutover, legacy compatibility,
  active-space identity), updated service/action/read/migration and frontend
  card tests.

### Fixed (PostgreSQL migration baseline — plan 51 Q3c1)
- **The PostgreSQL migration chain now runs end to end** from
  `0001_baseline` to `0012_vector_spaces` (PostgreSQL 16 + pgvector).
  `tests/test_migrations_postgres.py` executes against the configured test
  server instead of being skipped, and a fresh upgrade no longer fails at
  `CREATE TABLE courses`.
- Six boolean column defaults (`0`/`1`) became dialect-portable
  `sa.false()`/`sa.true()`: `courses.hidden`,
  `material_sources.mirror_subdirs`, `chat_sessions.quizme`,
  `chat_quiz_pendings.awaiting_answer`, `materials.starred` and
  `calendar_links.enabled`. The baseline decision-slot seed also casts its
  bind parameter (PostgreSQL rejected the reused parameter as
  `text` vs `character varying`).
- Revisions 0002–0011 no longer force a full table copy on PostgreSQL
  (`batch_alter_table(recreate="always")` broke dependent foreign keys when
  it dropped the primary key). SQLite still copies; PostgreSQL alters in
  place. Final schema and existing data are unchanged.
- The PG suite now seeds a real legacy store and asserts the 0012
  `content`/`legacy-chunk-vecs` space, document/record backfill shape,
  rowid parity, content hashes, no fabricated coverage snapshot, model/dim
  agreement with `vec_meta`, the Q3b partial indexes, and a
  downgrade/upgrade that leaves `chunk_vecs` intact.
- **PostgreSQL lexical search works again** (exposed by the now-runnable
  chain): the FTS/trigram chunk and material joins compared a UUID
  `materials.id` with the hex-keyed `material_fts*.material_id`, and the
  swallowed operator error returned no hits. Both twins now compare the
  hex form; SQLite behaviour is unchanged. Covered by
  `test_search_postgres.py` and `test_search_parity.py`.

### Added (vector storage foundation — plan 50 P3a)
- **The family vector contract is vendored byte-identically**
  (`storage/vector_contract.py` + its fixture table) with the canonical
  sha256 recorded in `docs/dev/retrieval-ops.md`; `test_vector_contract.py`
  runs every fixture group and the dev-checkout identity check.
- **Migration `0012_vector_spaces`** adds the portable metadata layer —
  `vector_spaces`, `vector_documents`, `vector_records` — and backfills the
  one `content` space (`legacy-chunk-vecs`) from `vec_meta`, with documents
  (materials) and records (chunk `body` + content hash + rowid reverse map)
  from `chunk_vec_ids`. `chunk_vecs` is untouched; no coverage snapshot is
  written.
- **`storage/vector_store.py::StudyVectorStore`** is now the read/write seam:
  search, embed writes, purge and the retrieval handlers use it. A
  model/dimension change raises `VectorSpaceChangeRequired` instead of
  silently dropping `chunk_vecs`; the old vectors remain readable until
  plan 51 Q3c's explicit new-space/cutover.
- **Honest state stays honest:** a cold store has no space row and no
  coverage number; `backfill_metadata()` fills content hashes idempotently
  for rows the SQL backfill mapped without them. The physical backend is
  still the legacy `chunk_vecs` store — P3a exposes the port, it does not
  claim the lifecycle yet.

### Added (retrieval operations — plan 51 Q3b)
- **Admin action API over the one legacy space.**
  `POST /api/v1/admin/retrieval/{reindex,maintenance,runs/{id}/cancel,
  runs/{id}/retry}` enqueues the existing `VECTOR_*` handlers; long work
  never runs in the request. Lifecycle verbs (build/activate/retire/drop,
  cutover, quality compare) answer with a structured `unsupported` 409
  instead of faking a space.
- **Idempotency and a database-level single-run lock** (migration
  `0011_retrieval_run_actions`): `jobs.idempotency_key` replays the
  original row inside the contract's 24 h window and 409s on a different
  payload; `jobs.lock_key` is a partial unique index over queued/running
  vector runs. `jobs.heartbeat_at` is written at worker progress
  checkpoints and a bounded reaper fails stale running rows (15 min) so a
  crash cannot block the space until restart.
- **Actions are audited in the existing `audit_events` table** (no second
  ledger): `vector.reindex.started`, `vector.reindex.cancelled`,
  `vector.reindex.retried`, `vector.maintenance.started`,
  `vector.run.stalled` and `vector.gate.failed` (full reconcile gate) —
  ids-only resources, never document/query/prompt text.
- **Tools → Indexing is now a real control surface** for admins: reindex
  (verify or force), recent runs with queued≠finished status, cancel,
  retry, orphan-sweep/vacuum/index-rebuild/retry-failed maintenance, an
  orphan-sweep dry run, and structured refusal messages. The legacy-space
  warning stays explicit. `tools.retrieval` is declared `aligned` in the
  study settings map (dev canonical sync is a follow-up handoff).
- **Read-DTO vocabulary parity test** pins study's run status, cold and
  degraded tokens to the shared career/study fixture table.
- **Deliberately not shipped (Q3c):** the real vector-space lifecycle and
  cutover target, golden-query quality gates/compare, the full family
  parity runner, alerts, and `ai_generations`-style metadata tagging.

### Added (retrieval operations — plan 51 Q3a)
- **The family retrieval-operations contract is vendored** (byte-identical
  to `dev-vector-p0`, sha-gated by the fixture wall) with the exact
  `VECTOR_REINDEX` / `VECTOR_MAINTENANCE` / `VECTOR_CUTOVER` job names.
  Study's closed `JobType` vocabulary and `jobs.type` CHECK gain the three
  slots; `jobs.result` carries the bounded
  `scanned/embedded/skipped/failed/failed_ids/truncated/gate` contract.
- **Bounded handlers over the existing legacy `chunk_vecs` store** — a
  resumable-free, limit/batch-capped reconcile that verifies or re-embeds
  chunks and publishes coverage only after a full pass; maintenance for
  orphan sweep, vacuum, index rebuild and scoped retry; a cutover handler
  that refuses honestly because study has no space lifecycle yet (Q3b).
- **Two operational aggregates** (`retrieval_query_rollups`,
  `retrieval_coverage_snapshots`, migration `0010_retrieval_ops`) with
  30/90-day TTLs. Query health (latency, zero-result, candidates, degraded
  reason) is buffered off the search hot path and flushed in 5-minute
  buckets; no query text is recorded. Rollups are aggregates, not audit
  history.
- **Admin read surface** `GET /api/v1/admin/retrieval/{overview,spaces,
  coverage,runs,query-health}` composed from the legacy store, jobs and the
  aggregates; cold/empty/degraded states stay truthful. Settings → Tools →
  Indexing gains a read-only status card for admins.
- **At Q3a this was deliberately not shipped:** the management/action UI,
  space lifecycle, quality gate, idempotency/single-active-run lock,
  `ai_generations`-style metadata tagging, and `tools.retrieval` alignment.
  Q3b (above) shipped the action API, lock, audit and Tools controls; the
  lifecycle, quality gate and full parity runner remain Q3c.

### Added (cloud calendars — ADR-0052 / plan 52)
- **A course can bind its own cloud calendar.** Providers come from the
  family catalog (Google, Microsoft 365, Nextcloud, iCloud, Fastmail, generic
  CalDAV, read-only ICS); exam, deadline and milestone plan items project as
  all-day events, and two-way sync is opt-in with an explicit study-event
  acceptance filter. Credentials live only in the OS keyring
  (`calendar:<link-id>:…`); the database stores a pointer, never a token.
- New `GET/POST/PATCH/DELETE /api/v1/calendar/links`, the provider catalog,
  one-shot secret write, OAuth start/complete, and test/sync verbs; migration
  `0009_calendar_links` adds the binding + identity-map tables and the
  `exam`/`deadline` plan kinds.
- Settings → Tools → Connectors → **Cloud calendars**: bind, status, test,
  sync and disconnect. The planner's add form offers the two new kinds.
- **The bind form is data-driven (plan 52 §12 Rev 4).** Fields — including
  the sign-in method (app password vs access token) — are derived from the
  catalog row's protocol, auth kinds and base-URL rule (`setup_fields` on the
  provider catalog response); adding a provider that speaks an existing
  protocol needs no frontend change, and the card holds no provider branches.
- **Calendar discovery (§9 M1).** `POST /api/v1/calendar/links/discover`
  lists an account's calendars (CalDAV PROPFIND, Google `calendarList`, Graph
  `me/calendars`) — capped at 50 rows, credentials held only for the one
  request, URLs sanitized to scheme+host+path. The bind form picks a calendar
  instead of pasting collection URLs; bound links offer **Choose calendar**
  (this is how Microsoft links select a calendar after OAuth).
- **OAuth honesty (§10 E12).** The bind flow's `state` is bound to the
  profile and single-use: the pending slot is consumed on success, expiry,
  profile mismatch or state mismatch, so a replayed or cross-profile
  completion is refused. The hand-rolled `app/core/oauth.py` flow is kept for
  now behind a marked seam in `calendar_sync.py`; migration to the family
  `nx_auth.oauth` module (PKCE S256, session-bound state) is documented in
  `docs/dev/cloud-calendars.md` and lands as a drop-in when that module
  ships.
- **Host contract pins** (`tests/test_calendar_sync.py`): the
  `local_hash`/`remote_hash` two-pin link schema (E3), the `skip` conflict
  default (C2/E4), window-aware reconcile — out-of-window links are skipped,
  never unlinked (E5) — and private-ICS-URL custody: the full URL goes to the
  keyring, the row keeps only scheme+host+path (C4).

### Changed (update checks — family version API, plan 48 W6)
- **`GET /api/v1/instance/update-check` now runs on the synced family
  version-check contract** (`backend/app/services/platform/version_check.py`,
  canonical in `the family contract canonical/`): the ad-hoc GitHub-Releases poll and its
  crude version tuples are replaced by the neuronection.com version API
  (ADR-0048) with real semver ordering, the stable-channel law (prereleases
  are never offered to stable clients), document validation before use and
  the skip-on-failure rule. Response shape is unchanged — the OpenAPI type
  is untouched. The plan-87 F banner is replaced by a discreet update badge
  in the sidebar footer (dot + popover with release links, self-clearing);
  accepted by the shared cross-language fixture wall
  (`backend/tests/fixtures/version_check.fixtures.json`).

### Changed (provider settings — family adoption)
- **Web search providers render through the family `web-search-providers`
  modules** (assistant-ui ^0.74.0), in the AI-providers pattern: configured
  providers are cards with all management actions in the `⋯` menu (enable,
  reorder, test, edit, delete), adding a provider is a two-step wizard
  (provider tiles → settings form) in a modal with the connection name
  auto-seeded from the provider label (numbered when taken), and the form
  keeps the main page minimal — the API key (or the required instance URL)
  plus the get-key link, with the name, endpoint overrides and the
  timeout/result-count tuning under **Advanced**. Endpoint overrides persist
  only when they deviate from the catalog default; editing keeps the stored
  key unless a new one is typed, and a **Clear stored key** action removes
  it. The search-provider API now accepts `timeout_ms` (500–30000, the
  catalog limit) alongside `max_results`.

### Added (connected sources — plan 86 / ADR-214–216)
- **One adapter family for source providers.** WebDAV/Nextcloud, Google
  Drive, Dropbox, OneDrive, a local Zotero collection and local Anki decks
  join RSS/YouTube/site search behind one reconciliation seam. Provider
  identity is catalog data (`providers.json`) validated at registration, so a
  new provider of an existing kind is a catalog row plus an adapter class —
  no migration (ADR-214).
- **OAuth2 loopback accounts.** Google Drive, Dropbox and OneDrive connect
  through an authorization-code + PKCE flow with a one-shot `127.0.0.1`
  listener; access/refresh tokens and token-provider passwords are sealed in
  the OS keyring, refresh stays inside the adapter layer, and disconnecting
  wipes the slots (ADR-215; supersedes plan 73's external-MCP-only OAuth
  ruling for loopback-capable providers).
- **WebDAV backup destination.** A WebDAV source (and a Dropbox connection)
  can hold `sa-backup/v1` archives: upload, list, download and restore
  round-trip from the source row. Google Drive and OneDrive stay read-only and
  request no write scopes.
- **Zotero and Anki bridges.** Zotero items arrive as citation-complete
  suggestions (DOI/authors/year/container) with attachment import; Anki
  reviews union-merge into `external_review_events` and deterministically
  recompute mapped cards' FSRS state (ADR-216).
- **RSS media enclosures.** Allowlisted audio/video enclosures become
  audio/video suggestions with a size cap; accepting one downloads it and
  feeds the existing transcribe job.

- **Discover integrates connected sources.** Saved suggestion rows from
  adapter-backed providers gain an **Import & parse** action that fetches
  through the source adapter (remote files never need to be publicly
  reachable), and a vanished remote file is marked missing on the next scan.

### Added (academic ingest — plan 85 / ADR-211–213)
- **Scholarly discovery providers.** arXiv (Atom), OpenAlex and Crossref join
  the Discover dialog beside web/YouTube/site presets — key-free, behind the
  polite perimeter, with `paper | dataset | reference` kinds and DOI metadata
  carried into saved suggestions (ADR-211).
- **Citations as schema.** Materials gain nullable citation columns
  (title/authors/year/DOI/container/kind); a `.bib`/`.ris` upload imports
  entries as link materials with DOI-first dedupe, a selection exports back to
  BibTeX, and notes render `[[cite:<id>]]` as an `Author (Year) — Title` chip
  (ADR-212).
- **Calendar import.** A `.ics` timetable stages a preview, expands recurring
  events into bounded planner items, dedupes re-imports by calendar UID, and
  fills `exam_date` only after an explicit confirmation (ADR-213).
- **Markdown-vault preset.** Link a folder of Markdown notes: frontmatter
  titles/tags, resolvable `[[wikilinks]]` with backlinks, versioned rescans, and
  a "download as vault" export (ADR-213).
- **Site presets.** Wikipedia, MIT OpenCourseWare and OpenStax join Khan
  Academy as default discovery site presets (data only).

### Changed (record — plan 83 / ADR-206/207)
- **`docs/STATUS.md` is a lean living index.** The phase header, module-status
  table, open issues and next-round pointers stay; the ~9,200-line narrative
  (round as-builts, dated changelog, incident post-mortems) moved to
  `docs/dev/history.md` (9,573 → 237 lines and 9,386 archived).
- **The STATUS version line is auto-derived.** `scripts/version_manager.py`
  gained a `check` command and a `[[propagate]]` entry for
  `docs/STATUS.md`; `scripts/check-status-version.sh` runs in CI, so a version
  bump cannot leave `v0.8.0` in the header again.
- **Three contradicting docs corrected:** the data model no longer lists the
  shipped `study_sessions` as "not yet built", and the SDK reference describes
  the live two-strikes `failing` status instead of calling it reserved.
- **Plan corpus hygiene:** seven shipped plans flipped to COMPLETE (as-built),
  the two stale `HANDOFF-*` files and the duplicate library-placement plan were
  archived, and a deferred-follow-ups register now lives in the family plans
  README.

### Added (quality gates — plan 84 C/D / ADR-210)
- **Coverage is measured report-only.** CI publishes `pytest --cov=app` and
  vitest v8 coverage artifacts on every PR; no floor is set until a month of
  numbers exists (baseline 2026-10-22: 88% backend statements, 77.5% frontend
  lines).
- **Golden OCR/extraction regression gate.** `tests/evals/test_ocr_golden.py`
  + `ocr_thresholds.json` score per-page routing, native PDF extraction and
  hybrid assembly against recorded thresholds (block structure, math-fence
  integrity, numeric fidelity). The deterministic subset runs in CI; the live
  vision half is opt-in (`SA_EVAL_LIVE=1`). Proven with three synthetic
  fixtures; the owner's real scans drop into the documented `golden/` slots.
- **Two e2e smoke specs:** `07-discovery` (link material → Discover dialog)
  and `08-extensions` (MCP connector → refresh → instance status → docs).

### Changed (structure — plan 84 A/B / ADR-208/209)
- **`NodeWorkspace` is a tab host (3,395 → under 400 lines).** Per-tab
  components live under `features/courses/workspace/` (`MaterialsTab`,
  `OverviewTab`, `NotesTab`, `CoverageTab`, `TutorTab`, plus `tabs.ts`,
  `navigation.ts`, `shared.tsx`); the shell keeps routing, query wiring and
  the shared header. The colocated test block was split 1:1 into
  `workspace/__tests__/` with a shared harness (95 tests, count unchanged).
- **Backend router domains split (zero route-shape change):** planner + ICS
  → `api/plan.py`, node/tree/placement/outline/concepts → `api/nodes.py`,
  genesis → `api/genesis.py`; `course_bundle.py` → `course_export.py` /
  `course_import.py` / `course_validate.py`. Regenerating `openapi.json`
  produces an empty diff (the proof).
- **`ca-course/v2` rows are TypedDicts:** manifest, course, tree, concepts
  (rows + links + coverage), materials (drawings/extraction/index card/links)
  and folders (rows + links) are declared wire types (plan 82-D residual 5).
- **Pyodide is lazy:** the code-question runner is dynamically imported, so
  the 9.6 MB runtime is no longer reachable from the initial route chunk
  (entry 1,709.10 kB → 1,689.25 kB min / 473.36 → 465.22 kB gzip).

### Fixed (frontend flake — plan 84 D)
- **`SnapIntoNote`'s insert no longer races the mutation options.** The
  capture flow reads current state through a latest-ref (and the reset moved
  from a passive effect to the render-phase transition), so a click cannot
  land on a stale `shot === null` closure. Suite deadlines are load-immune
  (testing-library 20 s, vitest 30 s); proven with 5/5 clean full-suite runs
  under concurrent-session load and 20/20 isolated suspect-file runs.

### Removed (legacy residue — plan 82 D / ADR-205)
- **The Phase-0 rendering harness is gone.** The `/spike` route and
  `features/spike/` are deleted; the Settings → Developer tab now shows build
  diagnostics (app/backend version + health). Three unused direct dependencies
  (`simple-icons`, `@radix-ui/react-slot`, `type-fest`) are removed.
- Hot-path payload typing: the chat turn-failure marker and the course-bundle
  adaptation maps are TypedDicts (service layer only; the DB shape is
  unchanged).

### Changed (vocabulary sweep — closed sets at every boundary, plan 82 C / ADR-204)
- **Question types, exercise kinds, flashcard kinds and job handler keys are
  StrEnums.** The API DTOs carry them, so the OpenAPI schema emits closed
  unions: an unknown quiz `type` is rejected with a 422 and a new member
  fails the frontend typecheck until the UI handles it. `questions.type` and
  `exercises.kind` gain DB CHECK twins in migration `0002_vocab_sweep`, and a
  job-dispatch test asserts every `JobType` member has a handler and vice
  versa.

### Changed (typed contracts — generated types everywhere, plan 82 B / ADR-203)
- **Every `lib/api` module consumes the generated OpenAPI schema.** The ~250
  hand-written wire interfaces are gone; what remains is 27 registered
  client-side shapes (narrowed views of open documents plus the few routes the
  schema cannot see), enforced by `pnpm check:api-types` in CI. A backend DTO
  change now fails `pnpm typecheck` instead of silently widening to `string`.
- **Closed payload maps are typed server-side:** the chat turn trace, proposal
  result document, provider status and preset model refs are generated shapes;
  `MaterialOut.provenance` stays an open metadata document by design and
  workspace materials expose `reextract_modes`.

### Changed (no-legacy sweep — mermaid fork removed, plan 82 A / ADR-202)
- **Mermaid diagrams render through `@neuronection/assistant-ui`.** The local
  `components/blocks/MermaidDiagram.tsx` fork is deleted; `BlockRenderer` and
  the editor's mermaid node view consume the library renderer via
  `components/ui/chat-markdown.ts`, and the editor keeps its own
  broken-diagram diagnostic (app logic, not renderer logic).
- **Chat composition hosts renamed** `StudyChatPanel` / `StudyChatSessionList`
  so the family usage audit stops flagging legitimate composition as a shadow
  copy; the app keeps zero local copies of library components.
- The family `HitlProposalCard` gained the study-promoted extras (body slot,
  conflict re-apply, conflict note, `reapply` label); study adopts it with the
  next library release.

### Changed (schema — payload contract law, plan 81 D / ADR-200)
- **Known-shape JSON state is typed; canonical content documents are
  versioned.** `chat_proposals` stores the card's target/snapshot as columns
  (`target_kind`, `target_name`, `target_node_id`, `target_node_path`,
  `original_md`) and its anchored edits in `chat_proposal_anchors`; the
  per-action instruction document stays JSON behind `payload_schema_version`
  and is validated by the action's payload model at every write.
  `chat_sessions.quiz_pending` moved to the one-row `chat_quiz_pendings` table
  (the session API exposes the public card state only — expected answers never
  leave the server), and drawing `view` JSON became
  `view_x`/`view_y`/`view_width`/`view_height`. `notes.body`/`note_versions.body`,
  `chat_messages.blocks`, `extractions.blocks` and drawing
  `strokes`/`ocr_blocks` keep their shape with `<column>_schema_version`
  siblings and write-boundary validation; `profiles.preferences` is validated
  at the preferences API edge. Every remaining JSON column has a named payload
  type and a `keep-open | typed-out` verdict in
  `contracts/data-model.jsonb-inventory.txt`; a model⇄DB drift gate asserts an
  empty autogenerate diff. Migration `0074_payload_law` (real downgrade).

### Fixed (extensions — bundled manifest provenance)
- **The three bundled connectors declared the wrong license.** The
  envelope manifests of `external-sources`, `discovery` and `mcp`
  carried `"license": "MIT"`, while Study Assistant itself ships under
  **Apache-2.0** (repo `LICENSE`, README) — and every sibling host
  (health / career / desktop) already declares `Apache-2.0` on its
  bundled manifests. The provenance field is rendered verbatim on the
  family's extension surfaces (the hub's extension detail pages, the
  in-app Docs dialog), so the wrong identifier reached visitors.
  Corrected to `Apache-2.0` in all three manifests — metadata only, no
  behaviour change.

### Added (per-extension docs — the wave-8 surfaces)
- **Every bundled connector now documents itself** (plan 34 wave 8): the
  three builtins (`external-sources`, `discovery`, `mcp`) carry a `docs/`
  tree (the closed-category `extensionDocsTree` form) with real,
  code-grounded pages — overview / setup / usage / troubleshooting, and
  the mcp connector adds **security** with the T3 perimeter disclosure
  rendered verbatim from the charter (byte-checked by the suite). The
  manifests bind the trees with the `docs` pointer, and the registry
  validates the binding at registration — a pointer with a missing or
  invalid tree throws exactly like an invalid manifest (red-checked).
- **The docs surface**: `GET /api/v1/extensions/{id}/documentation`
  (tree + markdown, opens on the landing page, traversal-safe,
  fence-aware raw-HTML neutralization) and the settings **Docs** action
  on the Web sources / Discovery / Connectors cards, rendering the kit's
  docs dialog (sidebar from the tree, audience badges, landing rule).

### Changed (docs — the Extension SDK set)
- **The extension documentation set lands at `docs/dev/sdk/`** (plan 34
  wave 5, the last content wave): all ten chapters of the family
  taxonomy with the `chapters` marker declared, quickstart = register an
  MCP server (the family template's shape) → refresh → declare the
  discovery contract → DISCOVER uses it, with a REAL transcript and the
  CI-pinned pipeline; five recipes in the four-part frame; the T3
  perimeter disclosure verbatim (byte-verified by the tree gate) in the
  security chapter and the new
  [Add an MCP connector](docs/user/add-an-mcp-connector.md) page. Four
  user pages (`add-a-search-provider`, `add-an-mcp-connector`,
  `manage-web-sources`, `extension-troubleshooting`) join the user
  guide; `docs/docs-tree.json` lists the set chapters and the new pages.
  The set's tree validates in-repo
  (`backend/tests/test_extension_docs_tree.py` — vendored schema +
  fixtures via the family sync, audience routing, both-trees listing,
  verbatim-disclosure + internal-link doc checks). Truthfulness pass
  over the pre-plan-28 leftovers: every stale `Settings → AI →
  Integrations/Skills` and `Settings → Search` path in user/dev docs
  now points at the real Tools-tab sections; `docs/dev/architecture.md`'s
  extension sections re-point to the set.

### Fixed (extensions — real MCP spawns)
- **Every real MCP server spawn raised `TypeError` before the first
  byte of protocol** (plan 34 wave 5 finding): `app/ai/mcp_client.py`
  exited its transport/session stack with a *sync* `with` on an
  `AsyncExitStack` — invalid, and never caught because the whole suite
  monkeypatches the spawn functions. Fixed to `async with` (two sites);
  the suite now carries a REAL-subprocess wall
  (`test_mcp_connectors.py::test_real_stdio_spawn_feeds_discovery_end_to_end`
  + the `tests/fixtures/mcp_discovery_server.py` twin) so the spawn
  path can never silently rot again. Refresh/call against actual
  external servers works for the first time since plan 73-G.

### Changed (settings — the MCP instance surface renders through the family kit)
- **The MCP connectors card swaps onto the `@neuronection/assistant-ui`
  integrations kit** (plan 33 Phase D / ADR-0040 D19/D25): the hand-rolled
  server rows are now `IntegrationInstancesList` — every configured MCP
  server renders as a D19 instance of the ONE bundled `mcp` extension (G1
  grouping), with the family status vocabulary (`ok | degraded | failing |
  stale`), `needs-config` conditions, `last_success_at` and
  `consecutive_failures` coming straight off the wire→kit mapping in
  `mcpIntegrationViews.ts` (desktop's pure-mapping-module precedent;
  statuses narrow through the kit's generated vocabulary). The wire line,
  sealed-credential chips, last error and the refresh/edit actions ride the
  kit's instance-actions slot; delete is the kit's tombstone action; enable
  is the kit toggle. **The Phase-7 wall holds: the T3 perimeter disclosure
  still renders verbatim from the vendored charter** (`GET /mcp/charter` →
  `mcp-t3-disclosure`, asserted byte-for-byte by the card test). The
  declared-tool contract editor (`discovery | parse`) stays study-domain
  app content under the list (the kit has no per-tool channel); the
  add/edit dialog keeps its bespoke keep-token/clear-env semantics.
  WebSourcesCard and DiscoveryCard stay app sections — course-scoped
  RSS/YouTube/site-search scanners and profile site presets are content
  pipelines, not extension sources (the kit's source row models the
  GitOps surface; recorded, not forced). Pin moves to `^0.67.0` (the
  pending library publish wave); local dev runs the tarball overlay
  until it lands.

### Added (family extension charter — plan 32 Phase 7, 2026-10-16)
- **Study converges onto the family extension charter (ADR-0040)** with the
  D24 subsystem home: `backend/app/extensions/` (vendored contract modules +
  the app-side registry, typed errors, instance status, the relocated
  ADR-0035 search trio, the MCP instance lifecycle) and repo-root
  `contracts/` (charter, envelope/source schemas, capability-RPC, the
  contract + polite-HTTP fixture walls — byte-identical via the dev sync
  scripts). Bundled connectors (`external-sources`, `discovery`, `mcp`)
  carry charter-envelope manifests validated at registration — an invalid
  or unhonored-capability manifest throws, never half-runs — and capability
  use is gated by declared data (D3), never probed.
- **MCP servers surface as D19 instances**: `GET /mcp/servers` rows now
  carry the family status vocabulary (`ok | degraded | failing | stale`,
  `last_success_at`, `consecutive_failures`, `needs-config` conditions —
  computed without a migration) and the declared `discovery | parse` tool
  contracts; the settings card renders the status and, verbatim from the
  vendored charter, the T3 perimeter disclosure (`GET /mcp/charter`).
- **The charter typed 15-code error model** (`extensions/errors.py`)
  replaces the local error vocabularies on the extension surface: external
  sources raise typed codes (`invalid`, `not-ready`, `protocol`,
  `provider`, `unreachable`), MCP validation raises `invalid`, and the
  vendored ADR-0035 `SearchError` taxonomy maps onto the charter codes via
  the D4 projection (the vendored trio itself stays byte-identical per the
  ADR-0035 wire contract).
- `docs/user/settings.md` corrected to the real settings tabs (General, AI,
  Tools, Data, Users, Developer) and the MCP/Integrations + status copy.

### Fixed (OpenAI-compatible wire sends `max_tokens` again — endpoint-routed token cap, 2026-10-15)
- **Local and OpenAI-compatible endpoints stop receiving
  `max_completion_tokens`:** Python `langchain-openai` renames the token
  cap unconditionally, which modern OpenAI models require but strict
  compatible servers (Ollama, LM Studio, llama.cpp, vLLM) reject. The
  factory now routes by endpoint (ADR-0038) — api.openai.com keeps the
  modern name, every other base URL gets `max_tokens` via
  `CompatibleChatOpenAI` (with `CompatibleCaChatOpenAI` preserving the
  reasoning-delta extraction). Model ids are never sniffed for the wire
  contract. Pinned by tests/test_chat_models.py.
- **The policy is canonical and enforced:** the wire rules live in the
  vendored `app/ai/wire_params.py` (byte-identical across the family —
  this repo no longer carries its own copy), temperature stays
  omit-unless-configured (study never manufactured a default), the
  shared fixture table (`tests/fixtures/wire_params.fixtures.json`)
  drives the new tests/test_wire_params_contract.py alongside the other
  repos, and alignment rules R6/R7 keep wire construction in the AI
  layer and temperature defaults out of app code.

### Added (model transport knob — reasoning + function tools on gpt-6 via the Responses API, 2026-10-15)
- **Model rows can set `chat_transport='responses'`** (nullable column,
  migration 0071) to ride the Responses API — honored only when the
  base URL is api.openai.com (compatible servers don't implement
  /responses and keep completions), always store-less (`store=False`).
  The gpt-6 family rejects function tools + `reasoning_effort` on chat
  completions; the knob keeps reasoning on tool tasks, while
  `reasoning_effort='none'` remains the zero-config alternative.
  `auto`/NULL stays on completions — nothing changes for existing rows.
  The shared fixture table pins the resolution matrix. **Field learning,
  same day:** gpt-6 rejects tool tasks on completions even with
  reasoning_effort omitted — so `auto` now routes by endpoint
  (api.openai.com → responses store-less, else completions;
  `chat_transport='completions'` pins the legacy wire).

### Changed (Add-model form polish — provider context, modern manual toggle, capability implications, 2026-10-13)
- **The form always answers "model of what?":** the add/edit modal opens
  with a discreet provider context banner (configured name + base URL)
  above the picker, and the manual-id toggle becomes a labelled ghost
  control with direction copy (pen icon → manual entry; "Pick from the
  catalog" to go back) — library 0.57.0 (`providerContextLabel`,
  `useCatalogLabel`).
- **Vision/tools imply text:** the form expresses the family's own
  semantics (`infer_caps` builds text first and appends the modifiers;
  every preset vision/tool model carries text) via `capImplications` —
  selecting Vision or Tools auto-enables Text, and deselecting Text
  drops everything that implies it. Catalog picks normalize the same
  way. i18n en + el + de.
- **Decision slots suggest their basic default:** an empty decision slot
  shows a muted "Suggested: {{model}} ({{provider}})" line from the
  first canonical preset declaring a `decision_default` — display-only,
  never an assignment.

### Changed (embeddings defaults wave — the embeddings slot gap-fills at setup, 2026-10-13)
- **Embeddings defaults join the setup flow:** the canonical presets gain
  `embeddings_model` (docs-verified: openai `text-embedding-3-small`,
  gemini `gemini-embedding-2`, mistral `mistral-embed`, ollama
  `nomic-embed-text` — pull-required; honest nulls elsewhere; openai and
  gemini ids join curated lists so catalog curation keeps them) and
  setup gap-fills the EMPTY `embeddings` default slot from it —
  `bind_embeddings` joins the options body (D14's binds + embeddings),
  `assigned_embeddings_model` rides the outcome, never-clobber rules
  hold, and `bind_embeddings: false` binds nothing. Contract matrix
  cases 21/21b pin the gap-fill both ways. i18n unchanged (the slot
  predates this wave).

### Added (plan 26 follow-up — decision models in the manual Add-model form, 2026-10-13)
- **Add-model speaks decision:** the models-tab add/edit form (library
  `ModelRegistry`, assistant-ui 0.56.0) gains standalone capability
  kinds — decision, speech-to-text, text-to-speech and embeddings select
  exclusively (a standalone kind replaces the chat caps and vice versa —
  the family's D4 slot-separation law expressed in the form), and a
  decision selection stamps the transport seam (read-only
  `Transport: systemone`, carried on the row). Generation options —
  temperature, max tokens, reasoning effort — now render per capability
  (only for chat-family caps), so decision/stt/tts/embeddings models get
  the minimal form.
- **Backend contract:** `POST/PATCH /api/v1/models` accept `decision`
  caps on any provider row (the API vocabulary gains the frozen §15
  `decision` capability) plus `decision_transport` (validated — the one
  shipping transport, `systemone`); creating/editing a decision model
  stamps the transport from the payload or the default, and editing the
  caps away clears it. Matrix-pinned by the new contract test.

### Added (plan 26 follow-up wave B — capability chips on the setup tiles, 2026-10-13)
- **The preset grid is self-explanatory:** the setup wizard derives
  per-tile capability chips from the API preset data — chat type → Chat
  (+ Vision where the preferred model carries it, + Speech-to-text where
  `stt_model` exists), `decision_models` → Decision, keyless-local →
  Local — rendered by assistant-ui 0.55.0's new `chips` prop with i18n
  labels (`settings.setup.chip*`, en + el + de). The grid now reads:
  openai [Chat, Vision, Speech-to-text] · gemini [Chat, Vision] ·
  openrouter [Chat, Decision] · typesafe [Decision] · anthropic
  [Chat, Vision] · groq/mistral/deepseek [Chat] · ollama
  [Chat, Decision, Local].

### Changed (plan 26 §13.3 follow-up — decision presets exposed, 2026-10-13)
- **Three decision providers, one transport, docs-verified:** the
  `typesafe` preset flips into `presetOrder` (a decision-only tile after
  OpenRouter; keyUrl → docs.typesafe.ai/api with console-worded steps —
  the console URL is not stated in the docs); Ollama gains decision
  models (`nimble` default, `tev1`, `clef`, `clef-flash` — pull-required,
  version floor riding the preset steps: v0.35.0+, clef models v0.35.1+);
  OpenRouter's decision ids are corrected to `typesafe/jev-1.13` (pinned,
  the default) + `~typesafe/jev-latest` (rolling) with the systemone
  surface pinned via `base_url_override` (`https://openrouter.ai/api` —
  the `/api` prefix; the SDK appends `/v1/systemone`). No `provisional`
  markers remain on decision data. Canonical + sync re-vendored
  byte-identical; `presets_data.py` regenerated.
- **Keyless decision resolution (local Ollama):** the official
  `typesafe-sdk` requires a non-empty API key (D9), so keyless presets
  (no `key_url` in the canonical data) resolve through the explicit
  sentinel key instead of failing `needs-key`; keyed presets keep the
  needs-key failure. Pinned by the conformance suite; the contract
  matrix's exposure assertions flip to the new reality (typesafe in
  `presetOrder`, openrouter ids corrected, ollama decision data pinned).

### Changed (plan 26 §13.8/§15 no-legacy + single-source sweep, 2026-10-13)
- **No canonical model ids as code literals:** the decision probe's
  model id derives from the synced preset data via
  `decision_probe_model_id()` (specs → `decision_default`, raising on a
  preset that declares neither — never an invented `jev-latest`), and
  the key-only `POST /providers/{id}/test` probe derives from the
  provider's preset stamp; a decision provider with neither models nor
  a derivable preset returns an actionable failure. Contract matrix
  gains the derivation pin (case 20b).

### Changed (plan 26 Phase 6 closeout)
- **Ruff: the generated presets module is excluded from the formatter**
  (`[tool.ruff.format]` exclude; the lint E501 per-file-ignore stays) —
  the scoped family accommodation for a file that is emitted, never
  hand-edited, and not formatter-stable. Ten Phase-3 files
  (`app/ai/decide/`, `app/ai/providers/`, `app/api/ai_settings.py` and
  four test files) are reformatted: `ruff format --check .` was red on
  them. Vendored gates re-synced (byok gate **R8** — no needle/llm
  decision-engine code; alignment family table all-strict; convergence
  `--self` layout probe).
### Fixed (plan 26 Phase 6)
- **The setup-modal clipboard mock restores the writeText Promise
  contract** (`mockResolvedValue`) — a bare `vi.fn()` returning
  undefined fired an unhandled rejection that red-exited the whole
  vitest run even at 1436/1436 green.

### Fixed (2026-10-13 incident)
- **One failing chat turn no longer locks the whole app:** the turn job
  held its SQLite write transaction across minutes of provider retries, so
  every concurrent request failed with `database is locked`. The handler
  now commits the pre-engine writes before the turn engine starts, and the
  mention-registry refresh inside turn preparation commits immediately
  instead of flushing into a transaction that stayed open until the
  contract step. Regression tests probe the write lock from a second
  connection during a blocked model call, blocked preparation, and the
  retry window.
- **`touch_last_used` is throttled and fail-soft:** the per-request
  profile-timestamp write runs at most once a minute per profile and a
  busy database logs-and-skips instead of failing the request.

### Added (plan 26 Phase 3)
- **Decision models (Python decision reference):** `decision` joins the
  model-capability vocabulary (explicit only) and `models.decision_transport`
  (`systemone`) is the transport seam (migration 0069, tested downgrade);
  assignment moves to four `decision:tool-dispatch | decision:boolean-gate |
  decision:choice | decision:score` slots (primary + fallback) in
  `DefaultTaskAssignment`/course defaults. Setup gains `bind_decision`
  (capability-aware gap-fill, never a live slot or `open-args`), decision
  rows persist from preset `decision_models`, and the provisional
  decision-only `typesafe` preset validates via the 10 s decision probe
  (classified failure persists nothing; it renders no tile). New
  `app/ai/decide/` funnel: transport registry over the slots (D2b routing,
  fallback chain, per-assignments-revision cache), `typesafe-sdk` client
  behind a typed seam, the tool-dispatch projection, `run_decision` with one
  audit row per invocation, and the shared conformance suite. Settings UI:
  *Decision models* group (library pickers, decision-only filtering, privacy
  notice at the group), decision rebind rows in the setup success panel, and
  the re-run review's five-bind body. Contract-test matrix grows to 20 cases
  (bind_decision, probe, slot separation, presets-v2 shape).

### Changed (plan 26 Phase 3)
- `scripts/check-ai-alignment.sh` re-vendored after a dev-master fix: R1's
  Python scope sanctions `typesafe_sdk` inside the whole `app/ai` layer
  (matching desktop's JS scope and the frozen §3.7 text) instead of the chat
  factory file alone. `typesafe-sdk>=0.7,<0.8` added (AI-layer confined).
- `pnpm api:types` works headless again: `scripts/export-openapi.py` now
  migrates its scratch database and pins `app_env=development` (the startup
  seed needs tables; the production boot guard no longer trips on export).
- `pnpm-lock.yaml` resolved the published `@neuronection/assistant-ui@0.54.0`
  integrity (owner published the RC; the Phase 2 registry-pin follow-up).

### Changed (plan 26 Phase 2)
- **Setup UI swaps to the library kit:** `ProviderSetupModal`'s tiles and
  guided form and `ReRunSetupDialog`'s review now render
  `@neuronection/assistant-ui` components (`provider-setup-tiles` with the
  manual tile, `provider-setup-form` with hosting/country riding
  `advancedExtra` and §15 error-enum copy via `errorLabels`,
  `setup-review` over the library switch row); the local `ProviderLogo.tsx`
  and the hand-rolled review `SwitchRow` are deleted in the same commit.
  The review keeps its four-key snake_case wire body (`bind_decision`
  arrives with the Phase 3 decision port). Dep pin `^0.51.0` → `^0.54.0`
  (0.54.0 pending publish — verified against the packed release-candidate
  tarball: frontend lint + typecheck + 1429/1429 tests + build, backend
  1407 passed + 4 skipped, byok R1–R7 + alignment gates green;
  `minimumReleaseAgeExclude` gains 0.54.0).

### Fixed (plan 20 S14 residual)
- **The §4.5 control now knows the entrypoint mode:** the public
  `GET /api/v1/instance/config` reports `identity_mode` (from the auth
  kit — public fact, not secret), and the settings Users tab passes
  `serverIdentity` to `InstanceModeControl` — "Remove login" is blocked
  with the server reason on server instances instead of being offered
  and failing at the API. OpenAPI types regenerated (`pnpm api:types`).

### Security (plan 21)
- **App-level rate limiting + hardened response headers (new coverage;
  kit v0.4.0, re-pinned `eb3499103ce91cb52e3282c72129f72ed419f3bb`).**
  Study previously had no limits above the auth surface and no response
  hardening. The kit's family limiter + `SecurityHeadersMiddleware` now
  mount with study's policy: `SA_RATELIMIT_{ENABLED,AUTH,AUTH_EMAIL,AI,
  MCP,DEFAULT}` ceilings (requests/minute; `0` disables a general
  bucket), login-shaped endpoints → AUTH, AI surfaces (`/ai`, `/chat`) →
  AI, other `/api/` → DEFAULT, trusted-proxy per-IP identity, and the
  family header baseline with the web/desktop CSP split (`'unsafe-eval'`
  only for the valid per-boot `?shell=` marker — the desktop shell
  document). New `tests/test_rate_limit.py` +
  `tests/test_security_headers.py` pin the R1–R7 / H1–H3 matrix rows as
  contract cases (§18.19–22).

### Security (plan 19 Phase 4)
- **At-rest secrets now sealed with the family cipher:** values stored in
  the OS keyring (AI provider keys, the web-search key, MCP server
  tokens/env) are written as `enc::<fernet-token>` strings under the
  per-instance `SA_DATA_KEY` (`nx_auth.atrest`, the shared audited
  implementation) instead of plaintext keyring entries — the keyring
  stays the only storage. Existing plaintext entries keep reading
  verbatim (study's values are keyring-held; there is no database
  ciphertext to migrate), and values that cannot be decrypted read as
  empty — never a guess.
- **At-rest key rotation:** set `SA_DATA_KEY_PREVIOUS` (comma-separated)
  to prior keys to keep old sealed entries readable after swapping
  `SA_DATA_KEY`; the production boot guard now validates every prior
  entry too. Runbook: `docs/dev/security.md` "Rotating the at-rest key".
- The legacy pre-rename `CourseAssistant` keyring-service fallback is
  gone (plan 20 §6c, folded into this phase): keyring entries written
  under the old service name are no longer copied forward.
- The pre-rename `CourseAssistant` data directory is no longer migrated:
  `default_data_dir()` is a pure path computation now (plan 20 §6c,
  folded into this phase). A machine still on the old directory name
  moves or re-links it manually (`SA_DATA_DIR` also relocates it).

### Changed (plan 24 V2)
- **One family chat vocabulary on the chat stream:** the WS chat topic now
  carries only the family events (`flow_started` / `node_started` / `delta`
  / `tool_call` / `flow_finished` / `flow_failed` / `flow_interrupted`) —
  the legacy names (`stream_start`, `phase`, `stream_delta`,
  `assistant_message`, `turn_error`, `stream_interrupted`) and the
  dual-emit mapper are gone, backend and frontend in the same change. A
  stopped generation now ends through the terminal `flow_interrupted`
  event (library ≥ 0.51.0), so every consumer of a turn learns about the
  stop; chat behavior is otherwise unchanged (same reasoning stream, tool
  cards, stop UX, edit/regenerate).

### Fixed
- **Dev-db interpolation could read the prod env file:** `docker compose -f
  docker/docker-compose.dev-db.yml` interpolates `${POSTGRES_DB}` /
  `${POSTGRES_TEST_DB}` / `${SA_DB_PORT}` from the compose file's *directory*
  `.env` — i.e. `docker/.env`, the standalone/prod stack's env file — so a
  prod value could silently reshape the dev DB that `run-dev.sh` then
  connects to (the bootstrap password was already pinned in the compose
  file against exactly this mismatch). `run-dev.sh` now pins the
  interpolation to the dev root `.env` (empty env when absent); shell
  exports (worktree-style `SA_DB_PORT`/`COMPOSE_PROJECT_NAME` overrides)
  still win over it.

### Changed (plan 20 Phases 6–7)
- **No-legacy sweep (D10):** the CourseAssistant-era surface is gone —
  `ca-drawing://` / `ca-image://` / `ca-material://` → `sa-*` schemes,
  `ca-course/v*` / `caq/v1` / `ca-backup/v1` / `ca-skills/v1` → `sa-*`
  format markers, legacy card kinds `basic`/`cloze`/`reverse` →
  `card_basic`/`card_cloze`/`card_reverse` (one-shot migration `0068`
  rewrites stored strings; the LLM card prompts speak `card_*` now).
  `LEGACY_CARD_KIND_MAP` and its two bridge functions are deleted; the
  `ca-*` storage-key namespace, drag MIME types and `CaMath` component
  drop the prefix.
- **Family convergence gate** (`check-family-convergence.sh`, vendored +
  CI).

### Fixed
- Migration `0068` is PostgreSQL-safe (json columns cast to text and
  back — `replace()` has no json form) and the deploy path works
  end-to-end: `entrypoint.sh` drops a bash-only substitution, the
  compose services pass the §8 key pins into the app container, and
  `sqlalchemy[asyncio]` is a declared dependency. Found by the
  standalone stack boot smoke (migrate → app healthy → nginx).


### Changed
- **Plan 20 Phase 4 — uniform family skeleton:** `main.py` is wiring
  only (≤250 lines): identity install → `app/auth/install.py`, profile
  binding + SPA fallback → `app/middleware.py`, per-boot seeding →
  `app/seeds.py`, job handlers → `app/jobs/registry.py`. The desktop
  bootstrap moves to `app/local.py` (career's reference shape: data dir,
  `SA_IDENTITY_MODE=desktop` env defaults, migrations) and
  `studyassistant` runs it before any `Settings` is built.
- **Migrations are never run by app code (D6):** `create_app` no longer
  runs `alembic upgrade head`. The desktop entrypoint migrates
  (`app/local.py:run_migrations`), the docker stack gained a one-shot
  `migrate` service (`entrypoint.sh migrate` / `serve` modes; `app`
  depends on its successful completion — the owner-role two-role split
  is unchanged), `scripts/run-dev.sh` migrates explicitly, and the
  backup **restore** flow migrates the restored DB through the same
  helper.
- **`.env` resolution (ADR-0028 §4):** explicit `SA_ENV_FILE` →
  source-anchored walk-up → none — and the walk-up is **disabled outside
  dev/test**, so a baked-in `.env` can never downgrade a production boot
  (health audit rule C-5). Production operators point `SA_ENV_FILE` at
  the deployment file explicitly.

### Added
- `tests/test_local.py` (bootstrap: desktop env defaults, entrypoint
  migrations) and S9 coverage for the `.env` resolution rules.

### Changed
- **Identity glue unified on the auth-kit (plan 20 Phase 2, ADR-0028):**
  the instance-init logic is now `nx_auth.instance.initialize_instance`
  — fixing two contract bugs in the old inline copy:
  - **§4.4 violation fixed (B1):** `SA_AUTH_MODE=open` with server
    identity used to seed an **open server instance**; it now initializes
    `authenticated` with a loud warning (desktop `open` is unaffected).
  - **`.env` knobs reached dead code (B2):** the kit config was built
    from `os.environ` only, so `SA_COOKIE_SECURE`, TTLs, lockout, etc.
    set in `backend/.env` were silently ignored. All §16 knobs are now
    routed from `Settings` through `nx_auth.config.knob_overrides` (OS
    env still wins per key).
- **New `Settings` fields (ADR-0028 §16):** `SA_APP_ENV` (fail-safe
  `production` default; `scripts/run-dev.sh` sets `development`),
  `SA_AUTH_ACCESS_TTL_MINUTES` / `SA_AUTH_REFRESH_TTL_DAYS` /
  `SA_AUTH_REFRESH_ABSOLUTE_DAYS` / `SA_AUTH_LOCKOUT_THRESHOLD` /
  `SA_AUTH_LOCKOUT_MINUTES` / `SA_AUTH_PASSWORD_MIN_LENGTH` /
  `SA_REGISTRATION_ENABLED` / `SA_COOKIE_SECURE` /
  `SA_TRUSTED_PROXY_COUNT` / `SA_RATELIMIT_AUTH` /
  `SA_RATELIMIT_AUTH_EMAIL`, and the §8 key pins `SA_SESSION_KEY` /
  `SA_REFRESH_KEY` / `SA_DATA_KEY` (all three or none). `SA_AUTH_MODE`
  is now validated fail-closed by the kit instead of raising at settings
  load.
- **Production boot guards (nx_auth.boot):** production boots abort on
  partial/weak key pins, non-Fernet `DATA_KEY`, `SA_DEBUG=1` or
  `SA_DEMO_MODE=1`; server boots require pinned keys (desktop keeps its
  generated 0600 `auth_keys.json`). Key resolution is
  `KeyRing.load_for("SA", config_dir, pinned=…)` (Settings-backed, so
  `.env` pins work like env pins).
- **`studyassistant web`** now declares desktop-class identity like the
  `app` mode (local entrypoint ⇒ `SA_IDENTITY_MODE=desktop`); docker/
  uvicorn runs stay server-class. `identity_mode` parsing fails closed to
  `server` on unknown values.

### Added
- `tests/test_contract_identity_glue.py` (§18 contract cases S1, S2,
  S13-S15) and `tests/test_sec16_env.py` (§18.14 knob-routing matrix,
  ported from career's `test_sec16_env.py`).

## [v0.12.1] - 2026-10-01

**Operational notes for deploy:** the v0.12.0 release's GHCR job failed
(no Docker image was published for v0.12.0) — v0.12.1 ships the first
image of the 0.12 line.

### Fixed
- **GHCR image build fixed (auth-kit git pin):** the Docker build still
  wired the family auth-kit as an editable `../auth-kit` path dep (named
  `auth-kit` build context, release workflow + compose flavors) while
  `pyproject.toml`/`uv.lock` had moved to a git-SHA pin — `uv sync` then
  cloned from GitHub and failed on the missing `git` binary, so no Docker
  image was published for v0.12.0. The Dockerfile now installs `git`
  transiently for the sync (purged before the layer commits), the obsolete
  build context is gone everywhere, and building needs network access to
  GitHub instead of a sibling `../auth-kit` checkout.

## [v0.12.0] - 2026-10-01

**Breaking changes:** web/server deployments now enforce the login gate
(identity class D — `users`/`auth_sessions`/`instance_settings`/
`audit_events`, cookie sessions + CSRF), and the web datastore was renamed
`neuro_*` → `neuronection_*` (ADR-0022 revision).

**Operational notes for deploy:** existing installs migrate the datastore
names automatically (`run-docker.sh` / `update-docker.sh` boot hook;
manual recipe in `docker/README.md` → "Renaming `neuro_*` →
`neuronection_*`"). Web deployments surface the login gate on upgrade —
the first registered user bootstraps as admin (§12).

### Added
- **Demo scripted tutor + use-case tour:** the local mock provider
  (frontend/e2e/mock_provider.py) gained prompt-keyed demo answers that
  the real pipeline renders as KaTeX math, a Plotly chart, a flashcard
  proposal card and grounded citations; `scripts/ui-capture/seed-demo-ai.py`
  provisions it as the demo instance's text/embeddings model (guarded,
  idempotent). The tour grew to 13 scenes including the node workspace,
  study session, material detail and a revealed flashcard with FSRS
  ratings.
- **Demo tour capture pipeline (family demo-tour standard):** reproducible
  screenshot gallery + `visual-tour.gif` generated from a seeded demo
  workspace via `./scripts/capture_ui.sh` (`scripts/ui-capture/`, family
  template v1.2.0). Cookie-session auth as the demo users, webapp-mode
  single-origin capture, `tour.manifest.json` emitted for the website; boot
  recipe in `docs/dev/visual-tour.md`. The capture seed also provisions the
  local scripted tutor (`scripts/ui-capture/seed-demo-ai.py` +
  `frontend/e2e/mock_provider.py` demo scripts) so the tutor chat demo
  renders math, charts and flashcard proposals with no AI configured.
- **Uniform family turn-error display**: failed turns persist a
  display-only `turn_failed` marker row (survives refresh; excluded
  from the model context), `turn_error` events carry stable codes,
  family-uniform `TaskUnassigned` wording surfaces as
  `ai_not_configured` with an "Open AI settings" deep-link, and the
  streaming error card replaces the footer alert (`ChatMessage` error
  card + regenerate; `chat.openAiSettings` in en/de/el).
- **ADR-0023 desktop dev loop**: `run-dev.sh` runs shell-less desktop
  dev (SQLite profile, desktop identity) with the §11 shell gate armed
  only when the shell attaches (`SA_SHELL=1`); `--web` runs server
  identity against the Postgres dev-db. The DIM exchange mints the
  implicit owner to **loopback callers only** (kit-side).

- **Demo flavor + demo seeding + "Demo — synthetic data" badge (S8,
  identity-auth §13):** `docker/docker-compose.demo.yml` runs the real app
  as a public demo — own compose project, `demo-net` `internal: true`
  (zero egress) + an `edge` network only for the gateway (loopback-bound),
  database `neuro_study_demo`, `SA_DEMO_MODE=true` with `SA_APP_ENV=demo`
  (the entrypoint's production guard), registration disabled, and a
  one-shot `demo-seed` service (the app never auto-seeds); optional
  reset-on-restart via `--profile reset` (`demo-reset`). Demo data is
  synthetic-only and seeded exclusively by the new `scripts/seed-demo.py`
  (idempotent; clearly fictional users/courses/materials/notes/flashcards,
  several study profiles per persona) — the seeder **refuses anything
  else** loudly: a non-`*_demo` Postgres target or a SQLite target without
  an explicit `--demo-dir`, and any instance without
  `instance_settings.demo_mode=true` (`--init-demo` initializes that flag
  on an **empty** demo database only). The SPA shows a persistent
  "Demo — synthetic data" badge on demo instances — rendered before login
  (boot gate) with i18n (en/de/el) — fed by the new public read-only
  `GET /api/v1/instance/config` (`demo_mode` / `auth_mode` /
  `registration_enabled`, no secrets; session- and profile-exempt). The
  credential-free `demo` principal stays kit-owned (`POST /api/v1/auth/demo`,
  `demo` tokens rejected on non-demo instances).
- **Admin users UI + account self-service (ADR-0013 rollout, S7-users):**
  a Settings → **Users** tab (admins only) rendering the shared
  `AdminUserTable` from `@neuronection/assistant-ui` — list with activity
  counts, promote/demote, activate/deactivate, inline reset password,
  force logout, guard-rail errors surfaced as friendly messages — plus
  an **Account** card on the General tab: own sessions list with revoke
  (current device flagged and confirmed), self-serve password change
  (other sessions end, you stay signed in), and account deletion with
  password confirmation. Full i18n (en/de/el).
- **User management + account self-service API (ADR-0013 rollout,
  S7-users):** the family contract's §12 surface now ships from the auth
  kit — `GET /api/v1/admin/users` (listing with activity counts),
  `PATCH /api/v1/admin/users/{id}` (activate/deactivate, promote/demote
  — guard rails: no self-demotion/deactivation, no demoting the last
  admin, `ver` bump on change), `POST /api/v1/admin/users/{id}/
  reset-password` + `/force-logout`, `PATCH /api/v1/admin/instance`
  (admin + password re-verification, §4.5 transitions via the
  `request_transition` guard), `GET/DELETE /api/v1/me/sessions`
  (device labels from the User-Agent), `PATCH /api/v1/me/password`
  (other sessions die, the caller stays signed in), and
  `DELETE /api/v1/me` (password confirmed, cascades). `auth_sessions`
  gains an additive `created_at` column (migration 0067).

- **Session enforcement + login gate (ADR-0013 rollout, S4b):** every
  `/api/*` request requires a valid session (health and auth flows
  exempt); the WebSocket handshake verifies Origin and the session
  cookie; the app establishes its session before rendering (live
  cookie → refresh rotation → desktop one-time exchange) and shows a
  sign-in/register gate when there is none. `apiFetch` transparently
  refreshes expired sessions and returns to the gate when they are
  really gone. Desktop stays zero-setup: the shell token drives a
  silent exchange on first boot.
- **Family auth surface (ADR-0013 rollout):** `/api/v1/auth/*`
  (register, login, refresh, logout, logout-all, me, demo) with cookie
  sessions + double-submit CSRF; identity tables `users`,
  `auth_sessions`, `instance_settings`, `audit_events` (migration
  0065). Instance `auth_mode` is initialized once (`SA_AUTH_MODE` —
  server ⇒ `authenticated`, desktop ⇒ `open`) and read from the
  database on every request; desktop builds send a per-boot shell
  secret and the CSRF token with every API call. Session enforcement
  and the login UI follow in the same rollout.

### Changed
- **Family datastore naming amended (ADR-0022 revision): `neuro_` →
  `neuronection_` prefix.** The truncated prefix read as meaningless to
  users — "neuro" suggests neurology, not the Neuronection family — and
  self-hosters see these names in psql, backups and error messages. The
  pattern shape is unchanged: study's database is `neuronection_study`
  (+ `neuronection_study_test` / `neuronection_study_demo`) with roles
  `neuronection_study_owner` / `neuronection_study_app`. Family law
  (ADR-0022 clause 5 + `guidelines/deployment.md`) was amended first;
  this repo adopts it across compose defaults (`standalone` / `prod` /
  `dev-db` / `demo`), `init-db.sh` / `init-dev-db.sh`, the
  backup/restore scripts, CI + release test jobs (test database *and*
  the bare `postgres` bootstrap user moved onto the family owner role),
  `config.py`, seeder messages, SECURITY and docs. **Existing installs
  migrate automatically**: `run-docker.sh` / `update-docker.sh` gain
  `migrate_legacy_db_names()` (`scripts/lib-docker.sh`) — a guarded,
  idempotent `ALTER DATABASE` / `ALTER ROLE` rename run before the stack
  boots; PostgreSQL can't rename the session's own user, so the owner
  role goes through a throwaway `sa_db_migrator` superuser. Fresh or
  already-renamed stacks no-op; an old+new pair that both exist aborts
  with instructions. Dev DBs are disposable (recreate with
  `docker compose -f docker/docker-compose.dev-db.yml down -v`), and the
  demo database is renamed by the manual recipe or re-seeded — recipes
  in `docker/README.md` → "Renaming `neuro_*` → `neuronection_*`".
- **PostgreSQL 16 for web/server mode (ADR-0022 rollout, S3 — deployment
  breaking):** one dialect-aware schema family-wide. The migration chain
  (incl. the raw-DDL migrations 0002/0019/0020/0026/0045/0053/0057/
  0061) now runs cleanly on PostgreSQL 16 as well as SQLite. Search
  keeps identical behavior across dialects — `material_fts` ↔ tsvector +
  GIN (`'simple'` config), `material_fts_trigram` ↔ pg_trgm,
  sqlite-vec `chunk_vecs` ↔ pgvector HNSW (cosine), shared RRF fusion —
  verified by a two-dialect parity gate (same corpus + queries, ≥80%
  top-5 overlap). Backup archives carry `database.sqlite` or
  `pg_dump -Fc` `database.dump` and restore via `pg_restore`; the
  LangGraph checkpointer runs `AsyncPostgresSaver` on server mode and
  prunes on both dialects. Config: `SA_DATABASE_URL` (wins) /
  `SA_DB_NAME` / `SA_DB_USER` / `SA_DB_PASSWORD` / `SA_DB_HOST` /
  `SA_DB_PORT`; desktop + tests stay SQLite. SQLite files follow the
  family convention now: `<data_dir>/study.sqlite3` +
  `checkpoints.sqlite3`. Compose (`standalone`/`prod`/`dev-db`) runs
  `db + app + nginx + backup` on `neuro_study` with owner/app roles;
  `scripts/backup.sh`/`restore.sh` + a documented restore drill
  (`docker/README.md`); CI verifies migrations on **both** dialects.
  Known divergence: PG fuzzy recall uses whole-column trigram
  similarity (long materials can miss where SQLite's per-trigram match
  hits; precision identical via the shared post-filter) — follow-up:
  `strict_word_similarity`.
- **Per-user profiles with UUID ids (ADR-0013 rollout, S2b — breaking):**
  `profiles` now matches the family normative schema
  (guidelines/identity-auth.md §5): app-generated UUID `id`, `user_id`
  (NOT NULL, FK → `users`, ON DELETE CASCADE), `is_default` (exactly one
  per user), `updated_at`, product columns `color`/`preferences` kept,
  plus `last_used_at` (§6). Every `profile_id` column is a UUID and its
  rows cascade on profile delete. User creation auto-provisions the
  Default profile in the same transaction; deleting the last profile
  re-provisions it. The `/api/v1/profiles` surface is user-scoped,
  `ProfileOut.id` is a string and carries `is_default`, `PATCH
  /api/v1/profiles/{id}` (rename/recolour/set Default) is new, and
  delete cascades content instead of refusing. Migration **0066** is the
  destructive, irreversible greenfield baseline (no backwards
  compatibility — recreate dev databases and reindex; see
  docs/dev/data-model.md Migration notes).
- **Profile binding (ADR-0013 rollout, S5):** `X-Profile-Id` is
  ownership-validated on every domain call (identity-auth §15) and its
  value is a string UUID — server mode requires it (absent ⇒ 400;
  malformed, unknown, or foreign ⇒ 403), desktop falls back to the
  last-used profile, and auth/`/me`/`/profiles`/`/admin` stay exempt.

- **Documentation is now split by audience** — the manual lives under
  [`docs/user/`](docs/user/README.md) (end-user guides) and
  [`docs/dev/`](docs/dev/README.md) (developer and operator guides), with a
  machine-readable [`docs/docs-tree.json`](docs/docs-tree.json) navigation
  tree consumed by the website's docs section. The local-AI settings hint now
  points at `docs/user/local-ai.md`.

### Fixed
- **Chat streaming no longer drops an answer's tail chunk** (the
  `test_stream_deltas_are_coalesced` CI flake): LangGraph's merged
  `updates`/`messages` queue can deliver a round's final token chunk
  after the last `updates` tuple, and the chat engine's teardown then
  flushed only the assembled buffer, silently dropping the pending
  tail. Teardown now flushes the pending line at round-end semantics,
  and the delta pump's buffers — shared between the node worker thread
  and the event loop — are serialized under a lock (the unlocked
  read-then-clear windows dropped text under thread interleaving).
- **auth-kit contract drift closed (identity kit refresh):** the
  `UserStore.create` adapter follows the kit's tri-state `is_admin`
  (`None` = §12 first-user-admin bootstrap; `False` = never admin — the
  demo principal stays a non-admin even as user #1, which the old
  `False`-as-unspecified coercion could bootstrap to admin; `True` =
  forced admin), and the instance-transition contract test follows §11.3:
  an `open` instance answers 404 to `/auth/register`, so the second
  account is now created after the open→authenticated flip. Green again
  under mypy strict and the full suite against auth-kit 0.1.0.
- **Blob loads over browser navigations** (PDF iframe documents,
  `<img>` subresources): both header gates (`X-Profile-Id` web-mode
  400, `X-Shell-Token` desktop 403) can never be satisfied by a
  navigation — `/api/v1/blobs` is exempt from both and owner-scopes
  the sha itself (ADR-0025). Also closes a data leak: any sha was
  previously fetchable by any authenticated caller; foreign and
  unreferenced shas now answer 404.
- **WS surface owner-scoped** (identity-auth §10): topic subscriptions
  must resolve to resources the caller owns (fail closed); client-side
  `publish` removed from the protocol (event-injection vector); editor
  transform jobs stamp their creator and answer 404 for foreign ids.

### Security
- Turn errors and job error rows are sanitized before persist/emit
  (credential-shaped material — DSNs, bearer tokens, API keys, JWTs —
  scrubbed).

- **Unauthenticated web surfaces closed** (family ADR-0013 rollout, S1):
  filesystem browsing is confined to granted roots (`SA_FS_ROOTS` +
  data dir + home), the WebSocket verifies its `Origin` before accept,
  CORS is explicit and deny-by-default (`SA_CORS_ORIGINS`), and the
  desktop-only file endpoints are no longer mounted in web/server mode.

## [v0.11.1] - 2026-09-20

### Added
- **Resizable course structure sidebar** — drag the sidebar's right edge to
  resize it (220–420 px, persisted).
- **Tree auto-expands to the current section** — navigating to any section
  at any depth expands its full ancestor chain, scrolls it into view and
  moves the keyboard cursor there (previously skipped whenever any expansion
  state had been saved).

### Fixed
- **Course structure sidebar was invisible in the real browser build** —
  an unlayered `.hidden { display: none }` from the bundled library
  stylesheet outranked layered responsive utilities in the CSS cascade
  (layers beat source order), so `hidden md:flex` collapsed the sidebar to
  zero size at every viewport — jsdom tests never see CSS, so it slipped
  through. The sidebar (and the chat "Quiz me" label, same pattern) now
  use layered `max-*` variants (`max-md:hidden` / `max-lg:hidden`); a
  real-browser Playwright regression spec (`06-tree-sidebar`) asserts the
  sidebar renders with actual size on a course workspace.

### Changed
- **Course structure sidebar is always visible in the course workspace** —
  the hide toggle is gone (a previously closed sidebar can no longer stay
  hidden), and the tree gained a visual refresh: indent guides, folder
  icons that reflect expansion, leaf dots, an accent bar on the active
  section and softened hover states.

## [v0.11.0] - 2026-09-20

### Added
- **Deep navigation: jump anywhere in a course (plan 80)** — the command
  palette now indexes every section of every course at every depth (with
  breadcrumb subtitles and matching on parent names, not just titles), so a
  depth-3 section opens in a few keystrokes instead of three drill-downs.
  Profile recents power a **"Continue where you left off" card** on Home, a
  Recent section atop the palette, a **"Jump back in" list** on the course
  overview and last-visited links on the course cards; the sidebar filter
  jumps to the selected match on Enter; and content-search results (palette
  `?query` and Library) deep-link into their section with the material
  docked in the workspace.
- **Interface feature-visibility toggles (plan 80)** — Settings → General
  → "Interface & features" hides or shows the recents surfaces (Home
  continue card, palette recents, course overview strip, course card meta)
  instantly; preferences persist locally.
- **MCP remote transports (custom connectors)** — stdio servers gain
  remote-transport and keyring secret support (desktop parity).
- **Two-pane family settings shell** — Settings is reorganized into
  grouped AI sections shared with the family apps.
- **BYOK one-click provider setup (plan 79, family plan 17 Phase 2)** —
  **Add provider** in Settings → Providers now opens a setup dialog with
  neutral one-click preset tiles (OpenAI, Gemini, OpenRouter, Anthropic,
  Groq, Mistral, DeepSeek, Ollama — same family order and curated model
  allowlists as every family app, synced from the family contract file).
  Picking a provider shows its key steps (with copy buttons), free-tier
  note and key link; connecting validates the key by fetching the
  provider's real catalog first (a rejected key persists nothing), saves a
  curated model default (snapshot-dated ids recognized automatically; if
  none match, the full catalog is saved and flagged), then sets up default
  chat/vision and speech-to-text (whisper) models without ever
  overwriting live assignments. Re-setup never duplicates providers
  (manual rows with the same type + base URL are adopted) and appends
  instead of replacing. Advanced discloses the API base URL (locked for
  fixed-base providers), hosting and country — edits there save through
  the manual form, as does the Custom tile (full manual fields:
  name, base URL, key, hosting, country). Setup failures are routed by
  stable error codes with a vendor mis-paste hint; model capabilities now
  use the family `stt`/`tts` vocabulary end-to-end (migration 0064
  rewrites stored values), with the gates (`check-byok-contract.sh` +
  ai-alignment) enforcing the contract in CI.

### Changed
- **assistant-ui 0.42.0 → 0.43.0** — family catch-up (drop-in).
- **Sidebar family menu lists Desktop Assistant** — new row (library
  `DesktopMark`, linking to neuronection.com/en/desktop/) alongside
  Health / Career / Study.

## [v0.10.0] - 2026-09-18

### Fixed
- **Desktop webkit fallback hardening (ported from career-assistant
  v0.11.x)** — the renderer-sentinel relaunch crashed on an invalid
  logging kwarg (`argv=`), so the software fallback never engaged; the
  fallback now also disables the WebKitGTK bubblewrap sandbox, forces
  the X11 GDK backend, pins EGL+GLX to Mesa when the default glvnd
  vendor is broken hardware, persists a `webkit_soft_fallback` marker
  in the data dir (later boots skip the blank GPU attempt), and every
  launch logs its render mode at WARNING. The .deb build now fails if
  any GL/X/render library survives the strip (regression guard).

### Added

- Tutor chat: the tools catalog now lists the assistant's proposal abilities
  as first-class HITL capabilities ("propose edits", "propose generations")
  with a warning-tone badge, and turns whose suggested actions fail
  validation say so honestly — a warning line plus per-fence reason codes
  (`trace.proposals_dropped`) instead of silently vanishing proposals
  (plan 78-A, ADR-192; family ADR-0015 conformance).
- Tutor chat: proposals are now grounded — every target id is checked
  against the offered manifest at contract time, and edit-in-place proposals
  (note/material edits and appends) require the target's full content to
  have been read in the same turn; ungrounded proposals trigger a repair
  round that names the exact `READ` call to make, and are dropped with an
  honest reason instead of becoming cards that can never apply (plan 78-B,
  ADR-192).
- Tutor chat: note and material edit proposals can now carry anchored
  `text_edits` (replace-with-exact-anchor / append / prepend) that resolve
  server-side against the current content — surgical diffs for targeted
  changes instead of whole-document regeneration, with
  mismatch/ambiguity/conflict dropped by stable reason codes (plan 78-C,
  ADR-192).
- Tutor chat: approving a proposal whose target changed in the meantime no
  longer dead-ends as stale — the card flips to "Changed" with the diff
  refreshed against the current content for explicit re-approval (anchored
  edits preserve interim manual edits), and the tutor now learns the outcome
  of its earlier cards on the next turn so it stops re-proposing resolved
  changes (plan 78-D, ADR-192).
- Tutor chat: suggested actions are now visible and resolvable outside the
  conversation — a cross-session proposals list (`GET /chat/proposals`), a
  pending count in the notification bell with a link to chat, and a badge on
  the chat rail entry (plan 78-E, ADR-192).
- Tutor chat: content-bearing proposals (create/edit/append notes and
  materials) gained a rendered preview — an eye button or clicking the card
  subject opens a large modal rendering the actual content (math, diagrams,
  tables) through the app's markdown surface, so nothing has to be judged
  from raw JSON (plan 78-F, ADR-192).
- Opening a material or note in the course workspace now docks it as a
  resizable, non-modal side panel beside the tutor chat instead of a modal
  drawer — the workspace stays fully interactive, both rails remember their
  widths, expand jumps to the full-page view, and deep links and back-button
  behavior are unchanged (ADR-191).
- Loading states across the app now use soft skeleton placeholders instead
  of spinners, and a keyboard shortcuts help overlay documents every binding
  in one place (plan 77-A).
- Materials show an index-card hover preview — summary, topics and metadata
  surface on hover without opening the file (plan 77-B).
- Extraction history and drawing re-OCR reviews now render the old-vs-new
  diff in the same formatted view as chat proposals — math, tables and
  headings render, unchanged blocks fold, raw view one click away (plan 77-C).
- One-tap "Study now" guided session: the home screen's Study action chains
  what the app knows needs doing — review, practice and wrap-up — from a
  single deterministic recommendation aggregate, no LLM in the loop (plan 77-D).
- The Concepts tab gained a persisted List ⇄ Graph toggle that renders the
  course's concept relations as an interactive canvas colored by mastery
  (plan 77-E).
- Materials and course tree nodes now join the trash — deleting them is
  recoverable via restore, like notes and quizzes before (plan 77-F).

### Changed

- Visual token refresh: softer two-layer elevation shadows, dark-mode shadow
  tuning, the success color deepened to meet WCAG AA contrast (with a new
  automated contrast gate so it stays there), and all hardcoded Tailwind
  shadows swept onto tokens — conservative, no component redesign (plan 77-G).

- Adopt `@neuronection/assistant-ui` 0.42.0 (chat-tools-catalog badge chip,
  chat-hitl module enhancements, ModalBody compound, token refresh).

## [v0.9.1] - 2026-09-16

### Changed

- Adopt `@neuronection/assistant-ui` 0.37.0 (session-list title wrapping,
  softer chat-bubble radius, standalone `InfoTooltip`, settings-shell
  container-query layout modes) and refresh the minor/patch dependency
  drift (React 19.3, TanStack router/query/virtual, i18next, lucide-react,
  framer-motion, vite, eslint, and friends). Rendering majors (plotly 4,
  mermaid 12, katex 0.18) and toolchain majors (TypeScript 7, vitest 5)
  are deliberately held for dedicated passes.

### Fixed

- Tutor page (`/chat`): the chat history panel now scrolls on its own while
  the conversation and composer stay fixed (previously the whole page
  scrolled as one), and the input is the standard multiline composer that
  grows with the message like in Career Assistant.
- Startup: a stray `.env` in the working directory no longer crashes the
  app at boot — unrelated keys in it are now ignored (only `SA_*` settings
  are read).

## [v0.9.0] - 2026-09-16

### Added

- Custom MCP connectors: register your own external MCP servers in
  Settings → Integrations, refresh to list their tools, and assign each tool
  as a discovery source (appears in Discover and chat DISCOVER) or a parser
  (keyed by a URL pattern, runs inside Import & parse). Servers are disabled
  by default, invocations are audited and time-boxed, and all external
  output is validated before use. (plan 73-G, ADR-170)
- Chat discovery with approval-only attach: the chatbot gained a DISCOVER
  tool (web, YouTube and site presets; `DISCOVER here` searches for the
  current topic without typing a query) and an attach_link proposal that
  turns a found URL into a placed link reference after you approve it.
  (plan 73-F, ADR-167/170)
- External web sources: add RSS/Atom feeds, YouTube channels or playlists and
  site-filtered searches as standing sources — a deterministic scheduler scans
  them on a schedule (manual "Scan now" included) and new items land as
  suggestions in the Discover dialog, never auto-imported and never LLM-called.
  Settings → Integrations gains the Web sources card; sources travel inside
  course bundles with fresh cursors. (plan 73-E, ADR-167/170)
- Discovery suggestions & Discover dialog: search results can now be kept —
  save for later, dismiss, or attach/import them as link materials, with one
  tracked row per normalized URL per profile and a "Saved & dismissed" list in
  the new Discover dialog (course Materials tab and Library create menus).
  Settings → Providers gains a Discovery card for provider toggles and
  site presets. (plan 73-D)
- Discovery provider registry: search across web, YouTube, and site-filtered
  presets (Khan Academy built in) through one normalized, never-persisted
  search endpoint with honest per-provider errors. (plan 73-C, ADR-166)
- Parser registry & YouTube transcripts: the "Import & parse" verb on link
  references now works — YouTube videos gain searchable, timestamped
  transcripts, direct file URLs (PDF, Markdown, Office, audio…) download into
  the standard library pipeline, and plain pages convert like the URL
  importer. Links without captions say so and offer one-click audio
  transcription; re-parsing keeps version history. (plan 73-B, ADR-165)
- Link materials: paste a URL to keep it as a real, first-class reference —
  placeable at any topic, taggable, starable and searchable, with
  database-enforced dedupe on normalized URLs (YouTube short links and
  tracking parameters count as the same link). The URL import dialog now
  defaults to attaching references, with full import remaining one click
  away. (plan 73-A, ADR-164/171)
- Async compose with progress and cancel: composing study material no longer
  blocks the app for the whole generation — documents are generated as a
  cancellable background job with live progress, single-job status polling
  and a cancel button; the chat approval path stays synchronous.
  (plan 70-D, ADR-156)
- Validated practice sets: AI-composed practice sets are now authored as
  structured items whose answers are verified server-side (SymPy-checked
  equations, distractors can't equal the answer, parseable numeric values)
  before the document is saved — a broken generation is repaired or refused,
  never persisted with a provably wrong key. (plan 70-C, ADR-158)
- Compose orphan-material awareness: when composing at a topic, materials
  that were uploaded but never placed anywhere are no longer silently
  ignored — the dialog offers an opt-in checkbox to also draw on them, with a
  shortcut to the course materials tab for placing them properly. (plan 70-B)
- Compose coverage honesty: AI-composed documents now measure how much of the
  scope's material retrieval actually surfaced (deterministic accounting, a
  diversified second retrieval round when a large scope is thinly covered)
  and report it — the GenerateDialog result names the shortfall ("Built from
  8 of 14 materials — 6 weren't retrieved.") and flags the document for
  review when coverage stays thin. The same review flag is now surfaced for
  formula sheets, whose "needs review" marker previously had no visible
  consumer. (plan 70-A, ADR-157)

### Changed

### Fixed

- Viewer drawer: no longer clipped off the left edge of the window while the
  chat side panel is docked — the overlay panel was double-inset by the chat
  width (once in the backdrop, once in the panel). It now sits flush against
  the chat dock and clamps to the available width on narrow windows.
- Viewer drawer: the material body is now the single scroll owner — the overlay
  panel no longer keeps a second, competing scrollbar (the inner one previously
  had only a few pixels of travel while the panel did the real scrolling).
- Viewer: display math indented inside list items no longer leaks raw LaTeX as
  red KaTeX errors — the `$$…$$` fence canonicalization now preserves the
  line's indentation instead of emitting a mixed-indent closing fence that
  remark-math rejects (`normalizeMathFences`).

## [v0.8.1] - 2026-09-10

### Added

- GitHub Sponsors funding (Buy Me a Coffee only) via `FUNDING.yml`.

### Changed

- README: direct stable download links for release assets, quick-start reorder,
  family wordmark colophon, new community and security sections, and a Website
  link in the header.
- Release workflow uploads stable-name download aliases next to the versioned
  assets so README links survive future releases.

### Fixed

- Graph chat engine: round-close straggler dropping now applies only to tool
  rounds, so a final answer's trailing token chunks are no longer dropped when
  the round-end flush races the merged token queue (regression from the
  2026-09-09 tool-call leak fix; could truncate streamed answers under load).
