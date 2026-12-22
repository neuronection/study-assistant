# Project Status

Single source of truth for what exists and what phase we are in. Update with
every change (see AGENTS.md). This page is the lean living index — phase,
module status, open issues, next rounds. Narrative history (round as-builts,
the dated changelog, incident post-mortems) lives in
[dev/history.md](dev/history.md).
[CHANGELOG.md](https://github.com/neuronection/study-assistant/blob/main/CHANGELOG.md)
remains the CI-enforced release log.

**Current phase: public beta** (v0.18.0-rc.4; prepared and tagged locally — published
stable remains v0.13.0 until the push/CI gate).

**Account-profile correction wave (2026-12-20, backend + docs):**
`PATCH /api/v1/me/profile` now validates timezones against the family
`UTC`/`Area/City` pattern plus `zoneinfo` (fixed aliases `GMT`/`EST`/`CET` and
offsets return 422) and serialization maps legacy stored invalid/alias values
to `null` so envelopes stay schema-valid. Avatar `GET` derives `Content-Type`
from the stored image's sniffed magic bytes instead of the shared
content-addressed `Blob.mime` (keeping `inline`, `nosniff`, ETag and
`private, max-age=300`/`Vary: Cookie`); `DELETE /api/v1/me/profile/avatar`
requires CSRF in addition to `PUT`. Account deletion now collects
`user_profiles.avatar_sha` and reclaims the blob reference-aware after the
user/profile cascade; `reclaim_blob` deletes bytes before committing the
`Blob` row deletion, treats a missing object as already deleted, keeps the row
discoverable for retry/sweep on storage failure, and leaves no undiscoverable
orphan bytes on a failed DB commit while preserving blobs shared with another
profile/material. `/me/profile` and `/me/ai/*` ignore `X-Profile-Id`; deleting a
study workspace leaves `user_profiles` and account-scoped personal AI intact;
default `details` stay within the 16-key schema cap. Docs
(`docs/dev/api.md`, `docs/dev/storage.md`, `docs/user/sources-and-profiles.md`,
`docs/user/privacy-and-security.md`) updated. Tests added/updated:
`test_user_profile_api.py`, `test_user_profile_contract.py`, `test_blobs.py`,
`test_ai_user_scope_api.py`.

**Account-session UI and focus fixes (2026-12-21, frontend + docs):**
Settings → Account renders auth-kit session IP/device/user-agent/last-seen
(with `—` fallbacks) beside created/expiry and the current-session marker,
offers confirmed per-session **Sign out** and **Sign out other sessions**
(keeps the current session signed in, refetches, announces success/error with
focus management, disables with a localized hint when no other active,
non-revoked, non-expired session exists, and reports zero revocations
honestly), and passes localized Cancel labels through `useConfirm`.
`useConfirm` restores focus to the opening control after cancel/close and
falls back to the main region when the opener is gone. `/profile` renders
stored UTC as UTC while unset stays “Not set”/saves `null` without silently
writing UTC. Study pins the merged auth-kit PR #18 commit `b9c5c777` (after
v0.9.0 on main and also carrying the H0 commits; device facts were introduced
in auth-kit 0.8.0; no release/tag bump). Adopted PR #18 behavior:
`GET /api/v1/me/sessions` responses carry `Cache-Control: private, no-store`
and `Pragma: no-cache`, and expired-unrevoked session device facts (`ip`,
`user_agent`, `last_seen_at`) are lazily cleared and persisted when the session
list is read while active rows keep their facts and revoked rows retain the
documented `last_seen_at` semantics. Copy ships in en/de/el/es/fr/zh-Hans;
`docs/user/settings.md` documents session facts and retention, and the admin
**Users** tab owns user/session administration.

**Account-deletion avatar erasure (2026-12-21, backend tests + docs):**
Account deletion keeps the product-owned post-commit media-erasure path rather
than adding an auth-kit `on_user_delete` callback: `StudyUserStore.delete`
captures `user_profiles.avatar_sha` beside persona media before the cascade,
invokes the hook once after commit, logs a reclaim failure without reopening
the committed deletion (the `Blob` row stays discoverable for the sweep), and
preserves shared avatar/tag bytes referenced by another owner's persona, draft,
system persona, profile or material. Reference stripping is owner-scoped:
`strip_persona_asset_references` filters personas and their drafts by the
erased user so only that user's own references are removed. No auth-kit
`on_user_delete` callback or kit release/tag bump is required (the pin bump to
merged PR #18 `b9c5c777` is recorded above for PR #18 session behavior).
Coverage adds direct hook-once/missing-avatar/hook-failure store cases,
material-shared account deletion, two-user shared-bytes/system-persona
preservation, and a storage-failure sweep-recovery case in
`test_user_profile_api.py`/`test_persona_media_upload.py`; `docs/dev/storage.md`
records the no-kit-callback design.

**Task scope policy audit (2026-12-20, backend + docs):**
Every Study `TaskDef` now declares a required `scope_policy`
(`TaskScopePolicy`: `system_only` | `user_overridable`). `embeddings` and the
registered `mcp_tool_call` MCP-client audit ledger row are `system_only`; the
other 17 tasks (`ocr`, `notes_ocr`, `description`, `outline`, `quizgen`,
`exgen`, `concepts`, `tutor`, `grade`, `chat`, `flashcards`,
`material_compose`, `material_translate`, `persona_localize`,
`editor_transform`, `transcribe`, `tts`) and all decision default/kind slots
are `user_overridable`. Resolution, personal `/me/ai` task/default lists and
writes, provider/course assignment helpers, setup/onboarding, course task/
default lists and model-capability filters now use the policy lookup instead
of hard-coded embeddings checks: `system_only` tasks ignore every personal/
course layer and stray user/course rows, resolve system-only, and are omitted
or rejected (422) on personal and course surfaces; `user_overridable` keeps
course override > course default > user task > user default > system task >
system default. `persona_localize` is dual-context: `POST /personas/localize`
(and persona bootstrap availability) resolves the caller's account override,
while `POST /admin/personas/localize` passes no owner so personal overrides
cannot affect system persona metadata. `mcp_tool_call` uses the registered
system-only ledger task constant; MCP client/server features and remote-MCP
default-off policy are unchanged. No schema migration was needed (policy is
registry-enforced); embeddings vector spaces and behavior are unchanged.
Tests: new `tests/test_ai_task_scope.py`, persona-localize dual-context test,
plus existing personal-scope/course/provider/onboarding/MCP suites.

**AI settings desktop admin visibility (2026-12-20, frontend):**
`SettingsPage` now gates tabs through `allowedSettingsTabs(isAdmin, isDesktop)`:
the class-D desktop implicit local owner/admin keeps both personal `ai` and
system `ai-admin` visible and reachable via direct `?tab=` URLs, while the
web-only admin tabs `users` and `personas-admin` are hidden and direct URLs
fall back safely to General (alongside the existing Developer `storage`
desktop hiding). Web admins still see every tab and non-admins remain blocked
from `ai-admin`, `users` and `personas-admin`. Tests:
`SettingsPage.test.tsx`, `adminSurface.test.ts`.

**Account-scoped AI overrides and personal `/api/v1/me/ai` settings (2026-12-19, backend + contracts + frontend):**
Study now has two AI config scopes. Every authenticated account has a personal
**AI** tab (`/settings?tab=ai`) backed by owner-implicit
`/api/v1/me/ai/*` routes (no admin requirement and no step-up); rows are keyed
by `users.id` and shared across that account's profiles. Personal setup is
preset-only (no custom/local endpoint or base URL in v1), cannot declare or
assign embeddings, omits the embeddings task/slot and its labels, and hides
system cost/budget views; writes ride the AI rate-limit bucket with a 64 KiB
body cap. The admin-only **Instance AI** tab (`/settings?tab=ai-admin`, direct
URL blocked for non-admins) keeps system `/api/v1/ai/*` administration at
admin + `AI_CONFIG` step-up (including `PUT /providers/{id}/set-default` after
system-row 404), owns shared embeddings, custom/local providers and instance
defaults/budgets. Resolution order is system capability default → system task
→ user capability default → user task → course capability default → course
task; embeddings remain system-only; course work resolves the account through
`courses.profile_id → profiles.user_id`, rejects foreign/missing request
`course_id`s with hidden 404 before AI resolution, and rejects an explicit
owner/course mismatch in `resolution.effective_scope`; decision-kind personal
defaults report the actual inherited layer (user vs system). Personal
providers use deterministic keyring refs `user:<uid>:provider:<id>` (system
`provider:<id>`), validated before every secret read/write; provider error
text is sanitized (URL query/userinfo, bearer/API-key headers/shapes, live key
stripped; Google key in `x-goog-api-key`); the decision resolution cache is
key-free, bounded (LRU 256) and invalidated on provider/model/task/user
flushes and restore; OCR owner threading covers quiz/solve recognize;
PostgreSQL backup restore pre-validates provider references by parsing the
archive dump locally with `pg_restore --data-only` (no scratch database and no
`CREATEDB` needed from the DML-only app role) before swapping, then requires
database-owner DDL privilege so the split DML-only deployment fails closed 503
without touching live data (use the restore runbook/`scripts/restore.sh` with
the owner credential); SQLite keeps pre-swap validation. Migration
`0054_study_ai_user_scope` adds `providers.scope`/`user_id`, partial unique
name indexes, owner/scope CHECKs, `user_task_assignments` and
`user_default_task_assignments` (embeddings CHECK-forbidden) and retires
course-level embeddings rows; SQLite downgrade clears surviving assignment
refs and deletes user-scoped models/providers while explicitly leaving
keyring entries to the documented operator runbook (`docs/dev/security.md`;
best-effort post-commit provider key deletion is an accepted residual); the
PostgreSQL migration twin is authored and CI-gated only. Frontend splits the AI
settings UI by scope, hides personal custom/local/embeddings, labels inherited
personal vs instance models, shows neutral **Owner's personal model (hidden)**
for non-owner admins in course overrides, makes
onboarding personal-scope/optional when instance AI exists, and ships copy in
all six locales. Course task/default API responses carry `is_owner`,
`has_override`, `model_scope`/`fallback_scope` and
`global_model_scope`/`global_fallback_model_scope`; foreign admins see no
owner personal model IDs/labels/scopes (`has_override` marks a hidden
override), and the course settings UI uses these fields authoritatively rather
than an `is_admin`/label-matching heuristic: an admin course owner can select
personal models/defaults and see personal inherited labels, while foreign-admin
primary, mixed and fallback-only hidden overrides show a disabled neutral
**Owner's personal model (hidden)** option plus the hidden-model hint. Recorded
implementation evidence: backend targeted/full
suites green (3,713 passed / 12 skipped locally on SQLite; PostgreSQL-gated
tests skipped without `SA_TEST_DATABASE_URL` — CI `postgres-gated` is required
and a local skip is not a PostgreSQL pass), ruff/format/mypy `.` (app + tests),
route/schema extraction and data-model/alignment/changelog checks green;
frontend `pnpm verify` green (bundle entry 299.2/300 kB). Tests include
`test_ai_user_scope_{api,migration,resolution,secrets_backup}.py`,
`test_ai_provider_error_redaction.py`, `test_google_provider_error_redaction.py`, `test_rate_limit.py`,
`test_backup_postgres.py`, `test_decide_conformance.py` and the Settings/
provider/models/tasks/course/onboarding/API scope frontend suites. Accepted
limits: personal budgets are not available (budgets/interactions remain
system-global with no per-user cost attribution), personal custom/local
endpoints are disallowed in v1, restore does not restore secrets, and the
owner-only `ai.tasks` contract predicate still awaits a Property/shared-family
audit (the family decision amendment is recorded; no dev edits in this checkout).
The H1A MCP proposal slice status immediately below remains current.

**Study MCP proposals with native HITL approval (first local slice, backend + native UI, 2026-12-19):**
`study_propose_note`, `study_propose_card` and `study_get_proposal` are the only
new MCP tools; they require the `study.propose` binding scope (H1A pair/exchange
accepts `study.read` + `study.propose` and still rejects `study.stage`; read-only
bindings get `forbidden_scope` for propose/get and propose-only bindings cannot
call read tools). Proposal tools are Class-B proposal-only (`approval=hitl_card`):
no direct write, approve, inference/FSRS or budget tool exists,
`study_stage_selection` was deferred to H1B in that slice (now implemented in the H1B entry below), and proposal outputs remain untrusted
input until the learner approves them natively in Study. `study_proposals` + `study_proposal_evidence` (migration
`0053_study_proposals`) persist 7-day pending note/card proposals owned by a
profile and binding, with closed kind/status/created-via/result/stale vocabularies,
1–10 owned evidence references with retention snapshots, `(binding_id,
client_operation_id)` idempotency (same canonical bytes replays, changed bytes
`operation_conflict`; same operation id on another binding is allowed), and a
link-table registry entry so orphan-evidence sweeps protect referenced rows.
Native session-only `/api/v1/proposals` routes (list with filters/cursor/limit,
detail, approve, reject; explicit session route rule; machine bearer 403,
anonymous 401, CSRF enforced, hidden 404 for foreign proposals/profiles,
structured no-store errors, fail-closed 503 while MCP restore recovery is unready)
show safe previews, course/node titles, evidence links, client origin/status/
lifecycle and `/proposals?proposal=<id>`; list responses keep the bounded
4,000-char preview with truncation flags while detail/decision responses return
the complete note body or card front/back. Approval locks/claims the proposal
atomically (PostgreSQL row locks; SQLite write-lock serialization; conditional
`pending` update checks), serializes duplicate-card checks per profile/course,
creates the native note or card through the existing create semantics and
evidence links, never creates `FsrsState`, returns the existing result on
repeated approval, and marks the proposal stale (409 `proposal_stale`) when
evidence was deleted or retention changed, the target node/course is invalid, a
propose grant/scope is revoked or expired, or an exact normalized duplicate
card exists in the same profile/course/node/kind (`duplicate_card`, no duplicate
write); reject is idempotent/conflict-checked, binding/grant revoke, expiry and
epoch bump/restore expire pending proposals and block approval, proposal note
tags are rejected (not truncated) over 60 chars/control/bidi/surrogate
characters, note bodies with embedded `sa-drawing://`/`sa-image://` references
are rejected at parsing and drawing blocks are validated at approval (tampered
drawings mark stale), and `/notifications` lazily expires proposals before
counting pending client proposals. Terminal proposal payloads are not purged on
decision: they remain until the proposal/profile/course is deleted or a backup
replaces the store, while linked evidence rows cascade with evidence deletion
(accepted residual; no terminal purge/redaction is claimed). The
native `/proposals` page adds pending/all-status filters, paginated
`useInfiniteQuery` list with `next_cursor` **Load more** (busy, error/retry,
preserved filter/deep link), `?proposal=<id>` deep-link, safe inert markdown
preview plus evidence chips/inspector and origin metadata, complete note/card
detail in bounded scroll previews for review before approval, focus-trapped
approve/reject confirmations, result links (note/review), retention/evidence
cache scrubbing on downgrade (fail-closed, offline/remount-safe), and
loading/empty/offline/error/not-found/stale/expired/rejected/conflict states
with axe/a11y checks and six-locale copy; the notification bell
and `/notifications` show one combined pending count with separate links to chat
tutor suggestions and client proposals, and Settings → Tools → Connected clients
offers read + propose or propose-only scopes (at least one) while stage is
never offered. MCP results keep the plain-dict H0 shape (`{proposal_id, kind,
status, expires_at, approval_path}` / `{proposal_id, kind, status, expires_at,
result_kind?, result_id?}` / `{error: code}`), audit rows store only
ids/enums/lengths/digests (no title/body/token/content), no approve/write/stage/
inference/budget tool or remote MCP/OAuth/DPoP/Cloudflare/Desktop support
exists, and all flags remain unchanged/default-off.
Implementation evidence: 555 targeted backend tests and 74 contract tests passed
after the concurrency/readiness/full-content/validation hardening follow-up,
mypy across 842 files, ruff clean, route/schema extraction, and frontend
`pnpm verify` green in the recorded implementation evidence, with the
pagination/cache-scrub follow-up tests added. Tests:
`test_study_proposals.py`, `test_proposals_api.py`, `test_mcp_proposals.py`,
`test_study_proposals_migration.py`, `ProposalsPage.test.tsx`,
`evidenceCache.test.ts`, `ConnectedClientsSection.test.tsx`,
`NotificationBell.test.tsx`, `NotificationsPage.test.tsx` and the
PostgreSQL-gated migration twin (CI-gated
only; a local skip is not a PostgreSQL pass); route extraction, schema
inventory, OpenAPI and generated frontend types are regenerated.

**Study staged-selection UI, evidence v3/provenance and docs (frontend + docs):**
Adds the lazy `/selections` route and `features/selections/` (list with Pending/All
filters, cursor pagination **Load more**, metadata-only rows, `?receipt=<id>` deep
link, detail metadata, claim preview with an in-memory one-time claim nonce and
focus-trapped confirmation dialogs for save/discard; inert plain-text selection
preview with no active HTML/Markdown/links/images, plain label/question, external
unresolved v3 locator details, display-only target hints “Suggested by client —
choose target yourself”, client/origin metadata, exact memory-only/backup
disclosure, retention choices Excerpt/Reference only/Redacted, result evidence id
and View evidence, and explicit empty/loading/offline/network/session-expired/
session-unavailable/wrong-profile/forbidden/hidden-not-found/expired/unavailable/
revoked/already-claimed/conflict/feature-disabled/store-unavailable/
restart-required/platform-unsupported/rate-limited/validation/states with live
region announcements for claim/save/discard/expire/conflict; no content, nonce or
retention in URL beyond the opaque receipt id, localStorage/sessionStorage,
analytics or console). Adds `lib/api/stagedSelections.ts` wrappers (no-store,
claim/consume/discard bodies only) exported from `lib/api/index.ts`; notification
bell and `/notifications` show a separate `pending_staged_selections` count and
link to `/selections`; Settings → Connected clients offers **Stage selections to
claim in Study** and `/selections` exposes list/detail/claim only when the
canonical descriptor confirms both `stage_enabled=true` from the boot snapshot
and `stage_platform_supported=true` (Linux/macOS supported; Windows v1
unsupported; backend descriptor field fail-closed `false` when platform probing
fails; never while descriptor loading/error/off; unchanged read/propose UX when
disabled, with the localized platform-unsupported status shown for unsupported
platforms and distinct localized checking/unavailable states with no
list/detail/claim requests until confirmed; disclosure “Allow this client to
stage selections for you to claim in Study (no model calls, no notes/cards)”),
plus updated scope/empty/audit-label copy and no admin settings UI/route. Evidence v3/provenance: `sourceLocator.ts` treats v3
locators as external/unresolved (never legacy v1/source), `EvidenceInspector`
labels v3 “External selection — not verified against Study source” and never
queries source summary/relink/jump, `EvidenceOut.client_binding_id` drives a
shared origin chip resolving the binding label (including revoked bindings) else
`created_via`/“Client unavailable” (never a raw token), and evidence caches retain
v3 fail-closed retention behavior. Adds complete copy in en/de/el/es/fr/zh-Hans,
axe/keyboard/focus tests, API/page/notification/settings/sourceLocator/provenance/
evidenceCache tests and regenerated `frontend/openapi.json` + generated
`api-schema.d.ts`. Docs: root `SECURITY.md`, `docs/user/{chat,privacy-and-security,
backup,settings}.md`, `docs/dev/{security,api,data-model,architecture,ai,
deployment}.md`, `backend/.env.example` bootstrap-seed comment (flag default off,
ops/SQL runbook + mandatory restart, no admin route/UI), platform matrix (Linux
`/proc`; macOS capability/HMAC fallback; Windows unsupported v1) and host matrix
(`SA_HOST=localhost`/`0.0.0.0`/`::`/LAN disables discovery/`stage_unavailable`;
browser mode uses actual loopback bind host), child startup restore-marker/
row-None exits `epoch_unavailable` (read/propose unavailable until app boots),
restore forces flag off and audits `mcp.stage.restore_reset`, and the honest
residuals (app memory swap/core-dump, same-OS-user discovery trust, app must be
running, single process, refresh-only logout 401, deferred admin surface, PG
CI-only twins, no remote/Desktop/real-harness claim). The only backend product
change in this T3 slice is the fail-closed `stage_platform_supported` descriptor
field (with regenerated `frontend/openapi.json` + generated `api-schema.d.ts`).
No flag enablement, no remote MCP/OAuth/Cloudflare/Desktop support.
Verification recorded on this branch: frontend `pnpm verify` exit 0
(`check:api-types`, eslint, tsc, full vitest 299 files / 2,463 tests, i18n,
build, bundle budget: entry JS 232.6/300 kB, initial JS 674.6/900 kB);
backend descriptor/API/schema verification passed (508 schema/mcp tests, 12
descriptor/API tests and 1 IPC descriptor test); `git diff --check`,
`scripts/check-data-model.sh --self --mode strict`, `scripts/check-ai-alignment.sh`,
`scripts/check-changelog.sh origin/main`, `scripts/check-status-version.sh`,
`scripts/check-dev-link.sh` and `scripts/schema_inventory.py --check` exit 0. No
Playwright/E2E or real-harness/Desktop/remote/PG run is claimed by this T3
slice (T4/tester owns acceptance execution; PostgreSQL twins remain CI-gated).

**Next rounds (planned 2026-10-21; plans live in the family plan index):**
81 schema baseline & hardening — COMPLETE 2026-10-21 · 82 no-legacy code &
typed contracts — COMPLETE 2026-10-21 · 83 ledger & docs truth — COMPLETE
2026-10-22 · 84 structure, test gates & eval corpus — COMPLETE 2026-10-22 ·
85 academic ingest integrations — COMPLETE 2026-10-22 · 86 modular source
providers & connected accounts — COMPLETE 2026-10-22 · 87 product gap
closure — COMPLETE 2026-10-22 · 88 release hardening — COMPLETE 2026-11-06 ·
89 v0.13 release execution — IN PROGRESS (rc.6). The family decisions behind it are recorded; **219** remains reserved by the family-contract rename.

**Source-aware study foundation (backend):** canonical `study_evidence` storage (migration `0047_study_evidence`) now holds pasted evidence with bounded UTF-8 validation, safe labels, retention consistency rules (including `redacted ⇒ quote/quote_mac NULL`), typed locator/verification/created-via vocabularies and nullable keyed-MAC columns; `chat_message_evidence`, `note_evidence` and `card_evidence` are typed profile-scoped link tables with deterministic per-owner `handle`s (`e0`, `e1`, …), unique ordering/evidence/handle keys and composite `(id, profile_id)` FKs to their owner and evidence parents (parent `UNIQUE (id, profile_id)` on `study_evidence`, `notes`, `exercises`, `chat_sessions` and `chat_messages`; `chat_messages.profile_id` is nullable for legacy/direct rows, backfilled/populated from its session, and tied to `(session_id, profile_id) → chat_sessions(id, profile_id)` when non-null). Trash snapshots/restores for notes, cards and chats include their evidence link rows and embedded `study_evidence` rows so handles/order/profile/evidence fields survive delete+restore while remaining profile-scoped (existing same-profile rows are reused, missing ones reinserted with original ids/fields, cross-profile mismatches rejected, legacy snapshots without embedded rows still restore existing links); the bounded profile-scoped orphan sweep and explicit `DELETE /api/v1/evidence/{id}` lifecycle land in W2-OPS below. `operation_ledger` stores a keyed HMAC-SHA256 request MAC under a per-instance key sealed outside the DB at `evidence:request-mac:v1` with `request_mac_version`, and evidence creation is savepoint-race-safe: exact `client_operation_id` replay returns the existing row only when the MAC matches, changed request bytes conflict with 409, and unknown/unavailable key versions fail closed. `POST /api/v1/evidence` and `GET /api/v1/evidence/{id}` are profile-owned (foreign/unknown 404), enforce bounded Pydantic fields plus a 512 KiB pre-parse declared/chunked body cap (bounded bytearray/chunk-count, JSON 413 with optional `request_id` passthrough, no input echo) registered inside the kit rate limiter and security headers so 413 responses are accounted and hardened, and omit internal MAC fields from responses (quote returned only for `retention=excerpt`). Existing chat, note and card creation accept optional `evidence_ids` linked in the same transaction; chat turns carry pinned excerpt quotes through follow-up active-path turns and edit branches, within explicit untrusted-data delimiters with marker sequences neutralized in quote/label/handle and metadata moved inside the block, a fixed server-authored data-treatment instruction and per-item/aggregate UTF-8 byte budgets with truncation/omission markers, while sanitizing labels at read time and excluding redacted/reference-only, other-profile and off-branch rows. Orphan cleanup and the explicit delete surface are implemented in W2-OPS below; remaining follow-ups include source resolution/jump fields (the `operation_ledger.expires_at` purge window and MAC key rotation/version-ring path are implemented by the evidence hardening wave below). This slice is backend-only — composer UI, Desktop intake, MCP/remote/bridge auth and anchors/relink remain planned.

**Selection-only turns, preview/approval and Find-theory (backend W2):** migration `0048_turn_metadata_and_ledger` adds nullable `chat_messages.turn_mode`/`intent` (closed TurnMode/TurnIntent CHECKs) and `approved_provider_digest`, plus `operation_ledger.result_job_id`; `POST /api/v1/evidence/preview` resolves owned selection/text or existing excerpt evidence (non-excerpt ⇒ 422 `retention_requires_excerpt`), computes the shared W1 prompt budget (selection first, per-item 4 KiB/aggregate 32 KiB, disclosed truncation/omission), provider chain availability/digest and continue-mode history disclosure/digest over the actual last-8 turned slice plus the last 3 earlier user messages' excerpt evidence, and issues a one-time transient approval token (no chat/evidence/approval DB writes, no chat-completion call; optional theory embedding/usage telemetry stays content-free). `POST /api/v1/chat/sessions/{id}/messages` accepts `mode=fresh|continue`, `intent=ask|explain|quiz|theory`, `input`, `retention`, `approval_token` and `client_operation_id`; fresh/theory/approval turns are gated, bind every canonical field (input snapshot incl. quote MAC/locator/verification, question, session/profile/user, mode/intent, provider digest, history digest, theory passage digest), revalidate sources/provider/history before atomically consuming the volatile in-memory approval store, and persist the user message (turn metadata/profile/handles `sel`/`p1..`), evidence rows/links, job and keyed-MAC operation ledger in one transaction. Find-theory runs explicit scoped course/node retrieval (profile-level embeddings preference, `ContextScope.subtree`, query ≤500 code points, ≤6 budget-included numbered passages, exclusions without oracles, locator/safe-label/verification-state, existing material→node→concept links, honest empty vs unavailable diagnostics, no web call) and approval binds the exact included set. Fresh/theory prompts are isolated (no history for fresh, no implicit retrieval/tools/embeddings/notes/registry/structure/exercise/quiz/proposals; `bound_tool_keys=frozenset()`, `native_tools=False`, tool execution skipped; skill/persona/language retained) in a canonical `<`→`\u003c`-escaped marker envelope with fixed server rules, numbered passages once, citation validation for out-of-range/zero-passage `[n]` and visible warnings. Regenerate/edit recheck persisted turn metadata/provider digest/evidence; edit of approval-bound/fresh/theory messages returns 409 `approval_required`. Settings gates `evidence_selection_enabled`, `evidence_theory_enabled` and `evidence_approval_store=volatile|disabled` return 503 `feature_disabled` while legacy continue and manual `/evidence`/notes/cards/review stay working; `RequestIdMiddleware` is outermost with request-id headers/error details, sanitized validation errors include top-level `request_id`, pre-parse 512 KiB caps cover preview/chat message bodies, approval store clears on restore (before swap and before return) and profile deletion, POSIX core dumps are disabled best-effort, and sentinel tests scan DB/backup/logs. The volatile store is single-process only (multi-worker deployments set `SA_EVIDENCE_APPROVAL_STORE=disabled`); review hardening adds canonical escaping to legacy/continue/notes/mentions/numbered-source/history prompt paths, provider-credential and quote-key fail-closed preflights, pinned provider chain into the job model call, bounded expiry sweeper plus user/logout/deletion invalidation clears, no-echo no-store validation envelopes with hidden-404 long IDs, isolated citation constraints over custom skills, material-excerpt source validation, and redacted approval-record repr; profile cascade and the W2-OPS evidence delete/orphan lifecycle below define the deletion claims (independent copies of quoted text are not erased). This slice is backend-only — composer UI, answer→card/chip rendering and Desktop intake remain planned.

**Note evidence linking for manual quote provenance (backend W3-BE):** `POST /api/v1/notes/{note_id}/evidence` appends owned evidence links to an owned note (request `{evidence_ids}` with 1–10 bounded items, normalized-duplicate rejection and closed DTO), preserving existing links/order/handles and assigning missing links deterministic ordinals after `max(ordinal)+1` with `e{ordinal}` handles; the per-note link cap is `NOTE_EVIDENCE_MAX_LINKS = 50` (409 `note_evidence_limit`, while an all-already-linked request stays 200 `created=0` even at cap). New links return 201 with requested links sorted by ordinal; repeats return 200 idempotently. Note ownership/existence is checked before evidence normalization so a malformed/foreign note resolves as hidden 404 `note_not_found` even alongside malformed evidence ids; malformed UUIDs within the 64-char bound and missing/foreign evidence resolve as hidden 404 `evidence_not_found`, while over-length items, list-shape violations and normalized duplicates are rejected by the no-store 422 validation envelope without input echo. Structured API errors (404/409 and 413 body-cap) use the W2 `{code,message,request_id}` envelope with `Cache-Control: no-store` and no input echo, and the route shares session/profile/CSRF, rate-bucket and 512 KiB pre-parse declared/chunked body-cap protections. Writes are atomic: PostgreSQL locks the note row with `SELECT … FOR UPDATE`, SQLite relies on writer serialization plus a single `IntegrityError` retry that re-reads existing links and returns idempotently, never duplicating ordinals/evidence/handles. No schema or migration change; OpenAPI and generated frontend types are regenerated. Composer UI wiring remains in W3 frontend.

**Evidence lifecycle, trash snapshots, orphan sweep and delete surface (backend W2-OPS):** note/exercise/chat trash snapshots embed the `study_evidence` rows referenced by their link tables in `payload["evidence_rows"]` (including quote/MAC until the 7-day trash TTL/purge); restore reuses same-profile evidence (without overwriting), reinserts missing rows with original id/fields including quote/MAC/retention/locator/profile, rejects cross-profile snapshot or existing-id mismatches with `TrashError`, validates link evidence ids, and keeps legacy snapshots without `evidence_rows` working. One registry (`EVIDENCE_LINK_TABLES`) covers every typed evidence-link table (`chat_message_evidence`, `note_evidence`, `card_evidence`) for reference checks and `purge_orphan_evidence(session, profile_id=None)` — deterministic id-ordered batches (500 default), one caller-owned transaction, idempotent, profile-scoped, content-free logging. Sweep candidates are locked (`FOR UPDATE` on PostgreSQL; SQLite write-lock serialization), re-checked under lock, and protected by active unexpired trash snapshots (embedded and legacy link rows, bounded malformed-safe scanning; purge/expiry releases); link writes lock evidence rows (`FOR KEY SHARE`/SQLite serialization) so concurrent link/restore commits are seen or fail cleanly, never cascade-deleted. A future link table additionally needs a migration with profile-scoped composite CASCADE FK and trash `_spec`/`_TABLE_REGISTRY` snapshot coverage. `ScanScheduler` runs it on the periodic maintenance seam via `run_orphan_evidence_sweep` wired in `main.py` (disable by omitting the callback); failures log a fixed content-free `evidence_sweep_failed` warning. `DELETE /api/v1/evidence/{id}` is profile/session/CSRF-protected, owner-only, returns hidden 404 `evidence_not_found` for malformed/foreign/unknown ids with `Cache-Control: no-store`, deletes the row (DB cascade removes typed links, including future cascade FKs), returns 204 no-store. Deletion removes stored evidence and links only — independent copies in chat markdown, note/card text, exports, backups, unexpired approval memory and existing `deleted_items` snapshots are not erased (a later restore can reinsert embedded evidence), and `operation_ledger` rows remain so replaying an old create op id returns 409 conflict rather than false success; no schema migration is needed. OpenAPI and generated frontend types are regenerated; tests `test_trash.py`, `test_evidence_lifecycle.py` and PG twin in `test_migrations_postgres.py`.

**Save-sheet backend: retention downgrade, provenance reads and note/card write idempotency (backend W3-OPS-SAVE-SHEET):** `PATCH /api/v1/evidence/{evidence_id}/retention` is session/profile/CSRF protected, owner-only, uses the structured `{code,message,request_id}` error envelope with `Cache-Control: no-store` on success/errors and the shared 512 KiB declared/chunked body cap; malformed/foreign/unknown ids return hidden 404 `evidence_not_found`, and request validation returns the no-store sanitized 422 envelope without input echo. Transitions are idempotent and downgrade-only: same retention returns 200 unchanged; `excerpt → reference_only` clears `quote`, `quote_mac`, `mac_key_version` and `verification_state` while retaining `safe_label`, locator/locator schema version, targets and links; `excerpt/reference_only → redacted` also clears the locator (`NULL`) while retaining label/targets/links; upgrades return 409 `retention_upgrade_forbidden`. Locator clearing uses an explicit SQL `locator = NULL` update so legacy JSON-`null` locators (loaded as Python `None`) are normalized and the `redacted_locator_null` CHECK cannot be bypassed, and data-only migration `0049_normalize_evidence_locator` rewrites existing JSON-`null` locators to SQL NULL on SQLite/PostgreSQL (no DDL/schema change). Responses use public `EvidenceOut` (full quote only for `excerpt`, never `quote_mac`/`mac_key_version`); clearing applies to the active stored columns only and is irreversible by design — backups, exports, trash snapshots, independent copies and `operation_ledger` rows are not erased. Supplying optional `client_operation_id` records `operation_ledger` action `evidence.retention.update` with a keyed HMAC request MAC over canonical `{evidence_id,target_retention}` plus MAC key-version metadata; the ledger records `result_kind=evidence` and `result_id` as the evidence id, savepoint unique-race rollback/re-read, exact replay returning the current owned evidence row (including after later downgrades), changed request bytes 409 `operation_conflict`, wrong result kind/missing/cross-profile result 409 `operation_unavailable`, and unavailable secret-store/key version 503 `evidence_unavailable` fail-closed. `GET /api/v1/notes/{note_id}/evidence` and `GET /api/v1/flashcards/{card_id}/evidence` return profile-owned provenance as `{links:[{handle,ordinal,evidence}]}` ordered by ordinal/handle (empty list for owned unlinked entities) with no-store success/errors, request-id envelopes, hidden 404 `note_not_found`/`card_not_found` for malformed/foreign/unknown ids, and the shared public link serializer (`EvidenceLinkOut`, 4 KiB quote preview with `quote_truncated`/`quote_bytes`, full allowed quote via `GET /evidence/{id}`, no MAC fields, retention masking). One registry-driven owner-link helper reuses `EVIDENCE_LINK_TABLES` with registered `owner_column` values for future typed link tables. Note and card creates accept optional `client_operation_id` (1–120 chars) with actions `note.create`/`card.create` and keyed MAC over canonical create payloads including ordered `evidence_ids`, all create fields, and tags; the created resource, typed evidence links and ledger row commit in one savepoint-backed transaction (link failure rolls back all rows), exact replay returns the existing resource DTO/status 201 without duplicates/versions/links, changed request bytes 409 `operation_conflict`, result-kind/missing/cross-profile results 409 `operation_unavailable`, secret-store/key failure 503 `evidence_unavailable`, same operation id across different actions/profiles is allowed by `(profile_id, action, client_operation_id)`, and legacy callers without a client id keep their existing behavior with no ledger row. Note/card create validation 422 responses keep the legacy sanitized list shape with top-level `request_id`, no input echo and `Cache-Control: no-store`. OpenAPI and generated frontend types are regenerated. The save-sheet UI retention controls and note/card provenance chips are implemented in the W3-OPS frontend slice below.
**Selection/composer, Find-theory preview and manual note/card/review UI (frontend W3-FE-S1):** the single app-wide `StudyChatProvider` now wraps the shell Outlet and optional chat panel in `AppShell` (`ChatPage` consumes it instead of nesting a provider); memory-only `pendingTurns` track accepted selection turns by ids and the chat panel polls/refetches missed WS events. `useTextSelection` captures mouse/keyboard selections (`mouseup`/`keyup`/`selectionchange` coalesced, cloned Range and focus restore) and the focusable `[data-selection-surface]` exposes a deterministic read-only `KeyboardSelectionDialog` (bounded to 262,144 UTF-8 bytes with explicit truncation, exact substring, 65,536-byte cap notice, focus trap/restore) plus `Menu`/`Shift+F10`/right-click action menu, roving `SelectionToolbar`, shared `selectionActions` registry consumed by toolbar/context menu/CommandPalette (last-surface cleared on route/unmount/collapse/dialog close), honest Copy reference (title + extraction version only) and Open in editor availability. `SelectionComposer` previews then approves/sends through the provider-owned non-abortable `sendSelectionTurn`: pinned excerpt, optional question, intent (ask/explain/quiz/theory), explicit target course/node via `TargetNodeSelect`, fresh lazy session (neutral title "Selection chat", reused for retries/re-preview; a cancelled composer leaves the empty session reusable by opening it) vs continue-active-chat only when course and normalized root/node match; preview abort/late-response guard, approval invalidation on every bound edit, provider/budget/history/retention disclosures, Find-theory passage list with concept/node chips or honest "No linked concept", exclusions capped at 32 with remove/restore re-preview, omission/degraded/empty/unavailable states and manual fallbacks/feature-disabled notice. W2 error matrix maps structured and legacy/ASGI wrappers (`ApiError` code/requestId/Retry-After) to localized actions: definitive codes clear approval and require new preview; 429/503 `evidence_unavailable` keep token/payload/operation id with Retry/Abandon and Retry-After hint; network/timeout/5xx are ambiguous and retry the exact payload + `client_operation_id`; editing while retryable abandons with a warning; the provider keeps at most 4 transient retry records in memory for ≤300 s (no selection/token in stores/DOM/URLs/storage/logs), clears them on success/definitive error/Abandon/TTL/profile change/logout, and surfaces non-sensitive Retry/Abandon notices after composer unmount. Manual flows use plain state/promises (no mutation cache): `ManualCardDialog` creates excerpt evidence with `client_operation_id` then `createFlashcard` with `evidence_ids` (2000-char front/back, 65,536-byte selection, retention notices, partial-failure evidence reuse, evidence-create fallback with honest notice/retry provenance, ambiguous-card Review warning, cards/cards-due invalidation); quote into an open note calls `createEvidence` → `linkNoteEvidence` → existing source-linked blockquote insertion with honest evidence-failure and link-failure fallbacks (retry link only, no duplicate quote/evidence), while standalone quote uses a single-target create-note form with the same fallbacks and ambiguous-create Notes warning. Saved transcripts render `MessageOut.evidence` chips/inspector (plain-text preview ≤4 KiB + truncation marker, locator, retention, copy reference, Make card, full quote via `GET /evidence/{id}` with 404 fallback), optional citation handle/evidence_id display and localized warning alerts; answer markdown keeps the sanitized renderer and external images render inert. Privacy/a11y/i18n tests cover no draft/token leaks, XSS/adversarial strings, dialog focus/keyboard behavior, six locales, service-worker static-only caching and `exportSessionMarkdown` public fields. OS screenshots/clipboard and device-level capture are outside app control (documented privacy note, no claim of preventing OS capture). Backend unchanged; OpenAPI/types untouched.

**Save-sheet retention controls and note/card provenance UI (frontend W3-OPS-FE-SAVE-SHEET):** typed API wrappers add `updateEvidenceRetention` (`PATCH /api/v1/evidence/{id}/retention`, body-only `retention` plus optional `client_operation_id`, inherited profile/CSRF headers) and `getNoteEvidence`/`getCardEvidence` (`GET /notes/{id}/evidence`, `GET /flashcards/{id}/evidence`) with normalized `ApiError` code/request-id mapping (`retention_upgrade_forbidden`, `operation_conflict`, `operation_unavailable`, `evidence_unavailable`, hidden 404s). `EvidenceInspector` exposes only explicit irreversible downgrade actions for stored excerpt evidence (`Keep as reference only`, `Redact source`) and `Redact source` for reference-only evidence — never upgrades — behind a focus-trapped confirmation alert dialog with target-specific copy: reference-only clears stored quote, quote MAC and verification data while keeping source label, locator and target links, and redacted additionally clears the locator while keeping label/target links; both disclose that backups, exports, trash snapshots, independent copies, OS screenshots/recording and clipboard capture are not erased or prevented (`retentionHelp.redacted` also states no quote or locator is stored). Controls use plain local state/promises (no mutation cache), crypto `client_operation_id` reused only for retryable exact retry and never logged/rendered/in URLs, optional `AbortSignal` + mounted/generation guard on unmount, disabled pending states, localized error + request id + Retry (with `unauthorized`/`forbidden`/`payload_too_large` mappings and no fake success), a Refresh evidence action (`GET /evidence/{id}`) for definitive `retention_upgrade_forbidden` instead of blind retry, immediate masked-evidence replacement, hidden excerpt controls and a polite live-region announcement; transcript chips share the updated row. On a server-confirmed success a shared cache helper cancels in-flight evidence/link queries, writes the masked row to `['evidence', id]`, rewrites matching links in `['note-evidence']`, `['card-evidence']` and `['chat-messages']` caches, and invalidates those link families so remounts/offline views cannot serve the cleared quote/locator or stale full quote. Aborted or ambiguous (network/server/unconfirmed) PATCH outcomes fetch server truth via `GET /evidence/{id}` independently of component unmount and apply the same masked sync on success; if truth cannot be confirmed the client fails closed by removing `['evidence', id]` and purging matching note/card/chat cache links (preserving unrelated transcript fields) so offline remounts cannot render the old quote/locator/full quote; chip overrides reconcile by retention rank so local state cannot shadow a fresher downgrade. `NoteEditor` and the current review card render shared provenance chips/inspector backed by id-scoped server-state queries (`['note-evidence', id]`, `['card-evidence', id]`, no draft content in keys) with a loading placeholder, hidden empty and hidden-404 fallback, cached masked rendering on failed background refetch, discreet non-404 retry, no MAC fields, copy-reference only (Make card hidden) and full quote via existing `GET /evidence/{id}`; quote/link and card-creation actions invalidate the relevant provenance query. Six-locale strings and API/privacy/XSS/a11y/cache-remount/note/card provenance tests added. **Remaining limits:** backups, exports, trash snapshots, independent copies, OS screenshots/clipboard and device-level capture are not erased/prevented; the `operation_ledger` expiry/purge window is implemented by the evidence hardening wave below, while remote MCP stays deferred.

**S1 hardening wave (2026-12-17):** H1-A/H2-A backend hardening, H1-B frontend hardening and H2-B browser E2E plus the single-link and ManualCard product fixes landed on PR #116 (branched from post-PR-#114 `48637ec8`) and merged into `main` at `011ea6d2` on 2026-12-18 (PR #116 CI passed: backend PostgreSQL dialect tests, frontend, gitleaks and Playwright e2e). At the end of the follow-up cleanup, `origin/main` was `f1bc8f6b` (2026-12-18, includes merged product PR #117); the later S2 lanes merge at `a615fa74` below. Ledger: migration `0050_operation_ledger_expires_at` adds NOT NULL indexed `expires_at` (nullable → keyset backfill `created_at + 7 days` → NOT NULL → index), `SA_EVIDENCE_LEDGER_RETENTION_DAYS` 1..90/default 7 at all six write sites, periodic bounded purge (500-row batches, 20-batch cycle cap, deterministic `(expires_at, id)`, content-free `ledger_sweep_failed`); expired rows replay until purged then start fresh; backups/exports/restored copies retain rows and restore does not purge immediately (active-store operational retention, not whole-system erasure). MAC ring: `SA_EVIDENCE_MAC_ACTIVE_VERSION`/`SA_EVIDENCE_MAC_PREVIOUS_VERSIONS` validated fail-closed, per-version caches, read-only row-version verification never creates/overwrites slots, executable census queries/horizon runbook, fail-closed config rollback. Trash/lifecycle: fail-closed per-profile collection (valid node and legacy snapshots accepted; malformed/oversized evidence-bearing snapshots raise `TrashSnapshotUnreadable` with zero deletions or per-profile isolation), 10,000 per-snapshot plus 50,000 cumulative per-profile per-sweep evidence-row scan budgets keyed by `item_profile` (raised content-free before protected-set updates/deletes; global sweep isolates one profile), PostgreSQL transaction advisory lock re-acquired per transaction under the DML-only role (no new grant), 15 s sweep deadline + 20-batch cap + 2 s/5 s lock waits, SQLite 30 s busy timeout, 1 h standalone evidence grace, fixed retryable 503 `trash_busy` for all trash writers (request id only, no ids/db detail), evidence-id lock ordering. Trust: exercise-context sanitizer parity, `validate_evidence_targets` hidden-404 wiring/no echo, pinned-chain and credential fail-closed job tests including real `ChatTurnEngine` and the sanitized `WsTopic.jobs` failure payload assertion (follow-up cleanup), refresh-only logout 401 residual documented with follow-up gate, SQLite DB/WAL/SHM/backup/log and PG decoded-dump sentinel scans with positive controls, Cf/zero-width/non-contiguous marker and raw-byte canonical coverage. Frontend: independent 10 s truth-GET timeout surviving unmount and fail-closed refresh/timeout/abort, explicit frontend rank confirmed-only sync, per-QueryClient sanitized refetch overrides, sanitized retained chip snapshot with inline alert/Retry and single-link host staying mounted, provenance unavailable+Retry, DOM privacy, void-prop removal, ManualCardDialog source-course default race fix. Measured evidence: backend full gate 3,394 passed / 12 skipped on local SQLite (PG-gated twins skipped locally — CI `postgres-gated` required); ruff/format/mypy/schema inventory/data-model strict clean; frontend `pnpm verify` exit 0 (274 files; bundle entry 222.5/300 kB, initial 661.8/900 kB); full Playwright 19/19 passed (1.8 min) including selection flows with fresh unique SQLite/env isolation/trace-off/artifact-token scans.

**S1.1 follow-up cleanup (2026-12-18):** implemented on the merged FE+BE integration tree `1de6b12f` (P0-FE `8e0ec30b` + P0-BE `306b5cf1`; merged as PR #118 at `6b5aa103` before the S2 lanes). Root/unassigned (`node_id: null`) selection now binds the canonical server-resolved course-root session with course-scoped pending-anchor reuse (one `createChatSession` across re-preview), mode-specific fresh/continue echo binding, latest-only stale-attempt recovery, explicit-root normalization without stuck `previewing`, and `treeReady && rootId !== null` send gating including empty-tree fail-closed send; E2E covers root/unassigned flows without the child-topic workaround. Full-quote `['evidence', id]` applies the shared per-QueryClient fail-closed override sanitizer on mounted and late/refetched responses; recorded minor defense-in-depth residual: the queryFn does not reject a response whose `data.id` differs from the requested `evidence.id`. Measured cleanup lane evidence: P0-FE targeted Vitest 3 files/84 tests, `pnpm verify` exit 0 (274 files/2144 tests; bundle entry 292.7/300 kB near cap, initial 731.9/900 kB), selection E2E 5/5 and full Playwright 19/19; P0-BE targeted 105 passed, full backend gate 3,398 passed / 12 skipped, ruff/format/mypy and schema inventory/data-model strict clean. The cleanup adds the four PG twins (MAC previous-version replay, trash-snapshot restore MAC verification, 15 s elapsed-deadline sweep loop, backup-restore MAC replay) alongside the SQLite suites; they skip locally without `SA_TEST_DATABASE_URL` (local skip is not a PostgreSQL pass) and require CI `postgres-gated` execution. CI's e2e job drops the redundant `Prepare e2e datastore` step and `SA_DATABASE_URL` env (Playwright creates a fresh temp SQLite DB and `run_backend.py` migrates it); standalone `run_backend.py` requires a non-empty contained `E2E_RUN_DIR` under the temp root and validates lexical then realpath containment of data/config/env/DB paths before reading them, rejecting escaped or symlinked targets. Remaining honest residuals: SIGKILL temp/state cleanup; H0/external harness and remote MCP remain deferred; local PostgreSQL/Chromium skips are never counted as passes.

**Source-aware Study S2/S2-N source revisions and projectors (2026-12-18):** all five lanes merged into `main`: S2-BE-a `dd5cdde8` (PR #119; migration `0051_source_revisions`, source revisions/units schema, code projector, ingest code branch, bounded `/source` API and OpenAPI/types), S2-BE-b `c40566f3` (PR #120; strict `source_selection` preview/manual/chat-send server resolution, locator v2, retention rules, source anchors with keyed MAC columns/immutable PATCH, material trash/backup integration and explicit legacy-snapshot accepted loss), S2-FE `ccefe3b5` (PR #121; lazy read-only `SourceView`/`CodeSourceView`, source-only tab routing, `OriginalView` no-blob-fetch, source-aware selection/composer/manual flows, locator chips and six locales), S2-N-BE `2460c95a` (PR #122; stdlib notebook v4 projector/embedded isolated worker, cell-source-only ordinal `cell-NNNN` units, flag-gated `.ipynb` activation and whole-file warning) and S2-N-FE `a615fa74` (PR #123; `NotebookSourceView`, exact outputs-hidden copy, whole-file upload confirmation across entry points and Playwright `11-source`). Current `origin/main` is `a615fa74` (includes all S2 lanes). Both `SA_SOURCE_CODE_ENABLED` and `SA_SOURCE_NOTEBOOK_ENABLED` remain **default `false`** and coherently gate upload/accepted suffixes/source-sync/reingest/ingest/`/source`/selection/anchors with 503 `feature_disabled` after hidden ownership resolution (existing stored materials stay listed with an honest disabled state); code/notebook ship dark until the staged rollout below. Schema/migration details: `source_revisions` (`record`) and `source_units` (`operational`, canonical source-only `text`/`byte_length`/`source_digest`/`line_starts`/`line_count`/bounded `enrichment`) with profile-scoped composite FKs, `study_evidence.revision_id` SET NULL FK preserving `ix_study_evidence_revision_id`, nullable `document_anchors.quote_mac`/`mac_key_version` with `code_range`/`cell_range` kinds, widened `MaterialKind` (`code`, `notebook`), unit-relative byte/UTF-16/line coordinates (half-open `line_end`, `column_end` on `line_end-1`, CRLF boundary rejection), v1 `LegacyLocatorAdapter` and lossy downgrade (`kind='txt'`/`status='missing'`, source anchors deleted, MAC columns and source tables dropped, v2 evidence locators unresolved). Ingest/extraction is cell-source-only for notebooks and source-only for code with no outputs/attachments/metadata/`execution_count`/preserved IDs in `source_units.text` or any API/UI/extraction/chunks/FTS/chat/export-metadata path; the original whole notebook blob (including outputs/attachments) remains in blob storage/backups/export `blobs/` by design and is disclosed before upload. Hidden 404/no-store/no-path-log rules, notebook `cell-NNNN` snapshot-local keys, process-grade worker isolation (child-startup POSIX rlimits, no parent `preexec_fn`, bounded stdout/stdin/stderr, kill/reap in `finally`, global-2/per-profile-1 gate; honest caveat: shared process baseline does not kernel-deny network), material trash/restore preservation of source revisions/units/anchors/evidence pins plus explicit accepted loss for legacy snapshots, and full-snapshot backup inclusion with restored-unit validation/lazy re-projection are documented in `docs/dev/{security,data-model,schema-contract,deployment}.md`, `docs/user/{library,privacy-and-security}.md`, `docs/capabilities.json` and the regenerated schema inventory.

**S2/S2-N residual testing evidence (recorded 2026-12-18):** latest lane-recorded backend full gate 3,531 passed / 12 skipped locally (final S2-N-BE acceptance head `62908757`; ruff/format/mypy and data-model strict clean). PostgreSQL-gated source migration, trash and backup twins are authored in `test_migrations_postgres.py`/`test_backup_postgres.py` and **skip locally without `SA_TEST_DATABASE_URL` — a local skip is not a pass; CI `postgres-gated` execution is required evidence**. Frontend `pnpm verify` exit 0 on the accepted S2-N-FE fix (2,249 tests recorded at the preceding accepted fix; targeted 21 files/265 tests), Playwright full suite 23 passed including `e2e/11-source.spec.ts` (4 tests), and the measured bundle is 294.2/300 kB entry and 735.4/900 kB initial. The AST symbol outline UI is trimmed to the parse-only AST enrichment kept in the API/unit descriptor and no production dependency or CodeMirror was added. OpenAPI/types drift was regenerated in S2-BE-a. Both flags remain false in production defaults.

**Study MCP bound server foundation (2026-12-18; follow-up security/implementation review fixes):** adds auth-kit pin `484f7855`, migration `0052_mcp_bindings` (`mcp_bindings`, `mcp_grants`, `mcp_pairing_codes`, `mcp_epochs`, `mcp_replay`, `mcp_revocations`, `mcp_receipts`, `mcp_payloads`, `mcp_audit` with closed CHECKs, hashed pairing/binding tokens at rest, server-derived user/profile scope, closed scopes `study.read` exposed in H0, course/node allowlists, expiry/epoch/revocation and redacted audit), `services/mcp/{bindings,service,tool_registry}.py` and a thin stdio adapter requiring `SA_MCP_BINDING_TOKEN` (no request-selected profile arg, no oldest-profile fallback, no per-call direct SQLite; twelve read-only tools, no write/stage/propose/approve/inference/budget tools). Local API: management `/api/v1/me/mcp-clients/pair` + list/rotate/revoke/audit, exact loopback bootstrap `/api/v1/me/mcp-clients/exchange` (per-identity auth-kit rate guard + redacted denial audit, no session authority, hashed single-use code ≤5 min, opaque 48-byte token returned in JSON only), exact session `GET /api/v1/mcp-server/descriptor`, deprecated `GET /api/v1/ai/mcp` alias with headers/telemetry, and no hosted OAuth/remote MCP mounts (`SA_MCP_REMOTE_ENABLED=true` fails boot; default-off in `.env.example`). Security fixes: node-limited bindings reject `scope='course'` and filter materials/chunks/notes/concepts/hints/related nodes/breadcrumb to the allowed subtree at the service + `ContextResolver` layers, hide non-allowed courses from `list_courses`, require explicit course allowlists for course-scoped aggregate tools; `_get_course_mistakes` returns only active system `ErrorPattern` rows for the course type; `ensure_epoch_ready()` is invoked at lifespan and stdio open, fails closed on store/uninitialized/restore-marker/epoch mismatch, revokes restored bindings/grants/replay/pairing/receipt/payload artifacts and restored auth sessions/refresh families (+ user token-version bump) before serving, treats a missing epoch row as restore/unknown even without a marker, and backup restore durably invalidates the on-disk restore marker plus keeps all `/api/v1/me/mcp-clients*` routes and the MCP verifier fail-closed (typed 503, restart required) on recovery failure so the next boot forces the restore bump/revocation; exchange denial audits are retention-pruned, capped and rate-limit coalesced without raw code/thumbprint; grant/profile/token-rotation rechecks run at tool use; unexpected tool errors log only a fixed tool label + exception class and unknown audit tool names map to `mcp.unknown`. Route classes: explicit Study rules over the vendored byte-identical `contracts/api-route-classes.json` (exact `/api/v1/instance/config` public, exact `/api/v1/instance/update-check` session, empty legacy auth-exemption list so prefixes cannot leak, `/api/docs`/`/openapi.json`/`/health`/`/ready` public, bootstrap exchange/refresh exact overrides, `/me/mcp-clients*` management except exchange, navigation `shell_exempt` blobs/personas media, SPA build/no-build `/`, `/api` catch-all, configured `SA_PUBLIC_URL` fallback `SA_APP_URL` public origin, fail-closed machine verifier seam) and schema-2 extractor regeneration; docs (`ai.md`, `architecture.md`, `data-model.md`, `chat.md`, this entry) and OpenAPI/frontend types regenerated. **Merge train:** the final H0.3 Study train is T3.1 backend + T3.3s Connected clients + T3.4s shell retirement (no standalone T3.1 merge); T3.4s completed the shell retirement below so the pinned auth-kit cookie-shell contract is wired end-to-end. Measured evidence: backend ruff/format/mypy clean; data-model strict/schema inventory/extractor clean; full backend suite 3,592 passed / 12 skipped locally on SQLite (PostgreSQL 0052 upgrade/downgrade/upgrade twin added in `test_migrations_postgres.py` and skipped locally without `SA_TEST_DATABASE_URL` — CI `postgres-gated` execution is required evidence, a local skip is not a PostgreSQL pass); `pnpm check:api-types`/typecheck/lint exit 0; changelog gates exit 0.

**Study shell retirement (2026-12-19; final MCP train with the bound server backend + Connected clients):** removed the URL query shell secret, legacy shell header and frontend `sessionStorage` shell carrier from `backend/app/shell.py`, `backend/app/auth/install.py` comments/wiring, `frontend/src/lib/api/client.ts` and `frontend/src/lib/auth-session.ts`; no shell secret/code travels in URL, query, history, storage, logs or Referer. `DesktopBridge` exposes a fresh one-time high-entropy exchange code from the auth-kit process-memory `ShellBootstrapStore` (TTL, single-use, boot-bound) via its pywebview `js_api`; the SPA asks the bridge for the code and POSTs it same-origin as JSON `{code}` to `/api/v1/auth/desktop/exchange` (cookies/CSRF preserved), and after an open-desktop restart with a still-valid access cookie (exchange 403) fetches a fresh bridge code and re-arms via `/api/v1/shell/exchange` (session + CSRF echo) before re-verifying `/auth/me`; missing bridges and wrong/expired codes fall back to the login gate. Browser/dev entrypoints (`pnpm webapp`, `pnpm dev`, `studyassistant web`) have no bridge: fresh profiles initialize authenticated desktop login/register (first user admin; real fresh-profile integration test without bridge), and an existing open desktop profile is refused clearly (open the desktop app to enable login or reset a fresh loginable profile). The refusal is a read-only preflight before migrations, startup seeds, boot-integrity writes, directory creation or instance initialization; `run-dev.sh` runs it before `alembic upgrade head`, and tests seed observable boot changes (missing task-seed row, expired trash row, removed `skill-template-scan.json`/cache dir) and assert DB byte hashes, row counts and files are unchanged; explicit fresh `SA_AUTH_MODE=open` is refused with no data/config dir created. Safe top-level loopback navigation only arms shell/marker cookies (no session) and is covered as an auth-kit primitive, not an authentication path. Auth-kit owns the cookie gate: boot-bound HttpOnly SameSite=Strict `sa_shell` + `sa_desktop_csp` marker cookies (no session authority; stale markers cleared and kept strict CSP); open desktop exchange mints session+shell+marker atomically, server/web and authenticated desktop answer 404 before any cookie/credential/CSRF check, open desktop with a valid session/refresh cookie answers 403 while valid cookies stay untouched and stale/invalid auth cookies are cleared/ignored; login/register/demo/refresh loopback responses arm shell+marker (re-login/restart re-arm), logout/logout-all clear all, authenticated desktop `/api/v1/shell/exchange` re-arm requires one-time code + valid session + CSRF echo + same-origin loopback (never mints/changes session), cookie-only/CSRF-missing re-arm is refused. Refresh keeps the exact `/api/v1/auth/refresh` bootstrap-kind refresh carve-out: scoped refresh cookie or Bearer refresh credential only (access/session cookie never authority), empty/non-JSON body accepted, server/web `Origin` matched against resolved `SA_PUBLIC_URL` fallback `SA_APP_URL` public origin (non-loopback configured base accepted, not loopback/Host bound), cross-origin/`null` rejected, desktop loopback refresh accepted; route classes/rules keep navigation `shell_exempt` `/api/v1/blobs` and `/api/v1/personas/media/` session/owner-scoped and machine/MCP routes unchanged. Tests add the `test_shell_bootstrap.py` positive/negative matrix and extend shell/security/identity/blobs/frontend auth-client suites; docs (`SECURITY.md`, `docs/dev/{security,architecture}.md`, `docs/user/{desktop-app,getting-started,troubleshooting}.md`, this entry) and `[Unreleased]` changelog updated; no remote MCP/OAuth/hosted claim. `check-data-model.sh --self --mode strict` also cleans the Connected clients `legacy` badge wording/key under the strict data-model gate. Security follow-up: limiter + baseline headers wrap auth-kit refusals (RequestId outermost; shell-gate/route-class/session 4xx header-hardened and rate-accounted); `StudySessionStore.rotate_if_current` CAS closes the concurrent refresh reuse race (one 200/one 423, family revoked, token-version bump); duplicate broad `shell_exempt_prefixes` removed in favor of a classifier-driven GET/HEAD-only shell-exempt guard with negative segment/POST tests; desktop-bridge guards missing/partial pywebview objects. Real pywebview-window restart remains unautomated (covered by mounted-app backend + frontend flow tests). Measured evidence: backend ruff/format/mypy clean; data-model strict/schema inventory/extractor clean; targeted backend 123 passed (15 files incl. shell/security/blobs/auth-store/contract-drift/config suites); full backend suite 3,610 passed / 1 failed (known pre-existing `test_asset_backup_restore_and_profile_erasure` flake) / 12 skipped locally on SQLite; isolated rerun of the failed test passed (`tests/test_persona_media_upload.py` 16 passed; PostgreSQL-gated tests skipped without `SA_TEST_DATABASE_URL` — a local skip is not a PostgreSQL pass); frontend `pnpm lint && pnpm typecheck && pnpm verify` exit 0 (292 files / 2,316 tests; bundle entry 296.2/300 kB, initial 737.7/900 kB); targeted vitest 79 passed (7 files: auth-session/api/desktop-bridge/render-beacon/SessionGate/desktopFolder/ConnectedClientsSection); Playwright full suite 24/24 passed (2.3m) including `e2e/12-auth-shell.spec.ts`; negative grep clean; changelog gates clean.

**Source privacy and accessibility review witness:** evidence recorded 2026-12-18 by the D-S2 closeout lane from the merged S2 lanes and their independent reviews; **human owner re-sign is still required before any environment flips either flag true — this is not an owner HITL sign-off and no flag is enabled (owner name/date/approval reference unrecorded pending sign-off).** Evidence owner/recording: Study source-aware S2 D-S2 closeout (agent) with independent implementation and security evaluations for each lane in the family dev repo at `implementations/study-source-aware-next/evaluations/` (outside this study-assistant checkout; the workspace path `dev/implementations/study-source-aware-next/evaluations/` uses `dev/` for the family dev repo) (`2026-12-18-s2-{be-a,be-b,fe,n-be,n-fe}-{implementation,security}.md`; accepted fix heads include S2-BE-a `ddc3221f`, S2-BE-b `2e9f0c5e`, S2-FE `c6ac581e`, S2-N-BE `62908757`, S2-N-FE `e4289de0`). Accessibility evidence: axe suites `frontend/src/features/source/sourceA11y.test.tsx`, `frontend/src/features/source/NotebookSourceView.test.tsx`, `frontend/src/components/materials/NotebookUploadWarningDialog.test.tsx` and `frontend/src/features/chat/selection/selectionA11y.test.tsx`; keyboard-only selection/focus-trap/live-region/reduced-motion and six-locale parity (`pnpm i18n`/`verify`) tests; Playwright `frontend/e2e/11-source.spec.ts` (4 tests) and full Playwright 23/23. Privacy/leak evidence: synthetic marker and isolation scans in `backend/tests/test_source_ingest.py` (extraction/chunks/FTS/search/chat/preview/`source_units.text`/database/backup), `test_notebook_projector.py`, `test_source_isolation.py` (explicit stdio/scrubbed env/no preexec/stdin-env-log sentinels, timeout/over-cap kill/reap, rlimits, semaphore), `test_source_api.py` (hidden 404/no-store/no paths), `test_source_notebook_api.py` (ordinal keys, zero-cell cold-cache confirmation and manifest-less legacy scope), `test_evidence_backup_restore.py`/`test_backup_postgres.py` and `test_trash.py`; e2e DOM/ARIA/storage/artifact marker scans and no `/blobs/{sha}` fetch for source kinds. Honest limits carried into enablement review: worker isolation is process-grade only (no kernel network deny; POSIX rlimits Linux CI only, Windows/macOS not claimed), whole-file notebook upload retains outputs/attachments in blob/backups by design with no local stripping, PG twins remain CI-only, AST outline UI is trimmed, and no execution/Desktop/MCP/repo/git/notebook-outputs/relinking is claimed. Staged enablement (§10): (1) all lanes merged with flags false — done; (2) this evidence record plus owner re-sign — owner sign-off **pending**; (3) enable `SA_SOURCE_CODE_ENABLED=true` for a stage, verify gates, then `SA_SOURCE_NOTEBOOK_ENABLED=true`; rollback disables flags, downgrades UI, then runs `alembic downgrade 0050_operation_ledger_expires_at` (lossy; back up first). The owner's name/date and approval reference are intentionally left unrecorded until the owner signs; enablement must not proceed on this agent record alone.

**Next programme (90–101; 90-A/90-B/90-E + 92-A/92-G landed 2026-11-10):** the November 2026
competitive-gap round — shared kernels (90), reading loop (91), capture
everywhere (92), lecture room (93), voice/audio (94), visual recall (95), exam
room (96), problem desk (97), studio (98), study brain (99), sync (100),
distribution/activation (101). The round was independently reviewed and revised on
2026-11-10 (family alignment, technical feasibility, product/UX); the review
reports are held with the maintenance notes.
The programme has an explicit go: slices 90-A (capture intake kernel + camera inbox), 90-B (document anchors + text highlights), 90-E (offline journal) 92-G (secure-context report + TLS guide) 92-A (PWA shell + mobile navigation) 99-A (study pace settings) and 99-B (review filters/preview/cap) and 99-C (adaptive weekly plan), 99-D (retention/workload), the diagram-label first cut of 95, the bank-paper first cut of 96 and the verified Problem Desk first cut of 97 and the Studio artifact first cut of 98 and the artifact registry/narrated-topic first cut of 90-D and the media-player first cut of 90-C and lecture recording (93-A), timestamped STT/text-only purge (93-B/F), lecture moments (93-D) and transcript editing/deep links (93-C) are implemented; 90-C/D and the rest of 91–101 remain proposed.

**Persona media uploads (backend, 2026-12-15):** persona avatars and tag
logos can be uploaded through the server-mediated multipart endpoint instead
of inline base64 only. The backend validates/re-encodes/strips metadata under
the contract caps (avatar ≤512 px/96 KiB decoded, tag ≤128 px/32 KiB, aggregate
≤350 KiB, raw upload ≤5 MiB), stores owner-scoped content-addressed canonical
bytes plus bounded thumbnails in `ai_persona_media_assets` (migration
`0046_persona_media_assets`), serves them through authenticated immutable-cache
GET routes with hidden-404 cross-user scope, carries asset references through
persona create/update/admin draft/publish/duplicate flows and list/bootstrap
thumbnail URLs, and reclaims unreferenced assets on replace/delete/archive/
draft-discard/profile-account erasure, plus post-rollback blob cleanup and a
7-day unreferenced-asset boot sweep; media GETs are profile-binding exempt for
GET/HEAD only (upload writes stay bound/shell-gated) and admins share
draft-only asset visibility while non-admins keep hidden 404s.
`ai.personas_media_upload_enabled` defaults true and is the operator rollback
switch; existing `data_url` rows and writes keep working. The frontend uses
`@neuronection/assistant-ui` 0.99.3 async upload pickers
(drag/drop/paste/crop/remove/progress), maps contract asset references through
lists/picker/editor/detail and falls back to local `data_url` encoding only
when uploads are unavailable/disabled (validation/permission/rate-limit/server
errors surface); the single-page editor adds the identity block with immutable
key/ID, read-only model info, **Compare revision** inline diff, compact
expandable summary rows with scroll/hashchange section deep links, schema-v1
persona-pack **Preview JSON** with Copy, and a sticky footer with
reset/conflict/saved states.

**Language coverage & AI output language (COMPLETE first wave
2026-11-24; family adoption 2026-12-01):** the shell, settings and onboarding
share one `localeOptions`-driven picker; `zh-Hans` shows 🇨🇳 简体中文 /
Chinese (Simplified); first visit resolves `navigator.languages` in preference
order, per candidate through case-insensitive BCP-47 truncation then H14
Chinese routing (TW/HK/MO/Hant/CN/SG → `zh-Hans`), and an explicit saved choice
always wins.
Slice 0 fixed #29 — the diversified second round dedupes opaque
chunk-id strings, fixtures use canonical dashed UUIDs, and FTS ids round-trip
through `uuid.UUID`. Slice A shipped the gateway output-language policy:
generated prose follows the material/request language, explicit targets win,
structured identifiers/code/LaTeX stay canonical, OCR/STT/TTS are exempt, and
Auto is the default. Slice B shipped `profiles.preferences.ai_language` with
Settings → Tools → Language, a General summary link, and one shared transient
content-language control in the quiz, exercise, flashcard, compose and note
dialogs (`output_language`, profile default / forced Auto / fixed tag);
composed materials persist the language and `{language, source}` provenance.
`app.language` (interface) and `tools.language` (generated content) are aligned
domains. `/profiles/preferences` requires a valid bound profile. Gates:
backend 2776 passed; frontend 1732 passed, lint/typecheck/build/bundle/i18n
green. **C1 is shipped**: Spanish, French and Simplified Chinese are the fourth,
fifth and sixth interface locales (en/el/de/es/fr/zh-Hans); `pnpm i18n` is a
CI/`verify` gate, `check-zh-hans.mjs` is the H3-substitute gate, and every
reviewed catalog is complete. `missingRatio` is CLDR-complete: French needs
`_one`/`_many`/`_other`, zh-Hans needs `_other` only, so an absent `_one` is
not a gap. C2 shipped:
notification titles, job status/type labels, task descriptions, solve step
kinds and calendar statuses are localized from stable codes (alert bodies, job
stages and API details stay English). Repair rounds repeat the language
directive; streaming passes the selection explicitly; 422 responses no longer
echo input. **Per-course content language shipped:** each course stores an optional content language
(`NULL` inherit, `auto` force automatic, or a base tag) in `courses.language`
(migration 0036), resolved between the per-generation override and the profile
default, editable in Course → Settings → General and carried by
`sa-course/v2`. **Default content language seed shipped:** `SA_DEFAULT_CONTENT_LANGUAGE` seeds new
profiles' `ai_language` (kit provisioning, POST /profiles, re-provisioning);
existing profiles are untouched and desktop ignores it. **Document translation shipped (v1,
materials):** an explicit "Translate document" action writes a new extraction
version with `translated_from` provenance, `needs_review`, and the original
kept in history; no hidden translation. **Per-language prompt profiles shipped:** per-language prompt
profiles (de/el/es/fr/zh) add a mathematics glossary, register, prose number/date and
script conventions to fixed-language output only. Audit hardening closed
cross-profile generation reads, seeded the kit user-creation path, restricted
search to the current extraction, added translation integrity guards, and
completed the review loop with an explicit "Mark reviewed" action. The per-action
divergence matrix is intentionally not built: it is conditional on observed
per-action divergence, which has no evidence, and the first wave explicitly
rejected the matrix.
Review hardening (`7a1aa88`, `ebd512b`) fixed desktop headerless preferences,
422 override validation, fixed-language audit, content-first chat/editor
policy, marker-free injection, profile defaults for flashcards/exercises/
composed notes, async compose source attribution, and the missing Settings
language-tab label. See
`docs/dev/ai.md` for the policy.

**Onboarding setup polish (2026-11-13, COMPLETE as-built):**
assistant-ui `0.87.0` ships `ProviderSetupForm.hideName` and
`ProviderSetupManualTile.icon`; the wizard is deployment-aware, the
data-location editor is desktop-only/read-only by default with a
non-registering native folder bridge, and onboarding now uses the same
`ProviderSetupConnect` grid/form as Settings (including the Local engines tile
and removal of the legacy `useProviderCreate` path); the defaults step now uses
the same library `TaskAssignmentPicker` as Settings and auto-fills missing
capabilities. Gates: frontend 235 files / 1692 tests, build + bundle budget
green (244.2 kB entry / 793.1 kB initial); `pnpm e2e` 12/12; the wave is a maintenance record.

**Family object storage — reference adoption (2026-11-13):**
study vendors the family `object-storage/1.1` contract
(`backend/app/storage/object_storage.py` + fixtures) and `BlobStore` becomes a
thin wrapper over its `ObjectStore`: the legacy `<aa>/<bb>/<sha>` layout,
`put/get/has/known_shas` and desktop data directories are unchanged; writes
are atomic, and `stream`/`materialize`/`delete` replace durable path use. All
direct `blobs_dir` seams are re-seamed (sources, course export/import/
duplicate, scan scheduler, lecture purge, `/api/v1/blobs/{sha}` streaming),
`SA_*` storage settings bootstrap and health-probe `app.state.objects`, and the
web image installs the optional `object-storage-s3` extra. Backup, restore,
reset and boot recovery are explicitly desktop/local-only (409 under an object
backend); cloud durability is provider-native and the compose backup sidecar
stops tarring `/data` under a cloud profile. Desktop stays local-only. The
storage row is on `/api/v1/health` (backend, `ok`/`degraded`/`unavailable`,
cached for 30 s; degrade-open on a transient provider failure, 503 only when
required or sustained) and boot logs one redacted storage line. AWS and Azure
deployment profiles and the manual `Cloud storage smoke` workflow are wired;
normal PRs stay local-only. Tests:
contract fixture wall + local conformance, legacy-tree migration, desktop-only
guard regressions, boot-log/health-probe cases, and env-gated MinIO/S3,
AWS S3 and Azure round-trips. Details:
`docs/dev/storage.md`. Career and health adopt the contract in their own
phases.

**Storage status operator card (2026-11-15):** admins get a
read-only Settings → Developer → **Storage** section backed by
`GET /api/v1/admin/storage/status` (403 for non-admins, desktop hidden). It
shows backend, bucket/container, prefix, region/endpoint host, SSE, cap,
presign TTL and the cached live health row; **Test connection** forces a fresh
probe. No credential form, provider tile or backend switch — a switch remains
`migrate_objects.py`. The response carries no credentials, connection strings,
presigned URLs or full endpoint URL. The family `app.storage` settings-map domain
(scope `instance (admin)`, secrets `none`) is declared and vendored. Details:
`docs/dev/storage.md`; tests: `test_storage_status.py`,
`StorageStatusCard.test.tsx`, settings-map conformance.

**Current round:** v0.13 release execution (2026-11-07 →
2026-11-10) — the audit's S1/S2 hardening, the one-commit history
rewrite at the `v0.12.1` boundary, the family-contract rename, and
the **pre-0.13 datastore quarantine**: on first launch the old SQLite
database, checkpointer, blobs and old backups move to
`previous-datastore-<timestamp>/` with a one-time notice before onboarding —
nothing is deleted; PostgreSQL volumes are preflighted and refused with volume
guidance. `0.13.0-rc.6` is published (prerelease); the website version feed is
live (beta `0.13.0-rc.6`). The calendar `KEEP_REMOTE`/revoke readiness findings
are fixed; `0.13.0` is prepared and tagged locally and the public-release gate
is clean. Pushing, CI on the tagged SHA and the remaining soak checks are the
only promotion steps. Release notes carry the deliberate schema break.

**Recent round:** chat service split (2026-10-24,
COMPLETE) — the 1,649-line `services/platform/chat.py` became the
`services/platform/chat/` package (`service` / `turn_context` / `tools` /
`errors`), coverage-first with a no-facade hard cut; the deferred-register
item 13 is closed.

**Previous round:** 87 product gap closure (2026-10-22, COMPLETE) — watched
import inbox, course duplication, item-analysis + export, quiz kinds through
the exercise engines, whiteboard preprocessing and the residual polish batch.

**Previous round:** 86 modular source providers & connected accounts
(2026-10-22, COMPLETE) — one SourceAdapter seam for WebDAV/Nextcloud, Google
Drive, Dropbox, OneDrive, Zotero and AnkiConnect, an OAuth2 loopback/PKCE
auth layer over keyring-sealed tokens, provider catalog data (zero migration
per provider), and RSS media enclosures into the transcribe path.

**Recent rounds (one line each; as-builts in [dev/history.md](dev/history.md)):**
- **AI-config and instance-persona step-up (2026-12-14):** the auth-kit pin moves to v0.9.0 (`aa2922c`) and study gates its two remaining configuration surfaces with the kit's closed actions: every admin mutation mapped to `ai.tasks` (providers/models/task assignments/defaults/budgets) asks for `ai_config`, and every `/api/v1/admin/personas` mutation asks for `persona_admin`. Proofs are family- and action-bound; authorization and hidden-404 resolution still run first, so non-admins get the ordinary refusal. `ai.tasks` and `tools.personas` flip to `mode: mechanism` in the vendored contract, proven by `backend/tests/test_step_up_admin_surfaces.py`; personal persona routes and web-search providers stay un-gated.
- **exam paper determinism (2026-11-24):** `exam_room.assemble_paper` now reads its candidate pool in the bank's `created_at` order (the order the question list, answer key and course export already use) instead of an unordered query, so a blueprint seed reproduces the same paper regardless of physical row order or dialect; the determinism test's "custom seed always reorders the draw" assertion became a five-seed distinctness check (it held only ~99.2% of the time with a bank the size of the paper) and a new test pins the row-order independence.

- **revoked account rows use the library flag — Phase 4 follow-up (2026-11-13):** `@neuronection/assistant-ui` is pinned at `^0.88.0`. Settings → Account passes `revoked: Boolean(session.revoked_at)` per `AccountSessionList` row, drops the app-side "Signed out" chip and sets `labels.revoked` from `settings.account.sessionRevoked`; the library paints its own badge and withholds the revoke action on those rows, so a signed-out session is content, not a no-op button. Active rows keep the confirmation, current-session warning and per-row busy state; a successful revoke returns focus to the sessions heading and the result line is a `role="status"`. Tests `AccountCard.test.tsx`: revoked row badge without an action, active-row confirm/revoke, busy row, focus/announcement after a revoke, current marker and listing/revoke errors.
- **onboarding setup polish (2026-11-13):** `@neuronection/assistant-ui@0.87.0` adds `hideName` + manual-tile `icon`; the wizard is deployment-aware (no working-directory step/copy on server identity), the data-location editor is read-only with an explicit desktop OS picker, and onboarding/Settings share one `ProviderSetupConnect` grid + form with a Local engines tile. Legacy `useProviderCreate`/`ProviderCreateFields` deleted; provider setup now binds curated defaults and the defaults step reuses the library `TaskAssignmentPicker` with auto-fill; recorded; frontend 235 files / 1692 tests + build green.
- **e2e boot harness repaired (2026-11-13):** the harness applies the Alembic chain before `create_app` and pins `app_env=test`, so the boot spec no longer fails on a missing `task_assignments` table or production key pins; all 12 Playwright specs pass.
- **responsive app chrome + mobile More sheet (2026-11-13):** the assistant-ui prebuilt CSS is imported into an `assistant-ui` cascade layer so app `md:*` utilities win — the sidebar is visible at ≥48rem and the bottom bar is hidden there, while compact views keep the bottom bar; the More sheet is portaled above overlays, closes on outside pointerdown/Escape/route change, and exposes `aria-haspopup`/`aria-controls`; `MobileBottomBar.test.tsx` covers the close paths.
- **onboarding welcome title + language flags (2026-11-13):** the wizard's dynamic `onboarding.<step>Title` lookup now has its missing `welcomeTitle` entry in en/el/de (the step previously rendered the raw key), and the shared `LanguagePicker` prefixes each endonym with the assistant-ui language catalog's country flag. `i18n-audit.test.ts` now covers the `onboarding` surface; `OnboardingWizard.test.tsx` and `GeneralTab.test.tsx` assert the translated heading and the Greek flag.
- **account session list adoption — Phase 4 (2026-11-13):** `@neuronection/assistant-ui` is pinned at `^0.86.0` and Settings → Account renders its sessions through the library `AccountSessionList` (new `components/ui/account-session-list` shim). The local `SessionRow`/`<li>` markup is deleted; the card keeps the query loading/error branches, the confirm-before-revoke flow (including the current-session sign-out warning) and the password/account-deletion forms untouched. Rows carry the signed-in/expiry lines from `formatDateTime`, the library current-session badge, a "Signed out" chip for revoked sessions, and a per-row `revoking` busy state (`settings.account.revoking`) that only disables the in-flight row. Tests `AccountCard.test.tsx` cover the marker/revoked state, confirmation, decline, current-session sign-out, the busy row, and listing/revoke errors.
- **family auth-kit 0.6.0 adoption — Phase 2B (2026-11-12):** `app/core/secrets.py` is a thin adapter over `nx_auth.secrets` (service `StudyAssistant`, sealed `secrets.json`, keyring → file, round-trip probe, fail-closed writes) and capture device tokens use `nx_auth.opaque` `mint`/`verify` with the unchanged URL-safe plaintext + SHA-256 digest-only lookup. No schema or API change; tests `test_secrets.py`, `test_deployment_modes.py`, `test_secrets_unavailable.py`, `test_capture_api.py`.
- **library command surfaces + dictation gate — Phases 2–4 (2026-11-12):** `@neuronection/assistant-ui` is pinned at `^0.85.0`. The `?` sheet is one library `Modal` composing `ShortcutList` + the `CommandList` feature map, and the global palette wraps the library `CommandPalette`; the app keeps the catalog, async `?`-prefixed content search, recents/course-tree ordering, quick capture/import and every action. The chat composer's unassigned speech-to-text state renders the library `DictationUnavailable` with the settings action. New `components/ui` shims: `command-list`, `command-palette`, `shortcut-list`; `dictation` exports `DictationUnavailable`. `?` open and the typing guard are AppShell tests; Escape/backdrop close, focus return and `tabBehavior="focus"` are locked by `ShortcutsDialog.test.tsx`; Ctrl/Cmd+K, async results, recents and selection by `CommandPalette.test.tsx`; primary/fallback/default/unknown and loading/error gating by `StudyChatPanel.dictation.test.tsx`. Residual: command-list rows are flat (the old tree indent is gone; breadcrumb hints remain), the content-search hint renders as a trailing disabled guidance row instead of a strip above the list, and async note creation keeps the palette open by suppressing the library's close-after-select.
- **bounded live indexing progress + read-only parity (2026-11-05):** migration `0019_job_progress_detail` adds nullable `jobs.progress_detail`; vector handlers fold one bounded counters document into the existing per-document progress UPDATE (phase, exact scan-start `total_documents`, cumulative/estimated chunks, embedded/skipped/failed documents and chunks, local-tokenizer tokens, embed calls, exactness, done), never a second write and never ids/text. Limited passes carry `progress_carry`; a retry seeds the continuation from the stored detail, and the detail is pruned when the final `result` commits (the result stays authoritative). The run read DTO/API exposes optional `progress_detail` additively and keeps the token-aware/tokenizer/chunk label (now with `source`); Settings → Indexing and the read-only observation run drawer render accessibly labelled bars/counters with estimated/approximate markers and no action controls. Tests: `test_live_progress.py`, updated contract/read/API/migration/lifecycle walls and PG twin, `RetrievalStatusCard`/`RetrievalObservationPanel`; T5d handoff in [dev/retrieval-ops.md](dev/retrieval-ops.md).
- **token-aware writes + v2 cutover (2026-11-05):** `services/retrieval/chunk_profile.py` resolves one effective tokenizer/chunk pair (explicit admin pair → curated OpenAI exact `cl100k_base` → labelled heuristic) plus separate per-item/per-request limits; `build_space` persists the pair, forces `chunker_version='2'`, computes `space_key_v2`, and leaves v1 builds on the character path. `pipelines/chunking.py` adds `chunk_tokens` (`encode_with_offsets`, exact char/token offsets, token overlap, `max_chars` ceiling, typed `input_too_long`) while `chunk_markdown` is unchanged; ingest, trash restore, material edits and course import use the active v2 profile via `chunk_texts_for_space`. `StudyVectorStore.store_specs` writes token-window records with the vendored `IndexRecord` token fields, reindex skips unchanged windows and batches by item count and token sum, and migration `0018_vector_record_token_windows` lets one source chunk own several windows while legacy rows stay one/NULL. A v2 space builds beside v1, backfills, passes coverage/quality, activates with the retired stored key, and retains v1; read DTOs/API expose `token_aware`/tokenizer/chunk. Progress detail/UI/rollout remain T5c. Tests: `test_token_chunking.py`, `test_token_writes.py`, `test_token_chunk_sites.py`, updated identity/lifecycle/token-migration walls; T5c handoff in [dev/retrieval-ops.md](dev/retrieval-ops.md).
- **stored space key + tokenizer/chunk schema (2026-11-05):** migrations `0016_vector_space_stored_key` (non-null `vector_spaces.space_key`, every existing row stamped once from the frozen v1 pre-image) and `0017_vector_token_schema` (nullable tokenizer/chunk identity on spaces, nullable token offsets on records, with all-or-none/kind/provenance/bounds/`chunker_version='2'`/ordered-token CHECKs; 0017 downgrade keeps the stored key). `ContentSpace`, `space_key_for`, build idempotency, activation/`previous_space_key`, status/DTO reads and `load_store` return the stored key; new spaces persist the v1 key, and a direct insert carrying tokenizer columns resolves the v2 key (T5b2) while a half pair is refused. Character chunking, token counts and writes are unchanged. Tests: `test_vector_space_identity.py`, `test_vector_space_token_migration.py`, updated lifecycle/PG migration twins; T5b2 handoff in [dev/retrieval-ops.md](dev/retrieval-ops.md).
- **offline tokenizer + real token accounting (2026-11-04):** the family tokenizer/chunk contract and the token-aware vector/retrieval DTOs are vendored byte-identically (dev ledgers record study); `app/ai/tokenizers/` ships the bundled, checksum-verified offline `cl100k_base` encoding (direct `tiktoken.Encoding`, bounded LRU, `count`/`encode`/`decode`/offsets, no network/`tiktoken_ext`/SentencePiece) and the labelled heuristic fallback. One `accounting.py` seam resolves the effective tokenizer for the assigned embedding model (curated OpenAI → exact cl100k; everything else → visible `exact=False`, no model-name guessing) and replaces every `len//4` estimate in ingest, trash restore, material edit/course import, chat trace/interactions, tutor/quiz help, note actions and the gateway ledger. `Chunk.token_count` counts the existing character chunks; token-aware chunk writes, token offsets/columns, `space_key` v2, cutover and progress details/UI are explicitly T5b/T5c. Tests: `test_tokenizer_service.py`, `test_tokenizer_contract.py`, `test_token_accounting.py`, updated vector/retrieval contract walls and `test_budgets.py`; handoff in [dev/retrieval-ops.md](dev/retrieval-ops.md).
- **retrieval observation inside Tools → Indexing (2026-11-04):** the admin-only `Retrieval observation` card sits inside the existing `indexing` section (`?tab=tools&section=indexing`) and adds URL-synced sub-sections (`&obs=overview|spaces|runs|quality|query-health|failures|usage`) over the shipped read DTOs — no new settings domain, no second audit stack and no performance ledger. Run, space and quality detail drawers use the pinned `detail=<id>` convention (`space:`/`quality:` prefixes distinguish the non-run drawers, matching the alerts' run-id links). Failures are grouped client-side from the structured run/space/gate/query-health facts (reason codes only; run errors and raw document/query text are never rendered). The observation card is strictly read-only: reindex/cutover/maintenance/compare/cancel/retry stay in the Tools controls above, with links between the two surfaces. Windowed `query-health`/`usage` reads and no backend change. Tests: `RetrievalObservationPanel.test.tsx` (cold/degraded, section URL state, run/space/quality drawers, failures, usage gaps, read-only source guard) and the updated `IndexingSection.test.tsx`/i18n wall. Q5 (family closeout) remains.
- **retrieval alerts, generation tagging & canonical adoption (2026-11-04):** migration `0015_retrieval_alerts` adds the `ai_interactions` metadata/schema-version seam and the boot-seeded deduped notification store; `services/retrieval/alerts.py` evaluates all ten contract kinds on the existing scheduler seam with dedup/recovery, bounded admin fanout, daily caps, structured no-text payloads and real Tools → Indexing manage URLs (`budget_exhausted` reports the honest no-token-budget gap); the quality gate now emits on the real below-floor compare and recovers on a pass; `GET /notifications` renders alerts in the existing bell and `GET /admin/retrieval/usage` reports calls/tokens by day/space/kind without prompt text. The `/dev` settings map marks study `tools.retrieval` aligned and the ledger records study, leaving `adoption:study-main` as the only parity blocker. Q3c3b (Retrieval observation) and Q5 remain.
- **golden-query quality compare & gate (2026-11-04):**
  `services/retrieval/quality.py` loads versioned admin golden sets, runs the
  bounded recall/precision@k compare through the real backend on the active
  and candidate space, records per-query misses and a bad-match detail
  (chunk/document ids, view, distance/score — never text) and returns the
  family `QualityCompareDTO`. `POST /admin/retrieval/quality/compare` persists
  the result on a `VECTOR_CUTOVER` job result (idempotent replay, no second
  ledger) and `GET /quality` reads the newest evidence honestly
  (`no_golden_set`/`not_sampled`/`sampled`/`stale_compare`). Activation and
  both cutover paths now require physical health + coverage + quality; a
  missing/blocked set or a below-floor compare is a structured refusal with
  persisted `quality`/`activation_gate` evidence, and the
  `quality=not_sampled` success path is gone. The Tools → Indexing card shows
  set/version, scores vs floor, pass/fail, the gate state, a compare action and
  a bad-match drawer. `services/retrieval/parity.py` + its test run the
  cross-repo career/study parity wall and record the sha/sync-gate status,
  without claiming the family `--strict` gate while the canonical ledger and
  settings map still list study as pending. Alerts, generation tagging and the
  canonical sync landed in Q3c3a.
- **vector space lifecycle & cutover (2026-11-04):**
  `services/retrieval/lifecycle.py` builds a real `building` space (metadata
  + `vec_<8hex>` provisioning), backfills it through the ordinary writer,
  activates on physical health + coverage (retiring the previous row),
  retires/drops with typed confirmation and grace, and `VECTOR_CUTOVER` is
  a real handler. Migration `0014` adds the space-local `vector_records.chunk_id`
  handle so two spaces coexist; search/rollups/query health follow the active
  real space id and `chunk_vecs` remains the compatibility store until the
  legacy space is dropped. Quality compare/gate landed in Q3c2b2.
- **vector backend & provisioning (2026-11-04):** the family
  `VectorBackend` protocol is real over the metadata layer (pgvector/HNSW,
  sqlite-vec vec0 + rowid map, linear fallback), migration `0013` moves the
  `content` space onto `vec_dfbcce9b` while `chunk_vecs` stays the
  dual-written fallback, and search routes through the backend with
  pre-ANN scope. Space lifecycle/cutover/quality remain Q3c2b.
- **update checks → family version API (2026-10-30):** `/api/v1/instance/update-check`
  migrated onto the synced `version_check.py` family contract —
  semver + channel law against neuronection.com, same response
  shape, fixture wall in `tests/test_version_check_contract.py`; the banner
  became a discreet sidebar-footer badge (dot + popover).
- **provider-settings family adoption (2026-10-26):** Settings → Tools → Web
  search re-rendered through the assistant-ui `web-search-providers` family
  (^0.74.0) in the AI-providers pattern — ProviderCards with the `⋯`
  management menu, add = tiles → settings-form wizard in a modal with
  auto-seeded connection names, minimal main form (key/core base URL only)
  with name, endpoint overrides and timeout/result tuning under **Advanced**
  (`timeout_ms` now accepted on the search-provider input; overrides persist
  only when they deviate from the catalog default); edit dialog with
  clear-stored-key. AI providers already render the family assembly;
  translation providers don't exist in study — nothing to adopt there.
- **Chat service split (2026-10-24, COMPLETE):**
  `platform/chat.py` split into the `chat/` package (CRUD + orchestration,
  turn-context assembly, tools seam, shared error) as a pure move — coverage
  tranche first, the engine-only helpers homed in `ai/graphs/chat_turn.py`,
  proposal glue kept thin over `proposal_actions.py`; empty regenerated-OpenAPI
  diff and test-count invariance are the proofs (register item 13 closed).
- **87 — product gap closure (2026-10-22, COMPLETE):** the import inbox joins the
  `ScanScheduler`; `POST /courses/{id}/duplicate` clones through the bundle
  serializer; Scores gains item analysis + CSV/JSON export; quiz kinds
  matching/ordering/cloze/essay reuse the exercise engines;
  OpenCV whiteboard preprocessing at the OCR seam; mistake node links,
  update banner and the catalog-truth re-scopes.
- **86 — modular source providers & connected accounts (2026-10-22, COMPLETE):**
  one SourceAdapter family (`providers.json` catalog + WebDAV/Nextcloud, Google
  Drive, Dropbox, OneDrive, Zotero, AnkiConnect adapters + a shared reconcile
  engine), OAuth2 loopback/PKCE with keyring-sealed tokens,
  WebDAV backup destination, and RSS media enclosures into `transcribe`.
- **85 — academic ingest integrations (2026-10-22, COMPLETE):** arXiv/OpenAlex/
  Crossref discovery, typed citation metadata + `.bib`/`.ris` import/export +
  cite chips, `.ics` planner import with exam-date confirmation, and a
  markdown-vault notes preset with wikilinks.
- **84 — structure, test gates & eval corpus (2026-10-22, COMPLETE):**
  `NodeWorkspace` became a tab host (3,395 → 383 lines), planner/node/genesis
  and course-bundle routers split with an empty OpenAPI diff, and the golden
  OCR eval gate + report-only coverage + discovery/extensions e2e landed
- **83 — ledger & docs truth (2026-10-22, COMPLETE):** this page split into
  the lean index plus `docs/dev/history.md` with an auto-derived version
  header; the data-model and SDK-reference contradictions were
  fixed, seven stale plan headers flipped, handoffs archived, and the
  deferred-follow-ups register seeded.
- **82 — no-legacy code & typed contracts (2026-10-21, COMPLETE):** both
  library forks deleted, generated-types-only wire contracts, the StrEnum
  vocabulary sweep (`JobType.COMPOSE`), and legacy residue removal; residual:
  the study `ProposalCard` swap waits on the library release.
- **81 — schema baseline & hardening (2026-10-21, COMPLETE):** one squashed
  `0001_baseline` migration (65 tables), DB-enforced contracts, UUID identity,
  payload law, and scope/lifecycle law.

## Module status

Rows marked `in progress` / `blocked` carry a grep-verified remainder; anything
a completed round leaves behind is registered in the family plans README's
deferred-follow-ups register.

| Module | Status | Notes |
|---|---|---|
| **Brand assets (approved kit)** | done | Public brand exposure uses the approved matte 3D PNG renders and raster derivatives only; no SVG logo or favicon files ship in `assets/` or `frontend/public/` (SVG sources stay in the private dev kit). Canonical `assets/` files are byte-identical copies of the approved Neuronection study-assistant kit (`icon-512.png`, `study-1280.png`, `icon-32.png`, `icon-16.png`, `favicon.ico`, `apple-touch-icon.png`) plus deterministic `icon-192.png` (LANCZOS from the approved 512). `scripts/sync-brand.sh` copies the runtime rasters to `frontend/public/` and derives PWA icons through `scripts/gen-brand-pwa.py` (Pillow; `icon-192.png` LANCZOS, opaque `#172f44` maskable `icon-maskable-512.png` with the mark at 0.64); `--check` verifies without rewriting. `index.html`/manifest use the approved study teal `#2f8d84` theme (navy `#172f44` background) and link the PNG favicons, ICO and apple-touch icons. Tests: `brand-assets.test.ts` |
| **Capture intake kernel** | in progress | `capture_staging` + `capture_tokens` (migration 0020), `services/capture/` (`CaptureSource` registry, staging/commit/discard/TTL sweep, hashed device credentials) and `/api/v1/capture` stage/list/commit/discard. Commit delegates to `MaterialsService.upload` (same dedupe/ingest), expiry is status-only (no blob delete), `client_op_id` is idempotent. UI: **Take photo…** in the New menu + Capture inbox on Library and the course Materials tab. Remaining slices: anchors (B), media player (C), artifacts (D), offline journal (E). Tests: `test_capture_api.py`, `CaptureInboxDialog.test.tsx` |
| **Lecture study action (first cut)** | in progress | Media player **Study this lecture** opens the existing compose builder with the lecture material pinned and a timestamp-preserving instruction; output uses the normal compose material/artifact path. Not yet: summary/key-points/cards/quiz one-click presets, coverage accounting, one-live-artifact per lecture. Tests: frontend wiring; existing compose tests cover generation |
| **Lecture STT + text-only purge (first cut)** | in progress | `lecture_transcribe` job (migration 0032) transcribes the finalized material once; OpenAI verbose-JSON segments become timestamped `media_segments`, fallback sentence windows are used otherwise, and a derived extraction is indexed. No STT model leaves audio ready with an error. `text_only` sessions get `audio_expires_at` provenance and are lazily purged after 7 days only when a transcript exists and no other material/drawing/capture references the blob; audio is hidden and transcript remains. Tests: `test_lecture_transcribe.py`, purge case in `test_lectures.py` |
| **Lecture recording session (first cut)** | in progress | `lecture_sessions` + `lecture_chunks` (migration 0031): consent/retention/status, ordered sha-checked chunk PUT (idempotent, gap check, part/size quota), pause/resume/rename/cancel, finalize concatenates parts into an audio material and queues ingest; Materials → New → **Record lecture** dialog with MediaRecorder, live chunk upload, timer and material link. Not yet: crash journal/resume prompt, WebM/MP4 container-box concat validation, text-only purge, live transcription and background/lock-screen handling. Tests: `test_lectures.py`, `LectureRecorderDialog.test.tsx` |
| **Transcript editing + deep links (first cut)** | in progress | Segment edits rebuild a new `media_transcript` extraction from ordered segments and enqueue postprocess for re-chunk/re-embed; explicit rebuild endpoint; inline transcript editing, speaker edit API and `?t=` deep links in the media player. Merge/split and speaker editing are live; transcript-span search jump remains. Tests: `test_media.py`, `MediaPlayer.test.tsx` |
| **Lecture moment actions (residual)** | done | A saved moment exposes **Make card** (basic card from quote/note), **Quote into note** (course-level note with the quote and note) and **Add to plan** (today’s study item), all reusing the existing card/note/planning APIs. Tests: `MediaPlayer.test.tsx` |
| **Lecture moments (first cut)** | in progress | Reuses `document_anchors` `time_range` payload: the media player marks the current timestamp (±10 s window) with an optional note and active transcript quote, lists/seeks/deletes moments. No schema change. Not yet: lecture session recording/chunk uploads (93-A), incremental STT (93-B), full transcript editing (93-C), card/quote/plan actions and recording consent/retention (93-F). Tests: `MediaPlayer.test.tsx` moment case; backend anchor validation already covered |
| **Media player + transcript timeline (first cut)** | in progress | `media_segments` (migration 0030) with ordered start/end/text/speaker/confidence/source; `services/media/` segment seed/update/add + `SpeechPipeline` gateway wrapper + `MediaRef`; `GET /materials/{id}/media`, segment create/patch/delete; extraction fallback seeds one full-duration segment. UI: audio/video material player with transcript search, timestamp seek, active row and speed. Not yet: timestamped incremental STT, merge/split, extraction re-chunk/re-embed on edit, global/background player. Tests: `test_media.py`, `MediaPlayer.test.tsx` |
| **Voice & audio settings (first cut)** | in progress | Settings → General **Voice & audio** card reads task assignments for STT/TTS, shows assigned model or device-voice fallback, browser speech synthesis and microphone availability, and links to AI task assignments. The chat mic is replaced by an unavailable note with an assignment button when no STT model is assigned. Not yet: a true input-device picker and recording retention controls; **Test voice**, a persisted browser-voice picker, speaking speed and an audio-input hint landed. Tests: `VoiceAudioCard.test.tsx` |
| **Frontend performance budget (first cut)** | in progress | Every page route is `React.lazy` (Home included); the shell, chat dock, palette and audio provider stay eager. German/Greek dictionaries load on demand. `frontend/scripts/check-bundle-budget.mjs` (CI + release) enforces entry ≤300 kB gzip, initial JS ≤900 kB gzip and nine named route chunks; budgets and chunk prefixes live in `frontend/bundle-budget.json`, and the checker is the byte-identical vendored family canonical (Phase 5, re-vendored via the dev sync script). Entry 267.4 kB gzip; initial JS 898.1 kB gzip (lecture recorder lazy chunk 8.6 kB / 2.9 kB gzip keeps it under the 900 kB budget). Not yet: Lighthouse artifact, PDF/Pyodide on-demand audit, list virtualization and responsive thumbs. Tests: bundle script. |
| **Study coach strip (first cut)** | in progress | Home renders up to two deterministic next-step cards from existing overview, materials, exam, quiz and task state, in fixed priority order; each has one deep link and per-rule dismissal persisted in `sa-coach-dismissed`. Clicks/dismissals emit first-party `feature_opened`/`tip_dismissed`. No AI call or new data source. Feature map lives in the `?` shortcuts dialog with search, grouped verbs and deep links. One-time tips on Library, Review and Practice persist their dismissal. Not yet: palette `?` disambiguation and the broader empty-state sweep. Tests: `StudyCoachStrip.test.tsx`, `ShortcutsDialog.test.tsx`, `OneTimeTip.test.tsx` |
| **Activation counters (first cut)** | in progress | `activation_events` (migration 0034) with a closed event vocabulary and bounded props, profile-scoped; `/activation` record/summary/export/clear. `props` is a closed `ActivationStep`/`ActivationSurface` vocabulary, `schema_version: 1` and a bounded numeric `value` (unknown/extra keys and out-of-vocabulary values are 422; `ActivationProps` and `ActivationPropsIn` are parity-tested). Settings → General **Usage insights** shows counts, export JSON and clear with deployment-aware disclosure (instance database on web, this device on desktop; no third party). Instrumented solve completion, moment→card, onboarding completion, first review, first finished quiz and first capture, with a scope-keyed `sa-first-event.<scope>.<event>` dedupe and clear that also removes those client keys. Not yet: every feature-opened surface and update/device-linked events. Tests: `test_activation.py`, `UsageInsightsCard.test.tsx`, `activation-events.test.ts`, `activation-vocab.test.ts` |
| **Spoken tutor replies (first cut)** | in progress | Settings pref **Speak tutor replies aloud**; the newest completed assistant message auto-plays through the existing read-aloud engine, and starting dictation cancels it for barge-in. Full voice quiz-me, streamed sentence-level TTS and confidence confirmation remain. Tests: `ReadAloudButton.test.tsx` auto-play. |
| **Global audio player (first cut)** | in progress | One `AudioPlayerProvider` at AppShell owns a single `<audio>` element, exposes play/pause/seek/speed/stop, persists the track+position+speed per `(user, profile)`, and sets Media Session metadata. Audio material pages drive it; the fixed mini-player survives route changes. Video stays inline. Offline downloads use the authenticated `apiFetch` path into a scoped `sa-audio-offline-v1:<scope>` Cache Storage namespace; logout/session loss purges the scope and its persisted state, profile switch stops playback and releases in-memory object URLs but keeps explicit downloads, and the pre-scope global cache is deleted on first boot. Settings → Developer shows cache diagnostics/clear. Chapter markers and lock-screen controls on unsupported contexts remain. Tests: `AudioPlayerBar.test.tsx`, `audio-player.test.tsx`, `audio-offline.test.ts`, provider-backed `MediaPlayer.test.tsx` |
| **Daily audio brief (first cut)** | in progress | `profiles.preferences.daily_brief` (enabled/time/length) validated in the preferences API; `ScanScheduler` invokes `run_daily_briefs`, which creates one review-aware `audio_brief` per profile/day after the local time for the newest non-scratch course and skips duplicates/no-course. Home **Daily brief** card opens the ready material or creates today’s brief via the existing narration dialog. Not yet: notification delivery, study-state fingerprint, per-profile timezone. Tests: `test_daily_brief.py`, `DailyBriefCard.test.tsx` |
| **Artifact browser voice (first cut)** | in progress | Audio brief specs carry chapter titles/scripts; when no TTS model is assigned the artifact records `renderer=browser`, and the narration dialog plays the script/chapters through `speechSynthesis` with stop, device-voice badge and an honest unsupported state. Provider TTS/chunk cache, chapters for provider audio and the global player remain. Tests: `NarrateDialog.test.tsx`, `test_artifacts.py` |
| **Artifact registry + narrated topic (first cut)** | in progress | `artifacts` (migration 0029) stores typed `ArtifactSpec` rows with kind/status/spec version/output material/job/model/voice; `services/artifacts/` spec validation + renderer registry + `ARTIFACT_RENDER` job; audio renderer uses the TTS gateway and falls back to a browser-voice script material; `jobs.type` widened. API narrate/list/get/retry/delete; node Overview **Narrate this topic** dialog polls the render and opens the audio material. Not yet: review-aware selection (due/weak/plan), chapters/global player, daily brief, voice tutoring, artifact HTML renderers and migration of Studio/Exam onto the registry. Tests: `test_artifacts.py`, `NarrateDialog.test.tsx` |
| **Studio artifacts (first cut)** | in progress | `studio_artifacts` (migration 0028) stores a typed slide-deck/handout spec plus source and generated material links; deterministic heading→slide outline from extracted material text, 20-slide cap, 16:9 deck/A4 handout print CSS, generated markdown material in the library, list/open/delete and spec editing API. UI: `/studio`, sidebar/palette entry, create dialog, viewer and print. Not yet: research sessions/briefs (98-A/B/C), rich layout/reorder editor, templates, chart/image slots, bundle export. Tests: `test_studio.py`, `StudioPage.test.tsx` |
| **Problem Desk (first cut)** | in progress | Profile-scoped `solve_entries` (migration 0027) with typed `SolveResult`; deterministic SymPy solver for simplify/evaluate/solve (linear/quadratic)/differentiate/integrate/factor/expand, each step checked (equivalence, derivative, antiderivative, substitution) and dropped or withheld on failure. `/solve` API (create/history/get/delete/save-note/variants/check/recognize), scratchpad note save, deterministic three-variant practice with server-side checking; typed (MathLive), pasted and photo OCR inputs; `/solve` route, sidebar/Home/palette/mobile entry, Ctrl/Cmd+Enter. Not yet: hand-drawn input, crop rectangles, graphing/exploration panel, limits/systems, AI narration. Tests: `test_solve.py`, `SolvePage.test.tsx` |
| **Exam papers (first cut)** | in progress | Bank-assembled papers: `exam_papers` (migration 0026) points at an `activities` row (`type=exam`) whose copied questions are the immutable snapshot; `document` stores typed sections/marks/question ids. Deterministic seeded assembly (stable blueprint seed or custom seed, duplicate-stem skip, difficulty/type filters, marks-per-question invariant), grade bands, exam-mode run through the existing attempts engine (deadline, no hints, deferred feedback), marks report with per-section and per-concept lost marks, print paper/key through the existing print route. UI: Practice → **Exam papers** list + builder, Sit/Report/Print/Delete. Not yet: document-backed past papers + self-marking, predicted-grade calibration, forecast integration, full palette/flag review screen, bundle export. Tests: `test_exam_room.py`, `PapersPanel.test.tsx`, exam-deferred `QuizRunner` case |
| **Diagram-label questions (first cut)** | in progress | `ExerciseKind.DIAGRAM_LABEL` through the structural engine (migration 0025): payload validation (image sha, hotspot bounds, duplicate labels, label-bank completeness), deterministic label→hotspot grading, public widget without answer labels. UI: **Diagram question** authoring dialog (pick image material, drag regions, name them) and a tap-label→tap-region player with disabled/replay states. Not yet: image occlusion, AI label proposals, Anki IO import, quiz-surface support, `caq/qpkg` round-trip. Tests: `test_diagram_label.py`, `DiagramLabelInput.test.tsx` |
| **Adaptive weekly plan** | done | `services/study/adaptive_plan.py` + `/plan/week/preview`, `/plan/week/commit`, `/plan/capacity`; deterministic cross-course candidates (exam proximity, weak concepts, due cards, untouched topics, fairness), 7-day capacity/blackout/light-week, manual items fixed, generated block replaced on commit. Migration 0024 widens `plan_items.origin` with `generated`. UI: Home **Plan my week** dialog with per-day minutes/evidence/overflow and editable capacity. Tests: `test_adaptive_plan.py`, `WeekPlanDialog.test.tsx` |
| **Retention & workload analytics** | done | `GET /analytics/retention` (true recall overall + young/mature interval buckets, lapses, target) and `GET /analytics/workload` (30-day due series, new-card availability, peak). Scores → **Retention** tab with honest empty state and a lightweight bar chart. No schema change. Tests: `test_analytics_retention.py`, `RetentionTab.test.tsx` |
| **Review filters, preview & cap** | done | `review_filters` + `review_log.source` (migration 0023). `GET /review/due` accepts `filter_id`/`course_id`/`node_id`/`include_not_due`/`due_window_days`/`sort_order`/`limit`/`respect_caps` and returns `preview`/`capped`/`remaining_today`; `POST /review/preview/{card_id}` logs `cram_preview` without touching FSRS. UI: Due today / Ahead N days chips, saved filter select + save/delete, preview chip + **Reschedule as reviewed**, daily-cap banner. Tests: `test_review_api.py`, `ReviewPage.test.tsx` |
| **Study pace settings** | done | `fsrs_settings` + `course_fsrs_overrides` (migration 0022), `FsrsParams` in `scheduling/fsrs.py` (retention + max interval applied to every scheduling path), resolution course → profile → shipped defaults, and `/api/v1/study/fsrs` + `/api/v1/study/courses/{id}/fsrs` GET/PUT/DELETE. UI: Settings → General **Study pace** (Light/Standard/Intense presets, retention slider, advanced caps/leech/bury/load). Existing profiles keep the previous 90%/365-day behaviour until they opt in. Tests: `test_fsrs_settings.py`, `FsrsSettingsCard.test.tsx` |
| **PWA shell & mobile navigation** | done | `frontend/public/manifest.webmanifest` + 192/512/maskable icons, a hand-rolled `sw.js` (app-shell cache only; `/api` and `/ws` network-only; old caches dropped on activate) and `lib/pwa.ts` registration (**production + secure context only, inert in pywebview**). Settings → General → Connection gains an **Install app** action from `beforeinstallprompt`. Mobile: `MobileBottomBar` (**Home · Courses · Review · Capture · More**, due badge, More sheet with Tutor/Library/Scores/Settings/Search), `100dvh` + safe-area layout, desktop rail hidden below `md`; Capture enqueues via the offline journal and opens the Library inbox. Multi-page scans: >=2 staged photos show a reorder/rotate/remove filmstrip with **Combine into PDF** (`POST /capture/assemble`, PyMuPDF); the resulting PDF stages and commits like any upload. Offline review ratings reuse the same journal (`submitReview`/`drainReviewQueue`), replay with the original `reviewed_at`, and surface a **rating saved offline / Sync now** pill; the review API accepts `reviewed_at` within a 30-day, no-future window. Tests: `MobileBottomBar.test.tsx`, `pwa.test.ts`, `SecureConnectionCard.test.tsx`, `review-submit.test.ts`, `ReviewSyncNotice.test.tsx`, `ScanPages.test.tsx`, `test_capture_api.py` |
| **Secure-context report** | done | `frontend/src/lib/secure-context.ts` — one probe (`isSecureContext`/localhost, service worker, install prompt, share target/standalone, `getUserMedia`/`MediaRecorder`, notifications, desktop) and a Settings → General **Connection** card with green/amber status, four capability chips, a **Plain HTTP** explanation and a **Desktop app** state. `docs/dev/tls-and-secure-context.md` documents the bundled `nginx-TLS.conf`, Caddy and local-CA paths; `deployment.md` links it. Tests: `secure-context.test.ts`, `SecureConnectionCard.test.tsx` |
| **Offline journal** | done | `frontend/src/lib/offline/journal.ts` — one IndexedDB-backed queue (`ops`/`blobs`/lease) with an idempotent `client_op_id`, per-op retry/failure isolation, a cross-tab lease, and a session-only memory fallback where durable storage is unavailable. Capture is the first entity: photos taken offline show **Waiting for connection** in the capture inbox (saved-on-device label, Retry / Retry all / Remove), auto-drain on `online`, and never block one another. No schema change. Tests: `journal.test.ts`, `CaptureInboxDialog.test.tsx` (queued/failed/retry states) |
| **Document anchors** | done | `document_anchors` (migration 0021) + `AnchorPayload` validation + `reanchor_material` (quote re-location, `orphaned_at` on loss) + `/api/v1/materials/{id}/anchors` and `/api/v1/anchors/{id}`. UI: selection **Highlight** and a Highlights panel in the extraction reading header with four colors, notes, jump-to-text, delete and an honest **source changed** state. Text ranges now; PDF quads/image regions/time ranges/transcript spans/card refs are validated kinds ready for their consumers. Tests: `test_document_anchors.py`, `HighlightsPanel.test.tsx` |
| **Chat service package** | done | `services/platform/chat.py` (1,649 lines) split into the `chat/` package: `service.py` (CRUD + turn orchestration + thin proposal glue over `proposal_actions.py`), `turn_context.py` (guards/notes/structure/registry as `TurnContextMixin`), `tools.py` (the tool seam as `ToolsMixin`), `errors.py` (`ChatError`). No facade — callers import submodules; the engine-only helpers (`flatten_prompt`, `_native_call_args`, `_tool_result_summary`) moved to their sole consumer `ai/graphs/chat_turn.py`; the dead `STREAM_DELTA_INTERVAL` copy (the adapter defines its own) was dropped. Pure move: empty regenerated-OpenAPI diff; suite 1934+6 at HEAD → 1975+6 after the 41-test coverage tranche → 1975+6 after the split (no test deleted or weakened); one seam deviation recorded — `_read_widget_state` landed in `service.py` (it walks the message path, a CRUD capability). Tests: `test_chat_turn_context.py`, `test_chat_tools_seam.py` |
| **Watched import inbox** | done | The `ScanScheduler` now owns an inbox leg on the linked-folder cadence (`scan_inbox`, per-pass error isolation, mtime signature, `inbox` WS topic), so a dropped `caq`/`qpkg` is discovered without `GET /quiz/inbox`; `GET /notifications` carries `staged_imports` and the bell renders them (with an unread dot) while `.imported`/`.rejected` disposition is unchanged. Tests: `test_inbox_scheduler.py`, `NotificationBell.test.tsx` |
| **Course duplication** | done | `POST /courses/{id}/duplicate` clones through the `ca-course/v2` serializer (fresh UUIDs in `import_course_bundle`), with an optional `title` and `copy_materials` (true deep-copies materials/extractions/placements; false keeps structure, notes, quizzes, exercises and task assignments, copies no materials and says so in the response). The bundle gains an optional `task-assignments.json` (`course_task_assignments` + `course_default_task_assignments`) so clones carry per-course overrides. Courses grid gets a right-click **Duplicate course** action + card button; "templates" is re-scoped to P2. Tests: `test_course_duplicate.py`, `CoursesPage.test.tsx` |
| **Analytics item analysis + export** | done | `GET /analytics/items` gains `discrimination` (point-biserial), `distractor_efficiency`, `elo_outlier` and `activity_id` (plus a `course_id` filter); the Scores → Diagnostics tab renders an **Item analysis** segment with weak-row tinting and per-question drill-down to the quiz. `GET /analytics/export?format=csv\|json` serializes the existing daily/concept/item computations into one stable union CSV (`section` column, fixed header) or typed JSON (`AnalyticsExportOut`), with the same `course_id` scope. Tests: `test_analytics_api.py`, `ScoresPage.test.tsx` |
| **Quiz kinds via exercise engines** | done | `QuestionType` gains `matching \| ordering \| cloze \| essay` (migration `0008_quiz_question_kinds` widens the CHECK twin); quizgen blueprints/validators accept them, `caq`/`qpkg` round-trip their answer payloads, and the runner reuses `ExerciseStructuralInput`/`RubricStepInput`. Grading delegates: matching/ordering/cloze → `check_structural`, essay → `RubricGrader` (`graded_by=rubric`, AI-graded label + rubric rationale). The practice builder lists all four. Tests: `test_quiz_kinds.py`, `QuizRunner.test.tsx`, `test_academic_ingest_migration.py` (head bump) |
| **Whiteboard preprocessing** | done | `app/ocr/preprocess.py` (confined `opencv-python-headless` + numpy) scores contrast/skew/border deterministically and, in `auto`, runs grayscale → CLAHE/stretch → deskew → border crop at the `prepare_ocr_image` seam; `preprocess: auto\|off` rides the typed ingest payload and the re-extract dialog (`Enhance photo quality`), `off` reproduces the legacy bytes. Synthetic skew/low-contrast fixtures record measured deltas in `tests/evals/ocr_thresholds.json` (real scans still awaited). Tests: `test_ocr_preprocess.py`, `test_ocr_golden.py`, `test_reextract_modes.py` |
| **Residual polish** | done | Mistake-notebook rows now carry `course_id`/`node_id`/`node_title` and deep-link to the node workspace (register item 1 closed). `GET /instance/update-check` runs the family version-check contract against `neuronection.com/api/v1/versions` (stable channel, skip-on-failure, 6 h cache) and the sidebar footer shows a discreet **update badge** — no updater machinery. The chat empty-state follow-up chips adopt the library `chat-suggestion-card` (new shim). P2/backlog rows (E9, G8, C4/G7, B14, I15, I11) are re-scoped in the same docs commit. Tests: `test_update_check.py`, `UpdateBadge.test.tsx`, `ScoresPage.test.tsx`, `StudyChatPanel.test.tsx` |
| **Cloud calendars** | shipped (CalDAV/ICS/OAuth host) | `api/calendar.py` + `services/study/calendar_sync.py` over the vendored `extensions/cloud/` engine; bind/discover/test/sync/disconnect, 14/400-day window, 3-failure stop, ICS feed custody (URL token stays in the keyring), profile-bound single-use OAuth state over `nx_auth.oauth`, server callback for web deployments. UI: `features/settings/CalendarCard.tsx`, mounted in Settings → Tools → Connectors. Google/Microsoft need `SA_*_CLIENT_ID` (a missing id is a typed `needs-config`, never a crash). Tests: `test_calendar_sync.py`, `test_calendar_callback.py`, `test_oauth_flow.py`, `CalendarCard.test.tsx`, `ConnectorsSection.test.tsx`; engine fixtures in `cloud-connectors.fixtures.json` |
| **Connected sources** | done | **A/B:** `external_sources` gains open registry-validated `provider`, `auth_kind` CHECK twin, keyring `account_ref` and `consecutive_failures` (0007); the bundled `external-sources` connector hosts `providers.json` + `providers.py` (catalog data, typed unknown-provider error) and the shared `engine.py` reconcile loop. `app/core/oauth.py` is the authorization-code + PKCE state machine with a one-shot `127.0.0.1` receiver; tokens seal through `core/secrets.py`, refresh stays adapter-side, disconnect wipes. **C:** WebDAV/Nextcloud (PROPFIND/ETag, app-password slot, backup upload/list/download/restore) and Google Drive (changes cursor, Google-native docx/pptx/csv export) adapters. **D:** thin Dropbox + OneDrive adapters on the same seam. **E:** Zotero local API (citation-complete suggestions + attachment ingest) and AnkiConnect (per-deck opt-in, union-merged `external_review_events`, deterministic FSRS recompute via `exercises.external_uid`). **F:** RSS media enclosures (MIME allowlist + size cap) accept through `url_import`/`transcribe_audio`. Sources report `ok\|degraded\|failing\|stale` + needs-setup/reconnect; every provider lands suggestions only. Tests: `test_source_providers.py`, `test_oauth_flow.py`, `test_source_providers_migration.py`, `WebSourcesCard.test.tsx` |
| **Review nudges** | done | Home strip ("N cards due · M overdue tasks" → /review, hidden at zero) over the shared `/notifications` query + opt-in browser notifications (`lib/review-nudges.ts`: `useReviewNudgeSetting` permission handshake + persisted `ca-review-nudges` flag in Settings → General; `useReviewNudgeInterval` 30-min single summary while visible/focused, click → focus + /review; unsupported/denied honest states). Tests: `review-nudges.test.tsx` |
| **Academic ingest** | done | **A:** arXiv (Atom), OpenAlex and Crossref discovery providers beside the YouTube class — key-free, polite-perimeter fetches, citation metadata in the suggestion `meta`, `DiscoveryKind.paper\|dataset\|reference` (0003 CHECK widen). **B:** typed citation columns on `materials` (0004), content-keyed `.bib`/`.ris` import with DOI-first dedupe, BibTeX export of a selection, `[[cite:<id>]]` note chip rendered as `Author (Year) — Title`. C: file-only `.ics` import with bounded RRULE expansion, staged preview, `plan_items.external_uid` re-import dedupe (0005) and an explicit exam-date confirmation. D: `material_sources.preset=vault` ingests `.md` as notes (frontmatter title/tags), `note_links` resolve `[[wikilinks]]` (0006), rescan versions edits, and “download as vault” exports Markdown+frontmatter. E (data only): Wikipedia, MIT OCW and OpenStax join Khan Academy as default site presets, selectable per search. Tests: `test_discovery.py`, `test_citations.py`, `test_ics_import.py`, `test_vault_source.py`, `test_academic_ingest_migration.py`, `CitationChip.test.tsx`, `BibliographyImportDialog.test.tsx`, `IcsImportDialog.test.tsx`, `NoteLinks.test.tsx`, `VaultSourcesDialog.test.tsx` |
| **Planner week view + ICS** | done | List⇄Week segmented toggle (`features/planner/PlannerWeekView.tsx`: Mon–Sun grid, today highlight, drag-between-days, overdue/done styling, layout re-flow) + `GET /courses/{id}/plan.ics` (`build_course_ics` in `services/study/planner.py`: all-day VEVENTs, stable UIDs, STATUS:CANCELLED for week-fresh done items, exam event, CRLF + folding + escaping). Tests: `test_plan_ics.py`, `PlannerWeekView.test.tsx` |
| **Notification center** | done | `GET /notifications` computed aggregate (no table: due cards + ≤10 due reviews + today/overdue plan rows + ≤3 exam countdowns) + `NotificationBell` in the rail footer (library PopoverButton/Badge/EmptyState; animated count dot; localStorage seen-marker `ca-notifications-seen`; focus + 5-min polling; mark-seen on close). Tests: `test_notifications_api.py`, `NotificationBell.test.tsx` |
| **Exam timing** | done | `activities.time_limit_sec` + `attempts.deadline_at` (0060); generate picker + Practice-tab Time-limit editor (`features/quiz/TimeLimitDialog.tsx`, `PATCH /quiz/activities/{id}/time-limit`); server enforcement in `api/quiz.py` (`_auto_submit_if_expired` + shared `_finish_attempt`, 422 `attempt_closed`, lazy sweep on report/finish); `CountdownChip` in FocusShell's new `chip` slot with server-offset correction; auto-submit summary banner. Tests: `test_quiz_time_limits.py`, `CountdownChip.test.tsx`, `TimeLimitDialog.test.tsx` |
| **Global Review queue** | done | `GET /review/due` (per-course groups + due counts, scratch excluded) + `/review` page (`features/review/`: `ReviewPage` + course-agnostic `ReviewQueue` with keyboard 1–4, progress bar, course chips, batch flow) + rail badge (`useDueCount` over the same endpoint); Practice tab cards segment embeds the same queue course-scoped with its print sheet (`features/practice/FlashcardPrintSheet`); `features/flashcards/` dissolved. Tests: `test_review_api.py`, `ReviewQueue.test.tsx`, `ReviewPage.test.tsx` |
| **Study time tracking + focus timer** | done | `study_sessions` table (0059) + `api/study_sessions.py` (`POST` start/resume, `PATCH` heartbeat/end with `last_beat + 120 s` clamp, `GET /summary`) + `services/study/sessions.py` (resume window 120 s, 12 h cap) + `lib/use-study-session.ts` auto-sessions on quiz/exercise/note/read surfaces + `components/layout/FocusTimer.tsx` floating pill (`lib/focus-timer-store.ts`) with 25/5, 50/10, custom presets and break flow; analytics: `daily_rollups.study_seconds`, minutes-or-answers goals (`study_goals.unit`/`minutes_per_day`), streak = answers/cards or ≥5 min sessions; Home Study-time card + study-aware heatmap. Tests: `test_study_sessions.py`, `use-study-session.test.tsx`, `FocusTimer.test.tsx` |
| **Working directory** | done | The app data directory (db/blobs/backups/cache) is a first-class setting. Backend: `core/working_dir.py` (pointer file in `SA_CONFIG_DIR`, default `<platform config dir>/StudyAssistant/working-dir.txt`), `Settings.data_dir` factory = pointer → platform default (`SA_DATA_DIR`/`.env` still wins), `api/config.py` — `GET /config/working-dir` (`path`/`default_path`/`custom`/`restart_pending`), `POST /config/working-dir/validate` (absolute, writable, empty **or** existing SA dir with `app.db`; reasons `relative_path`/`already_current`/`inside_current`/`contains_current`/`not_a_directory`/`not_writable`/`not_empty`/`invalid_path`; writability probed with a temp file, creatable paths via nearest existing ancestor), `PUT` (validate + write pointer; applies on restart), `DELETE` (clear). Frontend: shared `features/settings/WorkingDirEditor` (validate feedback, Save gated on a validated changed path, Use-default, Restore-default, restart-pending banner + Undo) in **Settings → Data** (top card) and **wizard step 2** (now 8 steps). No live rebind, no auto-copy — moving data = backup/restore (`usage/getting-started.md`). Tests: `test_working_dir.py` (8) + `WorkingDirEditor.test.tsx` (4) |
| **First-run wizard** | done | Fresh install (no provider AND no course, server truth) auto-opens a full-screen wizard overlay over the AppShell; `GET /onboarding/state` (`has_provider`/`has_enabled_model`/`defaults_set`/`has_course`/`has_material`) is the gate + Done-summary aggregate. Core-7 steps (`features/onboarding/`): Welcome → **Provider** (shared `useProviderCreate`+`ProviderCreateFields` extracted from the Settings dialog; create advances automatically) → **Models** (enable toggles + Enable all over discovered models) → **Defaults** (text/vision/embeddings/audio selects over enabled+cap-matching models, TasksTab pattern) → **Course** (create via `POST /courses` or load `POST /onboarding/sample`, adopts real title from the refreshed list) → **Files** (`UploadDropzone` + `useMaterialUpload` on the created course; ingest continues in background) → **Done** (checklist from refetched state + Open-course/Go-to-Today CTAs). Fully skippable (Back / Skip for now / header X), dismissal in localStorage `ca-onboarding-done` (same `ca-*` convention), re-openable via `useWizardStore.openWizard` from Settings→Providers empty state + Home onboarding card. Fetch error ⇒ never auto-open. Tests: `test_onboarding_state.py` (2) + `OnboardingWizard.test.tsx` (7) |
| **Retrieval operations** | in progress | **Q3a foundation:** the family `retrieval_ops.py` + fixture wall are vendored byte-identically; the exact `VECTOR_REINDEX`/`VECTOR_MAINTENANCE`/`VECTOR_CUTOVER` job slots and the bounded `jobs.result` contract; bounded verify/re-embed reconcile, orphan sweep/vacuum/index-rebuild/retry over `chunk_vecs`; migration `0010_retrieval_ops` adds the 30 d query rollups and 90 d coverage snapshots; admin reads `/api/v1/admin/retrieval/{overview,spaces,coverage,runs,query-health}`. **Q3b action seam:** `POST /reindex`, `/maintenance`, `/runs/{id}/cancel`, `/runs/{id}/retry` enqueue the same handlers (no long request work); lifecycle/cutover/quality verbs answer a structured `unsupported` 409. Migration `0011_retrieval_run_actions` adds `jobs.idempotency_key` (24 h replay, same-key/different-payload 409), `jobs.lock_key` (partial unique over queued/running = one active vector run), `jobs.heartbeat_at` + `jobs.cancel_requested`; a bounded reaper fails stale running rows (15 min) and releases the lock. Actions write the existing `audit_events` (`vector.reindex.started/cancelled/retried`, `vector.maintenance.started`, `vector.run.stalled`, `vector.gate.failed`) with ids-only resources. Tools→Indexing is a real admin control surface (reindex/force, runs with cancel/retry, typed maintenance + orphan-sweep dry run, structured refusals) and the legacy-space warning stays honest; study's settings map marks `tools.retrieval` aligned (dev-canonical re-vendor is a handoff). A read-DTO vocabulary parity test pins run-status/cold/degraded tokens to the shared fixture. Tests: `test_retrieval_ops_contract.py`, `test_retrieval_ops_service.py`, `test_retrieval_ops_actions.py`, `test_retrieval_ops_parity.py`, `test_retrieval_ops_migration.py`, `test_retrieval_run_actions_migration.py`, `test_migrations_postgres.py`, `RetrievalStatusCard.test.tsx`, `settingsMap.test.ts`. ** storage foundation:** the family vector contract is vendored byte-identically (`test_vector_contract.py`); migration `0012_vector_spaces` adds `vector_spaces`/`vector_documents`/`vector_records`, backfills the one `content` space (`v1-chunk-vecs`) from `vec_meta` and the chunk/rowid map, and `storage/vector_store.py::StudyVectorStore` is the read/write adapter over the legacy `chunk_vecs` backend (search/purge/reindex/reads go through it); a model/dim change now raises `VectorSpaceChangeRequired` instead of dropping `chunk_vecs`. Tests: `test_vector_store.py`, `test_vector_spaces_migration.py`. **Q3c1 (PostgreSQL chain):** the PG migration twin runs instead of skipping; the chain `0001_baseline`→`0012_vector_spaces` is green after repairing six boolean `0`/`1` server defaults, the baseline decision-slot bind cast, and the 0002–0011 `recreate="always"` table copies (dialect-aware). `test_migrations_postgres.py` seeds a legacy store and pins the `content`/`v1-chunk-vecs` space, document/record backfill, rowid parity, no fabricated coverage, model/dim↔`vec_meta` agreement, the Q3b partial indexes, and 0012 downgrade/upgrade preserving `chunk_vecs`; the runnable chain also exposed and fixed the PG FTS/trigram UUID↔hex material join (`test_search_postgres.py`, `test_search_parity.py`). **Q3c2a (backend + provisioning):** the family `VectorBackend` protocol is implemented per dialect in `storage/vector_backends.py` (`PgVectorBackend` filtered HNSW cosine with exact-below-threshold; `SqliteVecBackend` vec0 + `vector_records.rowid` map with over-fetch/post-filter; `LinearBackend` exact scan) and `storage/vector_provisioning.py` is the only DDL seam (`vec_<8hex>`, HNSW/vec0, atomic `index_table`). Migration `0013_vector_space_provisioning` provisions the `content` space's `vec_dfbcce9b`, copies `chunk_vecs` (`chunk_vecs ⨝ chunk_vec_ids ⨝ vector_records`), verifies the row count, then switches `index_table`; `chunk_vecs` stays the dual-written fallback and is never dropped. `StudyVectorStore.search` routes through the backend with pre-ANN document scope (`course_id`/`material_ids`/`profile_id`) and falls back to the legacy search when the extension/table is missing; `retrieve_chunks_hybrid`/FTS/RRF are unchanged. `health`/`space_status` feed truthful overview notes and `last_error`; partial/missing states are explicit. Tests: `test_vector_backends.py`, `test_vector_backends_postgres.py`, `test_search_vector_backend.py`, plus the 0013 SQLite/PG round-trip assertions. **Q3c2b1 (lifecycle + cutover):** `services/retrieval/lifecycle.py` builds real `building` spaces (model/dim/prefix metadata + `vec_<8hex>` provisioning), backfills them through the ordinary `VECTOR_REINDEX` writer, activates only on physical health + coverage (retiring every previous active row in one transaction), and retires/drops with the typed space name and 7-day grace. Migration `0014_vector_record_chunk_id` adds the space-local `vector_records.chunk_id`; record ids are deterministic per `(space, chunk)` so two spaces coexist and search still returns chunk ids. `VECTOR_CUTOVER` is real: backfill → coverage gate → activate → retire previous → retain `chunk_vecs` until the retired legacy space is dropped. `POST /spaces`, `/{id}/{activate,retire,drop}` and `/cutover` are wired with the Q3b idempotency/lock/audit seam (build/activate/retire/drop run as short job rows); `quality/compare` still answers `quality_not_sampled`. Rollups/coverage/query health follow the active real space id; Tools→Indexing adds the minimal space controls with typed confirmations and the explicit quality-not-sampled note. Tests: `test_vector_space_lifecycle.py`, plus updated action/service/read/migration and frontend card tests. **Q3c2b2 (quality + gate):** `services/retrieval/quality.py` loads versioned admin golden sets (`backend/app/data/retrieval/golden_queries.json`, empty by default — no fabricated pass), runs a bounded real-backend recall/precision@k compare on the active vs candidate space with deterministic ordering, per-query misses and a bad-match detail (chunk/document ids, view, distance/score; no raw text), and returns the family `QualityCompareDTO`. `POST /admin/retrieval/quality/compare` requires an idempotency key, persists the compare on the `VECTOR_CUTOVER` job result (same-key replay; no second ledger) and `GET /admin/retrieval/quality` reads the newest evidence (`no_golden_set`/`not_sampled`/`sampled`/`stale_compare`). Activation and cutover require physical health + coverage + quality; a missing/blocked set reports `quality_state=not_sampled`/`blocked`, a below-floor compare reports `quality=fail`/`sampled`, and both persist `quality`/`bad_matches`/`activation_gate` on the failed job — the `quality=not_sampled` success path is gone. `services/retrieval/parity.py` + `test_retrieval_ops_family_parity.py` run the cross-repo career/study parity wall (vocabulary, quality cases, DTO shape, byte identity, shas) and record the sync-gate status without claiming `strict` while the canonical ledger/settings map still list study as pending. Tools→Indexing adds the quality set/score/gate view, a compare action and a bad-match drawer; activation/cutover refusals render the gate reasons. Tests: `test_retrieval_quality.py` (SQLite) + PG quality twins in `test_vector_backends_postgres.py`, updated lifecycle/action/parity/card tests. **Q3c3a (alerts + generation tagging + canonical adoption):** migration `0015_retrieval_alerts` adds `ai_interactions.metadata` + `metadata_schema_version` (caller-supplied `space_id`/`kind`/`view`/`chunk_index`; the gateway writes only what the caller passes) and the boot-seeded `notification_kinds` + deduped `notifications` store. `services/retrieval/alerts.py` evaluates all ten contract kinds over the Q3a/Q3b/Q3c read model on the existing `ScanScheduler` periodic seam (not the request path): coverage_low, reindex_failed, reindex_stalled, quality_gate (now fed by the real sampled compare), query_slo, degraded_rate, provider_unassigned, index_missing, space_drop_pending; budget_exhausted reports the honest `unavailable` gap (study has no token-denominated budget). Dedup/recovery releases cleared keys, admin fanout is bounded (20), daily caps come from `ALERT_DEFAULTS`, payloads pass `assert_no_raw_text`, and manage URLs point at the shipped Tools → Indexing (`/settings?tab=tools&section=indexing`, run detail included) with assignment/budget at `/settings?tab=ai-admin&section=tasks`. `GET /notifications` carries active recipient-scoped `alerts` and the bell renders them. `GET /admin/retrieval/usage` reports embed calls/tokens by day/space/kind with honest gaps for errors and token budget; no DTO selects `prompt`. The `/dev` canonical settings map now marks career and study `tools.retrieval` aligned and study hosts it in the `indexing` section; `dev-vector-p0/contracts/retrieval-ops.sync.json` records study bytes (branch note), and the parity runner reports the single remaining blocker `adoption:study-main` until main carries the same bytes. Tests: `test_retrieval_alerts.py` (one per kind + dedup/recovery/fanout/caps/URLs/no raw text), `test_generation_tags.py`, `test_retrieval_ops_migration.py` (0015 round-trip), PG `test_migrations_postgres.py`/`test_vector_backends_postgres.py`, `test_retrieval_ops_family_parity.py`, `NotificationBell.test.tsx`, `settingsMap.test.ts`. **Q3c3b (observation surface):** the admin-only read-only `Retrieval observation` card lives inside the existing Tools→Indexing section (`?tab=tools&section=indexing`) with URL-synced `&obs=overview|spaces|runs|quality|query-health|failures|usage` sub-sections and the pinned `detail=<id>` drawers (run id; `space:`/`quality:` prefixes). It composes only the shipped read DTOs (overview/spaces/runs/quality/query-health/usage), groups failures from structured run/space/gate/query-health facts with reason codes only, renders no run error or document/query text, and exposes no write control — reindex/cutover/maintenance/compare/cancel/retry stay in the Tools controls above with links between the surfaces. No new settings domain, route, audit stack or ledger; no backend change. Tests: `RetrievalObservationPanel.test.tsx` plus `IndexingSection.test.tsx` and the i18n wall. **Q5 (remaining):** family closeout. See `docs/dev/retrieval-ops.md` |
| **Job retry + task-activity rail** | done |`api/jobs.py` — `GET /jobs` (status/type filters, labels, errors, `material_id`, `retriable` flag, **+`stale` flag when the job's material/chat-session no longer exists**), `GET /jobs/summary` (queued/running/failed/done + `failed_retryable`, **+`failed_stale`**, **+`cancelled` (54-A)**), `GET /jobs/types`, `POST /jobs/{id}/retry`, `POST /jobs/retry-failed` (optional type filter); retriable = failed + handler registered + not `chat_turn`; retry resets to queued, wakes pool; **B: `DELETE /jobs/{id}` (204; done/failed only, queued/running → 422) + `DELETE /jobs/failed` bulk delete (optional `{types}` filter, covers non-retriable `chat_turn`; literal route declared before `/{job_id}`)**; **boot-time prune of done history (39C: `prune_done_jobs`, `SA_JOBS_DONE_TTL_DAYS` default 14).** **Cancellation:** terminal `cancelled` status — cancel-on-purge for queued jobs, cooperative cancel flags + report checkpoints for running ones, commit-time stale re-checks in ingest/postprocess/drawing_ocr (`app/jobs/cancellation.py`); cancelled rows are grey, non-retriable, excluded from the failure badge, deletable; JobsPage Cancelled tab + ActivityPopover cancelled chips; upload banner treats cancelled as terminal.** Frontend (39D): `/jobs` page per-row delete + header **Delete…** menu (*Delete all failed* incl. Type-filter scope, *Delete source-missing*) + `source removed` chips with retry hidden; activity popover per-row delete + **Delete all failed** icon + **Delete source-missing (N)**; `ActivityButton` (rail footer): red failure badge from summary polling, panel with failed/in-progress/done sections, per-row ⭯ retry + **Retry all N**, 2 s refresh while open, **View all tasks** link → new `/jobs` page (status tabs w/ counts, search, full errors expandable, status·stage chips, material deep links); 3 JobsPage tests; `usage/activity.md`. D adds delete/stale UI affordances |
| **Interactive widgets & AG-UI** | done | **34A ** widget/state contract (`app/ai/widgets.py` grammar + `read_widget_state`; the original `app/agui/` package was retired by the one-family-vocabulary round); **34B ** `widget` block + `components/widgets/` registry + `app/ai/widgets.py` grammar; **34C ** `PlotlyChart`/`JsxGraphBoard` render `chart`/`geo`; **34D ** migration 0033 `state` columns + `PATCH /chat/messages/{id}/state` + `STATE` tool + `diffState`; **34E ** exgen `steps.widgets` + `step_attempts.state` recording + player collection; **34F ** `PLOT` tool + ` ```chart `/ ` ```widget ` fence parsing into chat blocks + chat-panel PATCH wiring. Deferred (non-goals): context-resolver `widget_state` slot, live WS `StateSnapshot` read, `ag-ui-protocol` SDK interop; numberline grading shipped in and graph-sketch/read grading in |
| **AI companion (P11)** | done | **11A mentions done** — registry/parser (`app/ai/mentions.py`), session-stable chat handles (0022), mentions on messages + explanation/step blocks, advisory `mentions_in_range`, `EntityMention`/`AiBadge` + BlockRenderer inline chips. **11B chat on-demand context done** — chat on ContextResolver (hybrid retrieval, subtree scope, manifest w/ index-card summaries first), `READ <handle>` tool (own budget 3/turn, 4k chars, model-only results; reads recorded 0023 + shown as eye chips), tool doc generated from `CHAT_TOOL_CATALOG` (single source w/ `/ai/tools`), `GET /chat/sessions/{id}/context` + "What the AI sees" panel, ProviderError logged in postprocess jobs, CONTEXT_VARS extended; **2026-08-21: READ covers quiz/exercise, composer attachments feed the registry (see Chat RAG row + changelog)**. **11C1 HITL
proposals core done** — `app/ai/proposals.py` (create_note whitelist + fence
protocol), blocking `proposal_valid` contract (repair loop; strip-on-failure),
migration **0024** `chat_proposals`, click-gated approve/dismiss endpoints
(create_note → real note via placement rules, tag `ai-proposal`, audited
`context_type=proposal`; 409 on non-proposed), `ProposalCard` UI with payload
preview + note deep-link. **11C2 proposal actions done** — assign_material /
cover_concept / set_node_ai_hint schemas + `services/platform/proposal_actions.py`
executor with **execute-time revalidation** (already-satisfied → executed
no-op note; invalid target → `stale` status + reason), generate_quiz /
generate_exercise approve → `approved` + `open_dialog` params (GenerateDialog
opens prefilled — the Generate click is the approval), dismissal feedback
(≥2 dismissals/session → conservative note in system prompt), ProposalCard
resolved-state rendering + stale explanation + Open-generator handoff.
**11D compose done** — `material_compose` task + `material.compose` skill,
`TaskRunner.run_text` (markdown variant), `pipelines/compose.py` (validators:
length + mention ranges; advisory sampled math lint; repair loop),
`ContextSpec.exclude_ai_composed` self-exclusion, migration **0025**
`materials.provenance`, `POST /materials/compose` (+ auto-assign + ingest),
compose preset on GenerateDialog, chat `compose_material` proposal, AiBadge in
library + workspace rows. **11E glue done** — `notes_ocr` registered through
SkillService (skill override test), exercise-completion **session summary note**
(`POST /exercises/sessions/{id}/summary-note`, deterministic mistakes/hints
recap, tag `session-summary`, Player completion button), Today **Ask the tutor
about {weak concept}** (pre-scoped chat session), Settings Tasks tab
**unassigned-model nudge** (embeddings/concepts consequence text). Skills
sandbox test-run covers the mention/proposal protocol by construction (chat
contract builders now include those constraints) |
| **Chat-engine cutover (family AI-alignment Phase 8)** | done | The checkpointed graph engine is the only chat engine (the legacy engine and its `SA_CHAT_ENGINE` switch were removed in 2026-09-09; the graph-default soak preceded it); `interrupt` proposals reserved. |
| **Family chat vocabulary (ex-Phase 6)** | done | Chat turns emit the family event vocabulary (`FlowEvent` StrEnum) **natively** on `chat:{id}` — the dual-emit mapper (`app/agui/family.py`) and every legacy WS name (`stream_start`/`phase`/`stream_delta`/`assistant_message`/`turn_error`/`stream_interrupted`) are deleted (2026-10-09); builders live in `ai/flow_events.py` (frozen §5 payloads, vocabulary-wall test). `stream_interrupted`'s replacement `flow_interrupted` (terminal broadcast stop, `reason`/`partial`) shipped in assistant-ui **0.51.0** and is consumed by `chatTransport.ts`. `FlowStatusCard` (^0.18.0, shim `components/ui/flow-status.ts`) still serves the shared editor's AI helper; chat keeps `TraceTimeline` (study surface). |
| **Chat-turn graph engine (family AI-alignment Phase 5)** | done | `app/ai/graphs/chat_turn.py` — the chat turn as a checkpointed LangGraph `StateGraph` (`retrieve → contract_guard → agent_round ⇄ → validate_repair → finalize`) mirroring `answer_streaming`: dual tool modes (native `.bind_tools` + in-memory degradation to the prompt grammar), per-kind budgets (math 2/READ 3/STATE 3/resource 5), deterministic contract repair loop; shared `ChatService` `prepare_turn_context`/`prepare_turn_contract`/`finalize_turn` helpers serve both engines so WS events, proposal cards, message rows, and the ledger are identical by construction (parity tests compare normalized event sequences over a scripted SSE model). `ChatTurnEngine` adapter consumes `astream(stream_mode=["updates", "messages"])` (messages → `delta`, updates → round flush + finalize payload, `__interrupt__` reserved for future `interrupt` proposals; v3 swap is a one-file adapter change; `_DeltaPump` mutations serialized under an RLock + teardown pending-line flush after the 2026-09-30 tail-loss fix, pinned by `tests/test_chat_turn_adapter.py`); dialect-picked checkpointer (`AsyncSqliteSaver`/`AsyncPostgresSaver`) held open in the app lifespan, `thread_id` = chat session id, boot-time prune (`SA_CHECKPOINT_TTL_DAYS`). `TaskRunner` single-call tasks untouched. See [ai.md](dev/ai.md) |
| **Data & Cost** | done | `ai_interactions` records nullable integer `cost_micros` + `usage_source`/`estimate_method`/`price_source`/`price_version` at call time; float `cost_usd` and `models.cost_in/cost_out` migrated once to `ai_price_overrides` and dropped. The gateway resolves through the vendored `model_pricing.py`/`model_pricing_data.py`; money caps move to `monthly_cap_micros`. Settings → Data shows overview, built-in/custom prices (`/api/v1/ai/prices`) and recent calls. Tests: `test_budgets.py`, `test_cost_provenance_migration.py`, `DataTab.test.tsx`, pricing API test |
| **AI gateway (A)** | done | `LLMGateway` speaks to providers through **LangChain chat models** behind the same surface (`resolve`/`generate`/`stream`/`stream_events`): `ChatOpenAI` (Ollama via the `openai_compatible` preset) / `ChatAnthropic` / `ChatGoogleGenerativeAI`; budget gate, keyring read, and `ai_interactions` ledger unchanged. **First-class retry loop** (transient-only: ≥500/429 or `httpx` cause; streams retry only before the first chunk) + **Fallback chain** now real (`[primary, fallback]`, `_ledger` + trace attributed to the answering model). **Real `usage_metadata` tokens** into the ledger (estimate kept only for offline/mock). Reasoning: OpenAI-compatible `reasoning_content` via the `CaChatOpenAI` subclass, Anthropic/Google `{"type":"thinking"}` content blocks. Mid-stream chat failures persist the streamed prefix with `trace.stream_interrupted` + a `stream_interrupted` event (no replay). **Native tool calling (37B):** `tools`-capable models get `.bind_tools` schemas (generated from the prompt catalogs) and stream structured `tool_call` events; chat executes the same deterministic tool body and feeds `ToolMessage`s back (prompt-grammar fallback for text-only models, identical `tool_call` events; **auto-degrades to the prompt grammar in-memory when a model's endpoint rejects bound tools**). **Structured generation (37C):** `generate_structured` uses `.with_structured_output` (cap-gated, permissive Pydantic schemas, degrades to plain `generate` on unsupported errors) as a fast path for quizgen/exgen/flashcards/rubric/pattern.discover. **Prompt caching (37D):** Anthropic `cache_control` on the chat turn's first system block + OpenAI cache-read accounting; ledger persists `cached_input_tokens` (migration 0037) with cost discounted at 0.1×; Google `cachedContent` descoped. **Gateway hardening:** `reasoning_effort` now reaches Google (filtered to `minimal/low/medium/high`) and is filtered per-provider on Anthropic too — an out-of-set stored value drops to the provider default instead of failing model construction; `generate_structured` bills real `usage_metadata` tokens via `with_structured_output(include_raw=True)`; a `model.profile["structured_output"]` pre-gate skips the structured fast path (no round trip) when the profile confidently says unsupported, keeping the error-based degrade for unknown profiles. New `app/ai/chat_models.py`, `app/ai/types.py`, `app/ai/structured.py`; **socket-blocking suite guard** (no live network in tests) + telemetry-off test (no `LANGSMITH_*`/`LANGCHAIN_TRACING_V2`). **Per-capability default task models (2026-08-26, migration 0041):** `default_task_assignments` keyed by capability (`text`/`vision`/`embeddings`) with `model_id`/`fallback_model_id`; `_resolve_chain` null-coalesces task → capability default (a per-task assignment is an override, partial overrides inherit the default fallback); `GET/PUT /api/v1/tasks/defaults` + `PUT /tasks/defaults/{requires}`; `TaskOut` gains `inherits_default` + default labels; Settings → Tasks shows a Default models section and per-task "(Inherit default)" / custom override; budgets stay per-task; provider/model delete + backup restore null/reseed defaults. |
| **AI task layer & context engine (P10)** | done | `services/knowledge/context.py` (ContextSpec→ContextBundle: scope/material include-exclude/notes/concepts/hints; hybrid chunk retrieval FTS⊕sqlite-vec via RRF, FTS-only fallback; manifest + budgeted render) · `ai/runner.py` (TaskRunner: skill resolution, JSON repair loop, uniform audit w/ model+latency; **`stream_text` added** — streaming generator w/ repair re-stream + `stop` callable) · `ai/parsing.py` (shared extract/fence/blocks→md/tokens) · quizgen/exgen/flashcards run on it · generate endpoints accept `scope/include_material_ids/exclude_material_ids/note_ids/concept_ids/context_hint` · `POST /ai/context/preview` · `tree_nodes.ai_hint` (0021; root = course-level; inherited from ancestors) · frontend `features/ai/GenerateDialog` (uniform dialog + preview) + `AiHintCard` (workspace overview). **Inline editor AI**: `editor_transform` task + `editor.transform` seed skill + `EditorTransformService` (`app.state.editor_ai`, in-memory job registry, `POST /ai/editor/transform` → WS `ai-editor:{job_id}` streaming + cancel + poll fallback, optional course grounding via the resolver). Deferred (10E): all closed — chat on the resolver + READ tool (11B), MCP `get_node_context`. **Per-course task-model overrides (2026-08-27)**: `course_task_assignments` + `course_default_task_assignments` (0042/0043) with `GET/PUT /courses/{id}/tasks[/{task}]` and `…/tasks/defaults[/{requires}]`; `LLMGateway`/`TaskRunner` thread an optional course_id so resolution is per-slot global default → global task → course default → course task; workspace root **Settings tab** (General: title/description; Tasks subtab: defaults card + override list). **Dictation** added the `transcribe` task (`audio` capability) for dictation — `LLMGateway.transcribe` (provider-native STT: openai_compatible `/audio/transcriptions`, Gemini inline audio, ledger + fallback like `generate`) behind `POST /ai/transcribe`, mic buttons in the shared editor + chat composer** |
| Repo scaffolding (uv + pnpm workspaces, CI) | done | Root uv workspace → `backend/`, pnpm workspace → `frontend/`; GH Actions runs both suites + `alembic upgrade head` |
| **Packaging & release** | done (Linux + Windows artifacts shipped since v0.12.1) | `packaging/studyassistant.spec` (PyInstaller 6: SPA + alembic + sqlite-vec + per-platform pywebview backends; Linux `gi.overrides` + system typelibs `gi_typelibs` + glib schemas; `SA_ONEFILE`/`SA_CONSOLE`), `runtime_hook.py` (windowed logs, GI typelib/schema paths), `build-linux.sh` → `.deb` (system webkit deps) + self-contained `.AppImage` (ldd-closure bundling incl. WebKitGTK + pixbuf loaders); `.github/workflows/release.yml` tag `v*` → test gate → artifacts → draft GH release; Windows onefile `.exe` via the same spec (shipped since v0.12.1). The frozen bundle now also ships `contracts/` and the extension data set (manifests, per-extension docs, provider catalogs); `app/core/resources.py` resolves them from `sys._MEIPASS` in a bundle and `backend/app` in a container. `default_data_dir` platform-aware (APPDATA / macOS App Support / XDG). See `docs/dev/deployment.md` |
| **Self-host release-bundle installer** | done | Source-free GitHub-release bundle (`study-compose-vX.Y.Z.tar.gz` + `manifest.json` schemaVersion 2 — `contractVersion`, `images.app` digest, bundle sha/bytes, per-file `sha256sums` — + `SHA256SUMS`), installed by the bundle's own `scripts/install.sh`: pre-flight (no root, Compose v2) → env file with five generated per-instance secrets (`SA_DB_OWNER_PASSWORD`, `SA_DB_PASSWORD`, `SA_SESSION_KEY`, `SA_REFRESH_KEY`, `SA_DATA_KEY` — umask 077, never printed, existing file kept; root `.env` is canonical; legacy `docker/.env` is honored and migrated) → `STUDY_IMAGE` pin from the manifest (digest only, `:latest`/`:main` refused) → port pre-flight (`--http-port`/`--auto-ports`/`--no-ports`, exit 4 before pulling) → pull → study's `up_stack` (`up -d --no-build`) → `/api/v1/health` wait (exit 3 with compose table + migrate/app logs on failure). `scripts/update.sh` bumps the pin and keeps the previous one for rollback (no git, no rebuild); `scripts/backup.sh` gains age encryption (`SA_BACKUP_AGE_RECIPIENT`, family alias `BACKUP_AGE_RECIPIENT`) and `restore.sh` decrypts `.age` archives. `installer.json` is the canonical product config; the release workflow's `docker` job now needs `ci-gate` and `deploy-bundle` attaches `study-bootstrap-v<tag>.sh` + the version-free alias when the generated `scripts/bootstrap.sh` exists. Wall: `scripts/install.selftest.sh` (fake docker/curl, 125 assertions). Docs: [dev/deployment.md](dev/deployment.md), [docker/README.md](../docker/README.md) |
| Backend skeleton (FastAPI, config, keyring, health) | done | `create_app()` factory, `GET /api/v1/health` (db-checking), pydantic-settings (`CA_*` env), keyring wrapper, structlog, in-process EventBus |
| Frontend skeleton (Vite, Tailwind, shadcn, i18n harness) | done | React 19 + TS strict, Tailwind 4 tokens, shadcn (button/card + components.json), react-i18next with **en/el/de/es catalogs shipped** (locale switcher in Settings → General, locale-aware `lib/format.ts`, `lib/locales.ts` completeness gate; `no-literal-string` lint rule), TanStack Router/Query, Zustand, framer-motion (`lib/motion.ts` = single motion-preset source per). **Bundle split**: note editor behind `React.lazy` (tiptap in a lazy chunk); vendor chunks `react-vendor`/`framer-motion`/`katex` via rolldown `codeSplitting.groups`; entry 1,864 kB min / 509 kB gzip (measured 2026-11-06; grew with retrieval/practice features — split work is tracked in) |
| pywebview shell | done | `pnpm app` / `python -m studyassistant` opens the SPA in WebKitGTK — **user-verified on Linux Mint**, incl. env de-snapping (snap VS Code) and `private_mode=False` (localStorage). **Window geometry persisted** (2026-08-28): 1280×800 centered first run, then size/position/maximized restored from `<data_dir>/window-state.json` with work-area clamping + drift-free move tracking. **Native folder picker bridge** (2026-08-30): `js_api DesktopBridge.pick_folder` (GTK SELECT_FOLDER via `webview.FileDialog.FOLDER`) + root-contained `GET /desktop/folder|file` (see `api/desktop.py`) — *Upload folder…* works in WebKitGTK, which can't pick directories natively. **Browser-first pivot (see Open issues)**: `python -m studyassistant web` + `scripts/{webapp,dev,app}.sh` / `pnpm {webapp,dev,app}` are the launch paths; webapp mode serves the built SPA on `SA_PORT` (default 8000) and opens the default browser |
| Design tokens & block renderers | done | Semantic palette (surface/subtle/border/primary/success/warning/danger, light+dark, OS-following theme), BlockRenderer for text(math)/math/diagram/chart/image/table/code/geo + unknown fallback |
| Golden eval fixtures (scans + handwriting) | blocked on owner fixtures | The deterministic gate (`tests/evals/test_ocr_golden.py` + `ocr_thresholds.json`) and three synthetic fixtures landed; **still needs the author's real scans (~20 pages, ~10 handwriting)** in `backend/tests/fixtures/golden/` — see Open issues |
| WS plumbing | done | `/ws` endpoint (subscribe/unsubscribe/publish/ping) + frontend `WsClient`; tested both sides |
| Storage (SQLite, blobs, FTS5, sqlite-vec) | done | Schema (Phase 1–8A tables) + content-addressed blob store + FTS5 table done; embeddings via providers (local embeddings deferred); vec rows cleaned on material purge |
| Ingestion + OCR pipeline (P1) | in progress | Core done: folders (**per-course trees, 8A**), providers/models/tasks, gateway, task-based OCR, **extraction QA editing — now the shared Tiptap rich editor (tables/links/math round-trip guarded, supersedes the textarea of)** (PATCH → new version → re-chunk → FTS re-sync → re-embed) **+ Save-as-material derive verb (`POST /materials/{id}/derive` → standalone md material, provenance `derived`, content-hash dedup excluding the source: batch `POST /materials/derive` from Library/workspace multi-select right-click with per-item created/deduped/skipped outcomes, filesystem-style naming — bare source stem, `_01`-counter on foreign-title collisions — and `has_extraction` flags on the material/workspace listings)**, **material drawings (2026-08-22): `material_drawings` (0032) + `sa-drawing://` refs in the extraction markdown — editable in-app (the extraction editor's pen button via a `DrawingAdapter`; reading view renders them via `resolveDrawing`), drawing OCR joins FTS + AI chunk context, derive copies + remaps refs, `sa-course/v1` carries them, and a material **Export.md** resolves refs to embedded base64 PNGs (shared `exportMarkdownWithDrawings` helper)**; **inline AI helper in the QA editor: the shared editor's ✨ button transforms/free-forms the extraction in place**; **OCR image prep**: long-edge cap (`ocr_image_max_edge`, default 1568) + WebP q85 re-encode at the engine boundary for every vision-OCR payload; **drawing OCR is a background `drawing_ocr` job** — drawing saves/re-OCR return immediately, transcripts arrive over WS, failures are retriable jobs; **re-OCR now shows an old-vs-new transcript diff (2026-09-05)** — the prior transcript is captured at re-run and the inline transcript renders a side-by-side `TextDiffView` (auto-open, "changed" badge, Show-plain dismiss) until dismissed. **originals served** (`GET /api/v1/blobs/{sha}`) for side-by-side view, **hybrid search** (FTS5 + sqlite-vec cosine, RRF fusion; falls back to FTS when embeddings unassigned; **typo-tolerant fuzzy tier via `material_fts_trigram` (0045) — `services/search/` engine shared by `/search` (course-scoped), RAG retrieval and notes search**), **embeddings** via `embeddings` task (google batchEmbedContents / openai-compatible; anthropic N/A), **LLM index cards** via `description` task (postprocess job, best-effort). ** (2026-08-31): upload honesty** — unknown types refused 422 with machine reasons at the door (`GET /materials/accepted` drives the pickers), linked sources skip-with-reason; **office/web kinds** (docx/pptx/epub/html) convert to markdown extractions at ingest (`pipelines/convert/`, provenance `converted`, `material_images` 0048 + async `image_ocr` joining FTS); **AV transcripts** — audio/video transcribe via the provider task into searchable materials (`transcribed` provenance, mutagen 0049 duration/bitrate, pre-flight 25 MB warning, no ffmpeg). Remainder: the real golden scans/handwriting await the owner's fixtures — the deterministic gate and three synthetic fixtures landed |
| Courses/outline/allocation (P3) | in progress | Course CRUD; **unified node tree (9A: migration 0019, tree service, node APIs; frontend migrated)** — `GET /courses/{id}/tree` returns the nested node list (undeletable root = course level, ≤4 levels), node CRUD + move (merge-delete: children + placements move to parent); outline **draft → review/edit → commit** flow unchanged (LLM drafts 2 levels; commit writes depth-1/depth-2 nodes); **scoped assignment (8A/9A)**: material_links per node via `/nodes/{id}/materials` (course level = root), `/courses/{id}/materials` listing, per-node manual allocate/deallocate in the outline tab and the workspace Materials tab (**MaterialPickerDialog** catalog picker — folder-tree sidebar, breadcrumbs, fuzzy filter, multi-select incl. whole-subtree/select-shown, assigned-locked rows, linked-source browsing with ingest-&-select, one-click batch allocate, **upload row into the browsed folder w/ auto-select + workspace *Upload files* action & empty-state dropzone (unfiled → auto-allocated, 2026-08-21)**; grid/list `ViewToggle` + right-click Open/Remove-from-node menu since 2026-08-21), drag-to-reparent; read-status (B16) per profile (`unread/reading/studied` + progress); **course deletion purges all owned content** (materials+extractions+FTS+vec, folders, tree, quizzes, exercises, flashcards, notes, chats). Frontend: Courses list + **unified NodeWorkspace (9B)** — one scaffold for the course root (`/courses/$cid`) and every node (`/courses/$cid/n/$nid`; old `/chapters/$nid` URL redirects for one release), routable tabs overview/materials/notes/concepts/practice/tutor (Cards merged into Practice as a Flashcards segment 2026-08-26; `?tab=cards` deep-links to it; underline tabs with icons + tree-count badges incl. a due-cards badge on Practice — restyled from pills 2026-09-01), single-row breadcrumb header (last crumb = bold page title + course accent dot, `aria-current="page"`; no separate title/summary block — 2026-08-27), depth-aware **Study here** (quiz generated at the node, jumps into the runner) and **Ask about this node** (chat session bound to the node, opened in the sidepanel — 2026-08-27), children-as-cards with quick actions, recursive outline editor (9A) embedded as the root overview tab, **node creation in the Overview action bar (2026-08-23: root Structure card and the inner Subsections "Add child" button retired — every node's bar adds Add child (inner) or AI outline + Add node (root) next to Compose/Review/Cheat sheet, with an inline title form below the bar; the sidebar right-click still works)**, scope chips on quiz/exercise/note rows (id→title map from the tree), generate flows default to the current node with a this-node/whole-course picker, concept coverage management (9C: per-node cover/uncover + add-coverage picker over the course graph), node-bound tutor tab (9D: `?node_id=` session list + CTA), palette node actions ("Quiz me on X" / "Open X", depth-indented, depth ≤ 2), **notes-in-context restructure (follow-up)** — NotesTab = search + tag chips + load-more over the node roll-up, rows/create/draft open `NoteEditorDrawer` via the `?note=` search param (no flat notes page, no /notes nav; `/notes` URLs redirect); **practice-in-context
restructure (follow-up)** — the Practice tab is the quiz+exercise home
(rolled-up lists with scope chips, question counts, difficulty, export/.qpkg/print on
quiz rows — **now in the row/grid context menu with Rename/Delete +
grid/list toggle (2026-08-21)**, per-row similar on exercises, generate quiz/exercise with this-node/whole-
course scope, quiz ImportDialog course-prebound, DrillsCard bound to the workspace
course; `/quiz` + `/exercises` flat pages removed, URLs redirect to `/courses`;
runners `/quiz/$id` + `/exercises/$id` unchanged as focus modes; palette fuzzy-searches
quiz/exercise titles into the runner/player, flat nav actions gone); **outline tree
collapse + virtualization** — per-node chevron collapse, flattened visible rows
rendered plainly ≤40 or via `@tanstack/react-virtual` (dynamic measurement) above;
**structure sidebar** — `GET /courses/{id}/tree` now carries per-node direct counts
(materials/notes/quizzes/exercises/flashcards, grouped-count queries); the workspace
gained `NodeTreeSidebar` (left panel, sticky, hidden <md + header toggle):
whole-course clickable tree with chevron expand/collapse, auto-expand of the
current node's ancestors, current-node focus style + `aria-current`, non-zero
count badges with tooltips, node total, expand/collapse-all, virtualization above
40 visible rows, tab preserved on navigation, **tree editing** (right-click menu:
add child / rename / delete with merge-confirm; inline forms; drag-to-reparent;
panel-wide right-click on non-row areas acts on the active node — falls back to
the course root, filter input keeps its native text menu);
**embedded outline tree retired** — root overview carries a compact Structure card
(AI outline draft/commit + add node; `OutlineActions.tsx` replaced
`OutlineEditor.tsx`); **chapter/section wording retired**
from the outline UI (single node/child vocabulary — `Add node`, `Node title`);
** round**: persisted open/expanded state (localStorage), fuzzy node
filter, keyboard navigation (↑/↓/→/←/Enter, aria-activedescendant),
drop-between reordering (before/after/into edges), material-drop assignment
(`application/x-sa-material` onto rows), study telemetry per node
(`studied`/`cards_due` in tree counts → progress ring + due badge),
scope/assigned-to chips deep-link into the node workspace, **undo node
delete** (snapshot registry + `POST /nodes/restore` + sidebar undo toast);
right-click → **Study…** opens the generic `EntityActionMenu`
via `courseNodeSource` (ask/quiz/exercises/flashcards/study guide/write note,
node-scoped; handlers shared with the mindmap through
`useEntityActionHandlers`); materials open **in place** from the
Materials tab — `MaterialDetailDrawer` over the workspace (`?material=` param,
shared `MaterialDetailBody` with the library page, FocusShell overlay chrome);
uniform **`TabActionBar`** as every tab's first element (one primary
action per tab — except the Practice tab's two peer generation actions, both
primary since 2026-08-21; ghost secondaries since 2026-09-01, built-in pending spinner,
right-aligned info slot — see [history](dev/history.md) 2026-08-21); ** (2026-08-22)**:
the Materials tab gets the library create grammar via the shared
`useCreateMaterialMenu` hook — **New…** primary menu (text/Markdown file w/
rich editor, folder, uploads) + right-click pane menu + rectangular marquee;
new files auto-allocate to the node, new folders assign to the node
  the new-file dialog stays open after Create so you can keep editing
  (Save writes without closing, Done exits — 2026-08-22 follow-up); header **node settings popover**
(title/description/AI instructions; badge when hint set; course PATCH syncs the
root node); the **Practice tab is one merged list** — quizzes +
exercises share one `EntityItems` surface with kind badges and a single primary **New
practice** action (extracted to `features/practice/PracticeTab.tsx`), unified
selection/move/delete/rename/context-menu grammar (per-kind extras preserved: quiz
export/.qpkg/print, exercise similar), while the generate entry point is the unified
**practice**-task builder in `GenerateDialog`; **item detail popovers (2026-08-22)**: the
shared `EntityItems` render a hover-revealed `InfoButton` (modular `InfoButton`/`FieldLabel` +
`info`/`infoTitle` on `EntityItemEntry`) next to the title in list/grid layouts, and the
practice-builder fields/chips show per-option details — all ℹ buttons open on **hover or
click** (`Popover.openOnHover`); ** (2026-08-23): the cheat-sheet action is a dropdown menu** (`TabAction.menu` → shared `PopoverMenu`): no sheet → Generate cheat sheet…, sheet exists → Open existing / Regenerate cheat sheet…; both generate items open the compose builder pre-locked to `cheat_sheet` (full context controls) and the result previews inline; the dedicated `POST /nodes/{id}/cheatsheet` + `cheat_sheet_markdown` prompt are retired — `POST /materials/compose kind=cheat_sheet` is the sole cheat-sheet path (one-live-artifact regeneration); remaining: mistake-notebook → node links (needs
a backend node binding) |
| Chat RAG (P7) + contracts engine | done | Migration 0005 (chat_sessions/messages, ai_interactions). Working: sessions + messages APIs; RAG turn (course-scoped chunk retrieval → prompt with numbered sources → `chat` task via gateway); **contracts engine live** (`citation_if_context`, `citations_in_range`, `max_words` — deterministic; repair loop 1 round); citations parsed to chunk/material/quote + grounded flag; every turn audited to `ai_interactions`; **token streaming over WS** (`delta` events; transport via LangChain chat models since 37A/ — OpenAI-compatible `reasoning_content` via `CaChatOpenAI`, Anthropic/Google `thinking` blocks; retry + fallback + real `usage_metadata` token accounting, see AI infrastructure row); **math tools** (`CALC` sandboxed numeric eval, `SYMPY` solve/simplify/diff/integrate/expand/factor/limit — tool lines extracted, executed, results fed back, stripped from final answer; max 2 tool rounds); **entity mentions (11A)** — session-stable handle registry (0022), resolved mentions stored per message, advisory `mentions_in_range`; **composer attachments (2026-08-21)** — "+ menu" (materials/notes/quizzes/exercises/courses/upload→*Chat uploads* folder), `attachments` on send → registry + user-message chips, READ covers Q/E; frontend chat sidebar with progressive markdown+KaTeX rendering, animated thinking dots, **per-call tool cards (2026-08-25)** — `tool_call` WS events + persisted `chat_messages.tool_calls` (0035) render every `CALC`/`SYMPY`/`READ`/`STATE`/`PLOT` as a collapsible `ToolCallCard` (name + argument, click to expand args + math result; READ shows `read N chars`, content stays model-only), **new-chat-on-open with deferred session creation (created on first send; the sidebar adopts the session in place and stays a sidepanel — 2026-08-25)**; **node-bound sessions (9D)** — create/list by `node_id`, workspace "Ask about this node" + Tutor tab; **since 2026-08-27 every node-ask opens the sidepanel pinned to the new session** (store-driven; full-page ⤡ collapse carries its session back into the panel, existing-session rows still open `/chat/$chatId`). **Turn trace + tool-call registry + streaming perf (2026-08-25)** — every assistant message persists a `trace` doc (0036): run_id, model, latency, input/output tokens, repair count, and a `rounds` timeline with per-round start/duration/phase; the WS stream carries `node_started` frames (thinking/computing/reading/plotting/repairing) and `tool_call` frames with `status`/`duration_ms` (family vocabulary since); provider reasoning is captured best-effort into `trace.thinking` (`Gateway.stream_events`; OpenAI `reasoning_content`, Anthropic `thinking_delta`, Google `thought`). Frontend: `useStreamBuffer` batches deltas to animation frames, the live bubble renders plain markdown (`StreamingBubble`, KaTeX deferred to the finalized message), `MessageBubble` is memoized, the 800 ms poll is dropped; `ToolCallCard` dispatches through `features/chat/tools/registry.tsx` (per-tool result views + duration/status chips) and a `TraceTimeline` renders the phase/tool timeline + reasoning disclosure; live `TurnTraceStatus` shows phase + elapsed during streaming. **Live reasoning stream + show/hide (2026-08-25)** — when the provider emits reasoning (`reasoning_content`/`thinking_delta`/`thought`), it streams into a collapsible `ReasoningBubble` (chevron toggle, `ca-chat-reasoning-open` preference) separate from the answer; the captured text also lands in `trace.thinking` for the `TraceTimeline` Reasoning disclosure. **Chat resource tools + shared MCP registry (2026-08-25)** — `mcp_resources.py` is a single `RESOURCE_TOOLS` registry (module-level functions) consumed by both the MCP stdio server and the chat; the chat gained `COURSES`/`NODE_OVERVIEW`/`NODE_QUIZZES`/`NODE_EXERCISES`/`NODE_NOTES` (line grammar, `here`/`T#` resolution, budget 5/turn, `tool_call` events with timing); `GET /ai/tools` lists only chat tools, `GET /ai/mcp` serves the MCP tool list + command to the new Settings → MCP server tab. All named slices landed; skills DB versioning (J5) is built — version/activate/restore/diff routes live in `api/skills.py` |
| Quiz engine + quizgen (P4) + score page (basic) | done | Full engine + UI (see [history](dev/history.md) 2026-08-19 ×2). Tail completed this round: **MathLive equation input** (shared `MathInput`, React-delegated events); **saq/v1 export/import** (export per quiz; import with dry-run validation preview — same validators as quizgen, imported questions graded identically; provenance `saq/v1`); distractor→misconception tags now land on wrong answers/mistakes; **Scores page** (History: attempts w/ score coloring; Mistake notebook: stem excerpts + error tags). Phase 5b added **practice-mode question help** (see Exercises row). Runner on shared `FocusShell` (context breadcrumb, details meta, progress dots) + `?from=` origin-return; `GET /quiz/activities/{id}` single-object. `quiz.generate` accepts `question_types` (allowlist — quizgen blueprint + repair-loop validator enforce it; unknown type → 422) and `shuffle` (questions persisted in randomized order; single/multi options shuffled with answers + misconception tags remapped); `QuizRunner` gains a **per-attempt Shuffle toggle** (localStorage `ca-quiz-shuffle`, default off) that randomizes question order and option display order while mapping submitted choices back to stored indices — grading/analytics untouched. `numberline` question type + step input kind answered by clicking/dragging on an interactive number line (`components/answers/NumberlineAnswer`), graded by deterministic region math (`math/regions.py`: tolerance, interval containment, boundary-kind strictness, Dice partial credit); `QuestionOut.input` exposes {widget,min,max} publicly; report rows carry `question_type`+`response` for replay. `table_fill` question type — per-cell graded grids (text/numeric/equation checkers per cell, locked display cells, partial credit), public grid spec on `QuestionOut.input`, `TableFillAnswer` in the runner + practice builder. `composite` question type — 2–4 typed parts with deterministic follow-through credit (SymPy relations over prior answers, proven at generation), per-part feedback + `follow_through` flag, `CompositeAnswer` in the runner + practice builder. `graph_read` question type — server-computed curve in the stem (model authors only expression/domain/target), computed expected reading (value or nearest-point), read-a-value + click-a-point answers, `GraphReadAnswer` + plotly click hook. `code` question type — Python runs in bundled Pyodide in the webview (no server execution, offline), visible tests, in-page comparison + backend payload re-verification (`math/code.py`), `CodeAnswer` editor in the runner + practice builder. item-level Elo (`math`-adjacent `services/study/elo.py`, migration 0051 `item_stats.rating` + `concept_skill_ratings`) — practice answers update question + student cell ratings (K 32→8, exam-excluded), focused generation targets the student's rating, item analysis gains `elo_outlier` |
| Exercises & tutor (P5/P5b) | done | **Exercise kinds (B3)**: `exercises.kind` registry — `multi_step`, `card_*` (flashcards, 0026), structural `matching`/`ordering`/`categorize`/`fill_blank` (deterministic), **AI-rubric `explain`/`error_spot`/`correct_solution`** (deterministic-first, `grade.freeform` skill, rationale feedback, AI-graded badges); kind picker in GenerateDialog; engines chain/exact/struct/fsrs/rubric. Migration 0007 (exercises, exercise_steps, exercise_sessions, step_attempts) + 0008 (quiz_help_events, chat_sessions.context). Exercise CRUD + steps; sessions (socratic toggle); step answers checked via equivalence chain w/ error classification; **hint ladder 1–5 with leak guard G11** (`no_answer_reveal` proves no hint math answer-equivalent; repair loop max 2; level 5 lifts the guard); ladder never skips (server-enforced); every hint audited; independence score at completion; session transcript endpoint.: player on shared `FocusShell` (context breadcrumb, details meta, step progress) + `?from=` origin-return; `GET /exercises/{id}` single-object. **Phase 5 remainder this round**: `exgen` task + pipeline (LLM exercise generator — validators parse every expected answer via the chain, invalid drafts rejected after repair loop); **similar exercises** — isomorphic variants with answers proven non-equivalent to source; **error-pattern drills** seeded with the G10 calculus taxonomy (8 patterns), counts from the mistake notebook; **Generalized drills**: `error_patterns` DB table (0031, code-seeded per `course_type` — G10 under `math`), course-scoped pattern resolution + counts (`GET /exercises/drills/patterns?course_id=`), deterministic detectors (`sign_slip`, `dropped_factor` proven by the equivalence chain at grade time — no LLM), `pattern.discover` skill proposing new patterns from recent wrong answers (HITL approve/dismiss → `POST /exercises/drills/patterns`), subject-agnostic drill prompt; DrillsCard shows Seeded/Discovered + *Find more patterns*; **P5b quiz-question help** — practice attempts get the hint ladder per question (levels 1–4 pre-submit, 5 post-submit, no-skip), exam mode refused server-side, help events stored (quiz_help_events) and copied onto answers.help_events, "ask about this question" opens a chat session bound to the attempt running under the chat no-answer wrapper (contract-extended with expected_candidates + forbidden_texts for choice questions) until the question is answered. Bug fixed en route: solveset stage wrongly equated expressions sharing root {0} — now equations-only. Frontend: exercise player, generate/similar/drills UI, quiz runner hint cards + ask button (practice only), shared chat store (sidebar opens on a bound session). exercise generation is reachable from the unified Practice tab via the `practice`-task builder (one exercise per chosen kind); engines unchanged. `numberline` step input kind checked by deterministic region grading (`math/regions.py`). drills + generic error_spot are proven error-spotting exercises (equivalence-chain proof of exactly one wrong line; detector-seeded flaws for `sign_slip`/`dropped_factor`); pick + chain-graded correction (`requires_fix`), legacy pick responses still deterministic; patterns endpoint gained `spotted` counts (DrillsCard chip) |
| Notes, handwriting, flashcards (P2/P8) | done | Slice 1 done. Migration 0009: notes (blocks body + search_text, owner binding, pinned), note_drawings (strokes kept as source of truth + content-addressed PNG + re-runnable OCR w/ version counter), flashcards, fsrs_states, review_log. Notes API + UI (markdown editor, search incl. OCR'd handwriting via search_text, handwriting canvas **inside the shared MarkdownEditor** — pen-button modal + host-injected `DrawingAdapter` (`create`/`update`/`reocr`/`remove`, 2026-08-22), **rewritten as an infinite canvas (2026-08-28)**: unbounded logical space with wheel-zoom-to-cursor, middle/Space/hand pan, floating zoom bar (−/%,+,Fit,1:1), fullscreen dialog toggle, crop-on-save (bbox + 24 px pad; `view` metadata column 0046 restores exact 100% scale on re-edit), natural-size image rendering, toolbar Σ/diagram insert buttons, `notes_ocr` vision task → markdown (LaTeX for any math), re-transcribe; **drawing OCR runs as a background `drawing_ocr` job — saves/re-OCR are instant, a *Transcribing…* placeholder resolves over the `jobs:{id}` WS topic (`useDrawingOcrSync`), failures are retriable jobs, vision payloads are capped (`ocr_image_max_edge`, Settings → Search & OCR) and WebP-re-encoded**); **inline AI helper (2026-08-22): the shared editor's ✨ button → `AiHelperPopover` (transform presets + free-form prompt + Context/Course-material chips, streamed preview, human-gated insert; **presets are always enabled — with no selection they transform the whole note** (scope pill Selection/Whole note, "Replace note" whole-document insert in review; 2026-09-05); **review is tabbed Diff/Formatted/Raw** — gitlens-style side-by-side `TextDiffView` (`-`/`+` gutters, `+N −M` stats, expandable unchanged-line folds highlighting each changed block, word-level intra-line highlights, source line numbers, prev/next change navigation, virtualized rows; 2026-09-05), markdown preview, editable raw, plus a compact left Original pane on wide panels; streamed deltas coalesced so streaming never blocks the UI; 2026-09-05; **movable + resizable floating window** — grip to move, edge/corner handles to resize, always clamped inside the window so action buttons stay visible, 2026-08-22)** — NoteEditor passes course/node context; **drawing delete (2026-08-22)**: ⋯ menu (inline + unreferenced cards) has a confirmed **Delete drawing** → `DELETE /notes/{id}/drawings/{did}` — inline refs dropped from the body, OCR text out of search; **list rows are uniform entity items (2026-08-21): grid/list toggle, kebab + right-click Rename/Delete (deleteNote finally wired into the UI)**; **selection parity with the Materials tab (2026-08-22): rectangular marquee via the shared `MarqueeSurface` (with the Materials tab), no "N selected" banner, bulk Move to node…/Delete in the multi-select context menu**. **Multi-item drag (2026-08-22): note rows are draggable — a selected-note drag carries the whole selection, dropping onto a sidebar node moves every dragged note**. **Crash-safe editing (2026-08-21): debounced autosave + retry + status chip, localStorage draft mirror + recovery banner, unmount/beforeunload flush, `base_updated_at` 409 stale-write guard w/ reload-or-keep-mine UI. Version history (0027): server-side coalesced pre-write snapshots (≥10 min / `force_version`, cap 50), History dialog w/ preview + undoable Restore + Save-version-now.** Flashcards: `flashcards` task generation (basic/cloze/reverse; validators incl. cloze-deletion + duplicate-front rejection vs existing cards; repair loop; audited) from notes / material extractions / mistake notebook; manual cards; **stored as `card_*`-kind exercises since (migration 0026 — table dropped, `/flashcards` API unchanged)**; FSRS-4.5 scheduler in pure Python (`app/scheduling/fsrs.py`, desired retention 0.9); due queue + review flow (Again/Hard/Good/Easy → interval, review_log). Frontend notes UI lives in the workspace (NotesTab list + `NoteEditorDrawer` overlay via `?note=` param) with a standalone `/note/{id}` page; command palette note-title search. Slice 2: **Anki.apkg import/export** (hand-rolled `app/pipelines/anki.py` — no anki dependency; round-trip tested; cloze `{{c1::}}` detection; import → `source=anki_import` cards); **C18 handwriting input** on text/numeric/equation quiz answers (write mode → DrawCanvas → `POST /quiz/recognize` via notes_ocr → "interpreted as" candidate chips — OCR proposes, the student confirms; strokes + input_mode stored on the answer; grading only ever sees confirmed LaTeX); **AI note actions** (P9: summarize/cleanup/explain/expand, contract-bound, audited as note_action; AI dropdown + editable result drafts w/ append+close); **chat "latest notes" context slot** (latest 3 notes incl. drawing OCR appended as uncited background context); "Make flashcards" button on notes. ** (2026-08-21): lossless body round-trip — blocks store verbatim text, boundary-aware rejoin (legacy-compatible), autosave never rewrites the editor (caret/multilines/undo survive); drawings render once (inline ⋯ menu: edit via PUT strokes+PNG / run OCR / copy; OCR-off clears stale text; canvas footer = OCR toggle + Save drawing); "OCR" vocabulary + extraction-only prompt; undo/redo buttons; editor body scrolls under a pinned toolbar.** The shared `MarkdownEditor` runs on Tiptap 3 (the 8C rich-editing upgrade); the extraction editor adopted it in. |
| Analytics/diagnostics (P7 first slice) | in progress | Migration 0010: concept_skill_stats, daily_rollups, item_stats, study_goals. `services/platform/metrics.py` = single source of truth (doc 10 definitions): weakness matrix (concepts×skills, sample-size aware — <3 answers flagged not-enough-data), error-pattern profile (totals + 7d trend), speed–accuracy quadrants (fluent/rushing/effortful/struggling vs expected time), item analysis (p-correct, avg-time ratio, distractor selection; n≥20 + p outside [0.1,0.95] auto-flags question `review`), streak/daily-history/XP/level, due-card counts, recommendations engine (review > weak cells [conceptual→read, else drill] > strong-but-stale challenge; each with evidence numbers; exam attempts excluded from mastery). API: /analytics/overview, /diagnostics, /recommendations, /items, /goal (PUT), /materialize (writes rollup tables + question flags). Frontend: **Today screen** (streak, goal ring w/ editable daily goal, due reviews, next-best-action cards with evidence + one-tap actions, 90-day heatmap), **Scores page → 4 tabs** (History, Diagnostics w/ matrix heatmap + error tags + quadrants, Tips, Mistakes). Slice 2: **weak-area sessions (H4)** — quiz generate accepts topic+skill focus (FOCUS TOPIC / SKILL FOCUS directives in the quizgen prompt; topic-scoped retrieval; title carries topic); Today drill/challenge buttons generate a targeted quiz and jump straight in. **Backup/restore (I6)** — `GET /backup/export` = consistent sqlite snapshot (backup API, converted to rollback-journal so archives are portable) + all blobs + manifest (`ca-backup/v1`); `POST /backup/restore` validates zip+manifest+integrity+alembic history, replaces DB (WAL sidecars removed) + blobs, re-runs migrations, reseeds; Settings→Data tab. **Automatic backups (2026-08-21)**: BackupScheduler (startup + interval), post-write archive validation, 14+8 daily/weekly retention, optional sync-folder copy, boot integrity check w/ auto-recovery + quarantine, `GET /backup/status` · `PUT /backup/settings` · `POST /backup/create` · `POST /backup/{name}/restore` · `DELETE /backup/{name}`, Automatic-backups card in Settings→Data. **Print export (I16 first cut)** — print CSS (rail/buttons hidden) + Print on quiz rows. Remainder: rollups on quiz-finish (`/analytics/materialize` is still a manual call); mastery coloring shipped on the concept graph and the tree's progress ring is live |

## Open issues

- **Delete-during-ingest hardening — RESOLVED (2026-08-31)**:
  in-flight jobs are now cancelled (cooperative report checkpoints + cancel flags +
  commit-time stale re-checks) instead of failing on the FK or committing into a
  purged entity; queued jobs are marked `cancelled` at purge time. See the
  [history entry](dev/history.md).
- **JSXGraph uses `eval` internally (C, 2026-08-24)**: `jsxgraph`'s bundled
  JessieCode/math evaluation (`createFunction`/parser) calls `eval`/`new Function` on
  expression strings — library code, not ours, and reachable only via the `geo` block's
  construction script in the local sandboxed shell. Accepted for now (G5's approved
  library); revisit if the `geo` script source ever widens beyond app-generated content.
- **Frontend suite flake watch items + the `frontend/dist` suite dependency —
  RESOLVED (2026-08-31)**: LazyNoteEditor Suspense race, folder-cascade
  sqlite contention, and the chat-turn timing flakes are fixed by waiting on
  observables (SPA-independent test client, queue-drain waits, 15 s deadlines);
  a fresh worktree now runs the backend suite without `pnpm build`.
- **Desktop shell white screen (RESOLVED 2026-08-28)**: the SPA loads and runs
  inside WebKitGTK (server logs show index/assets/health all 200; a screenshot
  harness showed the DOM renders) but the user's window shows white. localStorage
  crash already guarded (`abec8bf` + boot error surface). **Root-caused and fixed
  (see [history](dev/history.md)): the packaged builds' white screen was missing `gi.overrides`
  in the frozen bundle — pywebview's opacity fade-in threw
  `TypeError: Must be number, not method`, leaving the webview fully
  transparent.** Fixed via `collect_submodules('gi.overrides')` + system
  typelibs/schemas in the spec; pixel-probe now shows the UI painting in the
  frozen onedir and the rebuilt `.deb`/`.AppImage` smoke-test clean. Dev-mode
  white screens (recorded 2026-08-21…27) no longer reproduce on this machine
  today and were likely the same class of failure via different import-order
  timing; `pnpm webapp` remains the browser-first fallback.
- **WebKitGTK spike: PASSED** (user-verified 2026-08-18 on Linux Mint / snap VS Code
  terminal, after env sanitization).
- **Local embeddings (resolved, 2026-08-31 · landed 2026-09-01)**:
  sentence-transformers/bge-m3 clause is **superseded by the in-process rule** — no
  in-process ML models, ever; local embeddings = any OpenAI-compatible local server
  (Ollama `/v1/embeddings`, llama.cpp, LM Studio) via the existing `embeddings` task.
  Vector search degrades to FTS-only until the user assigns an embeddings model.
  **The discovery path landed (2026-09-01)**: local presets + detect-local +
  wizard wiring; the embeddings path was verified live against Ollama
  (`nomic-embed-text-v2-moe` → chunk vectors → hybrid search) and embeddings calls
  now write `ai_interactions` ledger rows (they had bypassed the ledger).
- **Golden fixtures need real material (user action)**: drop ~20 scanned math pages +
  ~10 worst handwriting photos into `backend/tests/fixtures/golden/{pages,handwriting}/`
  per its README (real scans, not synthetic). The regression gate now
  exists: `tests/evals/test_ocr_golden.py` +
  `ocr_thresholds.json` measure per-page routing, native extraction and hybrid
  assembly, and `expected/<stem>.md` is the recorded expectation per fixture;
  three synthetic fixtures prove the mechanics until the real scans land.
- **Flaky tests under parallel workers (observed 2026-08-28, twice) — RESOLVED
  (2026-09-01, see [history](dev/history.md), "load-immune poll deadlines")**: both chat-area
  races were deadline blows, not product races — `test_chat_branches.py` poll
  helpers now use 30 s deadlines and `wait_until`'s timeout error dumps the
  last polled messages; `test_failed_turn_emits_turn_error_and_fails_job`
  polls the DB for the job row (never asserts right after the WS event) and
  its `wait_for_condition` timeout error dumps the last observed event types /
  job status (2026-09-05).
- pnpm was bootstrapped via corepack on this machine; CI uses `pnpm/action-setup@v4`.
- Bundle split landed; entry 697 kB min / 192 kB gzip, vendor chunks
  cached. **Katex dedupe done (2026-08-21):** the direct dep was
  aligned to ^0.16 so the whole tree (rehype-katex/remark-math/mermaid/
  markmap-lib) resolves one katex@0.16.47 — the boot-loaded katex chunk dropped
  ~781 → 521 kB min (~260 kB saved); rendering verified by the block suites.

## History

The narrative record — round as-builts, the full dated changelog and the
incident post-mortems — lives in [dev/history.md](dev/history.md). The
post-mortems are the only home for some invariants (e.g. the chat turn-lock
scope and the stream tail-loss flush); read them before touching those paths.
Release notes stay in
[CHANGELOG.md](https://github.com/neuronection/study-assistant/blob/main/CHANGELOG.md).

## Feature build ledger (moved from user/features.md, 2026-12-22)

P0/P1/P2 refer to the product plan (vision tiers). "—" means not started; see
`docs/STATUS.md` for phase placement of the gaps.

## Ingestion & library

- ✅ Upload PDFs (text layer via PyMuPDF; scanned via OCR task), images, Markdown,
  plain text; content-hash dedup **per course** (re-upload to the same course =
  cache hit; the same file in two courses = two materials, one blob on disk) —
  B1/B2/B3/B8; **every material belongs to exactly one course (no global library;
  uploads require a course)** — Phase 8A; **uploads accept `node_id`**
  (assignment ride-along in the same request, dedupe hits still assigned)
- ✅ Versioned extractions; originals kept forever in the content-addressed blob
  store; `GET /api/v1/blobs/{sha}` serves them — B4
- ✅ Side-by-side original ⇄ extraction QA editor (**rich Tiptap editor since
   — tables, links and LaTeX math round-trip byte-identically behind the
   fidelity guards; supersedes the old textarea**); saving
  creates a new version, re-chunks, re-syncs search, re-embeds — B7
- ✅ **Text-file viewer vocabulary (2026-09-05)**: text/Markdown materials open
  with **Formatted / Raw text / Description** tabs instead of
  Extraction/Original/Side-by-side (redundant for authored files) — Formatted
  is the rendered extraction, Raw text shows the markdown source, Description
  shows the material's **description** (new nullable `materials.description`,
  set at creation or via `PATCH /materials/{id}`). Edit mode splits into
  **Content / Description** tabs (Save persists both), and the new text/Markdown
  file dialog has the same tab pair
- ✅ **Save as material**: one explicit verb turns the
  QA-edited extraction into a standalone md material (provenance `derived`,
  own blob, standard ingest); it also lands where the original lives — the
  source's node assignments are copied and, when derived from a node
  workspace, the opened node is linked too (merged, no duplicates);
  content-hash dedup applies — an identical existing material is returned
  instead (`deduped`, left untouched); the original is never modified.
  **Filesystem-style naming: the derived material is named after
  its source (`report.pdf` → `report.md`) — the source's own title doesn't
  collide; any *other* material with the same name in the target folder does,
  and gets a zero-padded counter (`report_01.md`, `report_02.md`).**
  **Batch verb: right-click one/many selected files in the Library
  or a node's Materials tab → Save as material / Save N as materials — one
  `POST /materials/derive` request, per-source outcomes (`created` / `deduped`
  / `skipped: no extraction`), sources without an extraction never block the
  batch; listings carry `has_extraction` so the menu item gates precisely.**
  **Drawings come along: the derived material copies the
  source's drawings and remaps `sa-drawing://` ids so it is self-contained.**
- ✅ **Material drawings**: text/markdown materials own
  drawings exactly like notes — `material_drawings` + `sa-drawing://` refs in
  the extraction markdown. The extraction QA editor gets the **pen button**
  (shared `DrawingAdapter`), drawings render inline in the reading view, OCR
  joins search + AI context, and **Export .md** downloads the material with
  drawings embedded as base64 images (self-contained single file); strokes stay
  editable while the file lives in the app. The **new text/markdown file dialog
  has the pen too** — drawings buffer in memory (placeholder refs, data-URI
  previews) and are committed with the create (create material → POST drawings →
  remap refs → save extraction); nothing is created until the user clicks Create.
  **The dialog stays open after Create**: Save writes again without closing (new
  drawings committed by the next Save), Done closes it (2026-08-22).
- ✅ **Infinite drawing canvas**: the handwriting canvas is
  unbounded — **scroll zooms toward the cursor**, **middle-drag / Space-drag /
  hand tool pans**, and a floating bottom bar has zoom −/%, +, **Fit drawing**
  and **1:1** (actual size); the canvas dialog (note editor + chat drawing)
  toggles **fullscreen**. Saves are **cropped to the strokes' bounding box +
  small padding** and store the exported region as `view` metadata
  (`note_drawings`/`material_drawings`, 0046), so **re-editing restores the
  exact 100% scale** and notes render drawings at natural size instead of
  stretching them.
- ✅ Virtual folders — **one folder tree per course** (nested, rename/move/delete-
  reparent within the course); Library page scopes by the selected workspace course
  and shows course chips in "All courses" mode — Phase 8A
- ✅ LLM index cards (summary, topics, key terms, difficulty, reading time) — B5
- ✅ Hybrid search: FTS5 BM25 + sqlite-vec cosine fused with RRF; FTS-only fallback
  when embeddings unassigned — B6; **typo-tolerant fuzzy tier** (trigram index +
  per-token verification; `services/search/` engine shared by library search, command
  palette, notes search and AI/RAG retrieval) + optional `course_id` scoping
- ✅ Job queue with progress streamed over WebSocket — B8
- ✅ Linked material folders (B15) as **symlink-style folder nodes** (L1): stat-first scans → new extraction versions, missing-file handling, content
  copied into the blob store; a source appears in the course tree with live
  browsing (virtual subdirectories), pending badge + explicit per-file/all
  ingest, dangling-target detection with re-link, rescan + reveal-on-disk,
  unlink keeps materials — never writes to a target
- ✅ File-manager context menus: pane (paste / new folder / new text·md file /
  upload / add linked folder / new course), materials (open / linked
  locations / cut / copy / assign-to-node / rename / delete with purge),
  folders (open / cut / paste-into / linked locations / rename / delete),
  links (open / rescan / reveal / rename / unlink); inline rename on tiles
- ✅ **In-tab folder browsing (2026-09-15)**: the course
  Materials tab drills into folders in place via `?tab=materials&folder=<id>`
  (back/forward + deep links), showing the folder's **full contents** —
  subfolders + materials from the standard library endpoints (shared
  `MaterialBrowser` component with the Library), breadcrumbs with a Materials
  root crumb, honest stale-id fallback, dock opening for folder materials,
  and Open / Open-in-library / Assign-to-node menus; linked-source folders
  browse over `browseSource` with subdirectory state, one-click ingest of
  pending files, and an "Open in library" crumb-row button in every browse mode
- ✅ **Needs placement (2026-09-15)**: `GET
  /courses/{id}/materials/unassigned` lists ready course materials visible at
  no node (direct link absent **and** not a member of any linked folder; cap
  40) — the course Materials tab shows a collapsible "Needs placement" strip
  and the Library course view lists them, each with an Assign… action reusing
  the node picker; the unassigned helper (via-folder counts
  as placed) is the shared compose wiring per the coordination note
- ✅ **Placement suggestions (2026-09-15)**: deterministic
  suggest-for-all in the needs-placement panel — `POST
  /courses/{id}/placement-suggestions` ranks candidate nodes by token
  overlap (material title + index-card topics/key-terms vs node
  titles/summaries/objectives/concepts; Jaccard + containment bonus, ≤3
  candidates each), renders evidence chips (`matched_on` tokens as tooltip)
  and places only on click — no LLM, works offline
- ✅ **Placement references**: library items show a small
  `Link2`+count badge when placed in the course tree (materials: direct
  `material_links` only; folders: the folder's own `material_folder_links`) —
  counts ride the list responses (`MaterialOut.link_count`,
  `FolderOut.node_link_count`, one grouped query each); right-click
  **Linked locations** (single selection) opens a read-only dialog listing
  each placement with breadcrumb, Auto/via-folder chips and rationale,
  deduped by node (direct wins), rows navigating to the node workspace;
  folders expose `GET /folders/{id}/links` (mirrors the material endpoint;
  the whole-subtree view stays in `delete-info`)
- ✅ **File-browser interaction grammar**:
  click / Ctrl-toggle / Shift-range / rubber-band marquee selection in the
  library; **single click selects, double-click (or Enter) opens** everywhere
  the grammar applies (library pane, workspace tabs);
  cut/copy/paste + Ctrl+X/C/V/Delete/Esc; drag-to-folder **move** with a
  multi-id payload (`application/x-sa-item`); **duplicate material** (copy
  shares the blob, deep-copies the latest extraction + chunks + FTS + index
  card, re-queues embeddings, fresh study state, no node links, "… (copy)"
  title); **assign-to-node** dialog for material selections; the workspace tabs
  (Materials/Notes/Practice) get the same selection with **placement verbs** —
  bulk unassign/assign, bulk delete (trash-undo where snapshots exist) and
  **move-to-node** for notes/quizzes/exercises
- ✅ Inline text/Markdown file creation (`POST /materials/text`) through the
  normal ingest pipeline
- ✅ Native-style folder picker for link targets (manual path + server-side real
  filesystem browsing via `GET /fs/dirs`)
- ✅ **Interactive mindmaps**: `mindmap`-kind extractions render as a
  pan/zoom `markmap` canvas (`MindmapCanvas`) instead of plain markdown; branches
  are selectable with a per-node action menu (ask / quiz / exercises /
  flashcards / study guide / write note / add-as-section / add child / edit /
  delete); the whole-map toolbar offers AI edit, **add root node**, **quiz/ask
  about the whole map**, and **History** — the extraction version list with a
  readonly preview and one-click **restore** (restore = new version, so it is
  itself undoable); the AI-edit preview shows the real interactive map
- ✅ **Unified material display**: one `MaterialRow`/`MaterialTile`/
  `MaterialList` family in `components/materials/` renders materials everywhere
  (library grid + list, workspace rows with drag/unassign, picker with
  assigned-lock and selection states, generate dialog) — status pill, read-state
  + progress, AI badge, rationale tooltip in one place
- ✅ **DOCX/PPTX/EPUB/HTML ingest (B10)**: office/web documents convert
  to markdown extractions at ingest (headings/tables/links/images; slide +
  speaker-note fidelity for decks; spine order for EPUBs), embedded images get
  their own `material_images` rows with async `image_ocr` transcription joining
  search/AI context, and unsupported types are refused at upload (422) — 47-A; audio/video (B13) lands with
  the lecture-ingest slice
- ✅ **Lecture audio/video ingest (B13)**: `.mp3/.m4a/.wav/.ogg/.opus/.mpga`
  and `.webm/.mp4/.mpeg` recordings transcribe through the provider **transcribe**
  task into normal markdown materials (searchable, quotable, quiz-generatable)
  with a metadata header and `transcribed` provenance; duration/bitrate are read
  at upload (mutagen) and oversized recordings warn before the provider sees the
  bytes; re-ingest re-transcribes into a new version
- — Perceptual-hash image dedup (B9), preprocessing (B11),
  version diffing (B12), watched import inbox

- ✅ **Material tags & ⭐ favorites (migration 0057)**:
  tag chips (add/remove inline) and a star toggle on the material header; the
  Library gains a starred-only filter, tag filter chips and **Star/Unstar in
  the material context menu** (single + multi-select); both fields round-trip
  in course bundles
- ✅ **Import from URL**: paste a page URL (Library
  "New…" menu or command palette) → it is fetched, converted to markdown with
  a provenance header, and lands as a standard searchable/READ-able material
  in the chosen course — with optional node assignment and an honest error
  when the page is unreachable

## Courses & structure

- ✅ **Folder→node mirroring (2026-09-15)**: a library folder tree
  becomes a node subtree — `POST /nodes/{id}/mirror-folder` reuses
  title-matched child nodes (case-insensitive, idempotent reruns) or creates
  them, folder-links each mirrored folder (its files attach implicitly,
  including files added later), caps at node depth 4 and reports deeper
  levels as `skipped_folders`; NodeWorkspace materials-tab folder menu
  "Mirror folder structure into nodes" shows created/reused + skipped counts
- ✅ Course workspace selector in the nav rail (**2026-08-26 consolidation**): one
  **course hub** under a logo header (approved matte PNG mark + wordmark, links home) — a
  popover switcher ("Select a course" placeholder when nothing is picked; rows with
  color-letter tile, subject + material count; fuzzy search box when >5 courses;
  All-courses row inside the listbox; Courses footer link) whose entries set the
  current course **and open its workspace**, plus a 2×2 shortcut grid (**Workspace /
  Materials / Notes / Practice**, `?tab=` deep links with active state) when a course
  is active, and a compact Create-course CTA when none exist; the flat nav below is
  Home · Courses · Tutor · Library · Scores — scoping Flashcards/Scores lists +
  generation + chat sessions + diagnostics/recommendations; study pages show a
  create-course-first gate when no course exists
- ✅ **Course-required study content**: every creation endpoint
  (notes, quiz/exercise/flashcard generate + create, drills, caq/qpkg/inbox
  imports, Anki import) requires a course — the frontend sends the workspace
  course, falls back to the single existing course, shows a required course
  picker in create/import dialogs, or an *open a course first* hint on one-click
  actions; legacy unbound content was migrated into a per-profile "Unsorted"
  course server-side
- ✅ **Scratchpad + Promote-to-course (2026-09-06)**: a
  per-profile hidden `origin=scratch` course (0053) is the home for
  exploration — notes, files, chat uploads and tutor chats work in it, hidden
  from the Courses page/rail until it has content (Home "Explore a topic"
  card), and excluded from exam forecasts and profile-wide recommendations
  (streaks still count). Right-clicking a scratch node offers **Promote to
  course…**: the subtree (nodes, notes, files, chat bindings) moves into a new
  real course, scratch-exclusive content moves with it, concept coverage is
  honestly dropped
- ✅ **Course genesis (2026-09-06)**: Home **Generate a
  course from a topic** → three-step dialog (topic+level → editable 2-level
  outline → generation options). `POST /courses/genesis/draft` drafts via the
  `outline` task with deterministic validators; `POST /courses/genesis` creates
  the course (`origin=genesis`, node `ai_hint` = objectives), enforces the
  genesis task budget (`genesis_task_cap` profile preference, default 60) and
  enqueues one cancellable **`genesis` job** that generates per chapter:
  `lesson` compose + 5-question quiz + 10 flashcards, per-task failure
  isolation (a failed task never blocks the rest)
- ✅ **`lesson` compose kind**: expository lesson
  (definitions → explanation → worked example → pitfalls) teaching from model
  knowledge when the node has no material; one-live-artifact per node,
  revision-aware regeneration that keeps the user's edits; also selectable in
  the compose builder like any other kind
- ✅ **Compose coverage honesty (2026-09-16)**: AI-composed
  documents now report how much of the scope's material they actually drew on —
  deterministic coverage accounting over the retrieval manifest (≥ 8 materials
  with < 50 % covered triggers one diversified second retrieval round before
  giving up), recorded in the material's provenance; the GenerateDialog result
  names the shortfall ("Built from 8 of 14 materials — 6 weren't retrieved.")
  and shows a review warning when coverage stays thin (`needs_review` — also
  finally surfaced for formula sheets); regenerating with better coverage
  clears the flag
- ✅ **Compose orphan-material awareness (2026-09-16)**: the compose
  builder (node/subtree scope) lists unplaced course materials ("N materials
  in this course are not placed at any topic yet.") with an opt-in checkbox to
  also draw on them (`include_unassigned`, default off) and a link to the
  course Materials tab for placing them; the coverage note includes them when
  checked
- ✅ **Validated practice sets (2026-09-16)**: composed
  practice sets are now authored as structured items and **every answer is
  checked server-side before saving** (SymPy equivalence for equations,
  distractors can't duplicate the answer, numeric values must parse — the
  quizgen validation machinery, extracted and shared); broken generations are
  repaired or refused (422), never saved with a provably wrong key. The
  document reads exactly as before (problems + answers section), and the
  structured items are stored in the material's provenance for future
  interactive practice
- ✅ **Per-extension documentation (2026-10-19)**: every
  bundled connector now explains itself in-app. The **Web sources**,
  **Discovery** and **Connectors** cards carry a **Docs** action opening a
  documentation dialog with a sidebar (Overview / Setup / Usage /
  Troubleshooting — and Security for MCP servers, including the
  external-process disclosure verbatim), so the connectors' behavior,
  limits and sharp edges are readable where you configure them
- ✅ **Custom MCP connectors (2026-09-16)**: bring your
  own source. Register an external MCP server (stdio, Streamable HTTP or
  SSE — auth tokens in the OS keyring) in **Settings → Tools →
  Integrations**, refresh to list its tools, and assign each tool a
  contract: **Discovery** tools appear as providers in the Discover dialog
  and behind chat DISCOVER; **Parser** tools (keyed by a URL pattern like
  `coursera.org/learn/*`) work inside Import & parse like any built-in
  parser. Servers launch on demand with per-call timeouts, stay disabled
  until you explicitly enable tools, every invocation is audited, all
  external output is validated app-side (invalid rows dropped, contract
  violations fail honestly), and per-server errors show right on the card
  — never a silent empty result
- ✅ **Chat discovery & attach proposals (2026-09-16)**: ask the chatbot to "find me a video on integration by parts"
  — the new **DISCOVER** tool searches across web, YouTube and site presets
  (with per-result provider badges) and can even be invoked as
  **`DISCOVER here`** to search for the current chapter/topic without typing
  a query (built deterministically from the node's title, summary, hint and
  concepts; falls back to the course, and is honestly refused when there is
  no course context). Results appear as citation chips — never saved or
  imported on their own. When the model finds something worth keeping it can
  propose **attach_link** {url, title, node}: approving creates a real link
  reference at the chosen topic (deduped on the normalized URL), previewed on
  the proposal card — approval is the only path from chat to material
- ✅ **Connected sources: one adapter family (2026-10-22)**: every source provider rides one reconciliation seam. Beside
  RSS/Atom, YouTube and site searches, the Web sources card now connects
  **WebDAV/Nextcloud** (app password, PROPFIND/ETag change detection, and a
  backup destination with upload/restore), **Google Drive** (OAuth2 with a
  loopback/PKCE browser flow, changes-API cursor, Google Docs/Slides/Sheets
  exported through the existing converter pipeline), **Dropbox** and
  **OneDrive** (same OAuth seam), a local **Zotero** collection (citation-
  complete link suggestions plus attachments) and local **Anki** decks
  (union-merged review logs recomputed deterministically into FSRS due
  states). Providers are catalog data: adding one is a catalog row plus an
  adapter class, never a migration. Sources report the family status
  vocabulary (`ok | degraded | failing | stale`, with needs-setup/reconnect
  conditions), and every item still lands as a suggestion — never an
  automatic import. RSS media enclosures become audio/video suggestions that
  accept through the existing transcribe path.
- ✅ **External web sources (2026-09-16)**: standing
  web sources that surface new material on their own — **RSS/Atom feeds**
  (feedparser over httpx with etag/last-modified resume), **YouTube channels
  and playlists** (yt-dlp flat extract, no downloads) and **site-filtered
  searches** (the slice-C search provider with a `site:` filter) — scanned on
  a schedule (per source, 15-minute politeness floor, 6 h default) by a
  deterministic scheduler: every new item lands as a **suggestion** in the
  Discover dialog (never a material, never auto-imported, zero LLM calls);
  a URL already saved or dismissed is never re-surfaced. Per-source enable
  toggle, manual **Scan now**, honest error badges (a dead feed shows its
  last error), overlap guard so slow scans never stack, and untrusted
  feed/yt-dlp metadata is HTML-stripped and http(s)-validated before
  storage. Settings → Tools → Web sources hosts the
  **Web sources** card with add/edit dialog (provider, URL, label, course,
  interval, per-provider options); sources are course-owned config that rides
  `sa-course/v2` bundles with fresh cursors on import
- ✅ **Suggestions: keep track + Discover UI (2026-09-16)**: found
  material no longer vanishes. Every discovery result row is annotated with its
  tracking state ("Saved" / "Dismissed"), and the new **Discover dialog** (in
  the create menu of the course Materials tab and the Library) searches across
  the enabled providers with per-row verbs — **Open** external, **Attach as
  link** (slice A, placed at the current node), **Import & parse** (slice B job
  with live polling), **Save for later**, **Dismiss** — plus a **Saved &
  dismissed** section listing every tracked suggestion with status chips,
  restore, re-pointable attach, open-material shortcuts and **Forget**.
  Suggestions are one row per normalized URL per profile
  (`material_suggestions`, migration 0062): attaching or importing links the
  row to its material, deleting that material reverts the row to `suggested`,
  deleting the course removes its rows (scratchpad rows survive), and Settings
  → Providers gains the **Discovery** card (web / YouTube toggles + site
  presets with kind and enable flags, honestly gated on a configured search
  provider)
- ✅ **Discovery provider registry (2026-09-16)**: one
  normalized search across pluggable providers — Web (the existing Tavily/
  SearXNG integration), **YouTube** (yt-dlp flat search, typed `video` with
  duration/channel), and site-filtered presets (**Khan Academy** ships
  built-in; no first-party Coursera/Udemy — a user may add their own site or
  an MCP connector later). `POST /discovery/search` returns normalized rows
  (kind from a closed vocabulary: video/course/article/exercise/other) with
  per-provider errors surfaced honestly — partial results render, silence
  doesn't; nothing is ever persisted by a search
- ✅ **Parser registry & YouTube transcripts (2026-09-16)**:
  the "Import & parse" verb on link references is now real — an ordered
  parser registry (YouTube → direct file → HTML) runs as a cancellable
  background job: YouTube URLs gain a **searchable, timestamped transcript**
  (`[mm:ss]` anchors, manual captions preferred over auto-generated, the
  material's language first) plus channel/duration metadata; direct file URLs
  (`.pdf`, `.md`, `.docx`, `.mp3`, …) download into the standard upload path
  and land like any upload; plain pages parse via the same HTML conversion as
  the URL importer. No captions? The reference card says so honestly and
  offers **Transcribe audio instead** (yt-dlp audio download into the
  existing transcription pipeline). Re-parsing creates a new version —
  restorable from history. Extractor breakage (a known YouTube reality) fails
  loudly with a "try updating yt-dlp" hint, never a silent empty transcript
- ✅ **Async compose with progress and cancel (2026-09-16)**: the compose builder no longer blocks for the whole generation —
  it submits a cancellable compose job and shows live progress with a cancel
  button; the dialog polls the new single-job status endpoint and lands on the
  same result view (coverage note, review warning, open document). Large
  documents can no longer hold the UI for minutes; the sync endpoint remains
  for chat approvals
- ✅ **Link materials — attach a URL as a reference (2026-09-16)**: a new `link` material kind keeps a web resource as a real,
  first-class material — placeable, taggable, ⭐, searchable metadata — with
  zero ingest. The URL-import dialog gains an **Attach as reference** mode
  (default) beside **Import & parse**, the node workspace create menu gains
  "Import from URL" (placing at the current node), and link materials render
  a compact reference card (title, domain, open-external, "Import & parse")
  instead of extraction views. Per-course dedupe is database-enforced on a
  normalized URL (`youtu.be/x` ≡ `youtube.com/watch?v=x`, tracking params
  stripped) — re-attaching the same link surfaces the existing material
- ✅ **Web research tools**: configurable web search
  providers (Settings → Tools → Web search — an ordered list of Tavily,
  SearXNG, Brave, Exa, Serper or Google PSE rows, API keys in the keyring,
  the first enabled provider that answers wins) unlock the tutor's **SEARCH** (2/turn) and **FETCH**
  (1/turn) tools — results render as source-domain chips, retrieved content is
  never stored, and an advisory contract nudges citation when search was used.
  Genesis gains a **Ground the outline in web sources** toggle; grounded
  courses carry a "Drafted with sources:" footer
- ✅ **Quiz-me chat mode**: a per-session **Quiz-me**
  toggle swaps the tutor into assessing mode — it asks one question at a time
  via the `QUIZ` tool (choices or free text/math) and the **server grades
  deterministically** (choice match / math equivalence chain / accepted text
  variants); the expected answer never enters any model-visible payload, the
  card shows the verdict + expected answer, and the tutor follows up. Graded
  verdicts **credit the daily answer count** (migration 0056:
  `quizme_answers` — counted beside quiz answers in streaks/goals/XP; no
  synthetic Answer row)
- ✅ **Study planner (2026-09-06)**: a root-only
  **Planner** tab per course + a **This week's plan** strip on Home (next 7
  days across courses). `plan_items` (0054) are user-owned rows
  (study/practice/review/milestone, due dates, check-off); **Generate plan**
  deterministically paces the course's untouched nodes across the days before
  the exam date (spacing arithmetic, no scheduler), adds weak-concept practice
  items from the diagnostics cells and weekly review milestones — all as
  **draft suggestions** the user keeps or discards individually; re-generate
  never touches done or manual items. Items drag between days (or +1-day
  button), feed streaks honestly, and join the Home surface
- ✅ Course CRUD; **unified node tree (9A)** — one `tree_nodes` tree per course
  (undeletable root = course level, ≤4 levels, merge-delete); reorder/move with
  reparenting — A1 (soft-delete/undo still missing); **deleting a course purges
  everything in it** (materials + extractions, folders, the node tree, notes,
  quizzes, exercises, flashcards, chat sessions, search index entries) — Phase 8A
- ✅ **Scoped material assignment (A13)**: a material can be assigned at course,
  any node of its own course (`material_links` on `node_id`; cross-course
  placement refused at the DB level); unlink ≠ delete; the tree carries node-level
  materials too — Phase 8A
- ✅ **Folder assignment**: a library folder (virtual or
  linked-source) can be assigned to a node like a material — membership is
  resolved at read time (new files join automatically), flows into workspace/
  tree/AI context/organizer, unassign/delete guards keep it honest. Picker
  folder toggles, workspace badge + Assigned-folders strip, library
  *Assign folder to node…*, via-folder chips on material detail (2026-08-22)
- ✅ AI outline: draft from material index cards → review/edit → commit; allocations
  with rationale + confidence; manual assign/unassign via the catalog picker — A6/A7
- ✅ Read-status per profile (unread/reading/studied + progress) — B16
- ✅ **Unified NodeWorkspace (9B/9C/9D)**: one scaffold for the course root
  (`/courses/{id}`) and every node (`/courses/{id}/n/{nodeId}`, old `/chapters/`
  URLs redirect) — routable tabs Overview · Materials · Notes · Concepts · Practice ·
  Tutor · Settings (root only), underline-style with icons and live content counts (plus a due-cards badge on
  Practice); flashcards live in Practice's **Flashcards segment** (`?tab=cards`
  deep-links there); breadcrumb + course accent; depth-aware **Study here** (opens the
  **study launcher** — quiz, exercises, flashcards, study guide, summary sheet,
  practice set, error recap, mindmap, or write-a-note, each pre-scoped to the node)
  and **Ask about this node** (chat bound to the
  node, opened in the side panel); children as cards with quick actions; generation defaults to the current
  node with a this-node/whole-course picker; per-node concept coverage management;
  node-scoped tutor sessions; scope chips on placed rows; palette node actions;
  **structure sidebar** (collapsible whole-course tree with per-node content
  counts + study telemetry — progress ring for studied materials, due-card badge —
  current-node focus, auto-expand to the current node, expand/collapse all,
  virtualized above 40 visible rows, hidden below md + header toggle; persisted
  open/expanded state; fuzzy node filter; keyboard navigation; tree editing:
  right-click Add child/Rename/Delete with **undo toast** (snapshot restore),
  inline forms, **panel-wide right-click (non-row areas incl. chrome)
  targets the active node**,
  drag-to-reparent **with before/after/into drop edges**; the
  workspace **Overview action bar** hosts node creation on every node
  (**2026-08-23**: the root Structure card and the inner Subsections "Add child"
  button are retired — inner nodes get **Add child**, the root gets **AI outline +
  Add node**, inline title form below the bar; **2026-09-01**: a brand-new course
  root shows a three-step getting-started card instead of the action bar); material
  rows drag onto sidebar nodes to assign; **Study…** in the row's context menu
  opens the entity action menu scoped to that node — ask / quiz / exercises /
  flashcards / study guide / write note, with generation prefilled to the node
  and chat sessions bound to it); node **scope chips and
  assigned-to chips deep-link** into the node workspace; the
  embedded outline tree is retired — the root overview keeps a compact Structure
  card (AI outline + add node); material
  assignment via a **catalog picker** (folder-tree browsing, fuzzy filter,
  multi-select incl. whole-subfolder/linked-source ingest-and-select, batch assign)
  ("Quiz me on X", "Open X")
- ✅ **Practice lives where you explore (follow-up)**: no flat global
  Quiz/Exercises pages — the workspace **Practice tab** is the home for both
  (rolled-up node lists with scope chips, question counts, difficulty chips,
  quiz export/.qpkg/print rows, per-exercise *similar*, generate quiz/exercise
  with the this-node/whole-course picker, course-prebound quiz import dialog,
  error-pattern drills bound to the workspace course); full-page runner
  (`/quiz/{id}`) and player (`/exercises/{id}`) remain focus modes; `/quiz` +
  `/exercises` list URLs redirect to Courses; the command palette fuzzy-searches
  quiz/exercise titles straight into the runner/player
- ✅ **Outline tree: collapse + virtualization**: per-node chevron collapse on
  nodes with children; visible rows flatten depth-first and render plainly up to
  40 rows, above that `@tanstack/react-virtual` windows them (dynamic row
  measurement, DnD intact)
- ✅ **Notes live where you explore (follow-up)**: no flat global Notes
  page — the workspace Notes tab is the notes surface (search incl. OCR'd
  handwriting, tag filter chips, cursor pagination, node roll-up), note rows and
  create/draft actions open a **docked editor panel beside the workspace**
  (`?note=<id>` search param — back/✕ close it) with a course▸node
  breadcrumb; a standalone full-page editor lives at `/note/{id}` (old `/notes/…`
  URLs redirect; `/notes` → Courses); the command palette fuzzy-searches note
  titles (`note: …` results) and its quick-note action opens the full-page editor
- ✅ **Concepts & knowledge graph (A9, Phase 8D)**: AI concept extraction from
  material index cards + outline → review → commit (validated); course Concepts
  tab with aliases, per-node coverage chips and relations; **per-node coverage
  management (9C)** — cover/uncover concepts at any node from its workspace;
  **concept-graph canvas** — additive List ⇄ Graph view
  (persisted per course, list stays below-lg/reduced-motion/a11y surface):
  hand-rolled seeded force-directed canvas (no new deps, deterministic),
  nodes sized by coverage and colored by a server-computed mastery bucket
  (strong/shaky/weak/none — `concept_skill_stats` joined by concept_id with
  exact-name fallback), edges = relations; click opens the concept sheet;
  declutters above 150 concepts to top-K by degree
- ✅ **AI node organizer (A10 first cut, Phase 8E, node-based since 9A; reworked)**: node Review with honest findings (gaps,
  ordering, orphaned material, missing coverage) — **persisted as dated `node_review`
  materials** (same-day reruns update that day's report; the Overview tab shows
  a clickable review history); one-page **cheat sheets persisted as materials**
  (AI badge, editable via extraction edit, node-linked) — the Overview **cheat-sheet
  button is a menu**: no sheet → *Generate cheat sheet…*, sheet exists → *Open
  existing* / *Regenerate cheat sheet…*, both opening the **compose builder
  pre-locked to cheat sheet** (materials/notes/concepts/instructions context
  controls, result previewed inline); AI-drafted node notes
  (tagged `ai-draft`, editable) with **find-existing dedup** (no duplicate per
  click). Organizer artifacts ride the **one-live-artifact rule**: cheat sheet
  regenerate = new extraction version on the same material with the current
  content (incl. manual edits) as revision context — generated via the compose
  pipeline (`POST /materials/compose kind=cheat_sheet`); the same rule guards the
  GenerateDialog compose kinds — an existing artifact at the placement node
  shows a banner (Open existing / Regenerate) and silent duplicates are
  refused with 409; `node_review` is excluded from AI retrieval (meta-content
  must not leak into quiz/tutor context) while cheat sheets participate
- ✅ **AI task layer & context engine (Phase 10)**: one uniform **generate dialog**
  for quiz/exercise/flashcards/practice — task parameters, scope picker (this node /
  node + children / whole course), **material context as removable chips**
  (in-scope materials included by default; *Add material…* / *Exclude from
  context…* open the library picker), **notes attached via a searchable note
  picker** (no checkbox lists — long lists never render), focus-concept selection,
  a one-time instruction field, and a live **context preview** ("exactly what will
  be sent" — no LLM call). Per-node
  **AI instructions** (`ai_hint`, editable in the workspace overview, root =
  course-level) are inherited down the tree into every AI task. Backend:
  ContextResolver (hybrid chunk retrieval, manifest, budgets) + TaskRunner
  (uniform skill resolution / repair loop / audit) — see ai.md
- — Course metadata beyond title/subject (A2), material groups (A4), favorites
  (A5)

## Media player and transcript timeline

- ✅ **Audio/video transcript timeline (first cut)**: audio and video
  materials render a player with a timestamped transcript list, click-to-seek,
  transcript search, active-segment follow, 0.75–2× speed, inline transcript
  editing (text and speaker), split/merge with a rebuilt extraction, `?t=` deep links and **Study this
  lecture** (opens the compose builder scoped to the lecture material). Manual
  segment creation is supported through the API; when no timestamped
  transcript exists, the existing extraction is seeded as one full-duration
  segment. Timestamped incremental STT and merge/split remain.

## Lecture recording

- ✅ **Record a lecture (first cut)**: Materials → New → **Record
  lecture** starts a consent-gated, foreground-only `MediaRecorder` session.
  Audio is uploaded in ordered, sha-checked parts; pause/resume and cancel are
  live, an unfinished session can be listed, and **Stop** concatenates the
  ordered parts into a normal audio/video material and queues ingest. Parts are
  persisted in the offline journal, uploaded idempotently by sequence,
  gap-checked on finalize and bounded by a hard part/size quota. A relaunch
  shows a global **Unfinished lecture recording** banner that reopens the
  recorder to resume the saved parts and finalize the session. Finalize validates
  the WebM/Ogg/MP4 container and refuses to publish an unplayable file.
  Finalize queues **lecture_transcribe**: provider timestamps become
  `media_segments` (fallback sentence windows when the provider has none), and
  the transcript replaces the extraction. With no STT model the audio stays
  ready with an honest “transcription unavailable” state. **Transcript only**
  sessions hide and purge audio after the 7-day retention window, keeping the
  transcript.

## Lecture moments

- ✅ **Mark a moment (first cut)**: while listening to an audio/video
  material, **Mark moment** writes a `time_range` anchor at the current
  timestamp with an optional note and the active transcript quote. Moments
  list below the player, seek back on click, can be turned into a basic card,
  quoted into a note, added to today’s plan, selected in bulk for a card
  batch, and are deletable. This reuses the
  same `document_anchors` contract as text highlights; lecture recording,
  live transcription and “make card / quote into note” remain.

## Global audio player

- ✅ **Route-persistent audio (first cut)**: audio materials hand
  playback to one app-shell player, so the recording keeps playing while you
  navigate. The mini-player shows title, progress, seek, speed and close;
  position/speed survive a reload, Media Session metadata is set when the
  browser supports it, a sleep timer stops playback, and the player can
  download the current audio into the browser cache for offline playback.
  Downloads are kept per user and profile and fetched through the signed-in
  API path; signing out removes them, while switching study profiles stops
  playback and keeps the previous study profile's downloads. Video remains
  inline. Offline downloads remain.

## Study coach on Home

- ✅ **Study coach (first cut)**: Home shows up to two deterministic
  next-step cards from existing state — add your first file, review due cards,
  practise before an exam, generate practice, or connect an AI provider. Each
  card has one deep-linked CTA and a dismiss button; dismissed rules stay gone
  (`sa-coach-dismissed`) and clicks/dismissals feed the first-party counters.
  The `?` shortcuts dialog also has a searchable **Find a feature** map
  grouped by Capture · Read · Practise · Review · Organise · Configure, with
  deep links and quick-capture/import actions. First-use tips appear once on
  the Library, Review and Practice surfaces and stay dismissed per tip
  (`sa-tip.<id>`).

## Usage insights

- ✅ **First-party activation counters**: Settings → General →
  **Usage insights** shows the milestones and feature events recorded for your
  profile, with JSON export and clear. On the desktop app they are stored on
  this device; on a web/server instance they are stored in that instance's
  database for your profile. They are never sent to a third party, and the
  event props are a closed feature/step vocabulary plus a bounded number — no
  content, query text or file names. Onboarding completion, first review,
  first quiz and first capture are recorded once per user/profile. Clearing
  removes the stored rows and the matching first-event markers.

## Spoken tutor replies

- ✅ **Speak tutor replies (first cut)**: Settings → General has
  **Speak tutor replies aloud**. The newest completed assistant message
  auto-plays through the existing read-aloud engine (provider voice or browser
  voice). Starting dictation cancels read-aloud for barge-in. Full voice
  quiz-me and streamed sentence-level speech remain.

## Daily audio brief

- ✅ **Scheduled daily brief (first cut)**: Settings → General stores
  an enable flag, local time and 5/10/20-minute length; the existing scan
  scheduler creates one review-aware audio brief per profile per day after the
  selected time, for the most recently created non-scratch course. The Home
  **Daily brief** card opens the rendered material or lets you create today’s
  brief immediately. Duplicate renders are skipped; no course means no brief.
  Notification delivery and the exact study-state fingerprint remain.

## Voice & audio settings

- ✅ **Voice capability card (first cut)**: Settings → General shows
  whether speech-to-text and text-to-speech models are assigned, whether the
  browser provides speech synthesis and whether a microphone is available,
  with a direct link to the AI task assignments, a **Test voice** action and a
  **Browser voice** picker, a persisted **Speaking speed**, and an audio-input
  count hint. If no speech-to-text model is assigned, the chat composer shows
  an unavailable note with an **Assign a speech-to-text model** button instead
  of a dead mic. It reports honest fallbacks, not dead controls.

## Narrated topic briefs

- ✅ **Narrate this topic (first cut)**: a node Overview action builds
  a deterministic script from the node title, due-card count, weak
  spots and its indexed material summaries, records it as a typed `audio_brief` artifact, and renders it in
  the background through the existing TTS gateway. With no TTS model assigned,
  the script material is still created and the UI honestly offers browser
  voice; the artifact records `renderer=browser`. Generated audio/script is a
  normal material in the library. One live brief per node, regenerate in
  place, failed/stale retry and delete. Not yet: full review-aware due/weak
  selection, chapters/global player, daily briefs or voice tutoring.

## Studio

- ✅ **Slide decks and handouts (first cut)**: `/studio` and the
  sidebar **Studio** turn a course material with extracted text into a
  deterministic 20-slide deck or A4 handout; headings become sections and
  paragraphs become bullets. The typed spec prints at 16:9 or A4 through the
  browser/desktop print dialog, and the generated markdown is saved back into
  the course library as a normal material. Reordering/rich layout editing,
  research briefs and templates remain.

## Problem Desk

- ✅ **Verified single-problem solving (first cut)**: route `/solve` and
  sidebar **Solve** (also Home card, palette and mobile More) accept typed
  (MathLive), pasted or photographed math; the classifier picks
  simplify/evaluate/solve/differentiate/integrate/factor/expand. Steps are
  deterministic and machine-checked (equivalence, derivative, antiderivative,
  substitution); failed or unsupported results show no invented answer. Three
  deterministic variants can be checked server-side, and a verified solve can
  be kept as a scratchpad note. History is profile-scoped. Limits/graphs,
  handwriting, crop editing and full graph exploration remain.

## Quizzes

- ✅ **Exam papers (bank first cut)**: Practice → **Exam papers**
  assembles a multi-section paper from the course question bank with a live
  marks total and deterministic seeded selection, snapshots the questions into
  an exam activity, runs it in the existing timed exam mode (no hints; feedback
  deferred), and reports marks per section and lost-mark topics with grade
  bands. Print paper/key reuse the quiz print surface. Document-backed past
  papers, self-marking, calibration and the palette/flag review screen remain.
- ✅ Types: single, multi (partial credit), true/false, type-in text, numeric
  (tolerance), equation (MathLive input), **numberline**
  C1/C2/C6 (block-format stems render markdown+math)
- ✅ **Number-line answers (C21)**: the `numberline` question type and
  exercise-step kind answer by clicking/dragging on an interactive number line —
  place points, shade one or more intervals (open/closed endpoints toggled per
  end, draggable), replayed exactly after grading and carried in the attempt
  report for review. Grading is deterministic region math (`math/regions.py`):
  point tolerance, interval containment, boundary-kind strictness, Dice-style
  partial credit for partial shading (see math-verification.md). Generators may
  propose numberline questions (validators enforce the payload schema + domain
  bounds; repair loop); `saq/v1` round-trips them
- ✅ **Table / matrix completion (C19)**: the `table_fill` question
  type answers a grid cell by cell — headers + row labels, pre-filled `"locked"`
  cells shown read-only, fillable cells typed per their declared kind
  (text = normalized match + accept list, numeric = tolerance, equation =
  SymPy equivalence). Grading is per-cell deterministic with partial credit =
  fraction of correct cells; generators propose tables (validators: alignment,
  kinds, parseable values, ≥1 fillable cell; repair loop) and `saq/v1`
  round-trips them; the filled grid replays in the attempt report
- ✅ **Composite questions with follow-through credit (C16)**: the
  `composite` type is one multi-part problem (2–4 ordered parts, each
  text/numeric/equation). Each part grades deterministically; when a part
  declares a `follow_through` relation (a SymPy expression over the prior
  parts' answers, symbols `a`/`b`/`c`), a later part answered correctly **from
  your earlier answer** earns credit flagged *follow-through* even when the
  earlier part was wrong. Validators prove at generation time that the relation
  is parseable, only references prior parts, reproduces the declared value from
  the declared answers, and still evaluates from a perturbed answer (repair
  loop); `saq/v1` round-trips the parts; the per-part feedback
  ("(a): incorrect, (b): correct (follow-through)") renders in the runner and
  the response rides the attempt report
- ✅ **Graph-reading answers (C5)**: the `graph_read` type renders a
  **server-computed curve** in the stem (deterministic SymPy evaluation over a
  domain — never model-authored numbers) and asks the student to read it:
  *read-a-value* (numeric answer with tolerance, e.g. "What is f(2)?") or
  *click-a-point* (click the chart, graded by nearest data point — plotly click
  events). The model authors only the expression, domain and target x; the
  expected value/tolerance/data-point index are **computed by the backend** and
  validators prove any declared value matches the computed data. The chart
  rides the stem as a standard `chart` block; the response (reading or clicked
  point) replays via the attempt report
- ✅ **Code-execution questions (C14)**: the `code` type
  runs the student's Python **in Pyodide (CPython → WASM) inside the
  webview** — no server-side execution path exists at all, identical in desktop
  and web modes, offline-capable (the runtime is bundled as a lazy chunk).
  Visible test cases (call expression → expected JSON value / stdout); the
  runner executes the code once, evaluates each call with stdout capture, and
  compares in-page (number tolerance, string normalization); the submitted
  per-case payload is **re-verified by the backend** against the stored tests
  (partial credit = passing cases). Generators may propose code questions
  (validators: 1–10 tests, call + expected per test, reference solution
  required; the reference solution stays server-side and is never exported to
  `caq`). Known limits: Pyodide stdlib + bundled packages only; no hard
  execution timeout without cross-origin isolation (infinite loops freeze the
  tab — documented)
- ✅ Generation: count/difficulty controls, course/node scope; deterministic
  validators enforce the full metadata taxonomy (concepts, skill, bloom, difficulty,
  expected time, misconceptions) — questions enter the bank tagged or flagged
  `review` — C7/C12/H4b
- ✅ Deterministic grading via the equivalence chain; distractors ≠ answer checked at
  generation — C8/G9
- ✅ Instant feedback with explanation; misconception tags land on wrong answers and
  the mistake notebook — C9/C13 (partial)
- ✅ Attempts (practice/exam modes server-side), finish, score, report — H2 (partial)
- ✅ Practice-mode per-question help (P5b): hint ladder levels 1–4 while the answer
  is open, level 5 (full solution) after submit; no-skip enforced; exam attempts
  refused help server-side; "ask about this question" opens a chat session bound to
  the attempt that runs under the no-answer-reveal wrapper until the question is
  answered; help events land on the answer transcript — C9b
- ✅ `saq/v1` export/import with dry-run validation preview — C22/C23 (single-file
  tier)
- ✅ `qpkg` package export/import: zip with sha256 manifest, integrity-checked,
  same validators — C22/C23 tier 2 (assets/ split form pending)
- ✅ **Course bundles (`sa-course/v1`)**: `GET /courses/{id}/export`
  → zip (manifest + course.json + tree + concepts/links/coverage + materials w/
  latest extraction + index cards + node links + notes w/ drawings + quizzes +
  exercises incl. `card_*` kinds + course-scope skill overrides + content-addressed
  blobs); **never exports personal data** (attempts/answers/mistakes, analytics,
  chats, scheduling, read-status). `POST /courses/import` with `dry_run`
  validation preview (counts + warnings) then import-as-copy with full id
  remapping (tree paths rebuilt via TreeService, concept/question refs remapped,
  extractions written directly with chunks + FTS rebuild, no re-OCR; title
  collision → " (imported)"); Courses page: per-card **Export** link +
  **Import course** with confirm dialog → navigates to the new workspace;
  each course card also shows its **description** when one is set
- ✅ Single-artifact export: note **Print** (standalone page w/
  `?print=1` auto-print; global print CSS hides chrome) and **Export .md**
  (self-contained download — `sa-drawing://N` refs inlined as base64 data URIs)
- ✅ **Split-view study mode (per-pane close; shared
  header)**: `SplitStudyPane` overlay — material (MaterialDetailBody
  tabs) left, `NoteEditor` right (rides autosave), both panes headed by one
  shared `StudyPaneHeader` band (title + meta chips + tabs + verbs + overflow +
  close; the note side hosts tag chips and the autosave "Save now" chip, the
  pane title band and duplicate "Study — {title}" header are retired), drag
  divider persisted per course
  (30–70 %, `ca-study-split:{course}`), ≥lg only (drawer fallback below);
  URL-addressable `?material=<id>&study=<noteId|new>` on both workspace routes;
  **per-pane close** — the note header ✕ drops only `study` (the material
  drawer remains; `onRequestClose` flushes a dirty autosave first), pane ✕/Esc
  closes everything; **visible divider** with grip dots, arrow-key
  resize (±5, persisted) and double-click 50/50 reset; **empty-note
  quick-start strip** (quote bridge / math+mermaid syntax, dismissed on first
  content); **Take
  notes** in the material drawer/page header;
  **header declutter** — all materials switch views via a compact
  "Switch view" dropdown (Formatted/Raw text for text files;
  Extraction/Original/Side-by-side for scans), Description renders in an ⓘ
  header popover (only when set), and one ⋯ More-material-actions overflow
  holds Export .md / Print / Save as material / History (hidden without an
  extraction; mindmaps skip History) while the extraction toolbar keeps only
  version meta + read-aloud + edit
  creates a note on the material's node; **Study alongside** on a note panel
  picks a material (catalog picker, select mode) for the reverse direction;
  the **material/notes panels expand to the full-page route** (material →
  `/library/<id>`, note → `/note/<id>`, carrying `from=` so back returns to
  the workspace);
  **selection → Quote-into-note bridge** (floating affordance on text
  selection in the reader → blockquote + `sa-material://` source link inserted
  at the tiptap cursor via `insertQuote` API)
- ✅ **Docked right-rail panels (2026-09-17)**: opening a material or
  note in the workspace (`?material=` / `?note=`) renders a **docked,
  non-modal side panel** — a flex sibling of the main content (no backdrop, no
  dialog semantics, main area stays interactive) — instead of the old modal
  drawer; the **tutor chat and the file panel dock side by side**
  (`main | file | chat`), each with a persisted resizable width
  (`ca-file-width` / `ca-chat-width`); `lib/dock-store.ts` owns the rail
  geometry with a deterministic squeeze policy — panels clamp chat-first,
  then file, and when both minimums cannot fit the chat rail **defers**
  (hidden while a file is docked; the rail's chat button closes the file and
  opens chat). The split-study view and the note focus page keep their
  overlay/full-screen forms.- ✅ Import inbox: watched-by-scan directory; files staged + validated, committed
  files renamed `.imported`, invalid → `.rejected` + error report; AUTHORING.md +
  schema.json written for agent self-service — doc 11
- ✅ "Author with AI" prompt builder: topic/count/types/difficulty → copyable
  prompt embedding the schema and every validator rule — doc 11 authoring kit
- ✅ Score page: History tab + mistake notebook — H2b first cut
- ✅ **Adaptive difficulty via item-level Elo (C11)**: every graded
  practice answer updates a deterministic Elo pair — the question's rating
  (seeded from its declared difficulty, `item_stats.rating`) and the student's
  rating for each concept×skill cell it touches (`concept_skill_ratings`); K
  declines from 32 to 8 with attempt count, exam attempts are excluded
  server-side. Consumers: focused quiz generation targets the student's cell
  rating (concept/skill focus without an explicit difficulty derives the
  target difficulty from the rating), and item analysis flags
  `elo_outlier` questions whose live rating drifts ≥200 points from their
  declared-difficulty seed after ≥10 attempts — too-hard/too-easy detection
  for the bank. Low-attempt questions keep wide uncertainty (no flag, and
  targeting falls back to the requested difficulty)
- ✅ Quiz time limits (C10 completion): `activities.time_limit_sec` +
  server-computed `attempts.deadline_at`; generate picker (none/30/60/90/120/custom)
  and a Practice-tab ⋯ Time limit editor; countdown chip in the runner
  (server-offset corrected), auto-submit at the deadline mark with an honest
  summary, post-deadline answers rejected `attempt_closed`, lazy sweep on read.
  Cloze/match/order (C3) and essay rubrics (C17) remain open (item analysis
  C15 shipped as first cut, see analytics)

## Exercises & tutor

- ✅ LLM exercise generation (`exgen` task): topic/difficulty/step-count in, a
  validated multi-step exercise out — every expected answer parses via the
  equivalence chain or the draft is rejected
- ✅ Similar-exercise generator: isomorphic variants on demand (same step
  structure, answers proven non-equivalent to the source)
- ✅ Error-pattern drills generalized: patterns are DB-backed
  and course-type-scoped (`error_patterns`; G10 calculus taxonomy seeds under
  `math`), counts are scoped to the open course, `sign_slip`/`dropped_factor` are
  detected deterministically by the equivalence chain at grade time, and the AI
  proposes new patterns from recent wrong answers via approve/dismiss HITL cards
  (`pattern.discover`) — G10
- ✅ **Error-spotting exercises, deterministic-first (C20)**:
  drills are now proven `error_spot` exercises — the generator returns both the
  flawed and the fully-correct solution with per-line math answers, and
  validators prove via the equivalence chain that exactly one line is wrong
  (flawed ≢ correct at the flaw, every other line equivalent, both versions'
  answers parse) before anything is banked; when the pattern has a code detector
  (`sign_slip`/`dropped_factor`) the flawed answer must additionally carry
  exactly the detector's signature (negation / a seeded factor multiple) —
   deterministic-first seeding. Grading is deterministic: picking the
  flawed line is exact; drills require typing the corrected line's answer,
  graded by the equivalence chain against the true line (right pick + wrong/missing
  fix = incorrect with precise feedback; legacy pick-only responses still grade).
  The DrillsCard shows a per-pattern **spotted** count (correct picks on drills,
  tracked separately from your own mistakes); every error_spot generation —
  generic or drill — carries the same proof. Lines input gains the correction
  field (`requires_fix` on the step input) — C20
- ✅ Multi-step exercises with expected answers per step; session transcript
  endpoint (every answer + hint visible in order)
- ✅ 5-level hint ladder (clarify → nudge → strategy → partial → full); levels never
  skip (server-enforced)
- ✅ Hint-leak guard: deterministic answer-equivalence check on every hint below
  level 5, with repair loop — G11 (audit trail kept)
- ✅ Socratic mode toggle (guiding questions)
- ✅ Error classification per step (misread / procedural / conceptual; taxonomy
  seed)
- ✅ Independence score per session
- ✅ Interactive widget blocks in exercises: a generated
  step's prompt can carry a chart (Plotly), interactive geometry (JSXGraph), a
  checklist, slider, choice, equation input or numberline; the player renders them
  and submits their state, which lands on the step attempt — G3/G5/C5/C6 (partial)
- — Multiple solution paths

## Tutor chat

- ✅ **Chat as a working actor**: the tutor proposes and
  the student clicks — **14 approval-gated proposal actions** (up to three per
  reply), including **edit/append for notes and materials reviewed as a diff**
  (formatted `MarkdownDiffView` review with a Raw source toggle, server-captured
  staleness snapshots — the model never authors diffs), **a visible target row**
  (kind + file/note name + course-tree breadcrumb on every create/edit/append
  card), **context-aware generation** (material/note ids,
  instructions, question types — unoffered ids trigger a repair round),
  flashcard/material/concept creation, organize moves/tags/exam-date and
  planner proposals. New read tools: **`FIND`** (course-scoped hybrid search
  whose hits become READ-able handles) and insight resources
  `NODE_CONCEPTS`/`NODE_FLASHCARDS`/`MISTAKES`/`PLAN`/`DUE` — the tutor can
  now see error patterns, plan items, due cards and readiness
- ✅ **Chat surface on the shared library core**: the sidebar and full-page chat are assembled from
  `@neuronection/assistant-ui` chat modules — `ChatPanel` (page/sidebar
  hosts), `ChatTranscript` (log semantics, stick-to-bottom + jump pill,
  turn-completion announcements), `ChatMessage` + `MessageVariantSwitcher`
  (bubbles, copy/edit/regenerate actions, `‹n/N›` variants), `MarkdownSurface`
  (math/KaTeX, tables, mermaid, copyable code; mention links via the `a`
  override), `ChatReasoning` (collapsible thinking, preference persisted),
  `ChatComposer` (IME-safe submit — composition never sends), `ChatBranchTree`
  (commit-graph rail) and `ChatSessionList` (fuzzy search, date groups).
  App-side remain the WS→family-event adapter (`chatTransport.ts`, run-id
  gated), widget/plotly/geo block renderers, TraceTimeline, tool cards with
  calculator views, attach/equation/draw/screenshot dialogs and the .md export
  — zero backend changes
- ✅ **Reading-view header cleanup (2026-09-07, UI modernization)**: the
  material page's top action row now holds **Ask AI / Take notes / Export .md /
  reading status** together — Ask AI moved up out of the extraction toolbar —
  and the **unread / reading / studied** pill trio became a **compact
  reading-status dropdown** (status dot + label + check-marked menu). The
  extraction toolbar slims to **read-aloud ▶, Edit (pencil) and a ⋯ More
  actions menu** holding the less-frequent verbs (**Print, Save as material,
  History**) — and the plain reading view regained its **Print** action (the
  print preview previously lived only on mindmap materials). Menu
  primitives come from the family library via the `popover-menu` shim
  (`Menu`/`MenuCheckboxItem` compound joins `PopoverMenu`)
- ✅ **Ask AI from the reading view**: the material
  reading header gains an **Ask AI** popover (attached-material chip, suggested
  question chips — explain / summarize / key terms / worked example / quiz me —
  and free text; chips fill the input, **one explicit Ask click sends**), and
  selecting a passage shows a floating toolbar with **Ask AI about this**
  (selection quoted as a capped blockquote above your question) plus
  quote-into-note in split view. Every ask opens the sidepanel chat pinned to
  **one session per material** (lazily created, titled after the material,
  scoped to its node) with the material attached — grounding rides message
  attachments + the READ tool, never pasted ids; the quiz-me chip flips the
  session into quiz-me mode first. The sidepanel and the file panel
  **coexist side by side**: `lib/dock-store.ts` clamps their widths against
  the viewport (chat yields first, then the file panel) and hides the chat
  rail when both minimums cannot fit — the rail's chat button then closes the
  file and opens chat; the remaining FocusShell overlay consumers (note focus
  page, split-study fallback) still inset by the live chat width, and the
  chat entrance/resize are 200 ms reduced-motion-safe animations
- ✅ **First-ask visibility fix (2026-09-07 follow-up)**: a pendingSend queued
  before the sidepanel mounts (the Ask AI / selection-ask path) is consumed on
  mount with a session adoption, so the provider's mount reset no longer wipes
  the in-flight turn — the thinking card, streamed reply and turn-final
  refetch now render from the very first ask (previously the request and the
  response only appeared after the next manual send). Browser-locked by e2e
  `05-ask` S6/S7 (paced mock provider, real-LLM turn length; S7 covers asking
  while the sidepanel is already open on another session), and the send path
  waits for the provider to catch up with the store's pinned ask session
  before sending
- ✅ **Multi-material Ask AI from the library (2026-09-07, follow-up)**:
  selecting one or more materials and right-clicking offers **Ask AI about N
  materials…** — a dialog with the selection as attachment chips, the five
  predefined question chips (multi-aware phrasings) and free text; one
  course-scoped session per selection tuple (reused on re-ask), every material
  attached as READ-grounded context (capped at 10, matching the backend), and
  the quiz-me chip switches the session into quiz-me mode before sending.
  Locked by e2e `05-ask` S8 + dialog/util/store vitest suites
- ✅ **Full-page chat fixes (2026-09-07 live-testing follow-up)**: the first
  send on the full-page tutor no longer loses the live turn — `/chat` became a
  layout route (index + `$chatId` children) so creating a session and
  navigating to `/chat/$chatId` no longer remounts the surface and orphans the
  in-flight stream (the thinking card, streamed text and stop button now
  render from send to finalize); `useActiveChatSession` bridges the
  just-created session from the chat store while the sessions refetch is in
  flight, and the AppShell effect that closes the sidepanel on `/chat` only
  fires when the sidepanel is actually open (it used to wipe the pinned
  session mid-bridge). A new e2e spec (02-chat S5) and a ChatPage streaming
  integration test lock the behavior. Styling rides the library: the `page`
  variant is now a full-bleed shell with a centered conversation column and
  assistant bubbles are muted/borderless (assistant-ui 0.26.0), and the app
  bridges its palette onto the `--as-*` tokens in the new
  `frontend/src/theme.css` — chat (and every library surface) now follows the
  app's dark theme
- ✅ Sidebar chat with saved sessions; token streaming over WS with live math
  rendering, animated thinking dots, auto-growing
  composer with starter prompts — F1
- ✅ **Tool-call cards**: every tool the tutor runs (`CALC`/`SYMPY`/`READ`/`STATE`/`PLOT`)
  appears as a collapsible card naming the tool and its argument — click to inspect the
  full argument and (for math) the exact result; persisted on the message so history
  shows it too — F4
- ✅ **Response trace & per-tool timing**: every answer shows how long the turn
  took, how many tools ran, and the model; expand a timeline of thinking/computing/reading/
  plotting/repairing phases and each tool call with its own duration, token counts, and
  (when the model exposes it) its reasoning — while streaming, a live status line shows the
  current phase and an elapsed timer; long math-heavy answers stream smoothly (no UI freeze)
- ✅ **Live thinking process (reasoning stream)**: when the model reasons out loud
  (OpenAI o-series `reasoning_content`, Claude extended thinking, Gemini `thought`), the inner
  stream appears in a collapsible **Thinking** bubble as it's generated — toggle it with the
  chevron (your choice is remembered), and it stays inspectable in the answer's trace
- ✅ **Browse your data in chat**: the tutor can list your courses and browse a
  node's quizzes, exercises and notes (`COURSES` / `NODE_OVERVIEW` / `NODE_QUIZZES` /
  `NODE_EXERCISES` / `NODE_NOTES`), read-only — the same tools external agents get via the
  MCP server (documented under Settings → Tools → Integrations; see
  [Add an MCP connector](user/add-an-mcp-connector.md))
- ✅ **Attach menu (+)**: reference courses, materials, notes, quizzes,
  exercises, **course-tree nodes** (flattened tree with
  summary/breadcrumb meta; picks send `kind:'node'` attachments the tutor can
  READ and target) and **file upload** through the chat (saved to the
  course library's *Chat uploads* folder and ingested); attachments become
  mention handles the tutor can READ — incl. full quiz/exercise content.
  Uploads are filed per conversation (`Chat uploads/<session> (#id)`, renamed
  with the session; drawings/screenshots enumerated per folder — uploading
  creates the chat if it doesn't exist yet). Quick actions above the tabs:
  equation editor, drawing canvas, screenshot crop (C); course-less
  chats resolve a fallback upload target — the **Unsorted** course, else the
  single active course — and hide uploads/drawing/screenshot
  only when no course exists
- ✅ RAG over course-scoped material with `[n]` citations resolving to
  material/quote; "not from your material" marker on uncited answers — F3
  (hallucination guard first cut)
- ✅ Math tools (CALC + SYMPY) with verified results fed back — F4
- ✅ **Plot tool + interactive widgets (F)**: `PLOT` renders a deterministic
  chart in the chat (SymPy-sampled, not model-authored), and the tutor can hand the
  student a checklist/slider/choice/numberline (` ```widget ` fences) whose state is
  read back on the next turn via the `STATE` tool — G3/F4 (plot) + generative UI
- ✅ Full audit to `ai_interactions` — audit-all-AI principle
- ✅ **Dictation**: a 🎤 button in the composer records your
  voice (pulsing red strip with timer + live level meter; Cancel to discard),
  transcribes it through the speech-to-text model assigned to the `transcribe`
  task, and drops the text into the draft at the caret
- — Auto-context slots beyond course scope (F2 partial), modes (F5), region ask
  (F6), pin-to-notes (F7)

## Platform & engineering

- ✅ **Skeleton loading + keyboard help**: spinner-only
  loading is gone from the high-traffic surfaces — the Library pane (grid/list
  shaped, per mode), course Materials-tab browse, the NodeWorkspace gate,
  Review's card, the chat session list and Home's stat cards/strips render
  layout-matched shimmer skeletons (`MaterialBrowserSkeleton` shared by both
  browse surfaces) instead of popping in; inline verbs keep their spinners.
  Primitives are the family library's `skeleton` module (`aria-hidden`
  decorations, CSS-only sweep via `--as-*` tokens, static under
  `prefers-reduced-motion`), consumed through the `ui/skeleton` shim; loading
  regions carry `aria-busy`. A **`?` keyboard-shortcuts overlay**
  (`components/layout/ShortcutsDialog.tsx` over the honest
  `lib/shortcuts.ts` inventory — palette, capture, review 1–4/space, library
  cut/copy/paste/delete, Esc, split-divider arrows — rendered through the
  family library's `ShortcutList` and searchable `CommandList` feature map in
  one dialog) opens from a rail button under the palette entry and never fires
  while typing (input/textarea/contenteditable guard)
- ✅ **Index-card hover previews**: hovering (or
  keyboard-focusing) a material tile, row or Library search hit opens a rich
  preview card — clamped AI summary, ≤6 topic chips, reading-minutes +
  difficulty — fetched lazily from the existing detail endpoint only on
  open (cached under the standard `['material', id]` key; no list-payload
  growth, no N+1) with an honest "No AI summary yet" state when no card
  exists. Touch devices are suppressed (`pointer: coarse` — taps never
  trigger fetches). The family library's `hover-card` primitive (Radix,
  focus-openable, Escape/blur close, 150/100 ms grace defaults) is composed
  app-side in `MaterialHoverCard`; GenerateDialog context chips are a
  recorded residual
- ✅ **Token refresh**: soft two-layer ambient+key
  elevation tokens (library `--as-shadow-1..3` refined; the app's dark-mode
  harsh 0.4-alpha overrides softened), all 27 hardcoded Tailwind shadow
  utilities across dialog/capture/panel surfaces replaced by token shadows,
  `--as-success` deepened to WCAG-AA for white text, and a library contrast
  gate (OKLCH→sRGB→WCAG ratio for all text token pairs) preventing silent
  a11y regressions
- ✅ **Formatted diff parity**: the extraction History
  dialog's version compare and the drawing re-OCR transcript review render
  **`MarkdownDiffView` formatted by default** (math/tables/headings
  rendered, unchanged blocks folded) with a Formatted | Raw toggle keeping
  the source-precise line diff one click away — matching the chat-proposal
  review contract. The history dialog composes both sides client-side
  (base via the version endpoint, `current` via the cached detail query);
  the backend diff endpoint and its stats are unchanged, and pairs over the
  100 000-char/side cap fall back to the raw diff with an honest note
- ✅ **"Study now" guided session**: a Home cockpit card
  ("Study now" + honest preview counts from the new read-only
  `GET /study/next` aggregate — due cards, open plan rows, weak topics,
  goal/streak; all-clear + disabled at zero) enters **`/study/session`**: a
  skippable phase ribbon (Review → Plan → Practice) where Review embeds the
  course-agnostic `ReviewQueue`, Plan embeds triage rows (Done / +1-day
  snooze over the existing plan endpoints), and Practice lists weak
  concept×skill cells (exam-nearest-course scoping rule pinned in the ADR)
  opening the standard prefilled GenerateDialog — the flow never auto-fires
  generation and never double-logs time (embedded surfaces keep logging
  their own `study_sessions`). The wrap-up shows counts, logged time and
  goal progress with a `SuccessBurst` on goal-met
- ✅ **Capture shell**: the **command palette**
  (`Ctrl/Cmd+K` — navigation, creates, jumps to any note/quiz/exercise,
  `?`-prefixed full-text search, ranked by the library fuzzy module) gains
  quick-capture, snap-a-region-into-note and import-from-URL actions, and
  **`Ctrl/Cmd+Shift+K` opens a quick-capture sheet** that saves a markdown
  note to the scratchpad with an undo toast; Home shows recent captures.
  Shared motion presets (`lib/motion.ts`) animate the surfaces and collapse
  under reduced motion
- ✅ Desktop shell (`python -m studyassistant`), WebKitGTK validated; browser dev
  mode — I1
- ✅ Providers/models/tasks Settings with keyring keys, discovery, vision gating,
  presets incl. Ollama, and per-capability **default models** with per-task override
  (inherit-or-custom) — I3/I7 (wizard polish pending); **account-scoped personal
  AI overrides** keyed by `users.id` across a user's profiles in **Settings →
  AI** (Providers · Models · Tasks; preset-only, no personal embeddings) with
  admin-only **Settings → Instance AI** (`/settings?tab=ai-admin`) for
  instance-wide defaults, custom/local endpoints, shared embeddings and budgets;
  resolution order system default → system task → user default → user task →
  course default → course task, with embeddings system-only; **per-course
  task-model overrides** via the workspace root's Settings tab → Tasks subtab
  (course title + description in the General subtab; embeddings hidden and
  personal-vs-instance inherited labels shown); **decision models**:
  a *Decision models* group with four `decision:*` slots (primary + fallback)
  in the same Tasks subtab, decision-capable models marked in Providers, and
  one-click setup that can fill the decision slots alongside chat/vision/stt
  (a privacy notice shows at the Decision group — decision models run in the
  cloud)
- ✅ **Settings in a two-pane shell** (family-uniform, 2026-09-20): the assistant-ui
  `SettingsShell` renders a sticky rail (icon + label + description per entry,
  collapsing to a chip row on narrow windows); URLs address both levels
  (`/settings?tab=ai&section=models` personal, `/settings?tab=ai-admin&section=models`
  instance AI; admin tabs are hidden and direct URLs refused for non-admins)
- ✅ Light/dark/system theme; **UI languages en/el/de/es** — Settings → General switcher,
  instant apply, locale-aware date/number formatting, completeness-gated picker
  (`docs/user/language.md`) — I4/I8
- ✅ CI mirroring the full verification suites (ruff, mypy strict, pytest; eslint,
  tsc, vitest, build + migrations) — I13
- ✅ Translation-readiness audit: test scans all `t()` literals against the
  catalog (plural-aware) — I8
- ✅ Backup/restore (see Progress & analytics) — I6
- ✅ Onboarding: one-tap sample course with real, searchable material — I9 first cut
- ✅ Study profiles in the schema from day 1 + switcher UI (create/switch from
  the account menu; per-profile data via header scoping; delete-with-content
  refused) — A12
- ✅ English UI, all strings keyed — I8
- ✅ Skills & prompt library (doc 08): code-seeded system skills, editable in a
  full editor (Jinja templates, contract panel, scope picker, versions +
  activate/restore, sandbox test-run, export/import pack); resolved
  system→course-type→course; every ai_interactions row logs its skill_version
  for reproducibility — J5
- ✅ Packaging: PyInstaller bundle bundling the SPA, Debian `.deb` build and
  AppImage AppDir build — I23
- ✅ Command palette (I5): Ctrl+K fuzzy-searches titles (notes,
  quizzes, exercises, courses, node actions) **plus a `?`-prefixed
  content mode** hitting the hybrid search API — snippet results deep-link to
  the material page
- ✅ **Job retry + task-activity rail button (2026-08-27)**: `GET /jobs` (+`/summary`,
  status/type filters) lists recent jobs with labels, errors and material ids;
  `POST /jobs/{id}/retry` and `POST /jobs/retry-failed` requeue failed jobs (only
  types with a registered handler; chat turns excluded). The rail's activity button
  shows a red failure badge, opens a panel with failed/active/done sections,
  per-item ⭯ retry, a **Retry all N** bulk action, live 2s polling while open —
  plus a full **`/jobs` page** (View all tasks): URL-persisted status tabs with
  counts (`?status=`), a type filter from `GET /jobs/types`, Completed/Started/
  Created sorting with direction toggle, status·stage chips showing where a job
  stopped, click-to-expand full errors and deep links to the failed material —
  see *Task activity* usage page. Library context menus gain **Re-ingest …
  (OCR again)** (single/multi, `POST /materials/{id}/reingest`) and **Retry failed
  AI tasks for this file** when that material has failed retriable jobs.
- ✅ **Extraction modes**: re-ingest now accepts an
  extraction **mode** — `POST /materials/{id}/reingest` body
  `{"mode": "auto" | "text" | "ocr"}` (`ReingestOptionsIn`): `text` = use the
  PDF's own text layer even when thin (extractor `pymupdf:forced`), `ocr` =
  force the vision model over every rasterized page (extractor `ocr:forced`),
  `auto` = the smart per-page choice. Applicability is
  server-computed and exposed per material (`MaterialOut.reextract_modes`,
  computed from kind: pdf gets all three, images get auto/ocr, everything
  else auto only) — non-applicable modes are refused with a 422 naming the
  allowed ones. Cancel-safe: OCR loops check the cancel flag between pages, so
  a long forced-OCR run aborts mid-flight instead of after completion.
- ✅ **Per-page hybrid auto extraction**: `auto` no
  longer trusts a text layer on a whole-document average (the old
  50-chars/page rule). Each page is scored deterministically (`pdf_pages.py`)
  — thin text (below the page floor), garbled glyph pages (`(cid:NNN)`
  markers, U+FFFD replacement chars over 1% of the page), and
  figure-dominated pages (image covering ≥ half the page with little text)
  are routed to the vision model; healthy pages keep their extracted text;
  results are spliced in page order. Mixed documents extract as `hybrid`
  (visible in version meta), all-text as `pymupdf`, all-OCR as `ocr`. If no
  vision model is assigned, `auto` degrades to plain text **only when the
  document has a text spine** (extractor `pymupdf:degraded`, honestly
  labeled); a fully-scanned document without a provider still fails with the
  honest "OCR task unassigned" message. Huffman-garbage sub-layers
  (≥50 chars/page of `(cid:…)` runs) that the old heuristic trusted now
  correctly re-OCR.
- ✅ **OCR prompt governance + page context**: page-OCR
  runs through the seeded **`ocr.page` skill** — the gateway resolves the
  active skill version once per ingest job and threads it as the system
  prompt (byte-identical to the previous hardcoded constant; falling back to
  that constant when the skill row is missing). Editing the skill in
  Settings → Tools → Skills immediately changes page OCR (it is a normal versioned
  skill now — the duplicate constant in `gateway_ocr.py` is gone, one source).
  The document title rides along as page context
  (`Transcribe this page. Document: {title}`) so short pages (captions,
  formulas alone on a page) are transcribed with framing. Handwriting/
  drawing OCR keeps its own `notes.transcribe` skill and path.
- ✅ **Viewer block copy actions + math-viewer fidelity**:
- ✅ **AI block fixer**: broken mermaid/math blocks in the
  editor show a ✨ **Fix with AI** affordance (on the failed block and inside both
  edit dialogs). A tier-0 deterministic repairer fixes known extractor mermaid
  sins instantly (quoting unquoted labels with parens/colons — validated by
  `mermaid.parse` before proposing); harder breakages go to the model as
  `fix_mermaid`/`fix_math` transform presets with the renderer's parse error
  attached, and a free-form **Ask AI** box lets the user steer or re-run the fix
  with their own instruction (combined with the repair directive in the prompt).
  Every proposal is reviewed as a diff and gated by the real renderer —
  Apply stays disabled until the fixed source parses; nothing is applied without
  the user's click
- ✅ **Selection-aware AI helper**: the ✨ helper captures
  **any selection shape** — plain text, a single diagram/formula node, or mixed
  text+blocks spans — by serializing the selection *slice* to markdown
  (tiptap-markdown serializer over `doc.cut(from, to)`, so node selections and
  atom blocks are included naturally). The idle popover shows a compact
  **selection summary chip** (collapsed by default, expandable to a ≤280-char
  preview + line count; per-kind counts: diagrams · formulas · code blocks ·
  tables · images · paragraphs), and the scope pill upgrades to
  "Selection — diagram" / "Selection — mixed (N blocks)". A **Try to fix** entry
  appears when the selection contains math/mermaid: it self-diagnoses via the
  renderer gate, runs the tier-0 repair + `fix_*` preset flow in the
  popover (no dialog round-trip), and its result lands in the same review diff.
  Single math/mermaid-node selections are **gated like the fix flow**: if the
  result still contains the same block kind it must parse before Apply
  (failure shows the renderer error and an explicit "Insert as markdown
  anyway" escape hatch); cross-kind results apply as explicitly-labeled
  markdown ("Applies as markdown"). Apply replaces the captured range in one
  undo step via the existing markdown replace path — every transform (not only
  fixes) reviews as a diff.
  every rendered-block surface (`BlockRenderer` — chat transcript, reading view,
  note history, quiz stems/explanations, flashcard review, exercise hints, cheat
  sheets) gains a hover/focus-revealed ⋯ **Copy options** menu composed app-side on
  the family library's `ActionMenu` — per block type: math → Copy LaTeX / Copy as
  Markdown (`$…$` or `$$…$$`), code → Copy as fenced block (the existing direct copy
  button stays), text → Copy markdown, diagram → mermaid source, chart → figure
  JSON, table → GFM markdown table, geo → JSXGraph script. Suppressed where a menu
  would misfire or print: inside clickable answer rows (quiz choices, math-trainer
  chips, error-spot lines, matching/ordering labels) and on the flashcard print
  sheet (`actions={false}`). Promotion-shaped for the library (presentational,
  labels via i18next at call sites) under the two-app rule. **Fidelity:** display
  math the extractor stored with `$$` sharing lines with content (broken in any
  remark renderer) is canonicalized viewer-side before parsing
  (`normalizeMathFences` — the editor's own text-level scanning rules), so
  multi-line `$$…$$` renders display like the editor and single-line `$$…$$` alone
  on a line renders display-style; stored markdown is never rewritten. **Mermaid:**
  diagram renders are serialized (a module-level queue — concurrent renders, e.g.
  many flowcharts mounting at once under StrictMode, previously cascaded failures
  via a global temp-DOM sweep when one diagram failed) and failures clean up only
  their own temp container, so one invalid diagram can no longer break the others;
  genuinely invalid mermaid shows its raw source in both editor and reader
- — Onboarding wizard (I9 polish)

## Progress & analytics (Phase 7 — in progress)

- ✅ Today screen: streak, daily goal ring (editable goal), due-review count,
  next-best-action cards (review/drill/read/challenge) with evidence lines and
  one-tap actions, 90-day consistency heatmap — H10/H11/I21 first cut
- ✅ Study time tracking: `study_sessions` rows auto-opened by focus surfaces
  (quiz runner, exercise player, note editor, material reading drawer) with a
  one-minute heartbeat and a server-side resume window so remounts fold into one
  row; Study-time card (today/this week) on Home; heatmap colors fold in study
  time — H3 study-time promise
- ✅ Focus timer (I18): floating AppShell pill — 25/5, 50/10 or custom presets,
  pause/resume/give-up, break offer on completion; focus blocks log
  `study_sessions` rows (`source=timer`) with the active route's course/node
  context
- ✅ Minutes-or-questions goals (H10): daily goal gains a unit
  (answers | minutes); streak counts any qualifying day — ≥1 answer/card review
  or ≥5 minutes of tracked study time
- ✅ Review nudges: Home strip (due cards + overdue tasks → /review, hidden at
  zero) and opt-in browser notifications (Settings → General; ≤1 summary per
  30 min while the app is open; feature-detected with honest fallbacks) —

- ✅ Cloud calendars: bind a course to Google, Microsoft
  365, Nextcloud, iCloud, Fastmail, generic CalDAV or a read-only ICS feed;
  the bind form renders from catalog setup fields (no provider hardcoding) and
  lists the account's calendars to pick one; exam/deadline/milestone plan
  items project as all-day events; optional two-way sync accepts only
  study-event categories; credentials live in the OS keyring, never the
  database — Settings → Tools → Connectors → Cloud calendars
- ✅ Planner week view + ICS: List⇄Week toggle (Mon–Sun grid, today highlight,
  drag-between-days, overdue/done styling) and a server-rendered
  `GET /courses/{id}/plan.ics` calendar export with stable UIDs (re-import
  updates, never duplicates) incl. the exam date as an all-day event
- ✅ Notification center: 🔔 bell in the sidebar footer over a computed
  `GET /notifications` aggregate — due-card count, today/overdue plan rows,
  exam countdowns; grouped popover deep-links to the review queue / planner;
  count-dot clears via a localStorage seen-marker (nothing persisted
  server-side)
- ✅ Global Review queue: cross-course due API (`GET /review/due`, grouped by
  course) behind a first-class `/review` page — rail entry with a live due-count
  badge, per-card course chips, keyboard 1–4 rating, progress bar, and honest
  all-clear state; the per-course Practice cards segment embeds the same
  course-agnostic `ReviewQueue` (one review implementation, two scopes) — H3
  dashboard promise
- ✅ Diagnostics: concepts×skills weakness matrix (sample-size aware), error-pattern
  profile with 7-day trend, speed–accuracy quadrants — doc 10 §3.3
- ✅ Recommendations v1 with evidence lines (read/drill/review/challenge),
  exam attempts excluded from mastery signals — doc 10 §3.5/§5
- ✅ Item analysis: p-correct, avg-time ratio, distractor selection; n≥20 outliers
  auto-flag questions `review` — C15 first cut
- ✅ XP/level accrual (calm: numbers only, no dark patterns)
- ✅ Weak-area sessions: one tap on a drill/challenge recommendation generates a
  topic+skill-focused quiz (difficulty banded) and opens it — H4
- ✅ Backup/restore: full-archive zip (consistent DB snapshot + all originals +
  manifest), validated restore with migration replay — I6
- ✅ Automatic backups: scheduler (startup run + every N hours,
  default 24), daily/weekly retention (14+8 default), post-write archive
  validation (integrity-checked before counted), **optional sync-folder copy**
  for off-machine redundancy, **boot integrity check with automatic recovery**
  from the newest valid backup (corrupt file quarantined, event surfaced in
  Settings → Data), Settings → Data card (toggle, interval, retention, sync
  picker, Back up now, list with restore-by-name/delete; runtime overrides in
  `backup-settings.json`, env defaults `SA_AUTO_BACKUP` etc.)
- ✅ Trash (materials + topics): deleting a **material** snapshots the row + extractions + links +
  study state + images/drawings + index card (blobs survive — restore is
  row-only, rebuilds chunks/FTS, drops dangling placements, dedupe-merges when
  the file was re-added) and deleting a **topic** moves the whole subtree to
  the trash (content placements re-point to the parent while trashed; restore
  rebuilds structure + links + coverage + placements under the nearest
  surviving ancestor with honest depth/skip reporting): deleting a note/quiz/exercise/chat snapshots
  the full subtree (children, drawings w/ embedded PNGs, review history,
  attempts) into `deleted_items` (7-day TTL, purged at boot + on demand) —
  **Undo strip** on every trashed delete, Trash card in Settings → Data with
  restore (original ids, id-collision-safe remap) and delete-forever; course
  deletion refuses to run without `confirmed_backup` — the guarded path
  creates a fresh full backup before purging
- ✅ Print export via print CSS (quiz list) — superseded by the **print/PDF
  engine**: dedicated print surfaces with a shared
  `PrintDoc` shell + print stylesheet (KaTeX renders natively; no headless
  renderer) — quiz **exam paper** and **answer key** (`?print=paper|key` from
  the quiz row menu, server-authoritative `GET /quiz/activities/{id}/answer-key`),
  **flashcard cut-out sheets** (front/back fold cards over the due set), a
  **Print** action on the extraction reading view (KaTeX/Mermaid render via
  `MarkdownSurface`), and a **Planner week sheet**. `?autoprint=1`-style
  surfaces open the dialog automatically; in the desktop shell `window.print()`
  opens the GTK print dialog (export-to-PDF included), and the documented
  fallback is printing from webapp mode. See `docs/user/printing.md`
- ✅ **Read-aloud TTS**: ▶ buttons on the extraction
  reading view, the note editor, chat assistant messages, and lessons
  (ai-composed materials) — zero-config **browser `speechSynthesis` first**
  (gated on actual voice availability after the `voiceschanged` settle, so
  voiceless WebKitGTK hides the buttons honestly) with the provider `tts`
  task as the natural-voice option when assigned; playback bar with stop +
  speed; math is read via a deterministic LaTeX strip-and-speak helper (no
  model round-trip); provider audio is ephemeral and ledgered per char count
- ✅ **Exam planner v1 (migration 0029)**: per-course `exam_date`
  (course settings popover on the root; PATCH clears with null); `GET
  /analytics/exams` — courses with an exam ≤30 days out get countdown,
  engagement coverage (nodes with studied material, notes, quizzes or
  exercises / total), **pace line** (remaining ÷ days, off-track when >1.5
  nodes/day) and the first untouched node; **exam card on Today** with
  coverage bar, red when off track, one-tap jump into the most-behind node
- ✅ **Course formula sheet**: `formula_sheet` compose kind
  **deterministic collector** first (math spans from course notes incl.
  drawing OCR + latest material extractions, whitespace-normalized dedupe,
  trivial arithmetic dropped, grouped by source node, cap 40/node; 422 when
  the course has no formulas yet), LLM only organizes/titles/hints; output
  validated by **stripping every formula not in the collected set**
  (no invented formulas, guaranteed) with a `needs_review` provenance flag
  when >20 % was stripped; launched from the study launcher at the course
  root
- — Mastery rings/tree (I19/I20), confidence calibration (P2), exam coverage,
  cost dashboard (H7), CSV export (H9)

## Notes, handwriting, flashcards (Phase 6 — in progress)

- ✅ Notes: markdown+LaTeX notes (Tiptap rich editor) with live preview, pinned,
  attachable to courses; editing happens
  in-context (workspace drawer / standalone `/note/{id}` page) — see Courses &
  structure
- ✅ Crash-safe editing: debounced autosave (1.5 s idle / 10 s max
  latency, 5 s retry on failure) with a truthful Unsaved/Saving…/Saved indicator;
  localStorage draft mirror + restore banner recovers text lost to a crash;
  closing/navigating away flushes pending edits; stale-write guard — a PATCH with
  `base_updated_at` older than the stored note returns 409 and the editor offers
  *reload theirs / keep mine*
- ✅ Note version history (migration 0027): every body change snapshots
  the pre-write state **server-side, coalesced** (≥10 min apart unless
  `force_version`) — cap 50/note, causes *autosave / manual / restore*;
  History dialog with rendered preview, one-click Restore (itself undoable) and
  Save-version-now; versions cascade with the note
- ✅ Canvas v2 + **inline drawing blocks**: DrawCanvas with
  pen/eraser (stroke-hit erase), 4 inks, 3 widths, undo/redo, guarded clear,
  pressure-sensitive widths, variable height (grows with content, DPR-aware);
  drawings embed **inside the note body** as `![drawing](sa-drawing://N)` —
  a tiptap image NodeView renders the PNG + collapsible OCR text with a
  per-drawing ⋯ menu (edit / run OCR again / copy OCR text); the canvas footer
  is [OCR toggle · default on] + Save-drawing, which inserts at the cursor;
  referenced drawings render only inline, cards below the editor are the
  fallback for unreferenced ones; body
  blocks gain `{"type":"drawing"}` (parsed/validated server-side, 422 on unknown
  ids); BlockRenderer `drawing` case (resolver prop); ContextResolver renders
  drawing OCR **in position** (fenced), unreferenced drawings appended
- ✅ Uniform entity actions on list rows: grid/list toggle, kebab + right-click
  Rename/Delete (shared `EntityItems` component with quizzes, exercises, chats
  and materials)
- ✅ Handwriting → markdown: draw on the canvas → subject-agnostic OCR (`notes_ocr`
  vision task, LaTeX for any math present) → editable markdown; strokes kept forever
  as the source of truth, OCR re-runnable with version counter —
  E3/E6 (first cut; menu + edit + toggle in that menu; delete in the drawing menu 2026-08-22);
  **re-OCR shows an old-vs-new transcript diff (2026-09-05)**: the previous
  transcript is captured at re-run, and when the new text arrives the inline
  transcript renders a side-by-side `TextDiffView` (`-`/`+` lines, auto-open,
  "changed" badge, Show-plain dismiss) instead of silently replacing the text
- ✅ Note search including OCR'd handwriting — E8 (first cut via search_text)
- ✅ **Snap a screen region into a note**: a 📸 note-editor toolbar
  button and a "Snap a region into note" palette action open the region-crop
  engine (extracted from the chat composer) — pick a window/screen, drag a
  rectangle, review the capture in a preview popover (Insert/Cancel), and
  Insert stores it as a strokeless snapshot drawing (OCR honestly skipped) and
  drops the `sa-drawing://N` ref at the cursor with an Undo toast; with no
  note editor open the shot lands in a new note in the current course, else
  the scratchpad
- ✅ Flashcards: basic/cloze/reverse; AI generation from notes / material /
  mistake notebook with validators + duplicate rejection; manual cards held to
  the same rules — E7 (generation half). **Storage is exercise-kinded since
  migration 0026**: cards are `card_*`-kind exercises (front = step prompt, back in
  `expected`), FSRS/review rows point at the exercise — one practice model
  under the hood; the flashcards UI/API surface is unchanged
- ✅ FSRS spaced repetition (FSRS-4.5, pure Python): due queue, Again/Hard/Good/
  Easy scheduling, full review log — E7 (scheduling half)
- ✅ Anki import (.apkg → cards, cloze detected, round-trip) and export
  (.apkg built from scratch, opens in Anki) — E7
- ✅ Handwriting input on quiz answers (C18): type ⇄ write toggle,
  "interpreted as" confirmation chips, strokes stored on the answer, graded by
  the equivalence chain — OCR proposes, the student confirms
- ✅ AI note actions: summarize / clean up / explain / expand (contract-bound,
  audited) — E5
- ✅ Chat auto-context: latest notes (incl. OCR'd handwriting) as background
  context — F2 (notes slot active)
- ✅ Rich-editor upgrade beyond notes: extraction QA editing uses
  the shared Tiptap `MarkdownEditor` (tables/links/math guarded);
  the notes link-parse fix landed with it
- ✅ **Inline AI helper in the rich editor**: a ✨ toolbar
  button (in notes, the extraction QA editor and the new text/markdown file
  dialog) opens a popover with transform presets (explain / answer / compact /
  expand / rewrite / simplify / grammar / structure / bullets / format-as-
  markdown / translate), a free-form prompt box, a Context chip (selection +
  surrounding text) and a Course-material chip (grounds the prompt in the
  course), a streamed live preview with Stop, and human-gated insertion
  (replace selection / insert at cursor / insert below / regenerate / discard) —
  **transform presets are always enabled: with no selection they run on the
  whole note** (the popover header + a scope pill — Selection / Whole note —
  state what will be transformed, and the review view offers **Replace note**
  via a whole-document replace), and the Context chip falls back to the whole
  note when nothing is selected; **the review view is a tabbed comparison**
  (2026-09-05): **Diff** (default for transforms — a gitlens-style side-by-side
  `TextDiffView` with `-`/`+` gutters, `+N −M` stats, expandable
  "unchanged lines" folds that highlight each changed block, **word-level
  intra-line highlighting** (exact changed words marked inside changed lines),
  **source line numbers**, **prev/next change navigation** with a change
  counter, fold re-collapse, and **virtualized rendering** for long diffs),
  **Formatted**
  (markdown preview) and **Raw** (editable plain text); with a selection and a
  wide panel, a compact scrollable **Original pane** sits left of the result
  for the Formatted/Raw views; streaming output is coalesced (50 ms) so token
  floods never block the UI; math, diagrams, tables and drawing refs survive
  insertion byte-faithfully; the
  popover is a **movable, resizable floating window** (grip bar to move, edge/
  corner handles to resize) that stays inside the app window so its buttons are
  never clipped
- ✅ **Dictation in the rich editor**: a 🎤 toolbar button
  (everywhere the shared editor appears — notes, extraction QA editor, new
  text/markdown file dialog) records a voice clip (timer + live level meter,
  Cancel to discard), transcribes it through the `transcribe` speech-to-text
  task, and inserts the text at the cursor
- — Pin-to-notes (F7)
