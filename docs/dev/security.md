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
   (Settings → AI Configuration must still show its `••••` mask), the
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
    proof. Study's
    `ai.tasks` scopes are `system` only, so there is no user-scope exception.
    The web-search provider routes (`/tools/web-search`) and the user-safe
    effective reads/summaries/usage/preset reads stay un-gated; the admin
    route manifest is the authority for the mapping.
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
  (`/api/v1/ai/*`, `/api/v1/chat/*`) ride AI, other `/api/` paths ride
  DEFAULT, and per-IP identity trusts only rightmost
  `SA_TRUSTED_PROXY_COUNT` hops of `X-Forwarded-For`. Responses carry the
  family baseline (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  CSP with `frame-ancestors 'none'`) from `nx_auth.headers` — web CSP
  strict, the desktop shell document (valid per-boot `?shell=` token)
  gets the `'unsafe-eval'` variant for the pywebview bridge. Pinned by
  `tests/test_rate_limit.py` + `tests/test_security_headers.py`
  (§18.19–22).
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

- Desktop binds `127.0.0.1` on a random port and every request carries the
  per-boot `X-Shell-Token`; the Docker stack runs `SA_HOST=0.0.0.0` behind
  nginx and terminates there. The shipped `nginx.conf` is HTTP-only
  (loopback/VPN/dev); internet-facing deployments use `nginx-TLS.conf`
  (certbot ACME + HSTS) and declare `SA_PUBLIC_URL=https://…` — cookie
  `Secure` derives from the public scheme (never a static true).
- **Every `/api/` route requires a session** (family `SessionAuthMiddleware`,
  deny-by-default 401) except the explicitly exempt auth/health/docs/shell
  prefixes; `/ws` requires the `Origin` gate and a valid access cookie.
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
  homes (`/settings?tab=users`, `/settings?tab=ai`) exactly — a bare
  `/settings` would lose the tab. The test also pins the Users and AI tabs as
  admin-only in `SettingsPage.tsx`.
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
  `preview_rate_limited`. There is no approval table, no DB/backup/log/URL
  exposure (sentinel-tested), and no durability or erasure claim for memory.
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
- **Keyed verification.** Request-payload digests use the sealed
  `evidence:request-mac:v1` key and quote verification uses the dedicated
  sealed `evidence:quote-mac:v1` key (`quote_mac`/`mac_key_version` on
  `study_evidence`, hidden from API responses). Secret-store/key-version
  failures fail closed as 503 `evidence_unavailable`; keys never enter the
  DB or backups. Key creation distinguishes a missing slot (generate) from a
  stored-but-unreadable value (fail closed without overwriting). Preview
  ensures the quote key is loadable before issuing a token and send ensures
  it before consuming; remote providers require a readable credential at
  chain resolution (`provider_unavailable` at preview/send/job), while
  explicitly local/keyless providers may resolve without one.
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
  `study_evidence` rows referenced by their link rows (including `quote` and
  `quote_mac` in `deleted_items.payload`, bounded to the 7-day trash TTL and
  cascade-deleted with the profile); restore reuses a same-profile row,
  reinserts a missing row with its original id/fields, validates link
  references, rejects cross-profile snapshot or existing-id mismatches, and
  keeps legacy snapshots without embedded rows working. The bounded,
  deterministic, profile-scoped orphan sweep (`purge_orphan_evidence`, 500-row
  batches, caller-owned transaction, no content logs) protects every evidence
  id referenced by active unexpired trash snapshots — both embedded
  `evidence_rows` and legacy link-table rows — with profile-checked, bounded,
  malformed-safe payload scanning; purge/expiry releases protection. It locks
  candidate rows (`FOR UPDATE` on PostgreSQL; SQLite write-lock serialization),
  re-checks the registered `NOT EXISTS` predicate under lock, and link writes
  lock the evidence rows (`FOR KEY SHARE` on PostgreSQL; SQLite write
  serialization), so a concurrent committed link is seen and skipped while a
  link arriving after the lock waits and fails FK cleanly instead of a
  cascade-deleted link. One registered link-table list
  (`EVIDENCE_LINK_TABLES`) drives reference checks; a future link table also
  needs a migration with a profile-scoped composite CASCADE FK and trash
  `_spec`/`_TABLE_REGISTRY` snapshot coverage. The sweep runs on the periodic
  scan-scheduler maintenance seam started with the app lifespan (disable by
  omitting the callback); sweep failures log only a fixed
  `evidence_sweep_failed error_type=<class>` warning, never ids/payload/DB
  text. `DELETE /api/v1/evidence/{id}` is owner-only under
  session/profile/CSRF: malformed/foreign/unknown ids return a hidden 404
  `evidence_not_found`, errors and 204 success are `Cache-Control: no-store`,
  and DB cascades remove typed links across registered/future cascade-FK
  tables. Deletion removes the stored row and its links only: independent
  copies in chat markdown, note/card text, exports, backups, unexpired
  in-memory preview approvals, and existing `deleted_items` snapshots are not
  erased — a later restore of a trashed owner can reinsert the embedded
  evidence row. `operation_ledger` rows also remain after delete/sweep, so an
  old create `client_operation_id` replay returns 409 conflict
  (`idempotent evidence result is missing`), never a false success; the ledger
  purge window is a follow-up. No content is logged.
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
  exports, backups, existing trash snapshots, approvals and
  `operation_ledger` rows are not erased, so no whole-system erasure is
  claimed. Retention updates and note/card creates accept optional
  `client_operation_id` and record keyed HMAC-SHA256 request MACs under
  `evidence:request-mac:v1` in `operation_ledger` (`evidence.retention.update`,
  `note.create`, `card.create`) with the canonical request payload (ordered
  `evidence_ids` and all create fields included), key version, result
  kind/id, savepoint unique-race rollback and fresh re-read; exact replays
  return the current owned resource only when the MAC matches, changed
  request bytes return 409 `operation_conflict`, wrong result kind/missing
  results/cross-profile results return 409 `operation_unavailable`, legacy
  callers without an operation id write no ledger row, and unavailable key
  storage/unknown versions fail closed 503 `evidence_unavailable`.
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

## The AI trust boundary

Model output is **untrusted input**. The rules:

- Every model call goes through the gateway in `backend/app/ai/` — no provider
  SDK calls in application code (see [ai.md](ai.md)).
- Structured outputs are pydantic-validated before use; a response that fails
  its contract is rejected, not repaired silently.
- Chat proposals are never applied directly. They are grounded against the
  turn's real context, surfaced as review cards, and applied only after the
  user approves — see the HITL proposal section of [ai.md](ai.md).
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
- **Out of app control / remaining limits:** OS screenshots/recording, clipboard
  managers and device-level capture are outside the application's control; this
  layer does not claim to prevent them. Retention clearing applies to active
  stored fields only: backups, exports, trash snapshots and independent copies
  are not erased. The `operation_ledger` purge window and remote MCP remain
  open follow-ups.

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
