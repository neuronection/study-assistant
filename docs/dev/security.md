# Security model

Study Assistant is a **dual-mode product** (family identity class D): a
local-first desktop app and a self-hosted web/server deployment, both with
accounts — sessions, profiles, and admin user management come from the
family auth-kit mounted at `/api/v1/auth/*`, `/api/v1/me/*`, and
`/api/v1/admin/*`. The security work is about
protecting local and in-transit secrets, enforcing user → profile
ownership, treating AI output as untrusted, and keeping user data and
tests isolated. This page is the map; the secrets rule is also in the
[repository `AGENTS.md`](https://github.com/neuronection/study-assistant/blob/main/AGENTS.md).

## Threat model

The threat model (identity-auth §20 — auth surface, instance mode, session
storage, trust boundaries, data isolation, secrets at rest, audit, admin
surface, deployment exposure) lives in the repository's
[`SECURITY.md`](../../SECURITY.md) — **one source of truth**; keep this
page's sections below in sync with it when security behavior changes.

## Secrets

- API keys live **only in study's secret store**, accessed through
  `backend/app/core/secrets.py` — a thin adapter over `nx_auth.secrets`
  with the frozen keyring service `StudyAssistant`. The OS
  keyring is the desktop backend; the server/Docker backend is the sealed
  file `<data_dir>/secrets.json` (0600). Values are never written to env
  blocks or the database, and an empty stored value reads as absent.
- Values are **sealed with the family at-rest cipher** (`nx_auth.atrest`
  via `nx_auth.secrets`): every write stores an
  `enc::<fernet-token>` string sealed under the KeyRing `SA_DATA_KEY`, so a
  keyring (or file) dump alone no longer exposes plaintext. Backend order is
  keyring → sealed file; the keyring is trusted only after a round-trip
  probe (a null backend accepts and discards writes) and writes fail closed
  when neither is writable. Reads are plaintext-tolerant:
  study's values are keyring/file-held — there is no DB ciphertext surface
  — so pre-adoption plaintext entries return verbatim (no backfill script
  is needed) and ciphertext that does not
  verify under the key ring reads as `None` — never a guess.
- Secrets are masked in every API response (for example `••••1234`); the full
  value never leaves the secret store except on the outbound provider call.
- **Connected-source credentials use the same store**:
  token providers declare keyring slots (`source:<id>:<slot>`); OAuth
  providers run an authorization-code + PKCE flow whose redirect is
  loopback-only (`http://127.0.0.1:<port>/oauth/callback`) and seal the token
  response in `app.core.oauth` via `core/secrets.py`. No client secret, refresh
  token or provider password is ever persisted outside the keyring, and the
  provider catalog declares only scopes and the client-id env name.
- **Token material is separate**: three independent per-instance keys
  (`nx_auth.keys.KeyRing`) — `SA_SESSION_KEY` (session JWTs), `SA_REFRESH_KEY`
  (refresh JWTs), `SA_DATA_KEY` (Fernet at-rest sealing) — env-first, else a
  generated `auth_keys.json` at 0600 in the config dir
  (`~/.config/StudyAssistant/`); no key is derived from another. They never
  appear in backup archives or the database.
- **Provider keys are scoped and validated before every secret access.**
  Provider rows carry `scope` (`system` or `user`) and deterministic keyring
  refs (`provider:<id>` / `user:<user_id>:provider:<id>`); forged or malformed
  refs fail closed before any decrypt. Outbound Google chat, transcription,
  embedding, remote-model and TTS calls send the key in the `x-goog-api-key`
  header (never a query parameter). Provider errors returned, persisted or
  logged (provider status, setup/test/discovery/remote responses, transcribe/
  speak/API details, `jobs.error`, `lecture.error`, streaming/editor failures,
  `ai_interactions` metadata, backup exports and retrieval/background logs) are
  bounded and sanitized (`app/ai/providers/errors.py` + the shared job/chat
  scrubber): URL userinfo/query/fragment, bearer/API-key headers, query
  credentials and known key shapes are stripped, and the live key is redacted;
  raw exception text is never persisted or returned. Pinned by
  `tests/test_ai_provider_error_redaction.py` and
  `tests/test_google_provider_error_redaction.py`.
- **Decision resolutions never cache decrypted keys.** The decision resolver
  cache is key-free, bounded LRU (256 entries), rehydrates session-bound rows
  and resolves/validates credentials per call, resolves the effective scope
  before revision checks so an explicit owner/course mismatch returns
  `UnconfiguredResolution` instead of leaking `ScopeMismatchError`, and
  invalidates on provider/model/task/user flush mutations plus backup restore.
  Provider key rotation through the settings API invalidates explicitly;
  restore clears the cache after the swap before serving resumes. Pinned by
  `tests/test_ai_user_scope_resolution.py`, `tests/test_decide_conformance.py`
  and the restore test in `tests/test_ai_user_scope_secrets_backup.py`.
- **Tests must never touch the real keyring.** `backend/tests/conftest.py`
  installs an in-memory backend for the whole suite and points
  `SA_CONFIG_DIR` at a per-process scratch dir (the cipher's `KeyRing`
  resolution); any new secret read/write goes through `secrets.py`, which
  that fixture isolates.

### Rotating the at-rest key

Non-disruptive, in order (dropping a prior key early is **permanent
ciphertext loss** — nothing recovers it):

1. Generate the new key: `python3 -c "from cryptography.fernet import
   Fernet; print(Fernet.generate_key().decode())"`.
2. Set `SA_DATA_KEY_PREVIOUS` to the **old** value (comma-separated for
   multiple priors) and move the new value into `SA_DATA_KEY`. Desktop
   instances without env pins: edit the `data` entry of the config dir's
   `auth_keys.json` and set `SA_DATA_KEY_PREVIOUS` to the old spelling for
   the transition. New writes now seal under the new key; everything old
   keeps reading.
3. Census — the bare `enc::` strings carry no `_kid` tags, so the proof
   is a **decrypt probe per secret surface**: every provider key
   (Settings → Instance AI or your personal AI settings must still show
   their `••••` masks), the
   web-search key, and each MCP server token/env must still resolve. A
   secret that suddenly reads empty where one was stored is a stale
   entry — the old key is missing from the ring.
4. Re-seal each surface by re-entering (or re-saving) the key so it
   seals under the new primary, then probe again.
5. Only after every probe passes **with `SA_DATA_KEY_PREVIOUS` unset**:
   drop the old key everywhere and restart once more.

Plaintext tolerance is a migration affordance, not a steady state: a
keyring writer who swaps a stored secret for chosen plaintext bypasses
Fernet's authentication. Study's surfaces are keyring-held
(ruled 2026-10-09: no DB ciphertext, no backfill script); a strict flip
would require a full keyring census first and stays tracked in the
per-product plaintext-tolerance ledger.

### Provider credential cleanup and 0054 downgrade

Provider deletes schedule their deterministic keyring deletion **after the DB
transaction commits** (`app/ai/scope.py`) so a rollback never loses a live key.
Keyring deletion is best-effort: a backend failure logs only the provider id
(and user id when applicable) and leaves the entry in place; that is an
explicitly accepted residual, not a silent claim of erasure. To reclaim a
stranded entry, remove `provider:<id>` or `user:<user_id>:provider:<id>` from
the configured secret store (OS keyring or the sealed file) after confirming
the provider row no longer exists.

Migration `0054_study_ai_user_scope` downgrade deletes user-scoped provider
rows, their models (clearing task/default assignment references first) and the
personal assignment tables. Alembic cannot access the keyring, so it does
**not** delete keyring entries; the migration comment says so explicitly.
Operator runbook before downgrading (SQLite or PostgreSQL):

1. Record user-scoped provider ids and owners:
   `SELECT id, user_id FROM providers WHERE scope = 'user';`
2. For each row, remove the deterministic ref
   `user:<user_id>:provider:<id>` through the configured secret store.
3. Run `alembic downgrade 0053_study_proposals`.

Any entries left behind after downgrade are inert (no row points at them) and
remain until removed manually; this is a documented residual, never described
as discarded by the migration.

### Rotating evidence MAC keys (plan 116)

Evidence request and quote verification MACs use a versioned per-instance key
ring; keys live only in the sealed secret store at
`evidence:request-mac:<version>` and `evidence:quote-mac:<version>` (the
existing `v1` slots are unchanged). `SA_EVIDENCE_MAC_ACTIVE_VERSION` (default
`v1`) signs new evidence rows and configured
`SA_EVIDENCE_MAC_PREVIOUS_VERSIONS` (comma-separated) stays
verification-readable. Both are validated against `^v[0-9]{1,4}$`; empty or
duplicate entries and an active version repeated in the previous list are
rejected and invalid configuration fails boot (fail closed). Key caches are
per version under the existing locks. Active first use creates only the active
slot; verification resolves the row's `request_mac_version` (ledger) or
`mac_key_version` (`study_evidence`) read-only, so unknown, missing, unreadable
or invalid keys fail closed (`EvidenceUnavailable` 503 on ledger replay,
`False` on quote verification) without creating or overwriting a slot.

**Census before dropping a version.** Run and record zero rows for the
candidate version in all three active surfaces, and in any backup/export copy
you rely on:

```sql
-- operation_ledger
SELECT request_mac_version, count(*) FROM operation_ledger GROUP BY request_mac_version;
-- study_evidence
SELECT mac_key_version, count(*) FROM study_evidence WHERE mac_key_version IS NOT NULL GROUP BY mac_key_version;
-- active trash payload embedded evidence_rows (PostgreSQL)
SELECT v, count(*) FROM deleted_items, LATERAL json_array_elements(
  CASE WHEN json_typeof(payload->'evidence_rows') = 'array'
       THEN payload->'evidence_rows' ELSE '[]'::json END) r,
  LATERAL (SELECT r->>'mac_key_version' AS v) s
WHERE purge_after > now() AND v IS NOT NULL GROUP BY v;
-- active trash payload embedded evidence_rows (SQLite; :now is a bound timestamp;
-- an operator copy-paste can substitute strftime('%Y-%m-%d %H:%M:%f','now'))
SELECT json_extract(j.value,'$.mac_key_version') AS v, count(*)
FROM deleted_items,
     json_each(CASE WHEN json_type(payload,'$.evidence_rows') = 'array'
                    THEN json_extract(payload,'$.evidence_rows') ELSE '[]' END) j
WHERE purge_after > :now AND v IS NOT NULL GROUP BY v;
```

The JSON array guards keep missing/non-array payloads from erroring.
`test_mac_rotation_census_queries_cover_ledger_evidence_and_trash_payloads`
executes the SQLite query directly; its PostgreSQL-gated twin executes the
`json_array_elements` query under `SA_TEST_DATABASE_URL`.

**Horizon rule, rotation order and rollback.** A zero active census is
necessary but not sufficient: full backup snapshots and restored copies can
resurrect rows and version references, and active trash snapshots embed
evidence rows with `quote_mac`/`mac_key_version` until their 7-day TTL/purge or
restore. Keep old versions in `SA_EVIDENCE_MAC_PREVIOUS_VERSIONS` and their key
slots until (a) all three active censuses show zero, and (b) every retained
trash horizon (7 days), backup retention horizon and external backup/restore
window has aged out — or the operator explicitly accepts fail-closed replay
and stale approvals for restored old rows. Rotate by setting the new active
version (the next sign creates its slot), adding the old active to the
previous list, running the censuses and recording the witness, then dropping
the previous version and old slots. Rolling configuration back to an older
ring while newer-version rows exist fails closed: affected ledger replays
return `EvidenceUnavailable` 503 and quote approvals verify `False`, never
silently succeed; keep the newer version readable in the previous list during
a configuration rollback.

## Identity glue & boot guards

- **One §4 implementation.** Instance init (`instance_settings.auth_mode`
  / `demo_mode`) runs through `nx_auth.instance.initialize_instance` —
  §4.4 coerces `SA_AUTH_MODE=open` on a server entrypoint to
  `authenticated` with a loud warning, unknown values fail closed, and
  post-init env flips are ignored loudly (mode changes are admin actions,
  `PATCH /api/v1/admin/instance`). The earlier inline copy seeded an
  open server on `SA_AUTH_MODE=open` (bug B1) — fixed and pinned by
  `tests/test_contract_identity_glue.py`.
- **§16 knobs are Settings-routed (bug B2, fixed).** The kit config is
  built through `nx_auth.config.knob_overrides` from `Settings`, so
  deployment `.env` values (`SA_COOKIE_SECURE`, TTLs, lockout,
  `SA_REGISTRATION_ENABLED`, `SA_TRUSTED_PROXY_COUNT`, `SA_RATELIMIT_*`)
  reach the kit exactly like OS-environment ones (OS env wins per key).
  Pinned by `tests/test_sec16_env.py` (§18.14).
- **The anonymous first-admin window closes after setup (plan 88a).**
  `RegistrationWindowMiddleware` refuses tokenless remote
  `/auth/register` on a fresh server; the first claim needs an expiring
  one-time `SA_SETUP_TOKEN` (with the mandatory
  `SA_SETUP_TOKEN_EXPIRES_AT`) or a loopback caller. A token without an
  expiry fails closed. Once any user exists the window closes
  (`SA_REGISTRATION_CLOSED_AFTER_SETUP=true` by default). Success and
  denial write `auth.setup_claim`; `GET /api/v1/instance/config` exposes
  `registration_open` and a typed `registration_closed` reason so the SPA
  hides the sign-up link. The bootstrap claim itself is an atomic
  `instance_settings` row (`ON CONFLICT DO NOTHING`), so two concurrent
  first creates cannot both become admin. Explicit
  `SA_REGISTRATION_ENABLED=false` still refuses every call. Desktop keeps
  the kit's own mode semantics. Pinned by `tests/test_bootstrap.py`.
- **Skill templates are a restricted dialect, not Jinja (plan 88a).**
  `app/services/platform/template_render.py` allows only allowlisted
  `{{variable}}` substitution (8 KiB template / 16 KiB rendered, no
  expressions/loops/includes/attribute traversal); save-time validation
  rejects unknown variables and raw templates are never a fallback.
  `system`/`course_type` authoring is admin-only, `course` is
  owner-or-admin with hidden-404, and a boot scan quarantines invalid
  active rows with a restore map; a replacement must stay in the same
  `(skill_id, scope_type, scope_ref)`, never a system row promoted into a
  course slot. Course-bundle import validates every skill entry and skips
  invalid ones. Pinned by `tests/test_skill_template_security.py` +
  `tests/test_skill_scope.py` + `tests/test_course_bundle.py`.
- **Instance AI config changes are audited.** Every provider/model/task,
  preset, default and budget mutation appends an `admin.ai.*` audit row in
  the same transaction. Only IDs/task names are recorded — never an API
  key, masked key or request body. Pinned by
  `tests/test_ai_config_gate.py`.
- **Admin user mutations are transactional (auth-kit plan 88b).**
  `StudyUserStore.apply_user_mutation` applies the role/activation,
  password-reset or force-logout change, the `ver` bump, the
  last-active-admin guard and the required audit row on one session;
  `StudyAuditSink.record_in_session` inserts into that same transaction.
  An audit-write failure rolls the mutation back (500), and a foreign
  store without the transactional method is refused rather than falling
  back to a best-effort audit. `audit_events.details` carries bounded
  non-secret display fields. Pinned by
  `tests/test_admin_transactional.py`.
- **Sensitive admin surfaces use a real password step-up.** Study installs
  the auth-kit 0.9 `PasswordStepUpVerifier` with a product-owned SQL proof
  store (`step_up_proofs`, migration `0043_auth_step_up_proofs`):
  `POST /api/v1/auth/step-up` verifies the caller's current password and
  registers a proof bound to the **session family** and exactly one
  `StepUpAction`. The kit's mounted `/api/v1/admin/users` mutations and the
  product routes below refuse a missing, expired, wrong-action or
  other-family proof with `403 {"code": "step_up_required", "action": …}`:
  role changes (`role_change`), admin grants (`grant_admin`), password resets
  (`reset_credential`), force-logout and deactivation (`force_logout`), AI
  configuration (`ai_config`) and instance personas (`persona_admin`). A
  successful proof is audited (`auth.step_up`, outcome `ok`); refusals and
  wrong passwords (`401 step_up_failed`) are audited `denied`. Proofs expire
  after the kit's 600-second TTL and are never reused across actions or
  families; the password itself is never stored or logged. Do not describe a
  UI confirmation as step-up.
  - **AI configuration (`ai_config`):** every system-scoped admin mutation
    under the `ai.tasks` resource — provider create/update/delete/test,
    model discovery, preset setup, set-default, model create/update/delete,
    task assignments, capability defaults and budgets — asks for a fresh
    proof after admin authz and target-row 404 resolution. Personal
    `/api/v1/me/ai/*` routes are owner-implicit account settings: they require
    an authenticated session only (no admin requirement and no step-up), every
    row lookup is scoped to the caller's own account (foreign/user-scope ids
    are hidden-404, including for admins), and a system admin cannot read or
    mutate another user's personal rows. The web-search provider routes
    (`/tools/web-search`) and the user-safe effective reads/summaries/usage/
    preset reads stay un-gated; the admin route manifest is the authority for
    the mapping.
  - **Instance personas (`persona_admin`):** every `/api/v1/admin/personas`
    mutation (create, update, duplicate, delete, publish, archive,
    move-to-draft, discard-draft, restore, scoped `PUT` locales and locale
    review, default, lock) asks for a fresh proof. Admin preview is a read and
    stays un-gated; personal `/api/v1/personas*` routes are the caller's own
    data and stay un-gated. Audit write failures roll back every mutation in
    its transaction.
  - **Persona data handling (data-minimization conclusion):** study has no
    health PHI detector or attestation workflow, so persona data is handled
    with data-minimization plus log/audit/error redaction and media hardening
    rather than a PHI workflow claim. Audit rows carry ids/keys/hashes only
    (never prompt, description, tag, locale or provider text), validation
    errors carry codes/field locations only (never raw tag/locale/icon/skill/
    prompt input), and generated media is validated before decode (avatar
    ≤96 KiB, tag image ≤32 KiB, aggregate ≤350 KiB decoded/request, streaming
    512 KiB JSON body cap including chunked bodies, exact MIME/magic, 4096 px
    bomb guard, no animation/SVG/remote URLs, EXIF/GPS stripped by canonical
    re-encode). Persona writes ride the family DEFAULT rate-limit bucket; no
    remote image fetch is performed. List/bootstrap/admin list responses use
    bounded pagination (`limit`/`offset`, max 200) and compact thumbnails. Locale
    `source`/`source_hash`/`reviewed_by`/`reviewed_at` are server-controlled:
    clients may submit `source:"machine"` only (explicit `authored`, review
    fields and hashes are rejected), server recomputes the source hash, clears
    review on source/content changes and keeps unchanged provenance; changes
    require an audited review action. Rollback switches:
    `ai.personas_enabled` gates bootstrapping/pinning/turns,
    `ai.personas_media_enabled` hides and refuses persona media, and
    `ai.personas_localize_enabled` (default off, plus a per-task model
    assignment) gates the stateless persona metadata localization endpoint.
    `persona_localize` sends only the three source metadata fields as JSON data
    in a code-owned prompt, validates structured output with at most one repair,
    never writes persona/locale/version rows and keeps source/generated text out
    of errors, logs, audit (`persona.localize` carries ids/locale codes/count/
    model/outcome only) and metrics.
  - **Ordering:** route authorization (`require_admin`) and the hidden-404
    scope resolution run first, then the proof, then the mutation. A
    non-admin always sees the ordinary `403 admin access required`, never a
    step-up challenge, and a foreign/private id stays a hidden 404.
  - **Familyless/local-boot waiver:** a session token without an `fid`
    (the familyless local-boot shape) cannot carry a family-bound proof. The
    verifier fails closed with `403 step_up_unavailable`; user administration
    is therefore unavailable to that session, never silently allowed. The
    password-less desktop owner is expected to use the DIM session family,
    and a password not being set is an explicit product limitation, not a
    step-up bypass.
  - **Admin-surface scope — study:** `app.users`, `ai.tasks` and
    `tools.personas` declare `safety.step_up: {mode: "mechanism", test: …}`
    with the proof tests in `backend/tests/test_step_up.py` and
    `backend/tests/test_step_up_admin_surfaces.py`. Other study resources
    whose actions do not map to the kit's closed `StepUpAction` set keep the
    dated, owned delta (`{mode: "delta", owner: "study", expiry:
    "2027-02-01"}`); the gate refuses an expired delta or a mechanism
    without a proof test.
- **App-level rate limiting + hardened response headers.** The
  kit's family limiter (`nx_auth.ratelimit`) mounts with study's policy:
  in-memory counter (single-process topology), Settings-routed
  `SA_RATELIMIT_{ENABLED,AUTH,AUTH_EMAIL,AI,MCP,DEFAULT}` ceilings read
  per request (`0` disables a general bucket; the AUTH/AUTH_EMAIL knobs
  also feed the kit's auth-flow limiters, which keep their F8 `>= 1`
  floor), login-shaped endpoints ride AUTH, the AI surfaces
  (`/api/v1/ai/*`, `/api/v1/chat/*`, `/api/v1/me/ai/*`) ride AI, other
  `/api/` paths ride DEFAULT, and per-IP identity trusts only rightmost
  `SA_TRUSTED_PROXY_COUNT` hops of `X-Forwarded-For`. Personal AI writes
  also carry a 64 KiB body cap before JSON/Pydantic parsing (413 without
  echoing input). Responses carry the
  family baseline (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  CSP with `frame-ancestors 'none'`) from `nx_auth.headers` — web CSP
  strict; the desktop shell document gets the `'unsafe-eval'` variant for
  the pywebview bridge only when the server-set HttpOnly desktop-CSP
  marker cookie is valid and bound to the live boot/session (query markers
  are never read; missing or stale markers keep the strict web CSP).
  Pinned by `tests/test_rate_limit.py` +
  `tests/test_security_headers.py` (§18.19–22).
- **Production boot guards.** `nx_auth.boot.validate_boot_config` runs at
  app construction and aborts production boots (`SA_APP_ENV=production`,
  the fail-safe default) on partial/weak key pins, non-Fernet
  `SA_DATA_KEY` or any non-Fernet `SA_DATA_KEY_PREVIOUS` entry, or
  `SA_DEBUG`/`SA_DEMO_MODE`; server boots require
  pinned keys while desktop self-hosting keeps its generated
  `auth_keys.json` (warning). `scripts/run-dev.sh` sets
  `SA_APP_ENV=development`.
- **Key pins** (`SA_SESSION_KEY`/`SA_REFRESH_KEY`/`SA_DATA_KEY`) resolve
  through `KeyRing.load_for("SA", config_dir, pinned=…)` — all three or
  none, from env **or** the deployment `.env`, else the 0600
  `auth_keys.json`. `SA_DATA_KEY_PREVIOUS` (comma-separated) is the
  decryption-only rotation ring (`app/core/keys.py`, validated by the
  boot guard; runbook above).


### Turning on login (the "desktop app with users" story)

- **At initialization:** set `SA_AUTH_MODE=authenticated` before the
  first boot of an empty DB (or answer "Shared device" in the first-boot
  wizard) — the desktop instance then shows the login screen instead of
  booting straight into the last-used profile. DIM auto-login stops
  applying (§11.5): no `local-boot` token is ever valid again.
- **At runtime:** Settings → Users → *Access mode* (the shared
  `InstanceModeControl`, §4.5): "Require login" sets the owner password
  and flips `open → authenticated` in one audited admin action;
  "Remove login" needs the current password plus an explicit
  acknowledgement, and is refused while other accounts exist (and always
  on server entrypoints).
- Mode changes are **never** launch-time actions — env flips after init
  are ignored with a loud warning (§4.1). Multi-user works once login is
  on: users register (while enabled) or are created through the admin
  surface, and every user gets an auto-provisioned Default profile (§6).

## Network exposure & access control

- Desktop binds `127.0.0.1` on a random port and opens a bare loopback URL
  (no URL secret); the shell gate uses boot-bound HttpOnly SameSite=Strict
  shell and desktop-CSP-marker cookies armed by a one-time process-memory
  code from the pywebview js_api bridge exchanged same-origin in a JSON
  body, or armed/refreshed on loopback login/register/demo/refresh
  responses (authenticated re-arm uses `/shell/exchange` with session +
  CSRF; after a restart with a still-valid access cookie the SPA re-arms
  via `/shell/exchange` and re-verifies `/auth/me`). Browser/dev modes
  (`pnpm webapp`, `pnpm dev`, `studyassistant web`) have no bridge: fresh
  profiles initialize authenticated desktop login/register, and an
  existing open desktop profile is refused with a clear read-only preflight
  error before migrations, startup seeds, boot-integrity writes or any file/DB
  mutation (use the desktop app to enable login or reset a loginable profile). The Docker
  stack runs `SA_HOST=0.0.0.0` behind nginx and
  terminates there. The shipped `nginx.conf` is HTTP-only
  (loopback/VPN/dev); internet-facing deployments use `nginx-TLS.conf`
  (certbot ACME + HSTS) and declare `SA_PUBLIC_URL=https://…` — cookie
  `Secure` derives from the public scheme (never a static true).
- **Every `/api/` route is classified** by the closed route-class table
  (`session`/`management`/`machine`/`public`/`bootstrap`); session and
  management routes require a cookie session (deny-by-default 401) except
  the explicit public/bootstrap declarations (exact `/api/v1/instance/config`,
  `/api/docs`, `/api/v1/shell/rendered`, auth login/register/demo/mfa/setup,
  exact `/api/v1/auth/refresh`, exact exchange routes); navigation-served
  owner-scoped `/api/v1/blobs` and `/api/v1/personas/media/` GETs stay
  session-authenticated and shell-exempt (the shell-safe-method guard
  enforces segment/GET-HEAD-only shell exemption; raw prefix lists are not
  duplicated); `/ws` requires the `Origin` gate and a valid access cookie.
  The general limiter and baseline security headers wrap auth-kit's
  route-class/shell-gate/CSRF/session refusals, so 4xx refusals carry the
  hardened header set and are rate-accounted; RequestId stays outermost.
  Auth, sessions, and admin user management come from the family auth-kit
  (`/api/v1/auth/*`, `/api/v1/me/*`, `/api/v1/admin/*`) — cookie sessions +
  double-submit CSRF, lockout and rate limits. See
  [`SECURITY.md`](../../SECURITY.md) for the full threat model.
- `X-Profile-Id` **is** an ownership boundary (identity-auth §15): the
  backend verifies the header names a profile the session user owns
  (server: absent ⇒ 400, foreign/malformed ⇒ 403; desktop: last-used
  fallback) and every domain query filters on `profile_id`. Out-of-ownership
  resources answer a hidden 404. Auth, `/me`, `/profiles`, `/admin` are
  header-exempt so the SPA can always discover its profiles.
- Uploads are capped at 200 MB (`MAX_UPLOAD_BYTES`); unknown types are refused
  at the door with a machine-readable reason.

## Admin surface contract

- The family admin-surface contract (`contracts/admin-surface.json`) is
  vendored byte-identically from `dev`; the canonical copy and the
  gate live there, not here. `contracts/admin-routes.source.json` enumerates the
  real admin routes and `contracts/admin-routes.json` is generated from it
  (method + path + name + class + permission/scope + resource or
  `manual_review`). Never hand-edit the generated manifest.
- Admin classification comes from `require_admin` and the admin settings nav,
  never from an `/admin` path prefix. Study's contract-mapped resources are
  `app.users`, `ai.tasks` and `app.storage`. Backup, `admin/retrieval`, AI
  provider/model administration, instance auth-mode and skill administration
  are explicit `manual_review` debt owned by study (target phase 4, expiry
  `2027-02-01`). Search-provider routes stay user/profile-scoped and are
  intentionally not admin routes.
- `frontend/src/features/settings/adminSurface.test.ts` proves route ↔ resource
  coverage, rejects an undeclared admin resource, and records the query-grammar
  homes (`/settings?tab=users`, `/settings?tab=ai-admin` for the system
  `ai.tasks` surface, `/settings?tab=ai` for personal account overrides)
  exactly — a bare `/settings` would lose the tab. The test also pins Users,
  Instance AI (`ai-admin`) and Instance personas as admin-only in
  `SettingsPage.tsx`, while the personal AI tab stays available to every
  authenticated account. In desktop mode the class-D implicit local
  owner/admin keeps both `ai` and `ai-admin` (hidden and URL-filtered only for
  non-admins) while the web-only `users`/`personas-admin` tabs and the
  Developer storage section stay hidden and fall back to General on direct
  URLs.
- `ai.tasks` visibility predicate for Study is owner-only for personal rows
  (`user_id = actor.id`), never `OR actor.system`: a system admin manages
  system rows through the admin routes but cannot read or mutate another
  account's personal provider/model/assignment rows (hidden-404). System reads
  remain admin-only; personal `/api/v1/me/ai` reads/writes are authenticated
  self-service. Study's vendored `contracts/admin-surface.json` carries the
  owner-only `study-assistant` predicate and the `ai-admin`/`ai` UI routes;
  the dev ADR-0069 amendment is recorded, while a Property/shared-family audit
  of the contract predicate remains pending (no dev edits here).
- **Course AI override metadata and foreign-admin redaction.** Course
  task/default reads and writes expose `is_owner`, `has_override`, the own-slot
  scopes `model_scope`/`fallback_scope`, and the inherited scopes
  `global_model_scope`/`global_fallback_model_scope`. A foreign admin gets only
  system model IDs/labels/scopes: owner-personal override and global fields are
  nulled while `has_override` still marks a hidden override (foreign admins
  cannot assign owner or own personal model ids — 422), and the course settings
  UI shows a disabled neutral hidden-model option/hint for primary, mixed and
  fallback-only hidden overrides. A course owner (including an admin who owns
  the course) can select personal models/defaults and sees personal inherited
  labels/scopes; pinned by `test_ai_user_scope_api.py` and
  `CourseSettingsTab.test.tsx`.
- Regenerate and gate with the family dev tooling (canonical contract, this
  checkout as `--repo-root`):

```bash
python3 "$DEV/scripts/generate-admin-routes.py" --repo-root . \
  --product study-assistant --check --strict
python3 "$DEV/scripts/check-admin-surface.py" --workspace "$WORKSPACE" --strict
```

## Evidence selection approvals (plan 115 S1 W2)

- **Volatile only.** `POST /api/v1/evidence/preview` returns a one-time
  `secrets.token_urlsafe(32)` approval token in a `Cache-Control: no-store`
  body; the server keeps only its SHA-256 hash in the per-app in-memory
  `EvidenceApprovalStore` (`app.state.evidence_approvals`). Pending entries
  expire after 300 s, clear selection/passage payload and leave a 300 s
  tombstone (unknown ⇒ 409 `approval_invalid`, expired ⇒ 410
  `approval_expired`, consumed ⇒ 409 `approval_consumed`). A bounded periodic
  sweeper (1 s interval, started/stopped with the app lifespan) and every
  store operation purge all expired records, so payloads are cleared within
  the TTL even without a request for that token. Caps (128 pending global /
  16 per profile / 8 MiB / 256 entries) refuse new tokens with 429
  `approval_capacity` without evicting unexpired entries; a per-profile
  preview limiter (20 per 60 s, 2 concurrent) returns 429
  `preview_rate_limited`. There is no approval table and the live token is not
  stored as an approval row. Sentinel tests (synthetic tokens only) assert the
  raw token and preview sentinel are absent from the tested SQLite database
  plus `-wal`/`-shm` sidecars, backup export archive members and application
  logs; the PostgreSQL-gated twin asserts absence from decoded `pg_restore`
  output of the backup `database.dump` plus application logs, with synthetic
  positive-control rows proving both scans reach stored text. Plan 117 adds
  service-level PostgreSQL-gated twins for MAC previous-version replay,
  trash-snapshot restore MAC verification, the 15 s elapsed-deadline sweep loop
  and backup-restore MAC replay; they skip locally when `SA_TEST_DATABASE_URL`
  is unset (a local skip is not a PostgreSQL pass) and CI `postgres-gated`
  execution is required evidence. Untested sinks remain PostgreSQL on-disk
  data/WAL internals, OS/access logs, swap/core dumps, Desktop `.bak` files,
  browser storage, external copies, screenshots and clipboard; no unqualified
  "never in PostgreSQL/logs" claim and no durability or erasure claim for
  memory is made.
- **Single-process topology.** The store is per-process; multi-worker
  deployments must set `SA_EVIDENCE_APPROVAL_STORE=disabled` (and
  `evidence_selection_enabled`/`evidence_theory_enabled` gate the new flows
  with 503 `feature_disabled` while legacy continue and manual
  `/evidence`/notes/cards/review paths keep working). Unknown tokens fail
  closed. `apply_restore` clears the store before the DB swap and again
  before returning; `DELETE /api/v1/profiles/{id}` clears that profile's
  entries after success. Logout/logout-all requests also clear the caller's
  entries (the auth session middleware is exempt on `/auth/*`, so the
  request-id middleware re-resolves the caller before the endpoint revokes
  it), and the auth user store clears the user's entries on user/account
  deletion and every token-version/admin-invalidation mutation
  (`apply_user_mutation`, `delete`, `set_password`, `set_active`,
  `bump_token_version`). Non-profile/auth cascades therefore retain no
  entries beyond the 300 s TTL; swap/core/OS-level memory capture remains an
  operator concern, and the store cannot prove erasure from swap/hibernation.
- **Refresh-only logout residual (follow-up gate).** The auth-kit logout
  endpoint and the request-id approval-clearing observer read only the access
  cookie/bearer, and the observer clears approvals only when the logout
  response status is `< 400`. If the access token has expired while a valid
  refresh cookie remains (reachable because the 300 s approval TTL can overlap
  the configurable access-token TTL, default 60 min), `POST
  /api/v1/auth/logout` returns 401, leaves the refresh session and any pending
  approvals live until renewal/expiry/consume, and does not clear approvals. A
  refresh-only cookie also receives 401 on an approval-consuming send without
  consuming the approval
  (`test_refresh_only_logout_returns_401_without_clearing_approvals`,
  `test_refresh_only_cookie_cannot_consume_pending_approval`). Follow-up gate:
  any future auth-kit refresh-only logout semantics must resolve that principal
  and clear approvals before activation; not implemented in this wave.
- **Keyed verification.** Request-payload digests use the sealed
  `evidence:request-mac:<version>` key and quote verification uses the
  dedicated sealed `evidence:quote-mac:<version>` key (`quote_mac` and
  `mac_key_version` on `study_evidence`, hidden from API responses; `v1` is
  the default slot). The active version signs new rows and configured previous
  versions verify existing rows read-only (see “Rotating evidence MAC keys”).
  Unknown/unconfigured versions, secret-store failures and unreadable keys fail
  closed (`EvidenceUnavailable` 503 on ledger replay, `False` on quote
  verification); keys never enter the DB or backups. Key creation distinguishes
  a missing active slot (generate) from a stored-but-unreadable value (fail
  closed without overwriting), and read-only verification never creates or
  overwrites a slot. Preview ensures the quote key is loadable before issuing a
  token and send ensures it before consuming; remote providers require a
  readable credential at chain resolution (`provider_unavailable` at
  preview/send/job), while explicitly local/keyless providers may resolve
  without one.
- **Binding and rechecks.** Tokens bind profile/user/session/mode/intent/
  canonical question/input snapshot (including quote MAC, locator and
  verification state)/retention/provider chain digest/{continue history
  digest}/{theory passage set digest}. Validation completes before
  consumption; changing any bound field, provider, history-window evidence or
  theory source (chunk/material/text) returns 409 `approval_stale` without
  consuming; provider unavailability at send returns 409
  `provider_unavailable` without consuming; a DB failure after consume
  requires a new preview. The job handler and regenerate recheck the
  persisted `approved_provider_digest` and linked evidence before any model
  call, emitting `flow_failed` `approval_stale` with no model call on
  mismatch. The resolved provider chain is pinned from that check through
  the turn engine/job graph into `LLMGateway.stream_events` (with legacy
  test/fake gateways continuing to resolve), so a provider assignment change
  between the digest comparison and the model call cannot swap the chain.
  Job-level tests prove the approved chain reaches the real `ChatTurnEngine`
  even when a later `resolve_chain` returns a swapped chain, and that a
  credential failure between the approval check and the model call fails the
  job closed with sanitized `api_key=***`, no provider call and no credential
  sentinel in job/state/log output.
- **Validation errors and repr.** Validation errors map Pydantic error types
  to fixed generic messages, drop attacker-controlled extra keys from `loc`,
  use the `{code,message,errors,request_id}` envelope with
  `Cache-Control: no-store` on preview/send/message routes, and never echo
  submitted values (manual `/evidence` keeps its legacy shape but is
  sanitized too). `ApprovalRecord.__repr__` includes only state/type/expiry
  fields, never selection/question/passage payloads or tokens.
- **Memory hygiene.** POSIX startup calls `setrlimit(RLIMIT_CORE, (0, 0))`
  best-effort (`app.state.core_dumps_disabled`); swap/OS-level memory capture
  is outside the application's control and remains an operator concern.
- **Evidence lifecycle and deletion.** Profile/user deletion cascades DB rows
  and clears approvals. Trash snapshots for notes/exercises/chats embed the
  `study_evidence` rows referenced by their link rows (including `quote`,
  `quote_mac` and `mac_key_version` in `deleted_items.payload`, bounded to the
  7-day trash TTL and cascade-deleted with the profile); restore reuses a
  same-profile row, reinserts a missing row with its original id/fields,
  validates link references, rejects cross-profile snapshot or existing-id
  mismatches, and keeps legacy snapshots without embedded rows working. One
  registered link-table list (`EVIDENCE_LINK_TABLES`) drives reference checks;
  a future link table also needs a migration with a profile-scoped composite
  CASCADE FK and trash `_spec`/`_TABLE_REGISTRY` snapshot coverage.
  `DELETE /api/v1/evidence/{id}` is owner-only under session/profile/CSRF:
  malformed/foreign/unknown ids return a hidden 404 `evidence_not_found`,
  errors and 204 success are `Cache-Control: no-store`, and DB cascades remove
  typed links across registered/future cascade-FK tables. Deletion removes the
  stored row and its links only: independent copies in chat markdown,
  note/card text, exports, backups, unexpired in-memory preview approvals, and
  existing `deleted_items` snapshots are not erased — a later restore of a
  trashed owner can reinsert the embedded evidence row. `operation_ledger` rows
  also remain after delete/sweep until their own expiry is purged, so an old
  create `client_operation_id` replay before ledger purge returns 409 conflict
  (`idempotent evidence result is missing`), never a false success. No content
  is logged.
- **Fail-closed trash collection, locks and standalone grace.** The bounded,
  deterministic, profile-scoped orphan sweep (`purge_orphan_evidence`, 500-row
  batches, one caller-owned transaction, no content logs) protects every
  evidence id referenced by active unexpired trash snapshots until purge or
  expiry. Collection selects active rows once per profile and scans only
  registered evidence-link tables plus optional embedded `evidence_rows`
  (non-evidence table rows are neither interpreted nor counted); evidence-free
  node snapshots (dict payload, no evidence tables) and legacy pre-embedding
  snapshots without `evidence_rows` are accepted. Missing/non-dict `tables`,
  non-list tables/`evidence_rows`, non-dict/foreign-profile/malformed-uuid
  evidence-bearing rows, exceeding the 10,000-row per-snapshot evidence scan
  cap, or exceeding the 50,000 cumulative per-profile per-sweep scan budget
  (counters keyed by `item_profile`, fresh per sweep cycle) raise
  `TrashSnapshotUnreadable` (content-free) before the protected set is updated
  or any delete runs. A profile-scoped sweep raises before any delete and rolls
  back (zero deletions); the scheduled global sweep isolates that failure per
  profile, leaves the affected profile's evidence untouched for the cycle,
  sweeps other profiles normally, and logs one content-free
  `evidence_sweep_failed error_type=TrashSnapshotUnreadable` warning. A
  malformed or over-budget snapshot therefore blocks only its own profile until
  purged or expired; node and non-evidence rows are neither interpreted nor
  counted. Every sweep and trash-writer transaction acquires the
  transaction-scoped PostgreSQL advisory lock (`pg_advisory_xact_lock`; two
  fixed keys derived from `STUD`/`TRAS`) first — available to the DML-only
  application role without a new grant or DDL — and re-acquires it
  unconditionally on every call/transaction (no Session marker; `SET LOCAL
  lock_timeout` is applied each transaction): 2 s sweep wait, 5 s writer wait.
  SQLite takes its database write lock at the same first point and has no
  `SET LOCAL lock_timeout`/`statement_timeout`; it relies on the database write
  lock and 30 s `PRAGMA busy_timeout`. The sweep holds the lock under a 15 s
  elapsed deadline (remaining `statement_timeout` per statement on PostgreSQL)
  and a 20-batch secondary cap; lock/statement timeouts (`55P03`/`57014`, SQLite
  `database is locked`) roll back with zero committed deletions and raise
  `TrashLockTimeout` (scheduler logs one content-free
  `evidence_sweep_failed error_type=TrashLockTimeout`). Snapshot, persist,
  restore and node-restore writers (including the node-restore subtree body)
  take the same writer lock first; the same driver failures map through the
  app-level handler to a fixed retryable 503 `trash_busy`
  (`{"detail":{"code":"trash_busy","message":"trash temporarily busy","request_id":...}}`,
  `Cache-Control: no-store`, no ids/db detail). Listing, expiry purge and
  single-item purge intentionally take no lock because they only reduce
  snapshot protection. Standalone orphan evidence is retained for the explicit
  1-hour grace window (`EVIDENCE_STANDALONE_GRACE_SECONDS = 3600`, validated
  non-negative non-bool int) before deletion; linked or trash-protected rows
  keep priority. Candidate rows are locked (`FOR UPDATE` on PostgreSQL; SQLite
  write-lock serialization), re-checked under lock, and link writers lock
  evidence rows (`FOR KEY SHARE`, ordered by evidence id) without taking the
  trash/deleted-items lock, so concurrent committed links are seen and skipped
  without a lock cycle or cascade-deleted link.
- **Operation ledger active-store retention (plan 116).** `operation_ledger` is
  lifecycle class `operational`; `expires_at` is NOT NULL with no server
  default and indexed (`ix_operation_ledger_expires_at`). Migration
  `0050_operation_ledger_expires_at` adds it nullable, keyset-backfills existing
  rows with `created_at + 7 days`, sets NOT NULL and creates the index;
  downgrade drops the index and column. `evidence_ledger_retention_days`
  (1..90, default 7) drives all six ledger write sites. The periodic scheduler
  deletes expired rows by expiry only in deterministic `(expires_at, id)`
  order, bounded to 500 rows per batch and 20 batches per cycle; failures log
  one content-free `ledger_sweep_failed error_type=<class>` warning. An expired
  row replays unchanged until purged; after purge the same
  `client_operation_id` starts a fresh operation. Backups/exports and restored
  copies can retain ledger rows past expiry; restore does not trigger an
  immediate purge, and restored expired rows replay until the next scheduled
  sweep prunes them. This is active-store operational retention, not
  whole-system erasure; trash snapshots embed evidence rows (quote/MAC copies),
  not ledger rows. Migration/rollback: deploy code and `alembic upgrade head`
  together because old code omits NOT NULL `expires_at`; to roll back, stop the
  app, downgrade to `0049_normalize_evidence_locator`, then run prior code
  (expiry metadata and rows purged before rollback are lost, and backup restore
  requires matching schema/version; MAC keys are untouched).
- **Evidence retention downgrade, provenance reads and note/card idempotency.**
  `PATCH /api/v1/evidence/{id}/retention` downgrade-only (`excerpt` →
  `reference_only` → `redacted`) clears `quote`, `quote_mac`,
  `mac_key_version`, `verification_state` and (for redacted) the locator, keeps
  `safe_label`/targets/typed links, rejects upgrades with 409
  `retention_upgrade_forbidden`, and returns hidden 404 `evidence_not_found`
  for malformed/foreign/unknown ids with `Cache-Control: no-store` and the W2
  structured request-id envelope (including 422 validation and 512 KiB body
  cap). Locator clearing writes an explicit SQL `NULL` update, so legacy
  JSON-`null` locators loaded as Python `None` cannot skip the update and
  violate `redacted_locator_null`; data-only migration
  `0049_normalize_evidence_locator` backfills existing JSON-`null` locators to
  SQL NULL on SQLite and PostgreSQL with no schema/DDL change. Clearing is
  irreversible and covers active stored fields only: independent copies,
  exports, backups, existing trash snapshots, approvals and active
  `operation_ledger` rows are not erased by a retention downgrade (expired
  ledger rows are pruned by the active-store retention sweep, not by this
  action), so no whole-system erasure is claimed. Retention updates and
  note/card creates accept optional `client_operation_id` and record keyed
  HMAC-SHA256 request MACs under the active `evidence:request-mac:<version>`
  slot in `operation_ledger` (`evidence.retention.update`, `note.create`,
  `card.create`) with the canonical request payload (ordered `evidence_ids`
  and all create fields included); the ledger stores the MAC-version
  metadata, result kind and result id. Writes use savepoint unique-race
  rollback and fresh re-read; exact replays return the current owned resource
  only when the MAC matches, changed request bytes return 409
  `operation_conflict`, wrong result kind/missing results/cross-profile
  results return 409 `operation_unavailable`, legacy callers without an
  operation id write no ledger row, and unavailable key storage/unknown
  versions fail closed 503 `evidence_unavailable`. Canonical operation bytes
  are raw UTF-8 JSON with sorted keys and no UUID or Unicode normalization:
  textual UUID case/hyphen variants and NFC/NFD text are distinct and conflict
  409, while omitted optional fields and explicit null/empty lists
  canonicalize identically and replay the same resource.
  Note/card resource creation, typed evidence links and the ledger row commit
  in one transaction and roll back together when a link fails. Note/card
  create Pydantic validation 422 responses keep the legacy sanitized list
  shape with a top-level `request_id`, no input echo and
  `Cache-Control: no-store`. `GET /api/v1/notes/{id}/evidence` and
  `GET /api/v1/flashcards/{id}/evidence` return owned, profile-scoped typed
  links ordered by ordinal/handle through the shared public serializer (4 KiB
  quote preview with truncation/byte counts, retention masking, no MAC fields;
  full allowed quote via `GET /evidence/{id}`, hidden 404
  `note_not_found`/`card_not_found` for malformed/foreign/unknown ids,
  no-store success/errors). Sensitive values are never written to ledger rows
  or logs.

## Source revisions, projectors and source-aware selections (plan 118)

- **Untrusted source inputs and non-claims.** All material bytes and notebook
  JSON are untrusted. Study never executes user code or notebook cells and does
  no `eval`/`exec`/import/bytecode compile, formula/HTML/SVG/Markdown/remote
  loading, or kernel/LSP work; Python enrichment is `ast.parse` only, off the
  event loop (syntax errors still yield a readable unit with no symbols).
  Notebook outputs, attachments, metadata, `execution_count`, active content
  and preserved cell ids are ignored and never returned to the API/UI or
  written into extraction/chunks/FTS/chat/export/`source_units.text`; markdown
  cells render as plain text. `source_units.text` stores only canonical
  source-only UTF-8 unit/cell text (code bytes with at most one leading UTF-8
  BOM stripped and CRLF/CR/LF preserved; notebook cell `source` strings joined
  with `""`) bounded by the caps, with `byte_length`, unit-level
  `source_digest`, 0-based byte `line_starts`/`line_count` and typed
  `enrichment` (bounded `.py` symbols, notebook `cell_count` manifest). Reads
  treat stored units as untrusted, validate digest/byte length/line index/
  ordinals/unit kinds/manifest, and deterministically re-project missing or
  tampered units from the retained original blob under the same bounded path.
  Non-claims: no execution/kernel/LSP, no notebook output or error opt-in, no
  cell deltas, no Desktop intake, remote MCP, repo/git, multi-file sources or
  automatic relinking; **Open in VS Code**/**Open in Jupyter** are disabled
  local-only actions with honest copy and no integration implication.
- **Flags, ownership and route rules.** `SA_SOURCE_CODE_ENABLED` and
  `SA_SOURCE_NOTEBOOK_ENABLED` default **false** and independently gate upload,
  accepted suffix listing, source-sync creation, reingest, the in-flight ingest
  job, `/source` reads, source-selection preview/manual/chat-consume and source
  anchors. While false: the format's suffixes are omitted from
  `/materials/accepted`; upload/reingest return 503 `feature_disabled` before
  any blob/material/revision is created (no filename echo); source-sync skips
  disabled files (explicit ingest refuses) without creating a material/revision;
  an in-flight ingest job exits without extraction/chunks/FTS and leaves
  `status=pending` (never `failed`, retryable after enablement); `/source`,
  selection/anchor/chat source paths refuse 503 `feature_disabled` only after
  hidden ownership resolution, so malformed/foreign/unknown ids remain hidden
  404. `GET /api/v1/materials/{id}/source` and
  `/source/units/{unit_key}` set `Cache-Control: no-store` and
  `Pragma: no-cache` on success and structured `{code,message,request_id}`
  errors, use hidden 404 `material_not_found`/`source_not_found` for
  malformed/foreign/non-source/unknown-unit requests, never echo input or
  paths/filenames/URLs/logs/source bytes/locators/preserved cell ids, and bound
  cursor/limit/start/count/slice/selection values (empty EOF slice returns
  `text:""`, `eof:true`, `locator:null`; empty selections are rejected). Unit
  keys are snapshot-local deterministic ordinals `cell-{ordinal:04d}`
  (`cell-0000`…), never preserved notebook cell ids: literal `cell-0001`,
  duplicate, missing or invalid ids remain collision-free and user ids never
  reach URLs, logs, labels, locator chips or the DOM. `source_digest` is
  unit-level only (range-invariant), never a selection digest. The original
  whole notebook file (including outputs/attachments/metadata) stays in the
  content-addressed blob store, backups and course-export `blobs/` by design;
  local stripping does not exist yet, and the whole-file disclosure is shown
  before upload (`notebook_whole_file_upload` response warning; confirm before
  upload, Cancel stops) and omitted when the flag is disabled.
- **Source-selection evidence, locator v2 and retention.** `source_selection`
  is strict (`extra="forbid"`; `material_id`, `revision_id`, `unit_key`,
  `start_byte`, `end_byte` only — client quote/label/locator/digest/path is
  rejected) and is server-resolved for preview, manual `POST /api/v1/evidence`
  and chat approval send. Resolution enforces ownership, enabled format,
  current revision (`409 source_revision_stale`), unit/range UTF-8 and CRLF
  boundaries (`422 invalid_source_range`), the 65,536-byte selection cap
  (`413 evidence_too_large`; slice `count` over the cap is
  `422 invalid_source_range`), refusal/conflict typing, `validate_evidence_text`
  and bounded deterministic safe labels (`filename:line` or
  `filename#cell-NNNN`, fallback `material`, ≤300 chars). Locator schema v2
  carries `coordinate_space:"source"`, format, revision id/key, unit key/kind,
  unit-level `source_digest`, start/end byte and UTF-16 offsets, line/column
  fields and the half-open coordinate rule: lines 1-based, columns 0-based
  UTF-16 code units excluding the terminator, `line_end` the exclusive line
  after the last selected line (`line_start + 1` for one line), `column_end`
  on `line_end - 1`, `\r\n` one terminator that no range may split, and
  offsets relative to `source_units.text`. New source evidence/anchors always
  write v2; an approval binds canonical selection fields plus resolved
  quote/digest/locator and revalidates revision/range/digest/MAC at consume,
  and chat send creates the evidence row and links `sel`. v2 source-selection
  turns validate via snapshot + MAC/revision without requiring `chunk_id`
  (v1 theory passages keep their chunk validator). Retention is excerpt-only
  for the selection MAC: `excerpt` stores quote + locator v2 +
  `quote_mac`/`mac_key_version`; `reference_only` keeps the unit-level locator
  with `quote IS NULL` and **no** MAC/key version; `redacted` clears
  quote/locator/MAC/key version. Clearing applies to active stored fields only
  (backups/exports/trash snapshots/independent copies are not erased; no
  whole-system erasure claim). Legacy v1 locators (`chunk`/`extraction` space)
  are read unchanged through `LegacyLocatorAdapter` with an explicit prior
  flag, never reinterpreted as source bytes; v2 jump logic branches on version
  and uses the source helper, stale chips apply only to v2 source locators and
  there is no automatic relink.
- **Source anchors.** `POST /api/v1/materials/{id}/anchors` source kinds
  (`code_range`/`cell_range`) use strict `SourceAnchorCreateIn` (anchor kind,
  revision, unit, byte range, color, note only; client quote/payload/digest/
  MAC forbidden for owned material), are server-resolved exactly like
  evidence (no `find_quote`), store the keyed selection `quote_mac`/
  `mac_key_version` in the new `document_anchors` columns under the sealed
  `evidence:quote-mac:<version>` ring, and verify read-only fail-closed
  (active/previous ring; missing, unknown, unreadable or mismatched
  revision/unit/range/quote/payload/MAC → 409 `anchor_integrity_invalid`).
  Anchors have **no `safe_label` field or validator** (only quote text is
  validated); PATCH rejects any payload change with 422
  `anchor_payload_immutable` and updates only color/note; `AnchorOut`, list,
  get and PATCH responses never serialize the MAC columns. Legacy non-source
  anchors keep nullable MAC columns unchanged and `reanchor_material` touches
  only text/PDF anchors.
- **Notebook worker isolation and honest limits.** The notebook v4 projector
  runs strict stdlib JSON parsing in an embedded worker executed as
  `sys.executable -I -B -c NOTEBOOK_WORKER_SOURCE` (no child script path;
  packaging test) with explicit `stdin`/`stdout`/`stderr=PIPE`, `text=False`,
  scrubbed env allowlist, temp cwd, `close_fds`, `start_new_session` where
  available, no parent `preexec_fn` (unsafe in the threaded server) and
  source-bytes-only stdin. The child sets its own POSIX `RLIMIT_AS`/
  `RLIMIT_CPU` at startup where available (Linux CI tested; Windows/macOS
  rlimit enforcement is not claimed). Validation order: pre-parse file size,
  iterative depth pre-scan (`SOURCE_JSON_MAX_DEPTH`), duplicate-key/nonfinite
  rejection, top-level object + `nbformat == 4`, ≤500 cells, allowed
  `code|markdown|raw`, string/list `source` joined with `""`, per-cell and
  projected caps, deterministic character classes (NUL →
  `binary_or_undecodable`; other Cc except `\t`/`\n`/`\r`, bidi/invisible/lone
  surrogates → `unsafe_text`). Stdout is read with a bounded loop capped at
  `NOTEBOOK_WORKER_STDOUT_MAX_BYTES + 1` (derived as 2× projected cap +
  per-unit framing + protocol header, covering worst-case JSON escaping and
  non-ASCII with `ensure_ascii=False`), decoded strict UTF-8; stderr is
  bounded/discarded and never logged. Timeout, over-cap, exception and
  cancellation kill and reap the process group (`SIGKILL` + `proc.kill`
  fallback), close pipes and never persist partial units; a shared projection
  gate bounds lazy route and ingest spawns at global 2 / per-profile 1, and a
  cancelled task holds its permit until the child is killed and reaped (busy
  ingest defers to `status=pending`; busy route returns retryable 503
  `projection_busy`). Caps: code 512 KiB, notebook 16 MiB / 500 cells /
  256 KiB per cell / 1 MiB projected, 100,000 line-index entries, 500 Python
  symbols, 65,536-byte slice/selection, 200-unit pages, depth 64, wall 10 s /
  CPU 5 s / memory 256 MiB. **Honest caveat:** isolation is process-grade; the
  shared process baseline does not kernel-deny network and the worker contains
  no network/socket code. The AST symbol outline UI is trimmed per plan 118 §2
  (parse-only enrichment remains in the API/unit descriptor).
- **Whole-file blob, leak-marker scans and backup sentinel note.** Synthetic
  leak-marker tests plant output/attachment/active-HTML/remote-URL/metadata/
  `execution_count`/preserved-cell-id markers in `.ipynb` fixtures and assert
  absence from extraction, chunks, FTS/search, chat/preview, `source_units.text`,
  database dumps, course-export metadata and DOM/ARIA/storage/artifacts. The
  original blob and backup/export `blobs/` member retain the whole-file bytes,
  so the same scan intentionally finds the output marker in `blobs/` (positive
  control) while `source_units.text` and DB dumps stay marker-free; this is
  disclosed, not claimed as exclusion. Restored/backed-up units never gain
  outputs/attachments because projections are source-only. Retention/evidence
  deletion does not erase the stored original material, backups, exports,
  trash snapshots or independent copies.
- **Trash/restore and backup preservation.** Material trash snapshots include
  `source_revisions`, `source_units` (text, byte length, line starts,
  enrichment), `document_anchors` (with `quote_mac`/`mac_key_version`) and
  material/anchor-linked `study_evidence` rows (deduped with link rows);
  restore re-attaches `material_id`/`revision_id`/`anchor_id` pins without
  touching quote/locator/MAC, reinserts missing evidence, validates
  profile ownership and rejects cross-profile rows. Source-bearing snapshots
  restore as a new material (bypass content-hash dedup/merge) so anchors and
  pins are not silently lost; legacy snapshots without source tables restore
  as before with explicit accepted loss (evidence `revision_id`/`anchor_id`
  stay NULL/unresolved, old anchors absent, lazy `ensure_current_revision`
  creates a new revision, never silently re-pinning). Backups are full
  SQLite/PostgreSQL snapshots plus blobs and therefore include both new tables
  (source-only `source_units.text`) and anchor MAC columns; restored units are
  treated as untrusted and integrity-validated/lazily re-projected
  deterministically when missing or tampered. PostgreSQL source
  migration/trash/backup twins skip locally when `SA_TEST_DATABASE_URL` is
  unset (a local skip is not a pass) and CI `postgres-gated` execution is
  required evidence.

## The AI trust boundary

Model output is **untrusted input**. The rules:

- Every model call goes through the gateway in `backend/app/ai/` — no provider
  SDK calls in application code (see [ai.md](ai.md)).
- Structured outputs are pydantic-validated before use; a response that fails
  its contract is rejected, not repaired silently.
- Chat proposals are never applied directly. They are grounded against the
  turn's real context, surfaced as review cards, and applied only after the
  user approves — see the HITL proposal section of [ai.md](ai.md).
- **External-harness proposals are untrusted Class-B inputs (plan 243 H1A).**
  A binding with `study.propose` can only create pending note/card proposals
  against 1–10 owned evidence references (retention snapshotted) with a 7-day
  TTL and binding-scoped idempotency; propose-only bindings cannot call read
  tools, and no MCP tool can approve, write, infer or spend budget (the separate
  default-off `study_stage_selection` tool only stages a bounded receipt for
  native claim; see “Staged-selection receipts…” below). MCP
  proposal results stay plain-dict (`{proposal_id, kind, status, expires_at,
  approval_path}` / `{proposal_id, kind, status, expires_at, result_kind?,
  result_id?}` / `{error: code}`), pending closed-envelope contract alignment.
  Audit/log rows keep only ids/enums/lengths/digests (never title/body/evidence
  content). Proposal note tags reject over-60-char/control/bidi/surrogate items
  (not truncated); note proposals reject embedded `sa-drawing://`/`sa-image://`
  references at parsing and validate drawing blocks at approval (tampered
  content marks stale). Approval is native/session-only under `/api/v1/proposals` (CSRF,
  machine-bearer 403, anonymous 401, hidden foreign 404, no-store, fail-closed
  `503` while MCP restore recovery is not ready): it atomically claims/locks
  the proposal, serializes duplicate-card checks per profile/course and
  conditionally transitions pending before creating the native note/card and
  evidence links, never creates `FsrsState`, marks stale on
  deleted/retention-changed evidence, invalid target, revoked/expired
  `study.propose` grant or an exact normalized duplicate card in the same
  profile/course/node/kind, and binding/grant revoke, expiry, epoch bump/restore
  expire pending proposals and block approval. List responses cap previews at
  4,000 chars with truncation flags; detail/decision responses return the full
  body/front/back. Terminal proposal payloads are not purged on decision: they
  remain until the proposal/profile/course is deleted or a backup replaces the
  store, while linked evidence rows cascade with evidence deletion (accepted
  residual; no terminal purge/redaction). The `/proposals` UI renders safe inert
  previews (no Mermaid, raw HTML, remote images or clickable links) with the
  shared evidence inspector, pages lists by `next_cursor` (**Load more**),
  renders complete detail/front/back in bounded scroll containers before
  approval, and scrubs proposal list/detail evidence caches fail-closed
  (cancelling/invalidating queries) on retention downgrade or unconfirmed truth
  so offline or remounted views cannot serve cleared quotes/locators.
  `study.stage` staged-selection receipts are implemented under plan 243 H1B
  (default-off shared flag, volatile app-memory payload, authenticated
  product-local loopback forwarding, native `/selections` claim/consume/discard
  and content-free audit; see the dedicated section below), and no remote
  MCP/OAuth/DPoP/Cloudflare/Desktop support is added.
- Externally fetched content (URL imports, discovery results, RSS/YouTube
  metadata) is untrusted too: HTML is stripped, URLs are http(s)-validated, and
  fetched pages are converted to markdown, never executed.
- **Selection-only/fresh and Find-theory turns suppress implicit retrieval,
  tools, embeddings, notes/registry/structure/exercise/quiz context and
  proposals**; evidence/passages are rendered only inside W1 untrusted-data
  markers with canonical `<`→`\u003c` escaping (and Cc/Cs/Cf/bidi stripping),
  JSON-escaped headers and byte-length prefixes, fixed server rules, numbered
  passages once, and citation validation/warnings for out-of-range or
  zero-passage `[n]`. The same shared canonical escaping applies to non-isolated
  continue/approval evidence, historical evidence in the window, legacy
  evidence blocks, numbered retrieval sources, notes and attached mentions.
  Isolated turns force `citations_in_range` and (with passages)
  `citation_if_context` constraints even when a custom `chat.answer` skill
  disables them, and material excerpts validate chunk/extraction/course
  ownership and quote/verification consistency before persistence. Persona
  overlays never re-enable tools (`bound_tool_keys=frozenset()`,
  `native_tools=False`, executor skipped).
- **Sanitizer and target-validation parity (plan 116).** Assembled exercise
  context blocks pass through the same `sanitize_untrusted_prompt_text` seam as
  notes and registry sources; marker-run neutralization covers contiguous and
  whitespace/Cf-separated runs of three or more `<`/`>` markers after Cf
  stripping, while `escape_prompt_angles` escapes every `<`. The frontend
  selection label sanitizer mirrors NFKC/Cf stripping and separated-angle
  neutralization. `validate_evidence_targets` normalizes malformed UUIDs and
  rejects foreign, missing or malformed material, note and anchor targets with
  hidden `EvidenceNotFound` (no target echo); `create_material_excerpt_evidence`
  calls it and retains the course ownership check. Foreign or malformed
  `evidence_ids` on a non-approval send map to hidden 404
  `evidence_not_found` with no message/job created; preview foreign/malformed
  ids keep the hidden 404. Approval-bound sends reject invalid targets earlier
  as 409/422, so future server-resolved writers accepting note or anchor
  targets must call the same validator before persisting evidence rows.
- The chat's math calculator runs deterministic SymPy evaluation with guards,
  not arbitrary code execution; grading never trusts the model's verdict (see
  [math-verification.md](math-verification.md)).

## Data and storage guards

- SQL is parameterized (SQLAlchemy core/ORM) — no string-built queries.
- Blob ids are validated against a strict sha256 pattern before serving;
  originals are content-addressed and never modified.
- The data directory (`~/.local/share/StudyAssistant/` by default) holds the
  SQLite database (`study.sqlite3`, desktop/tests), blobs, cache, thumbnails
  and backups; `SA_DATA_DIR` and the working-directory setting relocate it.
  Web mode runs PostgreSQL 16 (`neuronection_study`) instead — see
  [architecture.md](architecture.md).

## Browser storage (offline audio and local insights)

Both browser stores are scoped by the resolved `(user, profile)` identity and
treat a shared browser/device as hostile between profiles.

| Surface | Risk | Control |
|---|---|---|
| Offline audio Cache Storage | another user/profile replays cached audio | cache name `sa-audio-offline-v1:<scope>` where the scope is `u:<user-id>:p:<profile-id>`; downloads go through `apiFetch` (profile header/CSRF) and `cache.put`, never `cache.add`; logout, 401/`UNAUTHENTICATED_EVENT` and account deletion purge the scoped namespace; profile switch keeps explicit downloads but releases in-memory object URLs |
| `sa-audio-state:<scope>` | a stale title/position leaks across scopes | only read after the scope resolves; written per scope; removed on logout/session loss; `stop()` removes the current scope's entry |
| legacy `sa-audio-offline-v1` cache and unscoped `sa-audio-state` key | unscoped pre-hardening bytes/state | deleted on first boot, never adopted (a shared bucket cannot prove ownership) |
| activation counters | content/PII in props or a cross-profile read | closed `ActivationEvent`/`ActivationStep`/`ActivationSurface` vocabularies and a bounded numeric `value`; unknown or extra keys and out-of-vocabulary values are 422; profile-scoped queries/export/clear; per-scope `sa-first-event.<scope>.<event>` keys removed with the API clear; deployment-aware disclosure (device vs instance) and no third-party client |

Audio cache and player state are deleted on logout/session loss only — never
on a profile switch, where the previous profile's explicit downloads stay
available. Cleanup failures never block logout; they surface in Settings →
Developer's audio-cache diagnostics.

Security review (2026-11-12): the cache/session tests cover
logout, failed refresh (401/`UNAUTHENTICATED_EVENT`), account deletion, a
profile switch that keeps downloads, a second user/profile that cannot read
the first scope's bytes, stale boot state before scope resolution, `stop()`
object-URL revocation and the legacy cache/state deletion; the activation tests
cover unknown/extra props, out-of-vocabulary step/surface, numeric bounds,
profile-scoped export/clear and client first-event key cleanup. No durable
data (blobs, database rows) is deleted by either change.

## Selection composer, evidence UI and manual flows (plan 115 S1 W3-FE)

- **Draft selection/question and approval tokens stay in memory only.** The
  composer keeps draft selection/question in component/preview state and the
  approval token in component hook refs; the provider's transient selection-send
  retry record (max 4 records, absolute ≤300 s TTL that retry never extends, the
  only place an exact retry payload/token/`client_operation_id` survives a
  request failure) and the in-memory current-operation selection store for the
  active selection text are the other memory-only holders. None of this enters
  URLs, queries, localStorage/sessionStorage, React Query caches (saved server
  messages/evidence remain legitimate query data), analytics, console logs,
  hidden DOM attributes, ARIA/title/live regions or `window.title`. The token is
  never rendered in the DOM, and target/preview invalidation aborts or bumps the
  attempt sequence and rechecks captured target/echo identity before installing
  a preview or lazy session. A sending record is not pruned at TTL mid-flight;
  after the attempt settles an expired record becomes `approval_expired`, and
  the composer clears its local retry approval when provider metadata expires or
  disappears. Capacity rejects new sends instead of evicting a sending record;
  re-preview, passage removal/restore, bound edits and manual fallback abandon
  with the may-have-saved warning; retryable close/backdrop/Escape warn and keep
  the record for explicit Retry/Abandon; records are cleared on success,
  definitive error, Abandon, expiry (after settlement), logout/profile change
  and never persisted or put in the chat store (`pendingTurns` carries only
  job/message ids and timestamps, expired in the provider even when the panel is
  closed, resetting the provider live stream for the current session). The
  transport keeps no selection payload/token in a closure; a busy stream returns
  a deterministic busy outcome without queuing stale intent for a later chat
  send, and unmounted-composer notices surface busy/capacity results. Profile/
  logout cleanup clears provider records/notices, legacy `pendingSend`/
  `viewerAsks`/`selectionAsks`, transport intent/attachments, selection store
  state and open composer approvals.
- **Manual flows use plain promise state** (no mutation cache). Evidence
  excerpts/labels/citations render as plain text; answer and print markdown keep
  the sanitized renderer with `SafeMarkdownImage` so external images render
  inert, and source-quote markdown escapes quote/title markup and encodes the
  material id. Keyboard selection uses the rendered-block plain-text projection
  (not raw markdown) with its read-only textarea cleared on close. Evidence
  excerpts, labels and citations are untrusted input; Copy reference copies only
  the honest safe label/title (+ extraction version for selection references) on
  explicit user action, never selection text, and announces failure when the
  clipboard is unavailable or rejects. The service worker cache allowlist covers
  only the static shell and `/assets/` bundles (and skips `/api/` and `/ws`), so
  no API/evidence responses or arbitrary same-origin routes enter the cache.
  `exportSessionMarkdown` exports only public saved fields.
- **Save-sheet retention controls and note/card provenance UI.** Save-sheet
  evidence UI consumes the W3-OPS endpoints only through
  `updateEvidenceRetention` and `getNoteEvidence`/`getCardEvidence` wrappers
  that inherit profile/CSRF headers, send the retention body only (optional
  crypto `client_operation_id` reused only for retryable exact retries), accept
  an optional `AbortSignal`, and normalize structured/legacy errors to codes +
  request ids (`retention_upgrade_forbidden`, `operation_conflict`,
  `operation_unavailable`, `evidence_unavailable`, `unauthorized`, `forbidden`,
  `payload_too_large`, hidden 404s). The inspector exposes explicit downgrade
  actions only (`Keep as reference only` and `Redact source` for excerpt,
  `Redact source` for reference-only; upgrades are never offered), behind a
  focus-trapped `alertdialog` with target-specific copy: reference-only clears
  the stored quote, quote MAC and verification data while keeping the source
  label, locator and target links; redacted additionally clears the locator
  while keeping label/target links; both state that backups, exports, trash
  snapshots, independent copies, OS screenshots/recording and clipboard capture
  are not erased or prevented. The redacted retention help copy also states
  that neither the quote nor the locator is stored. Controls use plain local
  state/promises (no React Query mutation cache), disable while pending, show a
  localized error + request id + Retry with no fake success, and replace the
  displayed evidence immediately with the returned masked shape (hiding excerpt
  controls and announcing via a polite live region); definitive
  `retention_upgrade_forbidden` is not blindly retried with the same operation
  id but offers a Refresh evidence action (`GET /evidence/{id}`). A mounted and
  request-generation guard aborts the PATCH on unmount and ignores late
  state/parent callbacks. On a confirmed server response (including a late
  resolution after unmount) the shared cache helper cancels in-flight
  evidence/link queries, writes the masked row into `['evidence', id]`,
  rewrites matching links in `['note-evidence']`, `['card-evidence']` and
  `['chat-messages']` caches by evidence id, and invalidates those link families
  so remounts or offline views cannot serve the cleared quote/locator or stale
  full quote. Aborted or ambiguous (network/server/`evidence_unavailable`)
  PATCH outcomes independently fetch server truth via `GET /evidence/{id}`
  without the component abort controller; a successful truth fetch runs the
  same masked cache sync even after unmount, and if truth cannot be confirmed
  the client fails closed by removing `['evidence', id]` and purging matching
  links from the note/card/chat caches (preserving unrelated transcript fields)
  so an offline remount cannot render the old quote/locator/full quote before
  the next online fetch. Transcript chip overrides reconcile against incoming
  rows by retention rank so a local override cannot shadow a fresher downgrade
  from another surface. The operation id and quote never enter URLs, storage,
  logs or ARIA, and transcript chips share the updated row. Note/card provenance
  chips/inspector
  use id-scoped server-state React Query keys (`['note-evidence', id]`,
  `['card-evidence', id]`; no draft content), the shared inspector with Make
  card hidden (copy reference only), returned quote preview/truncation/masking,
  full quote only through `GET /evidence/{id}`, no MAC fields, a loading
  placeholder, hidden empty and hidden-404 fallbacks, cached masked rendering
  on failed background refetch, and a discreet non-404 retry with no raw
  detail; quote/link and card-creation actions invalidate the matching
  provenance query and only the current review card is fetched.
- **Fail-closed save-sheet/provenance hardening (plan 116).** The independent
  truth `GET /evidence/{id}` uses a 10 s timeout owned by the request (the
  timer is cleared only in `finally` after settlement and deliberately not tied
  to component unmount, so a hung truth fetch still times out and purges caches
  after unmount); refresh `GET` failures, timeouts and mounted aborts fail
  closed rather than returning early. Frontend retention rank direction is
  explicit (`excerpt=0, reference_only=1, redacted=2`): truth is confirmed only
  when it matches the evidence id and its rank is at least the requested
  target rank; only then are caches/state synced. Older/lower-rank or
  unconfirmed truth fails closed. Fail-closed purge registers a per-QueryClient
  sanitized override (`failClosedEvidence` strips quote, truncation/bytes,
  locator and verification state) before cancelling/purging caches, and note,
  card and chat-message refetch sanitizers apply it to raw, `{links}`,
  message-array and `{pages}` caches; successful confirmed sync clears the
  override. `EvidenceChips` keeps the active dialog mounted over a sanitized
  retained snapshot even when the link list becomes empty (single-link path),
  showing a persistent inline `role="alert"` with localized errors and Retry
  and restoring focus; `ProvenanceBody` shows the unavailable+Retry state for
  non-hidden 404 errors even with empty links while hidden 404 stays empty. No
  raw server detail/message, `client_operation_id`, quote or locator appears in
  DOM/ARIA; only the request id may appear in the existing details disclosure.
  Legacy void return props were removed from the selection/quote handlers and
  callers typecheck.
- **Full-quote query defense and selection binding (plan 117).** The
  `['evidence', id]` full-quote queryFn applies the shared per-QueryClient
  fail-closed override sanitizer (`sanitizeFailClosedEvidence`) after
  `getEvidence`, so mounted and late/refetched responses strip quote,
  truncation/bytes, locator and verification state for an overridden id while
  preserving unrelated rows; overrides stay rank- and QueryClient-isolated.
  Recorded minor defense-in-depth residual: the queryFn does not itself reject
  a response whose `data.id` differs from the requested `evidence.id` (an
  override still applies only to its own id). Root/unassigned fresh sessions
  bind the canonical course-root node only after course and node-target checks,
  pending anchors are cleared/invalidated if the tree resolves to a non-root
  child, an empty tree keeps send disabled, continue-mode echoes bind the active
  metadata node, and superseded/aborted previews never mutate newer state.
  Standalone `run_backend.py` requires a non-empty contained `E2E_RUN_DIR` under
  the temp root and validates lexical then realpath containment of data/config/
  env/DB paths before reading them (escaped or symlinked targets rejected).
- **Out of app control / remaining limits:** OS screenshots/recording, clipboard
  managers and device-level capture are outside the application's control; this
  layer does not claim to prevent them. Retention clearing applies to active
  stored fields only: backups, exports, trash snapshots and independent copies
  are not erased. The `operation_ledger` active-store expiry/purge is
  implemented by the plan 116 sweep (see “Operation ledger active-store
  retention”); remote MCP/OAuth/DPoP and Cloudflare edge adoption remain
  deferred behind `B-REMOTE-MCP` and plans 235/240, Study local MCP H0/H1A
  proposals and H1B stage selection are implemented locally with stage
  default-off, and no hosted/remote/Desktop trust is claimed.

## Staged-selection receipts, volatile store and local IPC (plan 243 H1B)

- **Single source flag and boot snapshot.** `instance_settings.mcp_stage_enabled`
  (`"0"`/`"1"`, seeded once from `SA_MCP_STAGE_ENABLED` only when absent,
  default-off) is authoritative. The app snapshots `(value, updated_at,
  generation)` at boot; `mcp_stage_enabled_generation` increments only through
  the migration trigger set when the key's actual value changes (SQLite
  `trg_mcp_stage_enabled_ins`/`trg_mcp_stage_enabled_upd`; PostgreSQL
  `trg_mcp_stage_enabled` + function-side INSERT/UPDATE guard). Any live SQL
  value/insert/update change bumps generation and fails closed until restart;
  there is no lazy live toggle and no off→on resurrection. Missing/corrupt
  generation or a missing trigger set fails closed/repairs via the idempotent
  migration seed. Effective flag = live row equals boot snapshot and value
  `"1"`. Restore upserts the row off immediately after post-swap migrations and
  in every post-swap failure path (inserting `"0"` when absent), refreshes the
  canonical UTC tuple and calls the snapshot setter so descriptor/claim routes
  report disabled without restart; boot/epoch restore-marker handling also
  forces the row off. No admin HTTP settings route/admin UI is added; owner-only
  ops/SQL runbook requires stopping the app, setting the row + `updated_at`,
  reading the post-trigger generation and restarting. Downgrade sets the row
  off (inserting absent-row `"0"`), drops the defined trigger set/function and
  deletes the generation row before dropping new schema; re-upgrade stays off.
- **Authz and route classes.** Native `/api/v1/staged-selections*` routes are
  session-only (CSRF on POST, machine/mixed bearer 403, anonymous 401, active
  profile ownership, foreign/unknown/malformed hidden 404, no-store success and
  errors, 4 KiB pre-parse cap, fail-closed 503). The product-local
  `POST /api/v1/local/mcp-stage` route is always mounted/extracted as exact
  `machine`; an outer pre-auth middleware returns hidden 404/403 on
  server/web/unavailable topology before auth-kit (never 401), accepts only
  loopback peer/Host, and requires the same-connection discovery capability/HMAC
  handshake before the binding bearer token is sent. Binding profile/scope/
  grant/epoch/revocation and the boot-snapshot flag are rechecked; no request
  selects profile/user/tenant; cookies/mixed credentials are refused; 413
  envelope cap is enforced pre-parse; `ProfileBindingMiddleware` skips machine
  routes. `study_stage_selection` is registered only through the child's
  forwarding wrapper; direct child `execute_tool`/`execute_bound_tool` rejects
  it before DB/audit and the app writes exactly one `mcp_audit` row with
  `created_via=local_ipc` (ids/enums/lengths/keyed digests only; unknown args
  are never inspected or hashed). Target hints are validated hidden-404 and
  displayed display-only; the preview is inert plain text (no HTML/links/images
  executed), with no model call, note/card/evidence/FSRS write or course-content
  read at stage time.
- **Discovery/platform/host matrix.** The 0600 per-boot discovery file (0700
  per-user runtime dir derived from resolved `SA_DATA_DIR` + uid, ignoring
  `XDG_RUNTIME_DIR`, outside data dir/backups) carries a per-boot random
  capability (never the binding token) used for a canonical-JSON HMAC server
  proof + client proof with bounded single-use nonces (30 s TTL/replay window,
  capped cache, no unauthenticated TCP discovery, no Authorization retry on a
  new connection). Linux validates `/proc/<pid>/stat` start-time and
  `/proc/<pid>/exe`; macOS uses the explicit capability/HMAC/loopback fallback
  without process-identity validation (documented residual); Windows v1 is
  unsupported (no discovery written; `stage_unavailable`). Discovery is written
  only for exact bound hosts `127.0.0.1`/`::1`; `SA_HOST=localhost`, `0.0.0.0`,
  `::` or LAN addresses write none and return hidden/`stage_unavailable`;
  browser mode uses the actual loopback bind host. Same-OS-user is the trust
  boundary; stale discovery/port reuse/replacement listener cannot obtain the
  bearer token; stale files are cleaned only with correct uid/mode and
  dead/mismatched boot id.
- **Payload and backup exclusion.** Selection payload lives only in the app
  process's volatile `StageSelectionStore` (10-minute draft TTL even when
  claimed, 24 h DB tombstone, per-binding 10/min and global/per-profile/byte
  caps, redacted repr, keyed/versioned claim nonce/session hashes; local-boot
  open-desktop identity is `HMAC(local_boot:<user_id>:<app_boot_id>)` with
  explicit OS-user trust, changed by restart). Durable `context_receipts` holds
  only ids/enums/byte size/timestamps/keyed MACs/hashes/retention — no payload
  or content digest; request MACs reuse the sealed evidence key ring. Payloads
  are cleared on terminal consume/discard, lazy expiry, binding revoke/expiry,
  epoch/restore, logout/logout-all, per-session revoke, revoke-others, user
  invalidation, profile delete and flag-off; sweep/restore/boot tests scan
  SQLite/WAL/SHM, backups, data-dir files, logs and PG-gated `pg_dump` for
  synthetic selection markers while payload never enters those sinks. Backups
  can retain non-content receipt metadata until restore purge/replacement; no
  payload erasure from swap/core dumps is claimed (core dumps remain disabled
  best-effort only). The refresh-only logout 401 residual leaves a still-live
  session/payload claimable until TTL/logout; all actual revocation paths purge
  immediately.
- **Restore/boot/audit.** Restore deletes receipts, clears the volatile store
  before swap and on failure paths, forces the flag off and records one
  content-free `audit_events` row (`action=mcp.stage.restore_reset`,
  `actor=system`, `resource=mcp_stage_enabled`, `outcome=ok`, string details
  `reason`/`receipts_deleted`/`payloads_cleared` computed independently from
  actual pre-mutation receipts/store state). Restore commits the mutation then
  records best-effort audit; boot/epoch uses a savepoint so audit failure rolls
  back only the audit row while the outer reset commits. Audit-sink failure
  never masks the restore error or leaves the flag enabled. Child startup on a
  restore-marker/epoch mismatch or `row is None` with surviving artifacts raises
  `McpEpochNotReady` before any mutation/epoch/marker/flag write and
  `run_mcp_stdio` exits `epoch_unavailable` (read/propose and stage unavailable
  until the app boots/resets). Sentinels and actual-state audit tests cover
  SQLite and PG-gated twins; PostgreSQL local skips are not a pass.

## Network surface & access roots

- **Bind:** the API binds `127.0.0.1` (`SA_HOST` overrides); desktop mode
  (`pnpm app`) additionally listens on a random loopback port.
- **Filesystem browsing (`GET /api/v1/fs/dirs`) is confined to granted
  roots:** the data dir and the user's home always, plus
  anything listed in `SA_FS_ROOTS` (comma-separated). Resolve first, then
  check — paths outside every root ⇒ 403, symlinked targets resolve before
  the check, and the returned `parent` never points outside the roots.
  There is deliberately **no HTTP grant endpoint** (a grant-all endpoint
  would itself need authentication); extra roots are configured via
  `SA_FS_ROOTS`, and a grant UI is still pending the family auth rollout.
- **WebSocket (`/ws`) verifies `Origin` and the session** (identity-auth
  §10): same-origin or an explicit `SA_CORS_ORIGINS` entry, otherwise the
  handshake is refused before accept (cross-site WebSocket hijack); then
  the access cookie must verify through the same path as the HTTP
  middleware (see `backend/app/api/ws.py`) —
  requests **without** an Origin (non-browser clients) pass the origin
  check but still need a valid session cookie. Known gap: bus topics are
  authenticated but not owner-scoped per subscriber.
- **CORS is explicit and deny-by-default:** no
  `Access-Control-Allow-*` headers are emitted unless `SA_CORS_ORIGINS`
  (comma-separated) lists the origin. The SPA is same-origin in every
  shipped mode (vite dev proxies `/api` and `/ws`), so the default (empty)
  needs no CORS at all.
- **Desktop file endpoints (`/api/v1/desktop/*`) mount only when
  `SA_IDENTITY_MODE=desktop`** — set automatically by the pywebview
  entrypoint. Web/server mode does not route them at all (in addition to
  the `state.desktop_files` guard).

## Test isolation

- Network is blocked for the whole backend suite (`socket.connect` is replaced
  with a raising function); HTTP must be injected as a mock transport.
- The keyring is in-memory (above), and each test gets an isolated data
  directory via `tmp_path` fixtures. See [testing.md](testing.md).

## Checklist for a security-relevant change

- [ ] No secret written to a file, env var, log line or DB column.
- [ ] New model calls go through the gateway and validate their output.
- [ ] New external fetches validate scheme/host and strip markup.
- [ ] Tests still never touch the real keyring or the network.
- [ ] Docs updated in the same commit (`docs/STATUS.md` + this page if the
      model changed).
