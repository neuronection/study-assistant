# Schema contract

What the database guarantees, in one place. Two halves:

- **The law** (below) — identity, closed sets, time, payload, scope and lifecycle rules. Written by hand.
- **The inventory** (bottom) — generated from `backend/app/domain/models/` by
  `scripts/schema_inventory.py`, so it cannot drift from the models.

Regenerate after any model change:

```bash
cd backend && uv run python ../scripts/schema_inventory.py --write
```

CI runs the same script with `--check`; a stale inventory is a red gate. The
hand-written facts the metadata cannot express (closed sets and their StrEnum
home, JSON species, profile scope paths) live in
`backend/app/domain/schema_contract.py`, and `tests/test_schema_contract.py`
proves every entry names a real table/column and that nothing is unclassified.

**Enforcement status:** A — inventory generated and drift-guarded.
B — named constraints + CHECK twins: enforced and wall-tested. C — UUID
identity: landed (folded into `0001_baseline`). D — payload law: landed — typed
state out of JSON, versioned content documents, TypedDict registry, JSONB
verdict inventory, and the model⇄DB drift gate. E — dead schema + scope &
lifecycle law: landed — `material_groups`/`materials.group_id` removed,
`skill_versions.scope_ref` typed as UUID, lifecycle inventory + single-tombstone
rule, nullable-unique law. F — the chain is one squashed `0001_baseline`
regenerated from these models; this document describes that
baseline, and the pre-squash revision numbers below are history.

## Identity law

- `users`, `profiles` and **every user-data entity** use a UUID primary key
  (`Uuid(as_uuid=False)`: canonical dashed strings in Python, `CHAR(32)` hex on
  SQLite, native `uuid` on PostgreSQL).
- Rows keyed by nature keep their natural key: `blobs.sha256`,
  `task_assignments.task`, `default_task_assignments.requires`,
  `study_goals.profile_id`, `material_index_cards.material_id`, and the
  `(course_id, task)` assignment tables.
- Catalogue/config tables (`course_types`, `error_patterns`, `skills`,
  `skill_versions`, `providers`, `models`) are **not** user content and are not
  exported in course bundles; their surrogate keys are UUIDs too (identity law
  retyped them), while the rows are seeded config. Every FK that points at a
  UUID entity is UUID-typed.
- Polymorphic references (`notes.owner_id`, `chat_messages.parent_id`,
  `ai_interactions.context_id`, `skill_versions.scope_ref`) are UUID strings
  too, because their targets are UUID rows. `skill_versions.scope_ref` was the
  one column the identity cut missed (typed `Integer` while its values are
  `courses.id`/`course_types.id`); 0075 retypes it.

## Closed sets

A column whose values come from a `StrEnum` in `backend/app/core/vocab.py` is a
closed set and carries a database `CHECK` mirroring the enum members
(`ck_<table>_<column>_allowed`, short name `"<column>_allowed"` for
`op.drop_constraint`). The enum and its CHECK land in the **same commit** —
widening a vocabulary without widening the CHECK makes inserts fail at runtime
(the family migration rules, §5b).

Adding a new closed-set column means: StrEnum member → `schema_contract.CLOSED_SETS`
entry → `CheckConstraint` on the model → migration → inventory regeneration.

## Temporal & attribution law

- One clock: `app.domain.models.core.utcnow` (`datetime.now(UTC)`). Never
  `datetime.utcnow()`, never a DB-side `now()` default — a second clock source
  forks truth in a single-writer local-first app.
- Every row carries `created_at` (`DateTime(timezone=True)`). Mutable documents
  add `updated_at` (`onupdate=utcnow`). Usage surfaces add
  `last_used_at`/`last_opened_at` (nullable, touched at use).
- **SQLite stores naive datetimes**; anything compared against a
  client-supplied value is normalized on both sides (`_utc_naive` in
  `app/api/notes.py` is the pattern). Never compare an aware in-memory value to
  a stored one directly.

## Payload law

JSON columns have exactly one of three species, recorded per column in
`schema_contract.JSON_SPECIES`:

- **document** — the canonical block/stroke content format (`body`, `blocks`,
  `strokes`, `stem`, `options`, `prompt`, `response`, `feedback`,
  `ocr_blocks`, citations): legitimately open-shaped, stays JSON.
- **state** — known-shape application state. Queryable state becomes typed
  columns/tables; the remainder is typed by a `TypedDict`/pydantic model at the
  write boundary and validated at the API edge.
- **list** — a typed JSON array of scalars or ids (`tags`, `goals`,
  `objectives`, `concept_ids`).

The law in practice (0074):

- Every JSON column has a **named payload type** in
  `backend/app/domain/payloads.py` (`PAYLOAD_TYPE_NAMES`); the schema wall
  proves the registry covers exactly the JSON columns and that each model
  annotation names its registered type.
- The canonical content documents (`notes.body`, `note_versions.body`,
  `chat_messages.blocks`, `extractions.blocks`, drawing `strokes`/`ocr_blocks`)
  carry a `<column>_schema_version` sibling; every ORM write is validated by
  `backend/app/domain/documents.py` (`DocumentShapeError` is the typed error).
- Known-shape state that the app queries is typed out: proposal target/snapshot
  columns + `chat_proposal_anchors`, `chat_sessions.quiz_pending` →
  `chat_quiz_pendings`, drawing `view` → `view_x`/`view_y`/`view_width`/
  `view_height`. The per-action proposal instruction document and the
  polymorphic proposal outcome map stay JSON behind their schema versions and
  are validated by `backend/app/domain/proposal_contract.py`.
- Classification is declared per column in
  `contracts/data-model.jsonb-inventory.txt` (`keep-open | typed-out`); typed-out
  rows record where the state went. The wall rejects a stale keep-open row and
  a typed-out row that still names a live JSON column.
- In-place edits of a JSON value need `flag_modified(obj, "column")` — assigning
  an equal-valued structure is not a change and silently does not persist.

## Scope & lifecycle law

- **Every mapped table has one lifecycle class** in
  `contracts/data-model.lifecycle.txt` (`record | operational | transient`),
  gate-checked by D6 and by `tests/test_lifecycle_inventory.py`:
  `record` is retained with the subject and erased only with it;
  `operational` has bounded retention (telemetry, logs, blobs, trash);
  `transient` is prunable at any time (auth sessions, pending quiz state, jobs).
- **`deleted_items` is the only tombstone surface** (`operational`). Deletion
  of a user-visible entity snapshots it there (row-only restore on
  the immortal blob store) and then hard-deletes; no other table carries
  `deleted_at` or `is_deleted`, and no query filters soft-deleted rows.
- Every user-data table is profile-scoped either by its own `profile_id` or by a
  documented derivation path through its parent (see the Profile scope column;
  the registry is `schema_contract.PROFILE_SCOPE`). Tables that are not user
  data declare why: `catalogue`, `instance`, `identity`, or `operational`
  (for example `ai_interactions` is instance AI telemetry, `jobs` is queue
  state; neither holds a user-content record). A new table without an entry is
  a contract violation.
- Hard delete is purge-only and cascade-complete: deleting a course leaves no
  rows outside `blobs` and `deleted_items` snapshots. The sweep test
  (`tests/test_purge_cascade.py`) seeds one row in every course-scoped table,
  purges, and asserts every table returns to its baseline.
- **Nullable-unique law (constitution §9).** Business-law uniqueness lives in
  the DB. Where a nullable column is part of the key, plain `UNIQUE` lets
  duplicate NULL keyed rows through on SQLite and PostgreSQL, so a partial
  `… WHERE scope_ref IS NULL` index supplies the SQLite equivalent of
  PostgreSQL's `UNIQUE NULLS NOT DISTINCT` (`skill_versions` global scope).
  Remaining nullable keys are intentionally NULL-distinct and documented here:
  `users(oidc_issuer, oidc_subject)` (local users have neither),
  `material_folders.source_id` (local folders have none), and
  `materials(course_id, source_url_norm)` (its partial index already excludes
  NULL).

## Persona draft, media and provenance law (plans 244 §B / 246 §1)

- **Per-persona draft record.** `ai_persona_drafts` holds at most one row per
  persona (`uq_ai_persona_drafts_persona_id`, cascade on persona delete) and
  stages identity/media (`name`, `description`, `icon`, `accent`, `avatar`,
  `tags`, `copyable`), a monotonically bumped `revision`, and the working
  `version_id` whose immutable version child rows carry content, tool rules,
  skills, generation and locale variants. Scope is inherited from
  `persona_id -> ai_personas` (the same profile/user ownership rule as every
  persona child; study enforces it in the service layer, there is no database
  RLS). Existing rows backfill with **no draft row**: the published row is the
  fallback state until an admin edits.
- **Published reads stay published.** User pickers/lists/bootstrap/detail read
  published `ai_personas` identity/media and the published version pointer
  only. Admin detail overlays the draft identity/media/working version while a
  draft exists; no draft leaks into user-facing responses.
- **Atomic CAS publish.** Publish compares the caller's `confirm_diff_hash`
  (and optional draft `expected_revision`) against the diff hash covering
  published pointer, draft revision, identity/media and version/locale
  content. Promotion of draft identity/media + working version + published
  locale statuses, draft deletion and the same-transaction audit row happen in
  one transaction. The row lock and `expected_revision` check for both PATCH
  and publish run inside the service transaction (system draft revision and
  user latest-version number), so two writers with the same expected revision
  yield one success and one typed 409 `diff_changed`. Publish promotes only
  the draft's staged `version_id`; with no draft it is an idempotent no-op
  only for the current published pointer, promotes a fresh draft-only
  persona's unpublished version, and otherwise returns 409 `no_draft`. An
  orphan unpublished version (for example from a discarded draft) is never
  promoted implicitly.
- **Discard / restore / duplicate.** Discard deletes the draft row **and** its
  unpublished working versions, and reverts the editor to the published
  pointer; version history no longer shows discarded content and a later
  publish cannot promote it. Restore creates a **new published version**
  immediately from the source version's content/tools/skills/generation/
  locales and clears any draft; identity/media stay persona-level
  (version-only restore rule). Duplicate is one transaction copying identity/
  media, version content, tools, skills, generation and locales with a legal
  ≤40-character unique name and a `forked_from_id` link; an injected audit
  failure rolls the whole copy back. Every admin persona mutation writes its
  audit row in the same transaction; an audit failure rolls the mutation back.
- **Locale provenance.** Locale edits always create new immutable version child
  rows; published locale rows are never mutated in place. `source`
  (`authored|machine`), `source_hash` (computed server-side from the source
  locale content), and `reviewed_by`/`reviewed_at` are server-controlled. The
  locale write DTO omits `source` (closed schema rejects it with 422);
  ordinary writes create/keep `authored` provenance, an unchanged write
  preserves previously stored machine provenance, and changing locale content
  or source metadata reverts it to authored. The review action appends a new
  revision with the audited reviewer; unchanged content/source preserves the
  review across version copies, and changing content or source clears it.
  Clients cannot send `reviewed_by`/`reviewed_at` either.
- **Contract limits + legacy normalization policy.** Name ≤40, description
  ≤120, language notes ≤500, locale code ≤35 matching
  `^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$`, locale name/description 40/120,
  prompt ≤8192 chars/8 KiB bytes, generation `max_tokens` ≤65536 and stop items
  1–64, full icon/accent enums, tool rule `inherit|allow|deny` (never `ask`).
  Migration `0045_persona_drafts_and_limits` normalizes pre-existing rows by
  truncating over-long strings to the contract ceiling (colliding scoped names
  get a deterministic ` 2`/` 3` suffix within 40 characters) and resetting
  unknown legacy icons/accents to `sparkles`/`neutral`; no persona row is
  deleted. Downgrade truncates back to the previous widths and drops the draft
  table; upgrade/downgrade are tested on SQLite and run in the PostgreSQL twin.
- **Media hardening + redaction + list budget.** Avatar ≤96 KiB decoded and tag
  image ≤32 KiB decoded (aggregate decoded media ≤350 KiB/request), canonical
  long edge ≤512 px for avatars and ≤128 px for tag logos, streaming aggregate
  request body cap 512 KiB for persona writes (413 `payload_too_large`,
  enforced even when a chunked body omits Content-Length), exact MIME/magic,
  4096 px/pixel bomb guard before full decode, single-frame only (no
  animation/SVG/GIF), EXIF/GPS stripped by re-encoding to a canonical PNG/
  JPEG/WebP, and over-cap canonical output rejected. No remote URLs. Persona
  writes ride the family rate limiter (DEFAULT bucket) rather than adding a
  new kit bucket; no external image fetch is performed. List/bootstrap/admin
  list projections return downscaled avatar/tag thumbnails (128/64 px) and
  accept bounded `limit`/`offset` (default/max 200) so media never serializes
  full-size per row; the `ai.personas_media_enabled` instance setting (default
  on) is an operator kill switch that hides stored media and rejects media
  writes, while `ai.personas_enabled` remains the picker/turn kill switch.
  Audit rows carry ids/keys/hashes only and validation errors carry codes and
  field locations only (no raw tag/locale/icon/skill/prompt text) — study has
  no health PHI detector/attestation workflow, so the recorded conclusion is
  **data-minimization + log/audit/error redaction + media hardening** (no PHI
  workflow claim).
- **Uploaded persona media assets.** `ai_persona_media_assets` (migration
  `0046_persona_media_assets`) stores owner-scoped, content-addressed uploads:
  `asset_id` is the SHA-256 of the canonical re-encoded bytes, `kind` is
  `avatar|tag`, and `blob_sha`/`thumb_blob_sha` are RESTRICT foreign keys into
  `blobs` for the canonical bytes and bounded thumbnail (avatar ≤128×128, tag
  ≤64×64). Uploads land through `POST /api/v1/personas/media` as
  `multipart/form-data` with a `file` field and `kind=avatar|tag` query
  parameter; that upload path enforces a 5 MiB raw body cap before re-encode on
  declared and chunked bodies, is rate-limited per user, and reuses the inline
  data-URL validation/EXIF stripping/canonical re-encode pipeline. The
  upload-specific operator rollback is
  `instance_settings.ai.personas_media_upload_enabled` (default true): when
  false, uploads and new asset references return typed 503
  `media_upload_disabled` while existing asset reads and `data_url` writes keep
  working (provided the overall `ai.personas_media_enabled` media switch is
  on). Persona identity/draft JSON carries `{asset_id, url}` references
  alongside portable `data_url`/`image_url`; `url` is normalized to the
  same-origin `/api/v1/personas/media/<sha256>` path (detail/editor) or
  `/thumb` (list/bootstrap), asset existence and kind are checked in the
  caller's scope, and unknown/foreign/kind-mismatched references are typed 422
  errors. `GET /api/v1/personas/media/{asset_id}` and `/thumb` authenticate the
  session user, enforce owner or referenced-visible-persona/draft scope
  (admin callers may read assets referenced only by a staged system draft;
  non-admin draft-only assets and foreign assets are hidden 404), are
  profile-binding exempt for GET/HEAD only (writes stay bound), and serve with
  `Cache-Control: private, max-age=31536000, immutable`, ETag/304, `nosniff`
  and the stored image Content-Type. Replace, delete, archive, draft
  discard/publish, version restore/move-to-draft and profile/account erasure
  reclaim unreferenced asset rows and then reference-aware blob bytes; failed
  upload transactions reclaim blobs created by that attempt, a boot sweep
  removes unreferenced abandoned uploads older than 7 days, and duplicate
  shares the asset safely. Assets and thumbnails remain in the local blob tree
  and database snapshot, so backup/export/restore include them unchanged.
- **Defaults.** Precedence is PersonaDefault row → config/local default
  (`instance_settings.ai.persona_default_key`, then `SA_PERSONA_DEFAULT_KEY`)
  → built-in `study-tutor`; archived/deleted/tombstoned targets fall through.
  Archiving/deleting a persona releases or reassigns referencing defaults and
  is blocked with 409 `default_locked` when the system default is locked.

## Study evidence law (plan 115 S1)

- **Canonical evidence + profile-scoped links.** `study_evidence` is
  profile-scoped and carries `UNIQUE (id, profile_id)`, retention consistency
  checks (`reference_only ⇒ quote NULL`, `redacted ⇒ locator/quote/quote_mac
  NULL`) and nullable target FKs using single-column `ON DELETE SET NULL`.
  `chat_message_evidence`, `note_evidence` and `card_evidence` use composite
  `(owner_id, profile_id)` and `(evidence_id, profile_id)` CASCADE FKs to their
  parents; `notes`, `exercises`, `chat_sessions`, `study_evidence` and
  `chat_messages` all publish `UNIQUE (id, profile_id)`. `chat_messages.profile_id` is nullable for
  legacy/direct rows, backfilled from `chat_sessions.profile_id` and populated
  by the chat service; a link cannot point at a null-profile message, and the
  composite `(session_id, profile_id) → chat_sessions(id, profile_id)` FK
  rejects a non-null profile that differs from its session. Each link
  row has a non-empty owner-unique `handle` (`e0`, `e1`, …) plus unique
  ordinal/evidence constraints. Note/card/chat trash snapshots include their
  evidence link rows plus the referenced `study_evidence` rows in
  `payload["evidence_rows"]`; restore reuses same-profile evidence, reinserts a
  missing row with its original id/fields, validates link evidence ids and
  rejects rows from another profile, while pre-embedding snapshots without
  embedded rows still restore existing links. Active unexpired trash snapshots
  protect their evidence from the bounded registry-driven orphan sweep until the
  item is purged or expires. The sweep acquires the trash-evidence advisory
  lock first on PostgreSQL (transaction-scoped `pg_advisory_xact_lock` with a
  bounded `lock_timeout`, available to the DML-only application role; SQLite
  takes its write lock first), collects snapshot references once per profile,
  locks candidates (`FOR UPDATE` on PostgreSQL; SQLite write-lock
  serialization), re-checks the registered `NOT EXISTS` predicate in
  deterministic id order, and deletes only unreferenced rows older than the
  explicit 1-hour standalone grace window (`EVIDENCE_STANDALONE_GRACE_SECONDS`,
  validated non-negative int). The sweep holds its lock under a 15-second
  elapsed deadline (enforced as remaining `statement_timeout` on PostgreSQL)
  and a 20-batch secondary cap; lock or statement timeouts roll back with zero
  committed deletions. Trash snapshot, persist, restore and node-restore writers
  (including the node-restore subtree body) acquire the same lock first:
  PostgreSQL uses a 5-second `lock_timeout`, while SQLite has no `SET LOCAL`
  timeout and relies on its bounded 30-second `PRAGMA busy_timeout` plus
  write-lock serialization (`storage/db.py`). PostgreSQL `55P03`/`57014` and
  SQLite `database is locked` failures map through the app-level handler to a
  fixed retryable 503 `trash_busy` (`{"detail":{"code":"trash_busy","message":
  "trash temporarily busy","request_id":...}}`, `Cache-Control: no-store`, no
  ids/db text). Listing, expiry purge and single-item purge intentionally take
  no lock because they only reduce snapshot protection. Evidence collection
  fails closed: malformed shapes, non-profile/unparseable link rows, malformed
  embedded rows, exceeding the 10,000-row per-snapshot evidence scan cap, or
  exceeding the 50,000 cumulative per-profile per-sweep scan budget (counters
  keyed by `item_profile`, fresh per sweep cycle) raise `TrashSnapshotUnreadable`
  (content-free) before the protected set is updated or any delete runs. A
  profile-scoped sweep raises before any delete; a global scheduler cycle
  isolates the failure to the affected profile, leaves its evidence untouched
  for that cycle and sweeps other profiles normally with one content-free
  warning (so even a malformed or over-budget snapshot blocks only its own
  profile until purged or expired); node/non-evidence rows are neither
  interpreted nor counted, and valid node snapshots (which carry no evidence
  tables) and pre-embedding snapshots without `evidence_rows` are accepted
  without aborting. A future typed link table needs a registry entry,
  a migration with a profile-scoped composite CASCADE FK to `study_evidence`,
  and trash `_spec`/`_TABLE_REGISTRY` snapshot coverage.
- **Keyed operation ledger.** `operation_ledger.request_digest` is HMAC-SHA256
  over raw canonical request bytes with a dedicated per-instance key stored
  outside the database through `app.core.secrets`, referenced dynamically as
  `evidence:request-mac:<version>`; the key version is persisted in
  `request_mac_version`. `evidence_mac_active_version` signs new rows and
  `evidence_mac_previous_versions` remains verification-readable (validated
  `v<1-4 digits>` versions, no duplicates, active not repeated in previous;
  invalid configuration fails boot). Key resolution is cached per process per
  version under a lock, first use creates only the active slot and converges by
  re-reading it, and verification resolves the row's version read-only so
  unknown, missing, unreadable or invalid keys fail closed without creating or
  overwriting a slot. Evidence create uses a savepoint so a losing idempotency
  race rolls back its evidence row before returning the existing result
  (matching MAC) or 409 (changed bytes); replay passes canonical bytes and uses
  the existing row's version. `operation_ledger.expires_at` is NOT NULL with no
  server default (migration `0050` adds nullable, backfills pre-existing rows
  from `created_at + 7 days`, sets NOT NULL and indexes `expires_at`); all six
  ledger write sites pass the configured active-store retention window
  (`evidence_ledger_retention_days`, 1..90, default 7). The periodic scheduler
  deletes expired rows by expiry only in deterministic `(expires_at, id)` order
  (bounded batches with a 20-batch total-cycle cap,
  `EVIDENCE_LEDGER_PURGE_MAX_BATCHES`). An expired row replays unchanged until
  purged; after purge the same `client_operation_id` starts a fresh operation.
  This is active-store operational retention, not whole-system erasure:
  backups/exports and restored copies can retain `operation_ledger` rows past
  `expires_at`; trash snapshots embed evidence rows (quote/MAC copies) rather
  than operational ledger rows, and restored copies can retain those embedded
  rows. A restore does not trigger an immediate purge (restored expired rows
  replay until the next scheduled sweep prunes them).
- **Evidence boundary.** `POST /api/v1/evidence` bounds `text` (65,536 chars)
  and `label` (300 chars) in Pydantic and caps the pre-parse body at 512 KiB
  for declared and chunked requests (bounded bytearray plus chunk-event
  ceiling, JSON 413 with optional `request_id`, no echo); the middleware sits
  inside the kit rate limiter and security headers so its 413 responses are
  accounted and carry the baseline headers. Responses omit
  `quote_mac`/`mac_key_version` and only return `quote` for `retention=excerpt`.
  Prompt evidence is rendered with per-item (4 KiB) and aggregate (32 KiB)
  UTF-8 budgets, truncation/omission markers, untrusted-data delimiters with
  triple-angle marker sequences neutralized in quote/label/handle and
  label/handle metadata inside the delimited block, a fixed server-authored
  data-treatment instruction and read-boundary label sanitization; edit
  branches copy links and follow-up turns read a bounded active-path window
  deduplicated by evidence id.

## Trash TTL

`deleted_items.purge_after` is the restore deadline (7 days); the pruning job
hard-deletes expired snapshots from the active store. Snapshots embed quote/MAC
fields and remain independent copies until that TTL; backup archives are outside
the active-store retention claim.

## Source revisions and source-aware evidence (plan 118)

- **Revision and unit schema.** Migration `0051_source_revisions` revises
  `0050_operation_ledger_expires_at` and adds immutable `source_revisions`
  (`record`) and deterministic `source_units` (`operational`).
  `source_revisions` is profile-scoped with a composite
  `(material_id, profile_id)` CASCADE FK to `materials(id, profile_id)` (using
  `uq_materials_id_profile`), nullable `original_blob_sha` RESTRICT FK to
  `blobs.sha256`, `revision_key` (`blob_sha` today), closed `format_id`
  (`code|notebook`), `projector_version`, closed `projection_status`
  (`pending|ready|refused`), nullable closed `refusal_code`, `truncated`
  (false for MVP; no partial units) and unique
  `(material_id, revision_key, projector_version)` / `(id, profile_id)`.
  `source_units` has composite PK `(revision_id, unit_key)`, direct
  `profile_id` index and composite CASCADE FK to
  `source_revisions(id, profile_id)`, unique `(revision_id, ordinal)`, closed
  `kind` (`code|notebook_code|notebook_markdown|notebook_raw`), canonical
  source-only `text` NOT NULL, `byte_length`, unit-level `source_digest`
  (SHA-256 of `text` UTF-8 bytes; never computed for a selection),
  `line_starts`, `line_count` and nullable typed `enrichment` (bounded Python
  `symbols` for `.py`, `symbols_truncated`, projector `cell_count` manifest).
  `projection_busy` is a retryable route 503, never a persisted refusal code.
  Both tables cascade on material/profile purge.
- **Study evidence revision pin and anchor keying.** `study_evidence.revision_id`
  becomes a single-column FK to `source_revisions.id` ON DELETE SET NULL named
  `fk_study_evidence_revision_id`; the pre-existing
  `ix_study_evidence_revision_id` index from `0047` is preserved untouched
  (asserted in upgrade/downgrade tests). Upgrade first clears pre-existing
  unparseable/orphan pins; downgrade drops only the FK and leaves values
  unresolved as required. `document_anchors` gains nullable `quote_mac` (64)
  and `mac_key_version` (20) columns plus `code_range`/`cell_range` kinds and
  widened payload validation; legacy non-source anchors keep nullable MACs
  unchanged, while source anchor reads require a keyed selection MAC under a
  readable version and a payload that still matches the owned revision/unit/
  range (fail-closed `409 anchor_integrity_invalid` otherwise). Anchors have
  no `safe_label` field; source anchors validate only `validate_evidence_text`
  and store no client quote/payload, reject payload PATCH (`422
  anchor_payload_immutable`), keep `quote_mac`/`mac_key_version` out of
  `AnchorOut`/list responses and never call `find_quote`.
  `reanchor_material` continues to touch only text/PDF anchors.
- **Unit-relative coordinates and locator schema v2.** Every canonical unit's
  `source_units.text` is the exact byte base for all offsets:
  `byte_length = len(text UTF-8)`, `source_digest = SHA-256(text UTF-8)`,
  `line_starts` is the sorted 0-based UTF-8 byte offset list of line starts
  (`[0]` for empty text; a trailing terminator yields a final empty line).
  Canonical text strips at most one leading UTF-8 BOM (original blob untouched;
  UTF-16/UTF-32 BOM rejected); code is one `code` unit equal to canonical
  BOM-stripped blob text (CRLF/CR/LF preserved), notebook is one unit per cell
  whose text is the cell `source` string/list joined with `""` (never raw
  JSON, outputs, attachments, metadata, `execution_count`, active content or
  preserved notebook ids). Line terminators are `\r\n`, `\n` or lone `\r`;
  ranges must sit on UTF-8 character boundaries and may not split `\r\n`.
  Lines are 1-based, columns are 0-based UTF-16 code-unit offsets excluding the
  terminator, and `line_end` is the exclusive line index after the last
  selected line (`line_start + 1` for one line); `column_end` is the UTF-16
  column on `line_end - 1` (the last selected line), never on `line_end`.
  Locator schema v2 carries `coordinate_space:"source"`, `format_id`,
  `revision_id`/`revision_key`, `unit_key`/`unit_kind`, `source_digest`
  (unit-level), start/end byte and UTF-16 offsets and line/column fields; new
  source evidence/anchors always write v2 and only an `excerpt` keeps the
  keyed selection MAC (`reference_only` keeps the unit-level locator with
  `quote IS NULL` and no MAC/key version; `redacted` clears
  quote/locator/MAC/key version). Empty EOF slices return `locator:null` and
  empty selections are rejected. `LegacyLocatorAdapter` reads v1 locators
  unchanged with an explicit prior-format flag and never reinterprets
  chunk/extraction offsets as source bytes; legacy text/chunk evidence and
  anchors remain readable v1.
- **Integrity, lazy rebuild and snapshot/backup contract.** Source reads treat
  `source_units` as untrusted: stored digest, byte length, kind/ordinal/unit-key
  shape, line starts/count and notebook cell-count manifest are validated;
  missing or tampered units (including a deleted trailing cell) are discarded
  and re-projected lazily from the retained original blob under the same caps
  and bounded projection gate, yielding byte-identical source text, digest and
  locator. A notebook's projected units carry a persisted
  `enrichment.cell_count` manifest; manifest-less legacy units are trusted
  contiguously on summary reads and repaired lazily when a missing
  valid-pattern cell is requested by slice/selection, restoring the manifest
  metadata; out-of-range keys proven absent by the manifest return hidden 404
  without spawning, while in-range missing slices/selections force bounded
  re-projection. Valid zero-cell notebooks are one projection while the
  process count cache is warm and pay one bounded confirmation after
  cache reset/restart before remaining stable. Material trash snapshots
  include `source_revisions`, `source_units`, `document_anchors` (with MAC
  columns) and material/anchor-linked `study_evidence` rows; restore re-links
  `material_id`/`revision_id`/`anchor_id` pins without touching quote/locator/
  MAC, rejects cross-profile rows, and restores source-bearing snapshots as a
  new material (bypassing content-hash dedup/merge). Legacy snapshots without
  source tables keep existing behaviour and accept explicit loss: evidence pins
  stay NULL/unresolved, old anchors are absent, lazy `ensure_current_revision`
  creates a new revision and never silently re-pins. Backups are full
  SQLite/PostgreSQL snapshots plus blobs, so both new tables (including
  source-only `source_units.text`) and anchor MAC columns are included;
  restored units are untrusted and validated/re-projected lazily. The original
  whole notebook file (including outputs/attachments/metadata) remains in blob
  storage, backups and course-export `blobs/` by design and is disclosed before
  upload; `source_units.text` and every projection/API/UI surface contain no
  outputs, attachments, metadata, `execution_count` or preserved cell ids.
- **Lossy downgrade.** `alembic downgrade 0050_operation_ledger_expires_at`
  drops the evidence revision FK (keeping `ix_study_evidence_revision_id`),
  maps `kind IN ('code','notebook')` materials to `kind='txt'` /
  `status='missing'` (blob/title retained, no extraction rewrite), deletes
  `code_range`/`cell_range` anchors before restoring the narrowed material/
  anchor kind CHECKs, drops anchor MAC columns, then drops `source_units`,
  `source_revisions` and `uq_materials_id_profile`. Evidence rows/quotes and v2
  locator JSON stay unresolved for the downgraded UI; no bulk reprocess. Back up
  before downgrade; restore requires matching schema/version. Source format
  flags remain default false and gate upload/accepted-suffix/source-sync/
  reingest/ingest/view/selection/rollback as documented in
  [deployment.md](deployment.md) and [security.md](security.md).

## Inventory

<!-- schema-inventory:start -->
<!-- generated by scripts/schema_inventory.py — do not edit by hand (124 tables) -->

| Table | Identity | Profile scope | Foreign keys | Closed sets (CHECK) | JSON columns (species) | Indexes & checks |
|---|---|---|---|---|---|---|
| `activation_events` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_activation_events_profile_id) | `event` → ActivationEvent | `props` (state) | `ix_activation_events_profile_at`(profile_id, at)<br>`ix_activation_events_profile_id`(profile_id)<br>CHECKs: `ck_activation_events_event_allowed`: event IN ('onboarding_step', 'first_file_ingested', 'first_review', 'first_quiz', 'first_ai_call', 'first_capture', 'update_installed', 'highlight_to_card', 'brief_played_50pct', 'solve_completed', 'paper_sat', 'device_linked', 'feature_opened', 'tip_dismissed') |
| `activities` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_activities_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_activities_node_id_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_activities_profile_id) | — | `config` (state)<br>`generated_from` (state) | `ix_activities_course_id`(course_id)<br>`ix_activities_profile_id`(profile_id) |
| `ai_interactions` | `id` CHAR(32) | operational (instance AI telemetry, no user-content record) | — | — | `bound_tool_keys` (list)<br>`metadata` (state)<br>`skill_version_ids` (list) | `ix_ai_interactions_context`(context_type, context_id)<br>`ix_ai_interactions_task`(task)<br>CHECKs: `ck_ai_interactions_price_source_allowed`: price_source IN ('user', 'builtin', 'local', 'unknown')<br>`ck_ai_interactions_usage_source_allowed`: usage_source IN ('provider', 'estimated', 'partial', 'unknown') |
| `ai_persona_defaults` | `id` CHAR(32) | scope='system' (instance) or scope='user' via scope_ref → profiles.id | `created_by`→`users.id` ON DELETE SET NULL (fk_ai_persona_defaults_created_by)<br>`persona_id`→`ai_personas.id` ON DELETE CASCADE (fk_ai_persona_defaults_persona_id)<br>`scope_ref`→`profiles.id` ON DELETE CASCADE (fk_ai_persona_defaults_scope_ref)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_ai_persona_defaults_user_id) | `scope` → PersonaScope | — | `uq_ai_persona_defaults_system`(scope) [unique, partial]<br>`uq_ai_persona_defaults_user`(user_id, scope_ref) [unique, partial]<br>CHECKs: `ck_ai_persona_defaults_scope_allowed`: scope IN ('system', 'user')<br>`ck_ai_persona_defaults_scope_owner_consistent`: (scope = 'system' AND user_id IS NULL AND scope_ref IS NULL) OR (scope = 'user' AND user_id IS NOT NULL AND scope_ref IS NOT NULL) |
| `ai_persona_drafts` | `id` CHAR(32) | persona_id → ai_personas (system or profile-scoped) | `persona_id`→`ai_personas.id` ON DELETE CASCADE (fk_ai_persona_drafts_persona_id)<br>`updated_by`→`users.id` ON DELETE SET NULL (fk_ai_persona_drafts_updated_by)<br>`version_id`→`ai_persona_versions.id` ON DELETE SET NULL (fk_ai_persona_drafts_version_id) | — | `avatar` (state)<br>`tags` (list) | CHECKs: `ck_ai_persona_drafts_revision_positive`: revision >= 1 |
| `ai_persona_locales` | `id` CHAR(32) | version_id → ai_persona_versions → ai_personas (system or profile-scoped) | `reviewed_by`→`users.id` ON DELETE SET NULL (fk_ai_persona_locales_reviewed_by)<br>`version_id`→`ai_persona_versions.id` ON DELETE CASCADE (fk_ai_persona_locales_version_id) | `source` → ContentLocaleSource<br>`status` → ContentLocaleStatus | — | `ix_ai_persona_locales_version_locale`(version_id, locale)<br>CHECKs: `ck_ai_persona_locales_revision_positive`: revision >= 1<br>`ck_ai_persona_locales_source_allowed`: source IN ('authored', 'machine')<br>`ck_ai_persona_locales_status_allowed`: status IN ('draft', 'published', 'superseded') |
| `ai_persona_media_assets` | `id` CHAR(32) | owner_user_id → users.id (user-scoped uploads; system personas may reference) | `blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_ai_persona_media_assets_blob_sha)<br>`owner_profile_id`→`profiles.id` ON DELETE SET NULL (fk_ai_persona_media_assets_owner_profile_id)<br>`owner_user_id`→`users.id` ON DELETE CASCADE (fk_ai_persona_media_assets_owner_user_id)<br>`thumb_blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_ai_persona_media_assets_thumb_blob_sha) | `kind` → PersonaMediaKind | — | `ix_ai_persona_media_assets_asset_id`(asset_id)<br>`ix_ai_persona_media_assets_owner_user_id`(owner_user_id)<br>CHECKs: `ck_ai_persona_media_assets_kind_allowed`: kind IN ('avatar', 'tag')<br>`ck_ai_persona_media_assets_media_dimensions_positive`: width > 0 AND height > 0 AND thumb_width > 0 AND thumb_height > 0 AND bytes > 0 |
| `ai_persona_skill_defaults` | `id` CHAR(32) | version_id → ai_persona_versions → ai_personas (system or profile-scoped) | `skill_version_id`→`skill_versions.id` ON DELETE SET NULL (fk_ai_persona_skill_defaults_skill_version_id)<br>`version_id`→`ai_persona_versions.id` ON DELETE CASCADE (fk_ai_persona_skill_defaults_version_id) | `activation` → SkillActivation | `variables` (state) | `ix_ai_persona_skill_defaults_version_priority`(version_id, priority)<br>CHECKs: `ck_ai_persona_skill_defaults_activation_allowed`: activation IN ('always', 'available', 'manual', 'off') |
| `ai_persona_tool_rules` | `id` CHAR(32) | version_id → ai_persona_versions → ai_personas (system or profile-scoped) | `version_id`→`ai_persona_versions.id` ON DELETE CASCADE (fk_ai_persona_tool_rules_version_id) | `mode` → PersonaToolMode | — | CHECKs: `ck_ai_persona_tool_rules_mode_allowed`: mode IN ('inherit', 'allow', 'deny') |
| `ai_persona_versions` | `id` CHAR(32) | persona_id → ai_personas (system or profile-scoped) | `created_by`→`users.id` ON DELETE SET NULL (fk_ai_persona_versions_created_by)<br>`persona_id`→`ai_personas.id` ON DELETE CASCADE (fk_ai_persona_versions_persona_id) | `template_engine` → PersonaTemplateEngine | `generation_config` (state)<br>`variables_schema` (state) | CHECKs: `ck_ai_persona_versions_response_language_valid`: response_language = 'auto' OR length(response_language) BETWEEN 2 AND 35<br>`ck_ai_persona_versions_template_engine_allowed`: template_engine IN ('restricted', 'jinja_sandboxed')<br>`ck_ai_persona_versions_version_positive`: version >= 1 |
| `ai_personas` | `id` CHAR(32) | scope='system' (instance) or scope='user' via scope_ref → profiles.id (owner user_id → users.id) | `created_by`→`users.id` ON DELETE SET NULL (fk_ai_personas_created_by)<br>`forked_from_id`→`ai_personas.id` ON DELETE SET NULL (fk_ai_personas_forked_from_id)<br>`scope_ref`→`profiles.id` ON DELETE CASCADE (fk_ai_personas_scope_ref)<br>`updated_by`→`users.id` ON DELETE SET NULL (fk_ai_personas_updated_by)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_ai_personas_user_id) | `scope` → PersonaScope<br>`status` → PersonaStatus | `avatar` (state)<br>`tags` (list) | `ix_ai_personas_scope_status`(scope, status)<br>`ix_ai_personas_user_status`(user_id, scope_ref, status)<br>`uq_ai_personas_seed_key`(seed_key) [unique, partial]<br>`uq_ai_personas_system_key`(key) [unique, partial]<br>`uq_ai_personas_system_name`(name_normalized) [unique, partial]<br>`uq_ai_personas_user_key`(user_id, scope_ref, key) [unique, partial]<br>`uq_ai_personas_user_name`(user_id, scope_ref, name_normalized) [unique, partial]<br>CHECKs: `ck_ai_personas_key_nonempty`: key <> '' AND name_normalized <> ''<br>`ck_ai_personas_scope_allowed`: scope IN ('system', 'user')<br>`ck_ai_personas_scope_owner_consistent`: (scope = 'system' AND user_id IS NULL AND scope_ref IS NULL) OR (scope = 'user' AND user_id IS NOT NULL AND scope_ref IS NOT NULL)<br>`ck_ai_personas_status_allowed`: status IN ('draft', 'published', 'archived') |
| `ai_price_overrides` | `id` CHAR(32) | instance | `provider_ref`→`providers.id` ON DELETE CASCADE (fk_ai_price_overrides_provider_ref) | — | — | CHECKs: `ck_ai_price_overrides_match_allowed`: match IN ('exact', 'prefix')<br>`ck_ai_price_overrides_metering_allowed`: metering IN ('tokens', 'input_only', 'output_only') |
| `answers` | `id` CHAR(32) | attempt_id → attempts → activities.profile_id | `attempt_id`→`attempts.id` ON DELETE CASCADE (fk_answers_attempt_id)<br>`question_id`→`questions.id` ON DELETE CASCADE (fk_answers_question_id) | — | `error_tags` (list)<br>`feedback` (document)<br>`help_events` (document)<br>`response` (document) | `ix_answers_attempt_id`(attempt_id)<br>`ix_answers_question_id`(question_id) |
| `artifacts` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_artifacts_course_id)<br>`output_material_id`→`materials.id` ON DELETE SET NULL (fk_artifacts_output_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_artifacts_profile_id) | `kind` → ArtifactKind<br>`status` → ArtifactStatus | `spec` (document) | `ix_artifacts_course_id`(course_id)<br>`ix_artifacts_course_node_kind`(course_id, node_id, kind)<br>`ix_artifacts_profile_created`(profile_id, created_at)<br>`ix_artifacts_profile_id`(profile_id)<br>CHECKs: `ck_artifacts_kind_allowed`: kind IN ('audio_brief', 'slide_deck', 'handout', 'infographic', 'exam_paper')<br>`ck_artifacts_status_allowed`: status IN ('pending', 'rendering', 'ready', 'failed', 'stale') |
| `attempts` | `id` CHAR(32) | activity_id → activities.profile_id | `activity_id`→`activities.id` ON DELETE CASCADE (fk_attempts_activity_id) | `mode` → AttemptMode | `meta` (state) | `ix_attempts_activity_id`(activity_id)<br>CHECKs: `ck_attempts_mode_allowed`: mode IN ('practice', 'exam') |
| `audit_events` | `id` CHAR(32) | identity | — | — | `details` (state) | `ix_audit_events_action`(action)<br>`ix_audit_events_created_at`(created_at)<br>`ix_audit_events_tenant_id`(tenant_id) |
| `auth_sessions` | `id` CHAR(32) | identity | `user_id`→`users.id` ON DELETE CASCADE (fk_auth_sessions_user_id) | — | — | `ix_auth_sessions_user_id`(user_id) |
| `blobs` | `sha256` VARCHAR(64) | global content-addressed store | — | — | — | — |
| `calendar_event_links` | `id` CHAR(32) | link_id → calendar_links → courses.profile_id | `link_id`→`calendar_links.id` ON DELETE CASCADE (fk_calendar_event_links_link_id) | — | — | `ix_calendar_event_links_link_id`(link_id)<br>`ix_calendar_event_links_local`(link_id, local_id)<br>`uq_calendar_event_links_link_uid`(link_id, uid) [unique] |
| `calendar_links` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_calendar_links_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_calendar_links_profile_id) | — | `options` (state)<br>`scopes` (list) | `ix_calendar_links_course_id`(course_id)<br>`ix_calendar_links_profile`(profile_id)<br>`ix_calendar_links_profile_id`(profile_id)<br>`uq_calendar_links_course_calendar`(course_id, provider, calendar_id) [unique]<br>CHECKs: `ck_calendar_links_direction_allowed`: direction IN ('push', 'pull', 'two-way')<br>`ck_calendar_links_status_allowed`: status IN ('ok', 'degraded', 'failing', 'stale', 'needs-auth', 'needs-secret') |
| `capture_staging` | `id` CHAR(32) | profile_id | `blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_capture_staging_blob_sha)<br>`material_id`→`materials.id` ON DELETE SET NULL (fk_capture_staging_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_capture_staging_profile_id) | — | `meta` (state) | `ix_capture_staging_group_id`(group_id)<br>`ix_capture_staging_material_id`(material_id)<br>`ix_capture_staging_profile_id`(profile_id)<br>`ix_capture_staging_profile_status`(profile_id, status)<br>`uq_capture_staging_client_op`(profile_id, client_op_id) [unique, partial]<br>CHECKs: `ck_capture_staging_source_kind_allowed`: source_kind IN ('upload', 'camera', 'clipboard', 'drop', 'share', 'clipper')<br>`ck_capture_staging_status_allowed`: status IN ('staged', 'committed', 'discarded', 'expired') |
| `capture_tokens` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_capture_tokens_profile_id) | — | — | `ix_capture_tokens_profile_id`(profile_id)<br>`ix_capture_tokens_profile_revoked`(profile_id, revoked_at)<br>`uq_capture_tokens_hash`(token_hash) [unique]<br>CHECKs: `ck_capture_tokens_scope_allowed`: scope IN ('capture:stage', 'capture:clip') |
| `card_evidence` | `id` CHAR(32) | profile_id | `card_id`→`exercises.id`, `profile_id`→`exercises.profile_id` ON DELETE CASCADE (fk_card_evidence_card_profile)<br>`evidence_id`→`study_evidence.id`, `profile_id`→`study_evidence.profile_id` ON DELETE CASCADE (fk_card_evidence_evidence_profile)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_card_evidence_profile_id) | — | — | `ix_card_evidence_card_id`(card_id)<br>`ix_card_evidence_evidence_id`(evidence_id)<br>`ix_card_evidence_profile_id`(profile_id)<br>`uq_card_evidence_card_evidence`(card_id, evidence_id) [unique]<br>`uq_card_evidence_card_handle`(card_id, handle) [unique]<br>`uq_card_evidence_card_ordinal`(card_id, ordinal) [unique]<br>CHECKs: `ck_card_evidence_handle_nonempty`: handle <> ''<br>`ck_card_evidence_ordinal_nonnegative`: ordinal >= 0 |
| `chat_message_evidence` | `id` CHAR(32) | profile_id | `evidence_id`→`study_evidence.id`, `profile_id`→`study_evidence.profile_id` ON DELETE CASCADE (fk_chat_message_evidence_evidence_profile)<br>`message_id`→`chat_messages.id`, `profile_id`→`chat_messages.profile_id` ON DELETE CASCADE (fk_chat_message_evidence_message_profile)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_chat_message_evidence_profile_id) | — | — | `ix_chat_message_evidence_evidence_id`(evidence_id)<br>`ix_chat_message_evidence_message_id`(message_id)<br>`ix_chat_message_evidence_profile_id`(profile_id)<br>`uq_chat_message_evidence_message_evidence`(message_id, evidence_id) [unique]<br>`uq_chat_message_evidence_message_handle`(message_id, handle) [unique]<br>`uq_chat_message_evidence_message_ordinal`(message_id, ordinal) [unique]<br>CHECKs: `ck_chat_message_evidence_handle_nonempty`: handle <> ''<br>`ck_chat_message_evidence_ordinal_nonnegative`: ordinal >= 0 |
| `chat_messages` | `id` CHAR(32) | profile_id (session_id → chat_sessions.profile_id) | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_chat_messages_profile_id)<br>`profile_id`→`chat_sessions.profile_id`, `session_id`→`chat_sessions.id` ON DELETE CASCADE (fk_chat_messages_session_profile)<br>`session_id`→`chat_sessions.id` ON DELETE CASCADE (fk_chat_messages_session_id) | `intent` → TurnIntent<br>`turn_mode` → TurnMode | `blocks` (document)<br>`citations` (document)<br>`mentions` (state)<br>`reads` (state)<br>`state` (state)<br>`tool_calls` (state)<br>`trace` (state)<br>`warnings` (list) | `ix_chat_messages_parent_id`(parent_id)<br>`ix_chat_messages_profile_id`(profile_id)<br>`ix_chat_messages_session_id`(session_id)<br>CHECKs: `ck_chat_messages_intent_allowed`: intent IS NULL OR intent IN ('ask', 'explain', 'quiz', 'theory')<br>`ck_chat_messages_turn_mode_allowed`: turn_mode IS NULL OR turn_mode IN ('continue', 'fresh') |
| `chat_proposal_anchors` | `position` INTEGER, `proposal_id` CHAR(32) | proposal_id → chat_proposals → chat_messages → chat_sessions.profile_id | `proposal_id`→`chat_proposals.id` ON DELETE CASCADE (fk_chat_proposal_anchors_proposal_id) | `op` → ProposalAnchorOp | — | `ix_chat_proposal_anchors_proposal`(proposal_id, position)<br>CHECKs: `ck_chat_proposal_anchors_op_allowed`: op IN ('replace', 'append', 'prepend') |
| `chat_proposals` | `id` CHAR(32) | message_id → chat_messages → chat_sessions.profile_id | `message_id`→`chat_messages.id` ON DELETE CASCADE (fk_chat_proposals_message_id)<br>`persona_locale_id`→`ai_persona_locales.id` ON DELETE SET NULL (fk_chat_proposals_persona_locale_id)<br>`persona_version_id`→`ai_persona_versions.id` ON DELETE SET NULL (fk_chat_proposals_persona_version_id)<br>`target_node_id`→`tree_nodes.id` ON DELETE SET NULL (fk_chat_proposals_target_node_id) | `status` → ChatProposalStatus<br>`target_kind` → ProposalTargetKind | `bound_tool_keys` (list)<br>`payload` (state)<br>`result` (state)<br>`target_node_path` (list)<br>`variable_snapshot` (state) | `ix_chat_proposals_message_id`(message_id)<br>CHECKs: `ck_chat_proposals_status_allowed`: status IN ('proposed', 'approved', 'dismissed', 'executed', 'stale', 'conflict')<br>`ck_chat_proposals_target_kind_allowed`: target_kind IS NULL OR target_kind IN ('note', 'material', 'concept', 'link') |
| `chat_quiz_pendings` | `session_id` CHAR(32) | session_id → chat_sessions.profile_id | `session_id`→`chat_sessions.id` ON DELETE CASCADE (fk_chat_quiz_pendings_session_id) | `verdict` → QuizVerdict | `accept` (list)<br>`choices` (list) | CHECKs: `ck_chat_quiz_pendings_verdict_allowed`: verdict IS NULL OR verdict IN ('correct', 'incorrect') |
| `chat_sessions` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_chat_sessions_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_chat_sessions_node_id_course_id)<br>`persona_id`→`ai_personas.id` ON DELETE SET NULL (fk_chat_sessions_persona_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_chat_sessions_profile_id) | — | `context` (state)<br>`mention_registry` (state) | `ix_chat_sessions_course_id`(course_id)<br>`ix_chat_sessions_persona_id`(persona_id)<br>`ix_chat_sessions_profile_id`(profile_id)<br>`ix_chat_sessions_public_id`(public_id) [unique] |
| `chunks` | `id` CHAR(32) | extraction_id → extractions → materials.profile_id | `extraction_id`→`extractions.id` ON DELETE CASCADE (fk_chunks_extraction_id) | — | — | `ix_chunks_extraction_id`(extraction_id) |
| `concept_links` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_concept_links_course_id)<br>`from_concept_id`→`concepts.id` ON DELETE CASCADE (fk_concept_links_from_concept_id)<br>`to_concept_id`→`concepts.id` ON DELETE CASCADE (fk_concept_links_to_concept_id) | `relation` → ConceptRelation | — | `ix_concept_links_course_id`(course_id)<br>`uq_concept_links_triple`(from_concept_id, to_concept_id, relation) [unique]<br>CHECKs: `ck_concept_links_relation_allowed`: relation IN ('prereq-of', 'part-of', 'related-to') |
| `concept_skill_ratings` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_concept_skill_ratings_profile_id) | — | — | `uq_concept_skill_ratings`(profile_id, concept, skill) [unique] |
| `concept_skill_stats` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_concept_skill_stats_profile_id) | — | — | `uq_concept_skill_stats`(profile_id, concept, skill) [unique] |
| `concepts` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_concepts_course_id) | — | `aliases` (list) | `ix_concepts_course_id`(course_id)<br>`uq_concepts_course_name`(course_id, name) [unique] |
| `context_receipts` | `id` CHAR(32) | profile_id (binding_id+profile_id → mcp_bindings → profiles; suggested_course_id → courses.profile_id; result_evidence_id → study_evidence.profile_id) | `binding_id`→`mcp_bindings.id`, `profile_id`→`mcp_bindings.profile_id` ON DELETE CASCADE (fk_context_receipts_binding_profile)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_context_receipts_profile_id)<br>`suggested_course_id`→`courses.id` ON DELETE SET NULL (fk_context_receipts_suggested_course_id) | `client_kind` → McpClientKind<br>`created_via` → EvidenceCreatedVia<br>`expire_reason` → ContextReceiptReason<br>`intent` → StageIntent<br>`retention` → ContextReceiptRetention<br>`selection_kind` → StageSelectionKind<br>`status` → ContextReceiptStatus | — | `ix_context_receipts_binding_epoch_status`(binding_id, binding_epoch, status)<br>`ix_context_receipts_expires`(expires_at)<br>`ix_context_receipts_profile_created`(profile_id, created_at)<br>`ix_context_receipts_profile_status_created`(profile_id, status, created_at)<br>`ix_context_receipts_purge_after`(purge_after)<br>`ix_context_receipts_suggested_course`(suggested_course_id)<br>`uq_context_receipts_binding_operation`(binding_id, operation_id) [unique]<br>CHECKs: `ck_context_receipts_binding_epoch_positive`: binding_epoch >= 1<br>`ck_context_receipts_byte_size_bounded`: byte_size > 0 AND byte_size <= 65536<br>`ck_context_receipts_claim_fields_consistent`: (status IN ('claimed', 'consumed') AND claimed_at IS NOT NULL AND claim_nonce_hash IS NOT NULL AND claim_session_hash IS NOT NULL AND claim_mac_version IS NOT NULL) OR (status NOT IN ('claimed', 'consumed') AND (status <> 'staged' OR (claimed_at IS NULL AND claim_nonce_hash IS NULL AND claim_session_hash IS NULL AND claim_mac_version IS NULL)))<br>`ck_context_receipts_client_id_nonempty`: client_id <> ''<br>`ck_context_receipts_client_kind_allowed`: client_kind IN ('harness', 'desktop', 'cli', 'other')<br>`ck_context_receipts_created_via_allowed`: created_via IN ('study_ui', 'desktop', 'external_harness')<br>`ck_context_receipts_decided_at_for_terminal`: status NOT IN ('consumed', 'discarded', 'expired', 'revoked') OR decided_at IS NOT NULL<br>`ck_context_receipts_expire_reason_allowed`: expire_reason IS NULL OR expire_reason IN ('ttl_expired', 'payload_unavailable', 'binding_revoked', 'binding_expired', 'binding_epoch_changed', 'session_ended', 'stage_disabled')<br>`ck_context_receipts_expire_reason_consistent`: (status IN ('staged', 'claimed', 'consumed', 'discarded') AND expire_reason IS NULL) OR (status IN ('expired', 'revoked') AND expire_reason IS NOT NULL)<br>`ck_context_receipts_expires_after_created`: expires_at > created_at<br>`ck_context_receipts_intent_allowed`: intent IN ('explain', 'quiz', 'quote', 'theory')<br>`ck_context_receipts_operation_id_nonempty`: operation_id <> ''<br>`ck_context_receipts_operation_id_uuidv4`: length(operation_id) = 36 AND operation_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'<br>`ck_context_receipts_purge_after_not_before_expires`: purge_after >= expires_at<br>`ck_context_receipts_request_mac_nonempty`: request_mac <> ''<br>`ck_context_receipts_request_mac_version_nonempty`: request_mac_version <> ''<br>`ck_context_receipts_result_evidence_iff_consumed`: (status = 'consumed' AND result_evidence_id IS NOT NULL) OR (status <> 'consumed' AND result_evidence_id IS NULL)<br>`ck_context_receipts_retention_allowed`: retention IS NULL OR retention IN ('excerpt', 'reference_only', 'redacted')<br>`ck_context_receipts_retention_iff_consumed`: (status = 'consumed' AND retention IS NOT NULL) OR (status <> 'consumed' AND retention IS NULL)<br>`ck_context_receipts_selection_kind_allowed`: selection_kind IN ('text', 'code', 'cell')<br>`ck_context_receipts_status_allowed`: status IN ('staged', 'claimed', 'consumed', 'discarded', 'expired', 'revoked') |
| `course_default_task_assignments` | `course_id` CHAR(32), `requires` VARCHAR(40) | instance | `course_id`→`courses.id` ON DELETE CASCADE (fk_course_default_task_assignments_course_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_course_default_task_assignments_model_id) | — | — | CHECKs: `ck_course_default_task_assignments_requires_not_embeddings`: requires <> 'embeddings' |
| `course_fsrs_overrides` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_course_fsrs_overrides_course_id) | — | — | `ix_course_fsrs_overrides_course_id`(course_id)<br>`uq_course_fsrs_overrides_course`(course_id) [unique]<br>CHECKs: `ck_course_fsrs_overrides_interval_range`: maximum_interval_days BETWEEN 30 AND 3650<br>`ck_course_fsrs_overrides_leech_action_allowed`: leech_action IS NULL OR leech_action IN ('tag', 'suspend', 'none')<br>`ck_course_fsrs_overrides_retention_range`: desired_retention BETWEEN 0.70 AND 0.97 |
| `course_task_assignments` | `course_id` CHAR(32), `task` VARCHAR(40) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_course_task_assignments_course_id)<br>`fallback_model_id`→`models.id` ON DELETE SET NULL (fk_course_task_assignments_fallback_model_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_course_task_assignments_model_id) | — | — | CHECKs: `ck_course_task_assignments_task_not_embeddings`: task <> 'embeddings' |
| `course_types` | `id` CHAR(32) | catalogue | — | — | — | `uq_course_types_key`(key) [unique] |
| `courses` | `id` CHAR(32) | profile_id | `course_type_id`→`course_types.id` ON DELETE SET NULL (fk_courses_course_type_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_courses_profile_id) | `origin` → CourseOrigin | `goals` (list)<br>`tags` (list) | `ix_courses_profile_id`(profile_id)<br>`uq_courses_id_profile`(id, profile_id) [unique]<br>`uq_courses_profile_scratch`(profile_id) [unique, partial]<br>CHECKs: `ck_courses_origin_allowed`: origin IN ('manual', 'genesis', 'import', 'scratch') |
| `daily_rollups` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_daily_rollups_profile_id) | — | — | `uq_daily_rollups`(profile_id, day) [unique] |
| `default_task_assignments` | `requires` VARCHAR(40) | instance | `fallback_model_id`→`models.id` ON DELETE SET NULL (fk_default_task_assignments_fallback_model_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_default_task_assignments_model_id) | — | — | — |
| `deleted_items` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_deleted_items_profile_id) | — | `payload` (state) | `ix_deleted_items_profile_id`(profile_id) |
| `document_anchors` | `id` CHAR(32) | profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_document_anchors_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_document_anchors_profile_id) | — | `payload` (state) | `ix_document_anchors_material_id`(material_id)<br>`ix_document_anchors_material_page`(material_id, page)<br>`ix_document_anchors_profile_created`(profile_id, created_at)<br>`ix_document_anchors_profile_id`(profile_id)<br>CHECKs: `ck_document_anchors_anchor_kind_allowed`: anchor_kind IN ('text_range', 'pdf_quad', 'image_region', 'time_range', 'transcript_span', 'card_ref', 'code_range', 'cell_range')<br>`ck_document_anchors_source_allowed`: source IN ('user', 'ai', 'import') |
| `error_patterns` | `id` CHAR(32) | catalogue | `course_type_id`→`course_types.id` ON DELETE SET NULL (fk_error_patterns_course_type_id) | — | `detection` (state) | `ix_error_patterns_course_type`(course_type_id)<br>`uq_error_patterns_key`(key) [unique] |
| `exam_papers` | `id` CHAR(32) | profile_id | `activity_id`→`activities.id` ON DELETE CASCADE (fk_exam_papers_activity_id)<br>`course_id`→`courses.id` ON DELETE CASCADE (fk_exam_papers_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_exam_papers_node_id_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_exam_papers_profile_id) | `source` → PaperSource | `document` (document)<br>`grade_bands` (list) | `ix_exam_papers_course`(course_id, created_at)<br>`ix_exam_papers_course_id`(course_id)<br>`ix_exam_papers_profile_created`(profile_id, created_at)<br>`ix_exam_papers_profile_id`(profile_id)<br>`uq_exam_papers_activity`(activity_id) [unique]<br>CHECKs: `ck_exam_papers_duration_positive`: duration_min > 0<br>`ck_exam_papers_marks_positive`: total_marks > 0<br>`ck_exam_papers_source_allowed`: source IN ('bank', 'document') |
| `exercise_sessions` | `id` CHAR(32) | exercise_id → exercises.profile_id | `exercise_id`→`exercises.id` ON DELETE CASCADE (fk_exercise_sessions_exercise_id) | — | — | `ix_exercise_sessions_exercise_id`(exercise_id) |
| `exercise_steps` | `id` CHAR(32) | exercise_id → exercises.profile_id | `exercise_id`→`exercises.id` ON DELETE CASCADE (fk_exercise_steps_exercise_id) | — | `expected` (document)<br>`hints_pregenerated` (document)<br>`prompt` (document)<br>`rubric` (state) | `ix_exercise_steps_exercise_id`(exercise_id) |
| `exercises` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_exercises_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_exercises_node_id_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_exercises_profile_id) | `kind` → ExerciseKind | `context` (document)<br>`created_from` (state) | `ix_exercises_course_id`(course_id)<br>`ix_exercises_external_uid`(external_uid)<br>`ix_exercises_profile_id`(profile_id)<br>CHECKs: `ck_exercises_kind_allowed`: kind IN ('multi_step', 'card_basic', 'card_reverse', 'card_cloze', 'matching', 'ordering', 'categorize', 'fill_blank', 'explain', 'error_spot', 'correct_solution', 'diagram_label') |
| `external_review_events` | `id` CHAR(32) | source_id → external_sources.profile_id | `source_id`→`external_sources.id` ON DELETE CASCADE (fk_external_review_events_source_id) | — | — | `ix_external_review_events_remote_card`(remote_card_id)<br>`ix_external_review_events_source_id`(source_id)<br>`uq_external_review_events_source_card_time`(source_id, remote_card_id, reviewed_at) [unique] |
| `external_sources` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_external_sources_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_external_sources_profile_id) | `auth_kind` → AuthKind<br>`kind` → ExternalSourceKind | `cursor` (state)<br>`options` (state) | `ix_external_sources_course_id`(course_id)<br>`ix_external_sources_profile_id`(profile_id)<br>CHECKs: `ck_external_sources_auth_kind_allowed`: auth_kind IN ('token', 'oauth2', 'none')<br>`ck_external_sources_kind_allowed`: kind IN ('rss', 'youtube_channel', 'youtube_playlist', 'site_search', 'webdav_folder', 'cloud_folder', 'zotero_collection', 'anki_deck') |
| `extractions` | `id` CHAR(32) | material_id → materials.profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_extractions_material_id) | — | `blocks` (document)<br>`confidence` (state) | `ix_extractions_material_id`(material_id) |
| `fsrs_settings` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_fsrs_settings_profile_id) | — | — | `ix_fsrs_settings_profile_id`(profile_id)<br>`uq_fsrs_settings_profile`(profile_id) [unique]<br>CHECKs: `ck_fsrs_settings_interval_range`: maximum_interval_days BETWEEN 30 AND 3650<br>`ck_fsrs_settings_leech_action_allowed`: leech_action IN ('tag', 'suspend', 'none')<br>`ck_fsrs_settings_retention_range`: desired_retention BETWEEN 0.70 AND 0.97 |
| `fsrs_states` | `id` CHAR(32) | card_id → exercises.profile_id | `card_id`→`exercises.id` ON DELETE CASCADE (fk_fsrs_states_card_id) | — | — | `ix_fsrs_states_card_id`(card_id) [unique] |
| `instance_settings` | `key` VARCHAR(100) | identity | — | — | — | — |
| `item_stats` | `id` CHAR(32) | question_id → questions → activities.profile_id | `question_id`→`questions.id` ON DELETE CASCADE (fk_item_stats_question_id) | `flag` → ItemFlag | `distractor_selection` (state) | `uq_item_stats`(question_id) [unique]<br>CHECKs: `ck_item_stats_flag_allowed`: flag IN ('ok', 'review', 'elo_outlier') |
| `jobs` | `id` CHAR(32) | operational (queue state; instance-level by design, no user-content record) | — | `status` → JobStatus<br>`type` → JobType | `payload` (state)<br>`progress_detail` (state)<br>`result` (state) | `uq_jobs_idempotency_active`(type, idempotency_key) [unique, partial]<br>`uq_jobs_lock_key_active`(lock_key) [unique, partial]<br>CHECKs: `ck_jobs_status_allowed`: status IN ('queued', 'running', 'failed', 'done', 'cancelled')<br>`ck_jobs_type_allowed`: type IN ('ingest', 'postprocess', 'chat_turn', 'drawing_ocr', 'image_ocr', 'genesis', 'url_import', 'compose', 'artifact_render', 'lecture_transcribe', 'VECTOR_REINDEX', 'VECTOR_MAINTENANCE', 'VECTOR_CUTOVER') |
| `lecture_chunks` | `id` CHAR(32) | session_id → lecture_sessions.profile_id | `session_id`→`lecture_sessions.id` ON DELETE CASCADE (fk_lecture_chunks_session_id) | — | — | `ix_lecture_chunks_session_id`(session_id)<br>`uq_lecture_chunks_seq`(session_id, seq) [unique] |
| `lecture_sessions` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_lecture_sessions_course_id)<br>`material_id`→`materials.id` ON DELETE SET NULL (fk_lecture_sessions_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_lecture_sessions_profile_id) | `retention` → LectureRetention<br>`status` → LectureStatus | — | `ix_lecture_sessions_course`(course_id, created_at)<br>`ix_lecture_sessions_course_id`(course_id)<br>`ix_lecture_sessions_profile_created`(profile_id, created_at)<br>`ix_lecture_sessions_profile_id`(profile_id)<br>CHECKs: `ck_lecture_sessions_retention_allowed`: retention IN ('audio_and_text', 'text_only')<br>`ck_lecture_sessions_status_allowed`: status IN ('recording', 'paused', 'uploading', 'transcribing', 'ready', 'failed', 'cancelled') |
| `material_drawings` | `id` CHAR(32) | material_id → materials.profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_material_drawings_material_id)<br>`png_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_material_drawings_png_sha) | — | `ocr_blocks` (document)<br>`strokes` (document) | `ix_material_drawings_material_id`(material_id) |
| `material_folder_links` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_material_folder_links_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_material_folder_links_node_id_course_id)<br>`folder_id`→`material_folders.id` ON DELETE CASCADE (fk_material_folder_links_folder_id) | — | — | `ix_material_folder_links_course_id`(course_id)<br>`ix_material_folder_links_folder_id`(folder_id)<br>`ix_material_folder_links_node`(node_id)<br>`uq_material_folder_links_node`(node_id, folder_id) [unique] |
| `material_folders` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_material_folders_course_id)<br>`parent_id`→`material_folders.id` ON DELETE CASCADE (fk_material_folders_parent_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_material_folders_profile_id)<br>`source_id`→`material_sources.id` ON DELETE CASCADE (fk_material_folders_source_id) | — | — | `ix_material_folders_course_id`(course_id)<br>`ix_material_folders_parent_id`(parent_id)<br>`ix_material_folders_profile_id`(profile_id)<br>`uq_material_folders_profile_course_path`(profile_id, course_id, path) [unique]<br>`uq_material_folders_source_id`(source_id) [unique] |
| `material_images` | `id` CHAR(32) | material_id → materials.profile_id | `blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_material_images_blob_sha)<br>`material_id`→`materials.id` ON DELETE CASCADE (fk_material_images_material_id) | — | — | `ix_material_images_material_id`(material_id) |
| `material_index_cards` | `material_id` CHAR(32) | material_id → materials.profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_material_index_cards_material_id) | — | `key_terms` (list)<br>`topics` (list) | — |
| `material_links` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_material_links_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_material_links_node_id_course_id)<br>`extraction_id`→`extractions.id` ON DELETE CASCADE (fk_material_links_extraction_id)<br>`material_id`→`materials.id` ON DELETE CASCADE (fk_material_links_material_id) | — | — | `ix_material_links_course_id`(course_id)<br>`ix_material_links_material_id`(material_id)<br>`ix_material_links_node`(node_id)<br>`uq_material_links_node`(node_id, material_id) [unique] |
| `material_sources` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_material_sources_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_material_sources_profile_id) | `preset` → SourcePreset | `include_globs` (list) | `ix_material_sources_profile_id`(profile_id)<br>CHECKs: `ck_material_sources_preset_allowed`: preset IN ('folder', 'vault') |
| `material_study_state` | `id` CHAR(32) | profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_material_study_state_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_material_study_state_profile_id) | `status` → StudyStatus | — | `ix_material_study_state_material_id`(material_id)<br>`ix_material_study_state_profile_id`(profile_id)<br>`uq_material_study_state`(material_id, profile_id) [unique]<br>CHECKs: `ck_material_study_state_status_allowed`: status IN ('unread', 'reading', 'studied') |
| `material_suggestions` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_material_suggestions_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_material_suggestions_node_id_course_id)<br>`material_id`→`materials.id` ON DELETE CASCADE (fk_material_suggestions_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_material_suggestions_profile_id) | `kind` → DiscoveryKind<br>`status` → SuggestionStatus | `meta` (state) | `ix_material_suggestions_course_id`(course_id)<br>`ix_material_suggestions_profile_id`(profile_id)<br>`uq_material_suggestions_profile_url`(profile_id, url_norm) [unique]<br>CHECKs: `ck_material_suggestions_kind_allowed`: kind IN ('video', 'course', 'article', 'exercise', 'paper', 'dataset', 'reference', 'other')<br>`ck_material_suggestions_status_allowed`: status IN ('suggested', 'saved', 'dismissed') |
| `materials` | `id` CHAR(32) | profile_id | `blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_materials_blob_sha)<br>`course_id`→`courses.id` ON DELETE CASCADE (fk_materials_course_id)<br>`folder_id`→`material_folders.id` ON DELETE CASCADE (fk_materials_folder_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_materials_profile_id) | `citation_kind` → CitationKind<br>`kind` → MaterialKind<br>`status` → MaterialStatus | `citation_authors` (list)<br>`provenance` (state)<br>`tags` (list) | `ix_materials_content_hash`(content_hash)<br>`ix_materials_course_id`(course_id)<br>`ix_materials_course_status`(course_id, status)<br>`ix_materials_folder_id`(folder_id)<br>`ix_materials_profile_id`(profile_id)<br>`ix_materials_source_url`(source_url) [partial]<br>`ix_materials_starred`(starred) [partial]<br>`uq_materials_course_source_url_norm`(course_id, source_url_norm) [unique, partial]<br>CHECKs: `ck_materials_citation_kind_allowed`: citation_kind IS NULL OR citation_kind IN ('article', 'book', 'chapter', 'conference', 'preprint', 'thesis', 'report', 'dataset', 'other')<br>`ck_materials_kind_allowed`: kind IN ('pdf', 'image', 'md', 'txt', 'doc', 'docx', 'pptx', 'epub', 'html', 'audio', 'video', 'link', 'code', 'notebook')<br>`ck_materials_status_allowed`: status IN ('pending', 'processing', 'ready', 'failed', 'missing') |
| `mcp_audit` | `id` CHAR(32) | operational (redacted ids/refs/enums/hashes; profile_id/user_id/binding_id SET NULL) | `binding_id`→`mcp_bindings.id` ON DELETE SET NULL (fk_mcp_audit_binding_id)<br>`profile_id`→`profiles.id` ON DELETE SET NULL (fk_mcp_audit_profile_id)<br>`user_id`→`users.id` ON DELETE SET NULL (fk_mcp_audit_user_id) | `created_via` → McpAuditVia<br>`outcome` → McpAuditOutcome | `details` (state) | `ix_mcp_audit_binding_created`(binding_id, created_at)<br>`ix_mcp_audit_user_created`(user_id, created_at)<br>CHECKs: `ck_mcp_audit_created_via_allowed`: created_via IN ('stdio', 'http', 'local_ipc', 'management', 'exchange')<br>`ck_mcp_audit_outcome_allowed`: outcome IN ('ok', 'denied', 'error')<br>`ck_mcp_audit_tool_nonempty`: tool <> '' |
| `mcp_bindings` | `id` CHAR(32) | user_id + profile_id (binding credential row) | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_mcp_bindings_profile_id)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_mcp_bindings_user_id) | `client_kind` → McpClientKind | `allowed_course_ids` (list)<br>`allowed_node_ids` (list)<br>`scopes` (list) | `ix_mcp_bindings_profile`(profile_id)<br>`ix_mcp_bindings_user_profile`(user_id, profile_id)<br>`uq_mcp_bindings_id_profile`(id, profile_id) [unique]<br>`uq_mcp_bindings_token_hash`(token_hash) [unique]<br>CHECKs: `ck_mcp_bindings_client_id_nonempty`: client_id <> ''<br>`ck_mcp_bindings_client_kind_allowed`: client_kind IN ('harness', 'desktop', 'cli', 'other')<br>`ck_mcp_bindings_token_hash_nonempty`: token_hash <> '' |
| `mcp_epochs` | `key` VARCHAR(32) | instance | — | — | — | CHECKs: `ck_mcp_epochs_epoch_positive`: epoch >= 1<br>`ck_mcp_epochs_key_current`: key = 'current'<br>`ck_mcp_epochs_restore_marker_nonempty`: restore_marker <> '' |
| `mcp_grants` | `id` CHAR(32) | binding_id → mcp_bindings → profiles/profile write scope | `binding_id`→`mcp_bindings.id` ON DELETE CASCADE (fk_mcp_grants_binding_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_mcp_grants_profile_id) | `scope` → McpScope | `allowed_course_ids` (list)<br>`allowed_node_ids` (list) | `ix_mcp_grants_profile`(profile_id)<br>`uq_mcp_grants_binding_scope`(binding_id, scope) [unique]<br>CHECKs: `ck_mcp_grants_scope_allowed`: scope IN ('study.read', 'study.stage', 'study.propose')<br>`ck_mcp_grants_scope_nonempty`: scope <> '' |
| `mcp_pairing_codes` | `id` CHAR(32) | user_id + profile_id (one-time pairing code row) | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_mcp_pairing_codes_profile_id)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_mcp_pairing_codes_user_id) | `client_kind` → McpClientKind | `allowed_course_ids` (list)<br>`allowed_node_ids` (list)<br>`scopes` (list) | `ix_mcp_pairing_codes_expires`(expires_at)<br>`ix_mcp_pairing_codes_profile`(profile_id)<br>`ix_mcp_pairing_codes_user`(user_id)<br>`uq_mcp_pairing_codes_code_hash`(code_hash) [unique]<br>CHECKs: `ck_mcp_pairing_codes_client_id_nonempty`: client_id <> ''<br>`ck_mcp_pairing_codes_client_kind_allowed`: client_kind IN ('harness', 'desktop', 'cli', 'other')<br>`ck_mcp_pairing_codes_code_hash_nonempty`: code_hash <> '' |
| `mcp_payloads` | `id` CHAR(32) | binding_id → mcp_bindings → profiles (transient payload-hash artifacts) | `binding_id`→`mcp_bindings.id` ON DELETE CASCADE (fk_mcp_payloads_binding_id) | — | — | `ix_mcp_payloads_binding`(binding_id)<br>CHECKs: `ck_mcp_payloads_payload_hash_nonempty`: payload_hash <> '' |
| `mcp_receipts` | `id` CHAR(32) | binding_id → mcp_bindings → profiles (transient receipt artifacts) | `binding_id`→`mcp_bindings.id` ON DELETE CASCADE (fk_mcp_receipts_binding_id) | — | — | `ix_mcp_receipts_binding`(binding_id)<br>CHECKs: `ck_mcp_receipts_receipt_hash_nonempty`: receipt_hash <> '' |
| `mcp_replay` | `id` CHAR(32) | binding_id → mcp_bindings → profiles (operational replay rows) | `binding_id`→`mcp_bindings.id` ON DELETE CASCADE (fk_mcp_replay_binding_id) | — | — | `ix_mcp_replay_expires`(expires_at)<br>`uq_mcp_replay_binding_jti`(binding_id, jti) [unique]<br>CHECKs: `ck_mcp_replay_jti_nonempty`: jti <> '' |
| `mcp_revocations` | `id` CHAR(32) | operational (instance revocation markers; ids/refs only, no content) | — | `kind` → McpRevocationKind | — | `ix_mcp_revocations_epoch`(epoch)<br>`ix_mcp_revocations_kind_identifier`(kind, identifier)<br>CHECKs: `ck_mcp_revocations_identifier_nonempty`: identifier <> ''<br>`ck_mcp_revocations_kind_allowed`: kind IN ('binding', 'token', 'epoch', 'family', 'receipt', 'payload', 'replay') |
| `media_segments` | `id` CHAR(32) | profile_id | `material_id`→`materials.id` ON DELETE CASCADE (fk_media_segments_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_media_segments_profile_id) | `source` → MediaSegmentSource | — | `ix_media_segments_material_order`(material_id, order_idx)<br>`ix_media_segments_profile_id`(profile_id)<br>`ix_media_segments_profile_material_order`(profile_id, material_id, order_idx)<br>CHECKs: `ck_media_segments_source_allowed`: source IN ('stt', 'import', 'manual') |
| `mistakes` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_mistakes_profile_id)<br>`question_id`→`questions.id` ON DELETE CASCADE (fk_mistakes_question_id) | — | `concept_ids` (list)<br>`error_tags` (list) | `ix_mistakes_profile_id`(profile_id)<br>`ix_mistakes_question_id`(question_id) |
| `models` | `id` CHAR(32) | instance | `provider_id`→`providers.id` ON DELETE CASCADE (fk_models_provider_id) | — | `caps` (list) | `ix_models_provider_id`(provider_id)<br>`uq_models_provider_external`(provider_id, external_id) [unique] |
| `node_concepts` | `id` CHAR(32) | node_id → tree_nodes → courses.profile_id | `concept_id`→`concepts.id` ON DELETE CASCADE (fk_node_concepts_concept_id)<br>`node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_node_concepts_node_id) | — | — | `ix_node_concepts_node_id`(node_id)<br>`uq_node_concepts`(node_id, concept_id) [unique] |
| `note_drawings` | `id` CHAR(32) | note_id → notes.profile_id | `note_id`→`notes.id` ON DELETE CASCADE (fk_note_drawings_note_id)<br>`png_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_note_drawings_png_sha) | — | `ocr_blocks` (document)<br>`strokes` (document) | `ix_note_drawings_note_id`(note_id) |
| `note_evidence` | `id` CHAR(32) | profile_id | `evidence_id`→`study_evidence.id`, `profile_id`→`study_evidence.profile_id` ON DELETE CASCADE (fk_note_evidence_evidence_profile)<br>`note_id`→`notes.id`, `profile_id`→`notes.profile_id` ON DELETE CASCADE (fk_note_evidence_note_profile)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_note_evidence_profile_id) | — | — | `ix_note_evidence_evidence_id`(evidence_id)<br>`ix_note_evidence_note_id`(note_id)<br>`ix_note_evidence_profile_id`(profile_id)<br>`uq_note_evidence_note_evidence`(note_id, evidence_id) [unique]<br>`uq_note_evidence_note_handle`(note_id, handle) [unique]<br>`uq_note_evidence_note_ordinal`(note_id, ordinal) [unique]<br>CHECKs: `ck_note_evidence_handle_nonempty`: handle <> ''<br>`ck_note_evidence_ordinal_nonnegative`: ordinal >= 0 |
| `note_links` | `id` CHAR(32) | from_note_id → notes.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_note_links_course_id)<br>`from_note_id`→`notes.id` ON DELETE CASCADE (fk_note_links_from_note_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_note_links_profile_id)<br>`to_note_id`→`notes.id` ON DELETE CASCADE (fk_note_links_to_note_id) | — | — | `ix_note_links_profile_id`(profile_id)<br>`ix_note_links_to_note`(to_note_id)<br>`uq_note_links_from_target`(from_note_id, target) [unique] |
| `note_versions` | `id` CHAR(32) | profile_id | `note_id`→`notes.id` ON DELETE CASCADE (fk_note_versions_note_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_note_versions_profile_id) | — | `body` (document)<br>`tags` (list) | `ix_note_versions_note`(note_id, id)<br>`ix_note_versions_note_id`(note_id)<br>`ix_note_versions_profile_id`(profile_id) |
| `notes` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_notes_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_notes_node_id_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_notes_profile_id)<br>`source_id`→`material_sources.id` ON DELETE SET NULL (fk_notes_source_id) | — | `body` (document)<br>`tags` (list) | `ix_notes_content_hash`(content_hash)<br>`ix_notes_node_id`(node_id)<br>`ix_notes_owner`(owner_type, owner_id)<br>`ix_notes_profile_id`(profile_id)<br>`ix_notes_source_id`(source_id) |
| `notification_kinds` | `key` VARCHAR(80) | catalogue | — | `key` → NotificationKind<br>`severity` → NotificationSeverity | — | CHECKs: `ck_notification_kinds_key_allowed`: key IN ('retrieval.coverage_low', 'retrieval.reindex_failed', 'retrieval.reindex_stalled', 'retrieval.quality_gate', 'retrieval.query_slo', 'retrieval.degraded_rate', 'retrieval.provider_unassigned', 'retrieval.index_missing', 'retrieval.budget_exhausted', 'retrieval.space_drop_pending')<br>`ck_notification_kinds_severity_allowed`: severity IN ('info', 'warning', 'error') |
| `notifications` | `id` CHAR(32) | operational (admin alert inbox; recipient ids, no user content) | `kind`→`notification_kinds.key` ON DELETE CASCADE (fk_notifications_kind) | `severity` → NotificationSeverity | `payload` (state)<br>`recipients` (list)<br>`source_ref` (state) | `ix_notifications_created_at`(created_at)<br>`ix_notifications_kind`(kind)<br>`ix_notifications_kind_created`(kind, created_at)<br>`uq_notifications_dedup_key`(dedup_key) [unique, partial]<br>CHECKs: `ck_notifications_severity_allowed`: severity IN ('info', 'warning', 'error') |
| `operation_ledger` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_operation_ledger_profile_id) | `result_kind` → OperationResultKind<br>`status` → OperationStatus | — | `ix_operation_ledger_expires_at`(expires_at)<br>`ix_operation_ledger_profile_created`(profile_id, created_at)<br>`ix_operation_ledger_profile_id`(profile_id)<br>`uq_operation_ledger_profile_action_op`(profile_id, action, client_operation_id) [unique]<br>CHECKs: `ck_operation_ledger_result_kind_allowed`: result_kind IN ('evidence', 'note', 'card', 'chat_message')<br>`ck_operation_ledger_status_allowed`: status IN ('completed', 'failed') |
| `plan_items` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_plan_items_course_id)<br>`course_id`→`tree_nodes.course_id`, `node_id`→`tree_nodes.id` ON DELETE CASCADE (fk_plan_items_node_id_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_plan_items_profile_id) | `kind` → PlanItemKind<br>`origin` → PlanItemOrigin | — | `ix_plan_items_course_due`(course_id, due_date)<br>`ix_plan_items_course_id`(course_id)<br>`ix_plan_items_profile_due`(profile_id, due_date)<br>`ix_plan_items_profile_id`(profile_id)<br>`uq_plan_items_course_external_uid`(course_id, external_uid) [unique, partial]<br>CHECKs: `ck_plan_items_kind_allowed`: kind IN ('study', 'practice', 'review', 'milestone', 'exam', 'deadline')<br>`ck_plan_items_origin_allowed`: origin IN ('manual', 'draft', 'generated', 'calendar') |
| `profiles` | `id` CHAR(32) | profile-scoped learner data (owned by an account user_id → users.id) | `user_id`→`users.id` ON DELETE CASCADE (fk_profiles_user_id) | — | `preferences` (state) | `ix_profiles_user_id`(user_id) |
| `providers` | `id` CHAR(32) | system (instance) or user scope via user_id → users.id (account-wide, shared by all profiles of that account) | `user_id`→`users.id` ON DELETE CASCADE (fk_providers_user_id) | `scope` → ProviderScope | `status` (state) | `ix_providers_scope_user_id`(scope, user_id)<br>`uq_providers_system_name`(name) [unique, partial]<br>`uq_providers_user_name`(user_id, name) [unique, partial]<br>CHECKs: `ck_providers_scope_allowed`: scope IN ('system', 'user')<br>`ck_providers_scope_user_consistent`: (scope = 'system' AND user_id IS NULL) OR (scope = 'user' AND user_id IS NOT NULL) |
| `questions` | `id` CHAR(32) | activity_id → activities.profile_id | `activity_id`→`activities.id` ON DELETE CASCADE (fk_questions_activity_id)<br>`parent_id`→`questions.id` ON DELETE CASCADE (fk_questions_parent_id) | `flag` → ItemFlag<br>`type` → QuestionType | `answer` (document)<br>`concept_ids` (list)<br>`distractor_misconceptions` (state)<br>`explanation` (document)<br>`input_modes` (list)<br>`options` (document)<br>`provenance` (state)<br>`source_refs` (list)<br>`stats` (state)<br>`stem` (document)<br>`sympy_check` (state)<br>`tags` (list) | `ix_questions_activity_id`(activity_id)<br>CHECKs: `ck_questions_flag_allowed`: flag IN ('ok', 'review', 'elo_outlier')<br>`ck_questions_type_allowed`: type IN ('single', 'multi', 'truefalse', 'text', 'numeric', 'equation', 'numberline', 'table_fill', 'composite', 'graph_read', 'code', 'matching', 'ordering', 'cloze', 'essay') |
| `quiz_help_events` | `id` CHAR(32) | attempt_id → attempts → activities.profile_id | `attempt_id`→`attempts.id` ON DELETE CASCADE (fk_quiz_help_events_attempt_id)<br>`question_id`→`questions.id` ON DELETE CASCADE (fk_quiz_help_events_question_id) | — | — | `ix_quiz_help_events_attempt_question`(attempt_id, question_id) |
| `quizme_answers` | `id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_quizme_answers_profile_id)<br>`session_id`→`chat_sessions.id` ON DELETE CASCADE (fk_quizme_answers_session_id) | — | — | `ix_quizme_answers_profile_id`(profile_id)<br>`ix_quizme_answers_session_id`(session_id) |
| `retrieval_coverage_snapshots` | `id` CHAR(32) | operational (instance vector coverage aggregate, no user-content record) | — | — | — | `ix_retrieval_coverage_snapshots_space_kind`(space_id, kind, as_of)<br>CHECKs: `ck_retrieval_coverage_snapshots_ann_recall_k_positive`: ann_recall_k IS NULL OR ann_recall_k > 0<br>`ck_retrieval_coverage_snapshots_ann_recall_range`: ann_recall IS NULL OR (ann_recall >= 0 AND ann_recall <= 1)<br>`ck_retrieval_coverage_snapshots_coverage_counts_non_negative`: total >= 0 AND missing >= 0 AND stale >= 0 AND failed >= 0 AND embedded >= 0<br>`ck_retrieval_coverage_snapshots_probe_size_non_negative`: probe_size IS NULL OR probe_size >= 0 |
| `retrieval_query_rollups` | `id` CHAR(32) | operational (instance query-health aggregate, no user-content record) | — | `degraded_reason` → DegradedReason | `latency_histogram` (state) | `ix_retrieval_query_rollups_space_bucket`(space_id, bucket_start)<br>`uq_retrieval_query_rollups_dims`(space_id, kind, bucket_start, bucket_width) [unique]<br>CHECKs: `ck_retrieval_query_rollups_bucket_width_positive`: bucket_width > 0<br>`ck_retrieval_query_rollups_candidates_sum_non_negative`: candidates_sum >= 0<br>`ck_retrieval_query_rollups_count_non_negative`: count >= 0<br>`ck_retrieval_query_rollups_degraded_reason_allowed`: degraded_reason IS NULL OR degraded_reason IN ('provider_unassigned', 'embed_failed', 'index_missing', 'space_mismatch', 'over_cap')<br>`ck_retrieval_query_rollups_zero_results_range`: zero_results >= 0 AND zero_results <= count |
| `review_filters` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_review_filters_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_review_filters_profile_id) | — | `kinds` (list) | `ix_review_filters_course_id`(course_id)<br>`ix_review_filters_node_id`(node_id)<br>`ix_review_filters_profile_created`(profile_id, created_at)<br>`ix_review_filters_profile_id`(profile_id)<br>CHECKs: `ck_review_filters_sort_order_allowed`: sort_order IN ('due', 'oldest', 'mixed') |
| `review_log` | `id` CHAR(32) | card_id → exercises.profile_id | `card_id`→`exercises.id` ON DELETE CASCADE (fk_review_log_card_id) | — | — | `ix_review_log_card_id`(card_id)<br>CHECKs: `ck_review_log_source_allowed`: source IN ('review', 'cram_preview', 'external', 'backfill') |
| `skill_version_locales` | `id` CHAR(32) | version_id → skill_versions (catalogue; course/course_type overrides) | `reviewed_by`→`users.id` ON DELETE SET NULL (fk_skill_version_locales_reviewed_by)<br>`version_id`→`skill_versions.id` ON DELETE CASCADE (fk_skill_version_locales_version_id) | `source` → ContentLocaleSource<br>`status` → ContentLocaleStatus | — | `ix_skill_version_locales_version_locale`(version_id, locale)<br>CHECKs: `ck_skill_version_locales_revision_positive`: revision >= 1<br>`ck_skill_version_locales_source_allowed`: source IN ('authored', 'machine')<br>`ck_skill_version_locales_status_allowed`: status IN ('draft', 'published', 'superseded') |
| `skill_versions` | `id` CHAR(32) | catalogue; course/course_type overrides via scope_ref → courses.id/course_types.id | `skill_id`→`skills.id` ON DELETE CASCADE (fk_skill_versions_skill_id) | `activation` → SkillActivation | `contract` (state)<br>`params` (state)<br>`tool_keys` (list)<br>`variables_schema` (state) | `uq_skill_versions`(skill_id, scope_type, scope_ref, version) [unique]<br>`uq_skill_versions_global`(skill_id, scope_type, version) [unique, partial]<br>CHECKs: `ck_skill_versions_activation_allowed`: activation IN ('always', 'available', 'manual', 'off') |
| `skills` | `id` CHAR(32) | catalogue | — | — | — | `uq_skills_key`(key) [unique] |
| `solve_entries` | `id` CHAR(32) | profile_id | `note_id`→`notes.id` ON DELETE SET NULL (fk_solve_entries_note_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_solve_entries_profile_id) | `input_kind` → SolveInputKind<br>`intent` → SolveIntent | `result` (document) | `ix_solve_entries_profile_created`(profile_id, created_at)<br>`ix_solve_entries_profile_id`(profile_id)<br>CHECKs: `ck_solve_entries_input_kind_allowed`: input_kind IN ('typed', 'pasted', 'photo', 'handwritten')<br>`ck_solve_entries_intent_allowed`: intent IN ('simplify', 'evaluate', 'solve', 'differentiate', 'integrate', 'limit', 'factor', 'expand', 'graph', 'unsupported') |
| `source_revisions` | `id` CHAR(32) | profile_id | `material_id`→`materials.id`, `profile_id`→`materials.profile_id` ON DELETE CASCADE (fk_source_revisions_material_profile)<br>`original_blob_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_source_revisions_original_blob_sha)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_source_revisions_profile_id) | `format_id` → SourceFormat<br>`projection_status` → SourceProjectionStatus<br>`refusal_code` → SourceRefusalCode | — | `ix_source_revisions_material_created`(material_id, created_at)<br>`ix_source_revisions_profile_id`(profile_id)<br>CHECKs: `ck_source_revisions_format_id_allowed`: format_id IN ('code', 'notebook')<br>`ck_source_revisions_projection_status_allowed`: projection_status IN ('pending', 'ready', 'refused')<br>`ck_source_revisions_projector_version_nonempty`: projector_version <> ''<br>`ck_source_revisions_refusal_code_allowed`: refusal_code IS NULL OR refusal_code IN ('unsupported_format', 'file_too_large', 'binary_or_undecodable', 'unsafe_text', 'malformed_notebook', 'duplicate_key', 'depth_exceeded', 'too_many_cells', 'cell_too_large', 'line_index_exceeded', 'projected_too_large', 'notebook_timeout', 'projection_failed')<br>`ck_source_revisions_refusal_code_matches_status`: (projection_status = 'refused' AND refusal_code IS NOT NULL) OR (projection_status != 'refused' AND refusal_code IS NULL)<br>`ck_source_revisions_revision_key_nonempty`: revision_key <> '' |
| `source_units` | `revision_id` CHAR(32), `unit_key` VARCHAR(64) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_source_units_profile_id)<br>`profile_id`→`source_revisions.profile_id`, `revision_id`→`source_revisions.id` ON DELETE CASCADE (fk_source_units_revision_profile) | `kind` → SourceUnitKind | `enrichment` (state)<br>`line_starts` (list) | `ix_source_units_profile_id`(profile_id)<br>CHECKs: `ck_source_units_byte_length_nonnegative`: byte_length >= 0<br>`ck_source_units_kind_allowed`: kind IN ('code', 'notebook_code', 'notebook_markdown', 'notebook_raw')<br>`ck_source_units_line_count_nonnegative`: line_count >= 0<br>`ck_source_units_ordinal_nonnegative`: ordinal >= 0<br>`ck_source_units_unit_key_nonempty`: unit_key <> '' |
| `step_attempts` | `id` CHAR(32) | session_id → exercise_sessions → exercises.profile_id | `session_id`→`exercise_sessions.id` ON DELETE CASCADE (fk_step_attempts_session_id) | — | `feedback` (document)<br>`response` (document)<br>`state` (state) | `ix_step_attempts_session_id`(session_id) |
| `step_up_proofs` | `id` CHAR(32) | identity | `family_id`→`auth_sessions.id` ON DELETE CASCADE (fk_step_up_proofs_family_id) | — | `methods` (list) | `ix_step_up_proofs_expires_at`(expires_at)<br>`ix_step_up_proofs_family_id`(family_id) |
| `studio_artifacts` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_studio_artifacts_course_id)<br>`material_id`→`materials.id` ON DELETE SET NULL (fk_studio_artifacts_material_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_studio_artifacts_profile_id)<br>`source_material_id`→`materials.id` ON DELETE SET NULL (fk_studio_artifacts_source_material_id) | `kind` → StudioArtifactKind | `spec` (document) | `ix_studio_artifacts_course`(course_id, created_at)<br>`ix_studio_artifacts_course_id`(course_id)<br>`ix_studio_artifacts_profile_created`(profile_id, created_at)<br>`ix_studio_artifacts_profile_id`(profile_id)<br>CHECKs: `ck_studio_artifacts_kind_allowed`: kind IN ('slide_deck', 'handout') |
| `study_evidence` | `id` CHAR(32) | profile_id | `anchor_id`→`document_anchors.id` ON DELETE SET NULL (fk_study_evidence_anchor_id)<br>`client_binding_id`→`mcp_bindings.id` ON DELETE SET NULL (fk_study_evidence_client_binding_id)<br>`material_id`→`materials.id` ON DELETE SET NULL (fk_study_evidence_material_id)<br>`note_id`→`notes.id` ON DELETE SET NULL (fk_study_evidence_note_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_study_evidence_profile_id)<br>`revision_id`→`source_revisions.id` ON DELETE SET NULL (fk_study_evidence_revision_id) | `created_via` → EvidenceCreatedVia<br>`evidence_kind` → EvidenceKind<br>`retention` → EvidenceRetention<br>`verification_state` → VerificationState | `locator` (state) | `ix_study_evidence_anchor_id`(anchor_id)<br>`ix_study_evidence_client_binding_id`(client_binding_id)<br>`ix_study_evidence_material_id`(material_id)<br>`ix_study_evidence_note_id`(note_id)<br>`ix_study_evidence_profile_created`(profile_id, created_at)<br>`ix_study_evidence_profile_id`(profile_id)<br>`ix_study_evidence_profile_kind`(profile_id, evidence_kind)<br>`ix_study_evidence_revision_id`(revision_id)<br>CHECKs: `ck_study_evidence_created_via_allowed`: created_via IN ('study_ui', 'desktop', 'external_harness')<br>`ck_study_evidence_evidence_kind_allowed`: evidence_kind IN ('material', 'note', 'paste', 'receipt', 'attachment')<br>`ck_study_evidence_redacted_locator_null`: retention != 'redacted' OR locator IS NULL<br>`ck_study_evidence_redacted_quote_mac_null`: retention != 'redacted' OR quote_mac IS NULL<br>`ck_study_evidence_redacted_quote_null`: retention != 'redacted' OR quote IS NULL<br>`ck_study_evidence_reference_only_quote_null`: retention != 'reference_only' OR quote IS NULL<br>`ck_study_evidence_retention_allowed`: retention IN ('excerpt', 'reference_only', 'redacted')<br>`ck_study_evidence_safe_label_nonempty`: safe_label <> ''<br>`ck_study_evidence_target_kind_consistent`: (evidence_kind != 'paste' OR (material_id IS NULL AND note_id IS NULL AND anchor_id IS NULL AND revision_id IS NULL)) AND (material_id IS NULL OR note_id IS NULL) AND (evidence_kind != 'note' OR (material_id IS NULL AND anchor_id IS NULL AND revision_id IS NULL)) AND (evidence_kind != 'material' OR note_id IS NULL)<br>`ck_study_evidence_verification_state_allowed`: verification_state IS NULL OR verification_state IN ('exact', 'normalized', 'unverified') |
| `study_goals` | `profile_id` CHAR(32) | profile_id | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_study_goals_profile_id) | `unit` → GoalUnit | — | CHECKs: `ck_study_goals_unit_allowed`: unit IN ('answers', 'minutes') |
| `study_proposal_evidence` | `id` CHAR(32) | profile_id (proposal_id → study_proposals.profile_id; evidence_id → study_evidence.profile_id) | `evidence_id`→`study_evidence.id`, `profile_id`→`study_evidence.profile_id` ON DELETE CASCADE (fk_study_proposal_evidence_evidence_profile)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_study_proposal_evidence_profile_id)<br>`profile_id`→`study_proposals.profile_id`, `proposal_id`→`study_proposals.id` ON DELETE CASCADE (fk_study_proposal_evidence_proposal_profile) | `retention` → EvidenceRetention | — | `ix_study_proposal_evidence_evidence_id`(evidence_id)<br>`ix_study_proposal_evidence_profile_id`(profile_id)<br>`ix_study_proposal_evidence_proposal_id`(proposal_id)<br>`uq_study_proposal_evidence_proposal_evidence`(proposal_id, evidence_id) [unique]<br>`uq_study_proposal_evidence_proposal_handle`(proposal_id, handle) [unique]<br>`uq_study_proposal_evidence_proposal_ordinal`(proposal_id, ordinal) [unique]<br>CHECKs: `ck_study_proposal_evidence_handle_nonempty`: handle <> ''<br>`ck_study_proposal_evidence_ordinal_nonnegative`: ordinal >= 0<br>`ck_study_proposal_evidence_retention_allowed`: retention IN ('excerpt', 'reference_only', 'redacted') |
| `study_proposals` | `id` CHAR(32) | profile_id (binding_id → mcp_bindings user/profile; course_id → courses.profile_id) | `binding_id`→`mcp_bindings.id` ON DELETE SET NULL (fk_study_proposals_binding_id)<br>`course_id`→`courses.id` ON DELETE CASCADE (fk_study_proposals_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_study_proposals_profile_id) | `client_kind` → McpClientKind<br>`created_via` → EvidenceCreatedVia<br>`kind` → StudyProposalKind<br>`result_kind` → OperationResultKind<br>`stale_reason` → StudyProposalStaleReason<br>`status` → StudyProposalStatus | `payload` (state) | `ix_study_proposals_binding_id`(binding_id)<br>`ix_study_proposals_course`(course_id)<br>`ix_study_proposals_expires`(expires_at)<br>`ix_study_proposals_node`(node_id)<br>`ix_study_proposals_profile_created`(profile_id, created_at)<br>`ix_study_proposals_profile_id`(profile_id)<br>`ix_study_proposals_profile_status`(profile_id, status)<br>`uq_study_proposals_binding_operation`(binding_id, client_operation_id) [unique]<br>CHECKs: `ck_study_proposals_client_id_nonempty`: client_id <> ''<br>`ck_study_proposals_client_kind_allowed`: client_kind IN ('harness', 'desktop', 'cli', 'other')<br>`ck_study_proposals_client_operation_id_nonempty`: client_operation_id <> ''<br>`ck_study_proposals_created_via_allowed`: created_via IN ('study_ui', 'desktop', 'external_harness')<br>`ck_study_proposals_evidence_count_bounded`: evidence_count >= 1 AND evidence_count <= 10<br>`ck_study_proposals_evidence_digest_nonempty`: evidence_digest <> ''<br>`ck_study_proposals_kind_allowed`: kind IN ('note', 'card')<br>`ck_study_proposals_request_digest_nonempty`: request_digest <> ''<br>`ck_study_proposals_result_kind_allowed`: result_kind IS NULL OR result_kind IN ('evidence', 'note', 'card', 'chat_message')<br>`ck_study_proposals_stale_reason_allowed`: stale_reason IS NULL OR stale_reason IN ('ttl_expired', 'binding_revoked', 'binding_expired', 'binding_epoch_changed', 'evidence_missing', 'evidence_retention_changed', 'target_invalid', 'duplicate_card')<br>`ck_study_proposals_status_allowed`: status IN ('pending', 'approved', 'rejected', 'expired', 'stale') |
| `study_sessions` | `id` CHAR(32) | profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_study_sessions_course_id)<br>`profile_id`→`profiles.id` ON DELETE CASCADE (fk_study_sessions_profile_id) | `kind` → StudySessionKind<br>`source` → StudySessionSource | — | `ix_study_sessions_course_id`(course_id)<br>`ix_study_sessions_profile_id`(profile_id)<br>`ix_study_sessions_profile_started`(profile_id, started_at)<br>CHECKs: `ck_study_sessions_kind_allowed`: kind IN ('focus', 'quiz', 'exercise', 'review', 'read', 'note')<br>`ck_study_sessions_source_allowed`: source IN ('timer', 'auto', 'manual') |
| `task_assignments` | `task` VARCHAR(40) | instance | `fallback_model_id`→`models.id` ON DELETE SET NULL (fk_task_assignments_fallback_model_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_task_assignments_model_id) | — | `params` (state) | — |
| `tree_nodes` | `id` CHAR(32) | course_id → courses.profile_id | `course_id`→`courses.id` ON DELETE CASCADE (fk_tree_nodes_course_id)<br>`course_id`→`tree_nodes.course_id`, `parent_id`→`tree_nodes.id` ON DELETE CASCADE (fk_tree_nodes_parent_id_course_id) | — | `objectives` (list) | `ix_tree_nodes_course_id`(course_id)<br>`ix_tree_nodes_course_parent`(course_id, parent_id)<br>`uq_tree_nodes_path`(path) [unique]<br>`uq_tree_nodes_root`(course_id) [unique, partial]<br>CHECKs: `ck_tree_nodes_depth`: depth >= 0 AND depth <= 4 |
| `user_default_task_assignments` | `requires` VARCHAR(40), `user_id` CHAR(32) | user_id → users.id (account-wide personal capability defaults) | `fallback_model_id`→`models.id` ON DELETE SET NULL (fk_user_default_task_assignments_fallback_model_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_user_default_task_assignments_model_id)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_user_default_task_assignments_user_id) | — | — | CHECKs: `ck_user_default_task_assignments_requires_not_embeddings`: requires <> 'embeddings' |
| `user_profile_links` | `id` CHAR(32) | user_profile_id → user_profiles (account-level user data) | `user_profile_id`→`user_profiles.user_id` ON DELETE CASCADE (fk_user_profile_links_user_profile_id) | `kind` → ProfileLinkKind | — | `ix_user_profile_links_user_profile_id`(user_profile_id)<br>CHECKs: `ck_user_profile_links_kind_allowed`: kind IN ('linkedin', 'github', 'portfolio', 'website', 'other')<br>`ck_user_profile_links_sort_order_non_negative`: sort_order >= 0 |
| `user_profiles` | `user_id` CHAR(32) | account-level user data (1:1 with users, not profile-scoped) | `avatar_sha`→`blobs.sha256` ON DELETE RESTRICT (fk_user_profiles_avatar_sha)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_user_profiles_user_id) | — | `details` (state) | — |
| `user_task_assignments` | `task` VARCHAR(40), `user_id` CHAR(32) | user_id → users.id (account-wide personal AI overrides) | `fallback_model_id`→`models.id` ON DELETE SET NULL (fk_user_task_assignments_fallback_model_id)<br>`model_id`→`models.id` ON DELETE SET NULL (fk_user_task_assignments_model_id)<br>`user_id`→`users.id` ON DELETE CASCADE (fk_user_task_assignments_user_id) | — | — | CHECKs: `ck_user_task_assignments_task_not_embeddings`: task <> 'embeddings' |
| `users` | `id` CHAR(32) | identity | — | — | — | `ix_users_email`(email) [unique] |
| `vector_documents` | `id` CHAR(32) | profile_id (source material's profile) | `profile_id`→`profiles.id` ON DELETE CASCADE (fk_vector_documents_profile_id)<br>`space_id`→`vector_spaces.id` ON DELETE CASCADE (fk_vector_documents_space_id) | — | — | `ix_vector_documents_profile_id`(profile_id)<br>`ix_vector_documents_space_id`(space_id)<br>`ix_vector_documents_space_kind`(space_id, kind)<br>`ix_vector_documents_space_profile`(space_id, profile_id) |
| `vector_records` | `id` CHAR(32) | document_id → vector_documents.profile_id | `document_id`→`vector_documents.id` ON DELETE CASCADE (fk_vector_records_document_id)<br>`space_id`→`vector_spaces.id` ON DELETE CASCADE (fk_vector_records_space_id) | — | — | `ix_vector_records_chunk_id`(chunk_id)<br>`ix_vector_records_document_id`(document_id)<br>`ix_vector_records_space_id`(space_id)<br>`ix_vector_records_space_view`(space_id, view)<br>CHECKs: `ck_vector_records_char_range_ordered`: char_start IS NULL OR char_end IS NULL OR char_end >= char_start<br>`ck_vector_records_chunk_index_non_negative`: chunk_index >= 0<br>`ck_vector_records_token_count_non_negative`: token_count IS NULL OR token_count >= 0<br>`ck_vector_records_token_end_non_negative`: token_end IS NULL OR token_end >= 0<br>`ck_vector_records_token_fields_consistent`: (token_count IS NULL AND token_start IS NULL AND token_end IS NULL) OR (token_count IS NOT NULL AND token_start IS NOT NULL AND token_end IS NOT NULL AND token_count = token_end - token_start)<br>`ck_vector_records_token_range_ordered`: token_start IS NULL OR token_end IS NULL OR token_end >= token_start<br>`ck_vector_records_token_start_non_negative`: token_start IS NULL OR token_start >= 0<br>`ck_vector_records_view_allowed`: view IN ('summary', 'requirements', 'responsibilities', 'skills', 'body') |
| `vector_spaces` | `id` VARCHAR(80) | global derived index configuration (operational) | — | — | — | `ix_vector_spaces_name`(name)<br>`uq_vector_spaces_name_active`(name) [unique, partial]<br>CHECKs: `ck_vector_spaces_dim_positive`: dim > 0<br>`ck_vector_spaces_index_table_shape`: index_table IS NULL OR index_table = 'chunk_vecs' OR (index_table LIKE 'vec_%' AND length(index_table) = 12)<br>`ck_vector_spaces_metric_allowed`: metric IN ('cosine')<br>`ck_vector_spaces_status_allowed`: status IN ('active', 'building', 'retired')<br>`ck_vector_spaces_tokenizer_chunk_bounds`: tokenizer_kind IS NULL OR (max_input_tokens > 0 AND chunk_max_tokens >= 32 AND chunk_overlap_tokens >= 0 AND chunk_overlap_tokens * 2 < chunk_max_tokens AND chunk_max_chars > 0 AND chunk_max_tokens <= max_input_tokens)<br>`ck_vector_spaces_tokenizer_exact_matches_kind`: tokenizer_kind IS NULL OR (tokenizer_kind = 'heuristic' AND tokenizer_exact = false) OR (tokenizer_kind <> 'heuristic' AND tokenizer_exact = true)<br>`ck_vector_spaces_tokenizer_group_all_or_none`: (tokenizer_kind IS NULL AND tokenizer_identifier IS NULL AND tokenizer_revision IS NULL AND tokenizer_artifact_sha256 IS NULL AND tokenizer_exact IS NULL AND max_input_tokens IS NULL AND chunk_max_tokens IS NULL AND chunk_overlap_tokens IS NULL AND chunk_max_chars IS NULL) OR (tokenizer_kind IS NOT NULL AND tokenizer_identifier IS NOT NULL AND tokenizer_exact IS NOT NULL AND max_input_tokens IS NOT NULL AND chunk_max_tokens IS NOT NULL AND chunk_overlap_tokens IS NOT NULL AND chunk_max_chars IS NOT NULL)<br>`ck_vector_spaces_tokenizer_kind_allowed`: tokenizer_kind IS NULL OR tokenizer_kind IN ('tiktoken', 'hf_tokenizers', 'sentencepiece', 'heuristic')<br>`ck_vector_spaces_tokenizer_provenance_by_kind`: tokenizer_kind IS NULL OR (tokenizer_kind = 'heuristic' AND tokenizer_revision IS NULL AND tokenizer_artifact_sha256 IS NULL) OR (tokenizer_kind IN ('hf_tokenizers', 'sentencepiece') AND tokenizer_revision IS NOT NULL AND tokenizer_artifact_sha256 IS NOT NULL) OR (tokenizer_kind = 'tiktoken' AND tokenizer_artifact_sha256 IS NOT NULL)<br>`ck_vector_spaces_tokenizer_requires_chunker_version_2`: tokenizer_kind IS NULL OR chunker_version = '2' |
<!-- schema-inventory:end -->
