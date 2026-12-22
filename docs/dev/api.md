# REST API

The backend exposes one versioned JSON API under `/api/v1`, plus a WebSocket at
`/ws`. Public/bootstrap and auth routes are unauthenticated:
`GET /api/v1/instance/config`, `/api/docs` (debug), auth
login/register/demo/MFA/setup, `/api/v1/auth/refresh`, and the shell/desktop
exchange routes. **Every other `/api/v1` request is authenticated**
(identity-auth, §4): browser sessions ride the §10 cookie triple, per-app
prefixed (`sa_access` / `sa_refresh` / `sa_csrf`) with double-submit CSRF;
non-browser clients may use `Authorization: Bearer <session token>`.
Unauthenticated calls to protected routes ⇒ 401. The identity surface itself
is the family §12 API (`/api/v1/auth/*`, `/api/v1/me/*`, `/api/v1/admin/*`,
implemented by the auth kit) plus `GET /api/v1/instance/config` (public:
`{demo_mode, auth_mode, registration_enabled}`). The frontend never talks to
anything else; the typed client in `frontend/src/lib/api/` is generated from
this surface. See [frontend.md](frontend.md) for the client side and
[jobs.md](jobs.md) for background work.

## Authentication and API conventions

Every `/api/v1` route other than the public/bootstrap and auth routes listed
above (instance config, interactive docs, auth login/register/demo/MFA/setup,
refresh, and shell/desktop exchange) is authenticated through the family auth
kit. Browser sessions ride the prefixed cookie triple (`sa_access`,
`sa_refresh`, `sa_csrf`) with double-submit CSRF on unsafe methods;
non-browser clients may send `Authorization: Bearer <session token>` instead.
Profile-bound domain routes take `X-Profile-Id`. Entity ids are opaque strings
— clients never parse, validate or coerce them. The committed wire schema is
[`frontend/openapi.json`](https://github.com/neuronection/study-assistant/blob/main/frontend/openapi.json);
use it as the reference rather than copying schema descriptions into these
pages. `pnpm api:types` regenerates the schema and typed client (see
[OpenAPI and generated types](#openapi-and-generated-types)).

## Shape

- **Base path:** `/api/v1`. Interactive docs are served at `/api/docs` only when
  `SA_DEBUG=1`.
- **App factory:** `backend/app/main.py` builds the app, runs migrations, seeds
  the default profile and task registry, and includes `api_router`.
- **Router map:** `backend/app/api/router.py` registers the area routers in
  order. The areas are:

| Area | Router(s) | Covers |
|---|---|---|
| System | `health`, `config`, `desktop` | Health, app config, desktop-shell helpers |
| Jobs | `jobs` | List/summary, retry, retry-failed |
| Materials | `materials`, `blobs_router` | Upload, detail, extraction versions, drawings, blob serving |
| Search | `search` | Hybrid search hits with node placements |
| Discovery | `discovery`, `external_sources`, `mcp_servers` | Provider search, external sources, MCP connectors |
| Extensions | `extensions` (`/extensions/{id}/documentation`) | Per-extension docs surface: the bundle's docs tree + markdown pages |
| Library | `folders`, `sources`, `fs` | Folders, linked sources, filesystem browsing |
| Courses | `courses` | Courses, tree nodes, tree operations |
| Chat | `chat` | Sessions, turns, proposals, tools |
| Study | `quiz`, `review`, `exercises`, `notes`, `flashcards`, `study`, `study_sessions` | Quizzes, review, exercises, notes, cards, Study-now, sessions |
| Client proposals | `proposals`, `staged_selections` | Native session-only client-proposal list/detail/approve/reject (`/proposals`) and staged-selection claim/consume/discard (`/selections`) |
| Analytics | `analytics`, `notifications` | Scores, metrics, notification aggregate |
| Data | `backup`, `trash`, `profiles` | Backups, trash/restore, profiles |
| Planner | `plan` | Plan items and the upcoming view |
| AI | `ai`, `ai_settings`, `my_ai_settings`, `skills` | Tools catalog, system providers/models/tasks, personal `/me/ai` provider/model/task settings, skills |
| Onboarding | `onboarding` | First-run state |

The shared resources are served at their family canonical paths:
`/ai/{providers,models,tasks}` (model access and assignment), `/tools/catalog`,
`/tools/connectors` (MCP servers + charter), `/tools/web-search` and
`/tools/skills`, plus the persona collection actions `/personas/default` and
`/admin/personas/default` (`/lock`). The old root paths (`/providers`,
`/models`, `/tasks`, `/search-providers`, `/mcp`, `/skills`, `/ai/tools`,
`/persona-defaults`, `/admin/persona-defaults`) remain as duplicate routes for
one compatibility window; they carry `Deprecation`/`Sunset` headers and
OpenAPI `deprecated: true`. New clients use the canonical paths.

### Personal AI settings (`/api/v1/me/ai`)

Owner-implicit account settings (authenticated session only; **no admin
requirement and no step-up**): provider presets/list/setup/update/delete, the
provider test/discover/remote-model operations, own model create/list/update/
delete, task overrides and capability defaults. Rows are keyed by the
authenticated `users.id` (shared across that account's profiles) and every
lookup is scoped to it — foreign/cross-user and system ids are hidden 404s
(including for an admin calling their own `/me/ai`), and admin system routes
cannot address personal rows. Setup is preset-only and task scope is enforced
from the registry `scope_policy`: `system_only` tasks (currently `embeddings`
and the `mcp_tool_call` audit ledger row) are omitted from `/me/ai/tasks`,
`/me/ai/tasks/defaults` and course task/default lists, rejected on personal/
course writes (tasks, defaults, provider set-default, provider setup binding
and personal model capabilities), and ignored by resolution even if a stray
user/course row exists. `user_overridable` tasks and all decision slots keep the
full course > user > system chain. `PUT /me/ai/providers/{id}/set-default` is personal and un-gated;
`PUT /providers/{id}/set-default` is the separate system admin route and asks
for a fresh `AI_CONFIG` step-up proof after resolving the system row (404
before proof). Personal `/me/ai` writes also carry a 64 KiB body cap and the
whole `/api/v1/me/ai` prefix rides the AI rate-limit bucket. System admin
surfaces (`/api/v1/providers`, `/api/v1/models`, `/api/v1/tasks` admin writes)
remain admin-only with step-up proof and `system` scope. A foreign or missing
`X-Profile-Id`-bound course in an AI request is a hidden 404 before model
resolution; provider error text is sanitized before returning/persisting.

Course task/default responses (`GET/PUT /courses/{id}/tasks[/{task}]` and
`/courses/{id}/tasks/defaults[/{requires}]`) carry `is_owner`, `has_override`,
own-slot scopes (`model_scope`, `fallback_scope`) and inherited-resolution
scopes (`global_model_scope`, `global_fallback_model_scope`). For a foreign
admin, owner-personal model IDs, labels and scopes are nulled in both override
and global fields while `has_override` still marks a hidden override; the course
owner (including an admin owner) sees their personal metadata and may select
personal models/defaults, while a foreign admin can only select system models.
Course task/default lists only include `user_overridable` tasks/slots and reject
`system_only` writes. Persona localization keeps two contexts:
`POST /personas/localize` resolves the caller's account override, while
`POST /admin/personas/localize` resolves system assignments only (personal
overrides cannot affect system persona metadata).

### Account profile, avatar and scope headers (`/api/v1/me/profile`)

`GET/PATCH /api/v1/me/profile` are user-scoped from the authenticated principal
(`users.id`) and ignore `X-Profile-Id` (no header, own header, another profile,
or a foreign header all return the caller's own envelope). `PATCH` accepts
`displayName`, `fullName` (0–200, writes `users.full_name`), `bio`, `timezone`
and `links`; identity/envelope fields (`userId`, `email`, `schemaVersion`,
`details`, `updatedAt`, `avatarUrl`) are rejected with 422. `timezone` must be
`UTC` or a schema-valid IANA `Area/City` zone — fixed abbreviations/aliases
(`GMT`, `EST`, `CET`) and UTC offsets return 422; legacy stored invalid values
serialize as `null` so the envelope stays schema-valid. `details` is
product-owned with a schema cap of 16 top-level keys (Study emits
`{schemaVersion, product}`).

`GET/PUT/DELETE /api/v1/me/profile/avatar` manage the caller's avatar (2 MiB
cap, sniffed PNG/JPEG/WebP, EXIF/GPS stripped, 1024 px long edge; Pillow
decompression-bomb errors map to a typed 422). `GET` serves
bytes with `Content-Type` derived from the stored image bytes (never the shared
`Blob.mime`), `inline`, `nosniff`, ETag and `private, max-age=300` + `Vary:
Cookie`; `404` when unset/missing. `PUT` and `DELETE` require CSRF for cookie
sessions. Replacing/removing or deleting the account reclaims the avatar blob
only when no other profile/material references the shared sha; see
[storage.md](storage.md). Deleting a study workspace
(`DELETE /api/v1/profiles/{id}`) leaves `user_profiles` and account-scoped
personal AI settings (`/api/v1/me/ai/*`) intact; those routes also ignore
`X-Profile-Id` and are shared across the account's profiles.

### Persona media

`POST /api/v1/personas/media` accepts `multipart/form-data` with a `file` part
and a `kind=avatar|tag` query parameter (5 MiB raw body cap, per-user upload
rate limit). It validates magic/dimensions/pixels/animation, strips EXIF/GPS
by canonical re-encode, downscales to the contract caps, stores canonical bytes
plus a thumbnail, and returns `PersonaMediaAssetRead` (`asset_id`, `kind`,
`url`, `thumb_url`, `width`, `height`, `bytes`, `content_type`, `sha256`).
`GET /api/v1/personas/media/{asset_id}` and `/thumb` serve the image only to
the session user who owns the asset or can see a persona/draft that references
it (admins also see assets referenced only by a staged system draft), with
`Cache-Control: private, max-age=31536000, immutable`, ETag/304 and
`X-Content-Type-Options: nosniff`; a foreign, non-admin draft-only or unknown
asset is a hidden 404. Media GETs are profile-binding exempt for GET/HEAD only
so browser `<img>` loads work, while the upload POST stays profile-bound and
desktop shell-token gated.
Persona create/update/admin/draft DTOs accept avatar `{asset_id, url?}` and
tags `asset_id`/`url` alongside `data_url`/`image_url`; unknown, foreign or
kind-mismatched references are typed 422s, and list/bootstrap responses expose
the `/thumb` URL while detail/editor responses expose the full URL. The
operator rollback switch `ai.personas_media_upload_enabled` (default true)
disables uploads and new asset references with typed 503
`media_upload_disabled` without breaking existing asset reads or `data_url`
writes. See [storage.md](storage.md) and [schema-contract.md](schema-contract.md).

DTOs are Pydantic models; shared schemas live in `api/schemas.py` and
`api/courses_schemas.py`, area-specific shapes in their router module.
The `/config/working-dir*` routes are desktop-only and return 404 on server
identity; the desktop shell resolves the OS folder picker through its bridge.

### Connected-source surface

`/external-sources` keeps the original CRUD and adds the provider seam:
`GET /external-sources/providers` returns the catalog (labels, kinds,
auth kind, fields, secret slots, the verbatim secret-slot disclosure);
`PUT|DELETE /{id}/secret` set/clear one keyring slot; OAuth providers use
`POST /{id}/oauth/start` (authorize URL + state), `POST /{id}/oauth/complete`
(code + state), `POST /{id}/oauth/connect` (one-shot loopback flow) and
`POST /{id}/oauth/disconnect`; `POST /{id}/accept` imports a suggestion
through the adapter fetch; `POST /{id}/backup`, `GET /{id}/backups`,
`GET /{id}/backups/{name}` and `POST /{id}/backups/{name}/restore` are the
backup-destination verbs. Scan responses carry provider-specific integer
stats (`new`, `updated`, `missing`, plus Anki's `merged`/`recomputed`/
`unmatched`); provider failures are typed `ExtensionError`s projected to
422 (configuration) or 502 (remote/network), never a 500.

## Client proposal review

`/api/v1/proposals` is session-only: `GET` lists pending or
decided external-harness note/card proposals for the bound profile with optional
`status`/`kind`/`course_id`/`node_id`, `limit` (1–100, default 50) and opaque
`cursor` (response `next_cursor` drives the next page; the `/proposals` UI
**Load more** keeps the active filter and `?proposal=` deep link);
`GET /{proposal_id}` returns one proposal; `POST /{proposal_id}/approve` and
`POST /{proposal_id}/reject` decide it. Responses
carry safe previews (truncated at 4,000 chars), course/node titles, evidence
links, client origin/lifecycle and `/proposals?proposal=<id>`, and success and
error responses are `Cache-Control: no-store` with the structured
`{code,message,request_id}` envelope. List items carry a bounded 4,000-char
preview with `body_truncated`/`front_truncated`/`back_truncated` flags; detail
and decision responses return the complete stored body/front/back with those
flags false. Machine bearer tokens are refused (`403`), anonymous requests get
`401`, unsafe methods require the session CSRF token, foreign
profiles/proposals resolve as hidden 404s, and invalid filters/limits return
422; routes fail closed `503` while an MCP restore recovery is not ready.
Approval atomically claims the proposal and serializes duplicate-card checks
per profile/course before creating the native note or card plus existing
evidence links (never `FsrsState`), is idempotent on repeat, and marks the
proposal stale (`409 proposal_stale`) on missing/retention-changed evidence,
invalid target, rejected/revoked propose grant or an exact normalized duplicate
card in the same profile/course/node/kind (`duplicate_card`); reject is
idempotent/conflict-checked. Proposal note tags are rejected (not truncated)
over 60 chars or containing control/bidi/surrogate characters; notes containing
internal `sa-drawing://`/`sa-image://` embedded image references are rejected at
parsing, and drawing blocks are validated before creating notes (tampered
content marks the proposal stale). Pending proposals expire after 7 days or on
binding/grant revoke, expiry, epoch bump/restore, and `GET /notifications`
lazily expires them before counting pending client proposals alongside chat
proposals. Terminal proposal payloads are not purged on decision: they remain
until the proposal/profile/course is deleted or a backup replaces the store,
while linked evidence rows cascade with evidence deletion (no terminal
purge/redaction; accepted residual). The `/proposals` UI pages via `next_cursor`
(**Load more**), renders the complete detail/front/back in bounded scroll
previews before approval, and scrubs proposal list/detail evidence caches
fail-closed on retention downgrade or unconfirmed truth. Proposal tools remain
plain-dict in MCP pending family-contract envelope alignment; see [ai.md](ai.md).

## Staged selections

`/api/v1/staged-selections` is session-only and profile-scoped: `GET` lists
metadata (`status=pending|all|staged|claimed|consumed|discarded|expired|revoked`,
`limit` 1–100 default 50, keyset `cursor`/`next_cursor`; `pending` means
`staged`+`claimed`), `GET /{receipt_id}` returns metadata only (never content),
`POST /{receipt_id}/claim` takes `{claim_nonce}` (`[A-Za-z0-9_-]{32,128}`) and
returns the preview (inert `selection` text/label/optional external v3 locator,
optional question, client id/kind, provenance `client_binding_id`, display-only
`suggested_course_id`/`suggested_node_id`), `POST /{receipt_id}/consume` takes
`{claim_nonce, retention: excerpt|reference_only|redacted}` and creates one
`study_evidence` row (`evidence_kind=receipt`, `created_via=external_harness`,
`client_binding_id`, v3 external locator unless redacted, `verification_state=
unverified`; excerpt stores quote + keyed `quote_mac`), and
`POST /{receipt_id}/discard` takes `{}`. Bodies are capped at 4 KiB pre-parse;
success/error responses are `Cache-Control: no-store` + `Pragma: no-cache`;
machine/mixed bearer requests are 403, anonymous 401, unsafe methods require
CSRF, foreign/unknown/malformed receipts are hidden 404 and every route fails
closed 503 `feature_disabled`/`stage_unavailable` while the shared flag/store is
off or restore recovery is unready. Error taxonomy: 400 `invalid_request`; 401
`unauthorized`; 403 machine/profile/`session_unavailable`; 404
`receipt_not_found`; 409 `receipt_already_claimed`/`receipt_conflict`; 410
`receipt_expired`/`receipt_unavailable`/`receipt_revoked`; 413 body cap; 422
`validation_error`; 429 `rate_limited`; 503 `feature_disabled`/
`epoch_unavailable`/`stage_unavailable`. Claim is bound to the session family
(or open-desktop local-boot identity), claim nonce and stored keyed hashes; a
different window/session gets `receipt_already_claimed`, and the owner session
may discard a claimed receipt to release the payload. Consume/discard commit the
terminal DB state before clearing the in-memory payload; repeat consume with
the same session/nonce/retention returns the stored result (even after the
evidence row was deleted) and a different retention/nonce is `receipt_conflict`.
`GET /notifications` lazily expires due receipts before returning the separate
`pending_staged_selections` count; the `/selections` UI and notification links
read these routes.

The product-local loopback forwarding route is always mounted and extracted as
exact `machine`: `POST /api/v1/local/mcp-stage` (`backend/app/api/
local_mcp_stage.py`) for the stdio child's `study_stage_selection` forwarding
only. It is loopback peer/Host only, hidden 404/403 before auth on server/web or
unavailable topology (never 401), uses a per-boot 0600 runtime discovery file
with a per-boot capability and same-connection HMAC server/client proof
handshake before sending the binding bearer token, caps the envelope at 66,560
pre-parse bytes (413 no-store) and writes exactly one `mcp_audit` row with
`created_via=local_ipc` (closed audit details: ids/enums/lengths/keyed digests
only; unknown arguments are never inspected). Discovery is written only for
exact loopback bind hosts (`127.0.0.1`/`::1`; browser mode uses the actual
loopback bind host); `SA_HOST=localhost`, `0.0.0.0`, `::` or a LAN host writes no
discovery and stage returns `stage_unavailable`. Platform matrix: Linux uses
`/proc/<pid>/stat` start-time + `/proc/<pid>/exe` validation; macOS uses the
explicit capability + HMAC/loopback fallback without process-identity
validation; Windows is unsupported in v1 (no discovery/write; `stage_unavailable`).
No admin HTTP settings route (`/api/v1/admin/mcp-server/settings`) or admin UI is
added; the DB flag is toggled only by the owner-only ops/SQL runbook with a
required restart. On child startup, a restore-marker/epoch mismatch or
`row is None` with surviving artifacts raises `McpEpochNotReady` before any
mutation and `run_mcp_stdio` exits `epoch_unavailable` (read/propose and stage
are unavailable until the app boots/resets). Restore deletes receipts, clears
the volatile payload store, forces `mcp_stage_enabled="0"` immediately after
post-swap migrations and in every post-swap failure/boot/epoch path, and records
one content-free `audit_events` reset (`action=mcp.stage.restore_reset`,
`actor=system`, `resource=mcp_stage_enabled`, `outcome=ok`, typed string details
`reason`, `receipts_deleted`, `payloads_cleared` computed from actual pre-mutation
state; restore uses commit-then-best-effort audit, boot/epoch uses an audit
savepoint so audit failure rolls back only the audit row).

## Profile scoping

Every domain call is bound to a **profile owned by the session user**
(identity-auth §15, `ProfileBindingMiddleware`): `x-profile-id` must
reference an owned profile — **absent ⇒ 400, malformed/unknown/foreign ⇒ 403**
(server mode); desktop falls back to the last-used profile. Profile
scoping is a data partition; the ownership check **is** part of
authorization — see [security.md](security.md).

### Identity & account surface (§12, family contract)

`/api/v1/auth/*` (register — first user becomes admin —, login, refresh
with rotation + reuse detection, logout/-all, me, desktop exchange in
`open` desktop mode), `GET|DELETE /me/sessions` (private `no-store` list),
`POST /me/sessions/revoke-others` (revokes other sessions and keeps the
current one), `PATCH /me/password`, `DELETE /me`, `/api/v1/profiles` CRUD
(1:N per user, Default auto-provisioned), `GET|PATCH /api/v1/admin/users*`
(guard rails), and `GET /api/v1/instance/config`. MFA (TOTP) is available
via the kit's extension point; see [security.md](security.md) for the threat
model.

## Errors

Errors are standard FastAPI `HTTPException`s with a `detail`:

- `422` — validation failure (bad payload, unparseable import, invalid
  vocabulary value). Some endpoints return a structured detail object; the BYOK
  setup endpoint returns `{code, suspected_vendor, detail}` and persists nothing
  on a classified failure.
- `404` — missing entity (or missing profile).
- `409` — conflict (for example cross-provider default assignment).
- `502` — an upstream provider or fetch failed; the error text is passed
  through and, where applicable, recorded on the row.

Handlers translate domain exceptions to these codes; keep new endpoints
consistent with the surrounding router.

## Pagination

List endpoints take an explicit `limit` (bounded, for example `Query(default=50,
ge=1, le=100)`) and either an offset or an id cursor. The chat proposals list
uses an id cursor; most library/course lists return the full scoped set. Prefer
a bounded `limit` for any new list endpoint and document the ordering.

## WebSocket

`/ws` (see `api/ws.py`) uses subscribe/unsubscribe/publish/ping frames. The
backend `EventBus` bridges worker threads to subscribers via
`publish_threadsafe`, and topics are built by `WsTopic` factories in
`core/vocab.py` (`jobs:{id}`, `chat:{id}`, `source:{id}`, `externalsource:{id}`,
`note:{id}`). The frontend mirrors these builders in `lib/constants.ts`. Job
progress streams over `jobs:{id}`; chat turns stream the **family event
vocabulary** over `chat:{id}` (see [ai.md](ai.md) — event name in the `type`
field, `FlowEvent` StrEnum, frozen §5 payload fields).

## OpenAPI and generated types

The contract is generated, not written by hand. The committed document is
[`frontend/openapi.json`](https://github.com/neuronection/study-assistant/blob/main/frontend/openapi.json):

```bash
pnpm api:types
```

This runs `scripts/export-openapi.py` (which boots the app against a temp data
dir and writes `frontend/openapi.json`) and then `openapi-typescript` to produce
`frontend/src/lib/api-schema.d.ts`. Commit both; CI drift-guards them. Never
hand-edit either file — change the Pydantic model instead.

Entity id fields are plain `string` in the schema (no `format: uuid`), matching
the UUID-string response models and how identity ids already surfaced. Clients
treat them as opaque: no parsing, validation or numeric coercion. The generated
schema is the wire truth — hand-written client types may narrow optionality but
must not redeclare entity ids as numbers.

**Generated-types-only rule.** Every module in
`frontend/src/lib/api/` imports `@/lib/api-schema`; a wire shape is a
`components['schemas'][…]` alias, never a hand-redeclared interface. Where a
DTO is genuinely open (block documents, widget input maps, `provenance`
metadata, the per-action proposal payload) the generated open map is the wire
type and the app narrows it once at the read boundary. The narrowed views and
the few shapes the schema cannot express (the `nx_auth` kit's admin/me/sessions
routes publish no response models; the desktop-only folder routes are not in
the web export) live in `frontend/src/lib/api/hand-types.ts`, whose
`HAND_TYPE_REGISTER` is the exhaustive exception list. `pnpm check:api-types`
(CI) fails any hand declaration that is not registered, any register entry with
no declaration, and any `lib/api` module that stops importing the schema.
Service-layer payload types (`app/domain/payloads.py` TypedDicts) are now the
wire shape too where the map is closed: the chat `trace`, `provider.status`,
and the proposal `result` document are typed objects in the generated schema.

## Adding an endpoint

1. Add the handler to the right area router and the DTOs beside it.
2. Wire the router into `api/router.py` if it is a new area.
3. Run `pnpm api:types` and commit the schema + types.
4. Add a backend test with the `client` fixture (see [testing.md](testing.md)).
5. Update this page's router map and `docs/STATUS.md` in the same commit.
