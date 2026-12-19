# Security Policy

## Reporting a vulnerability

Please report security issues privately rather than opening a public issue:

- **Email**: constliakos@gmail.com (put "study-assistant security" in the subject), or
- **GitHub Security Advisory**: use "Report a vulnerability" on the
  [Security tab](https://github.com/neuronection/study-assistant/security/advisories/new).

Include a description, the affected version (`python -m studyassistant` prints
it; also in Settings → About), and reproduction steps. You will get an
acknowledgement within a few days and a fix timeline once the issue is
triaged. Fixes land as patch releases; reporters are credited in the release
notes unless they prefer otherwise.

## Scope

Study Assistant is a **dual-mode product** (family identity class D): a
local-first desktop app (`python -m studyassistant app`) and a self-hosted
web/server deployment (`docker/`, `python -m studyassistant web`). The
supported security scope is:

- the FastAPI backend and its API (loopback + boot-bound HttpOnly shell and
  desktop CSP marker cookies on desktop; nginx-fronted in the Docker stacks), including the family
  identity surface — accounts, sessions, profiles, admin user management
  (`/api/v1/auth/*`, `/api/v1/me/*`, `/api/v1/admin/*`),
- the datastore: SQLite (`study.sqlite3`) on desktop/tests, PostgreSQL 16
  (`neuronection_study`) in web mode, the blob store, and backup archives
  (in-app `backups/`, `pg_dump` sidecar, `scripts/backup.sh` archives),
- the OS keyring integration (AI/search/MCP API keys are stored via the
  system keyring, never in files, environment blocks, or the database),
- the desktop shell (pywebview/WebKitGTK) and the served SPA,
- the deployment configurations (`docker/`, nginx configs, CI pipelines),
- the AI provider integrations (keys are sent only to the provider base URLs
  you configure).

Out of scope by design: multi-tenancy (there are no tenants — isolation is
`user → profile`, see the threat model below) and any exposure the operator
adds beyond what the shipped configs describe (reverse-proxy chains not
matching `SA_TRUSTED_PROXY_COUNT`, plain-HTTP internet exposure, and so on).

## Family baseline (enforced in CI where possible)

- Secrets never committed; `.env` gitignored; `.env.example` value-free.
- API keys: OS keyring — never in code, env files of clients, or logs. (The
  family baseline's "DB-config via admin UI" web alternative is **not**
  implemented in study — both modes use the keyring; see known gaps.)
- AI model output is untrusted input: schema-validated, allowlisted tools.
- Evidence selection approvals (plan 115 S1 W2) are volatile per-process
  in-memory tokens (hash only, 300 s TTL + tombstone purged by a bounded
  lifespan sweeper and every store operation, no DB/backup/log/URL exposure);
  multi-worker deployments set `SA_EVIDENCE_APPROVAL_STORE=disabled`, and
  restore, profile deletion, logout/logout-all, user/account deletion and
  admin/user token invalidation clear the relevant entries; POSIX core dumps
  are disabled best-effort (swap/OS capture remains an operator concern).
  Selection-only/fresh and Find-theory turns suppress implicit retrieval,
  tools, embeddings and proposals, and render evidence in escaped
  untrusted-data markers with fixed rules and citation validation; the same
  canonical escaping covers legacy/continue evidence, history evidence,
  numbered sources, notes and mentions. Remote provider credentials and MAC
  keys fail closed before issuing/consuming approvals, and the resolved
  provider chain is pinned into the job model call.
- CSP single-sourced in the serving config; no external origins.
- Dependencies: Dependabot + pip-audit; lockfiles committed.

## Threat model

The family identity & auth standard (identity-auth §20) defines these
surfaces; this table is the single source of truth for study's answers and
is linked from [docs/dev/security.md](docs/dev/security.md).

| Surface | Answers for this repo |
|---|---|
| Auth surface | Unauthenticated: `POST /api/v1/auth/register` (403 when `SA_REGISTRATION_ENABLED=false`). On a server, a fresh instance refuses **tokenless remote** registration: the first claim needs an expiring `SA_SETUP_TOKEN` (`X-Setup-Token`, with the mandatory `SA_SETUP_TOKEN_EXPIRES_AT`) or a loopback caller. A token without an expiry fails closed. After one user exists the window closes (`SA_REGISTRATION_CLOSED_AFTER_SETUP`, default true). The public instance config exposes `registration_open` plus a typed `registration_closed` reason so the SPA hides the sign-up link. `/login`, `/refresh` (exact route; needs a valid refresh cookie or Bearer refresh — access/session cookies are never refresh authority; server/web validates `Origin` against the configured `SA_PUBLIC_URL`/`SA_APP_URL` base origin and is not loopback-bound, desktop uses the loopback origin; accepts empty/non-JSON bodies), `/demo` (404 unless `demo_mode=true`), `/shell/exchange` (exact loopback one-time-code shell re-arm; sets shell/marker only), `/desktop/exchange` (mounted only in desktop; open desktop accepts a loopback JSON `{code}` one-time code from the pywebview js_api bridge, while server/web and authenticated desktop answer 404 before any cookie/credential/CSRF check; open desktop with a valid session/refresh cookie answers 403 and clears stale/invalid auth cookies); browser/dev entrypoints (`pnpm webapp`, `pnpm dev`, `studyassistant web`) initialize fresh profiles in authenticated desktop login/register mode and refuse an existing open desktop profile (or explicit fresh `SA_AUTH_MODE=open`) during a read-only preflight before migrations, startup seeds, boot maintenance or any file/DB write (no pywebview bridge; open the desktop app to enable login or reset a fresh loginable profile); plus public `/api/v1/health`, `/api/docs`, `/api/v1/shell/rendered`, `/api/v1/instance/config`, and the static SPA. Everything else under `/api/` is classified by the closed route-class table (`session`/`management`/`machine`/`public`/`bootstrap`): session/management require a cookie session (401 JSON) with CSRF on unsafe cookie-authenticated requests; machine routes accept only verified local MCP binding tokens and reject browser cookies/session JWTs; navigation-served owner-scoped `/api/v1/blobs` and `/api/v1/personas/media/` GETs are session-authenticated and shell-exempt; `/ws` requires the `Origin` gate **and** a valid access cookie. Rate limits: in-process sliding windows — 10/min per IP on register/login/refresh, 30/min per email on register/login (429 + `Retry-After`; ceilings are code defaults in `AuthConfig`, per-IP identity from the rightmost trusted proxy hop via `SA_TRUSTED_PROXY_COUNT`, default 0). Lockout: 5 consecutive failures ⇒ 423 for 15 min (`SA_AUTH_LOCKOUT_THRESHOLD` / `SA_AUTH_LOCKOUT_MINUTES`), generic `Invalid email or password`, dummy-hash verify against timing enumeration. Passwords ≥ 10 chars, bcrypt. |
| Instance mode | `auth_mode` / `demo_mode` are rows in `instance_settings` — DB is authoritative, read per request, unknown value fails closed to `authenticated`. `SA_AUTH_MODE` / `SA_DEMO_MODE` are consumed **only** when initializing an empty DB (first boot); later env flips are ignored with a warning. Runtime changes: `PATCH /api/v1/admin/instance` only (admin + current password re-verification, §4.5 transitions, audited `admin.instance_transition`) — `open → authenticated` sets credentials for the implicit owner; `authenticated → open` is refused on server entrypoints, needs explicit confirmation + the current password, is refused while other user rows exist, and revokes every session (+ `token_version` bump). `demo_mode` has **no** runtime API. A copied/restored DB keeps its mode, users, and settings (a restored authenticated backup stays authenticated — test kit §18.6); token keys are not in the DB, so a bare DB copy cannot mint tokens. The production container aborts if started with `SA_DEMO_MODE=true` unless `SA_APP_ENV=demo` (`docker/entrypoint.sh`). |
| Session storage | Cookies, per-app prefixed (kit 0.7): `sa_access` (`__Host-sa_access` when `SA_COOKIE_SECURE=true`, i.e. TLS), `sa_refresh` (Path `/api/v1/auth`), `sa_csrf` (JS-readable). Cookies are scoped by hostname — ports are ignored — so the prefix keeps co-located family apps from shadowing each other; pre-prefix `nx_*` cookies are expired automatically on upgrade (one re-login). Access/refresh are HttpOnly + SameSite=Lax (+ `Secure` under TLS); access 60 min (24 h hard cap), refresh 7-day rolling / 30-day absolute, rotated on every use via an atomic conditional-UPDATE compare-and-swap — sequential or concurrent replay of a rotated `jti` revokes the whole family + bumps `token_version` (423). CSRF: double-submit — non-GET must echo `sa_csrf` in `X-CSRF-Token` (403 on mismatch); no tokens in localStorage. Revocation paths: `POST /auth/logout` (one family), `/auth/logout-all` (+ `token_version` bump = global sign-out), `DELETE /api/v1/me/sessions/{id}`, admin `PATCH /users/{id}` + `POST /users/{id}/force-logout` (bump), `DELETE /api/v1/me` (cascade), and the `authenticated → open` transition (all sessions). Non-browser clients may send a Bearer refresh token to `/auth/refresh`; access tokens are verified from the cookie (and accepted as Bearer at dependency level, see known gaps). |
| Trust boundaries | **Shell ↔ backend:** study is not Electron — the pywebview window loads the same SPA over a random loopback port with a bare URL (no query secret, header, storage or log carrier). The SPA asks the shell's js_api bridge for a fresh one-time high-entropy code (process-memory `ShellBootstrapStore`, single-use ~30 s TTL, boot-bound), then POSTs it in a same-origin JSON body to `/api/v1/auth/desktop/exchange` with loopback peer/Host and same-origin loopback `Origin` rules. Auth-kit arms boot-bound HttpOnly SameSite=Strict shell + desktop-CSP-marker cookies (no session authority) on the one-time-code exchange, login/register/demo/refresh loopback responses, and authenticated `/shell/exchange` re-arm with session+CSRF; after an open-desktop restart the SPA re-arms via a fresh bridge code to `/shell/exchange` and re-verifies `/auth/me`; logout/logout-all clear session + shell + marker; restart/expiry leaves stale markers strict web CSP until re-armed; `/api/v1/desktop/*` mounts only when `SA_IDENTITY_MODE=desktop`. Browser/dev modes have no bridge and default fresh profiles to authenticated login/register, refusing existing open profiles clearly. **User ↔ agent tools:** model output is untrusted input — chat tools are read-only or propose-first; state-changing actions reach the user as HITL proposal cards (Class-B) applied only after explicit approval; the MCP resource server (`python -m studyassistant mcp`) is local stdio exposing read resources plus proposal-only H1A tools (`study_propose_note`, `study_propose_card`, `study_get_proposal`; scopes `study.read`/`study.propose`), with no direct write, approve, inference, FSRS or stage tool — `study_stage_selection` is deferred to H1B — and approval only in the native Study UI/API; deterministic validators (math equivalence chain, pydantic contracts, import validators) gate model output before it can affect grading, storage, or exports. **Client ↔ server:** cookie sessions + CSRF, deny-by-default CORS (`SA_CORS_ORIGINS` — no CORS headers unless listed), WS `Origin` + session gate, file browsing confined to granted roots (data dir + home + `SA_FS_ROOTS`; no HTTP grant endpoint). **Device ↔ integration API:** local-only MCP bindings (plan 258 H0; plan 243 H1A read+propose): a paired harness gets a per-binding opaque token via loopback-only `/api/v1/me/mcp-clients/exchange`, used by the local `python -m studyassistant mcp` stdio adapter for read resources (`study.read`) and Class-B note/card proposals (`study.propose`, native approval only; stage deferred H1B), and never accepted on management/session routes; browser cookies/session tokens are rejected on machine paths, tokens are SHA-256 at rest, and no hosted OAuth/remote MCP/DPoP/Cloudflare/Desktop route is mounted (`SA_MCP_REMOTE_ENABLED=false`, remote default-off); provider/search traffic remains outbound-only with keys read from the keyring. |
| Data isolation | No tenants. Every domain row hangs off exactly one `(user, profile)`: `profile_id` UUID FKs with `ON DELETE CASCADE`, profile-scoped queries filter on `profile_id` everywhere. `X-Profile-Id` is ownership-bound per §15 — server: absent ⇒ 400, malformed/foreign/unowned ⇒ 403; desktop: falls back to the last-used profile; auth, `/me`, `/profiles`, `/admin`, health/docs are exempt so the SPA can always discover its profiles. Out-of-ownership domain resources answer a hidden **404** ("course not found") so existence never leaks; **403** is reserved for "authenticated but this binding is not allowed" (foreign profile header, admin-only routes); **401** means unauthenticated. |
| Secrets at rest | AI/search/MCP API keys live **only** in the OS keyring (`backend/app/core/secrets.py`, service `StudyAssistant`), each value sealed as `enc::<fernet-token>` under `SA_DATA_KEY` with the family cipher (`nx_auth.atrest`) — never in DB columns, files, env blocks, or logs; responses mask them (`••••1234`); pre-adoption plaintext keyring entries read verbatim (study's values are keyring-held, there is no DB ciphertext surface). Token material is three independent per-instance keys (`nx_auth.keys.KeyRing`): `SA_SESSION_KEY` (signs session JWTs) / `SA_REFRESH_KEY` (signs refresh JWTs) / `SA_DATA_KEY` (Fernet, seals at rest — never signs), never derived from each other; stored env-first, else generated `auth_keys.json` at 0600 in the config dir; `SA_DATA_KEY_PREVIOUS` (comma-separated) is the decryption-only rotation ring (boot-guard-validated; runbook in `docs/dev/security.md`). A disk thief with read access to the data dir **and** the config dir gets DB + blobs + signing keys (can forge sessions); keyring entries stay behind the OS login **and** the DATA_KEY seal. Backup archives (in-app `backups/`, `pg_dump` sidecar, `scripts/backup.sh`) contain DB + blobs but never keyring entries or `auth_keys.json`. |
| Audit | `audit_events` (append-only) via the kit's audit sink covers the identity/admin surface: `auth.register`, `auth.login` (ok/denied), `auth.setup_claim` (first-user bootstrap, ok/denied), `auth.refresh` (incl. `reuse-denied`), `auth.logout`, `auth.logout_all`, `auth.demo_login`, `auth.session_revoke`, `auth.password_change`, `auth.account_delete`, `admin.user_update`, `admin.password_reset`, `admin.force_logout`, `admin.instance_transition` — actor, action, resource, outcome, timestamp. Skill authoring/import/restore changes append `skill.version_save`, `skill.version_activate`, `skill.restore`, `skill.pack_import`, `skill.pack_export`, `skill.course_type_create`, `skill.course_type_update`, and the boot scan appends `skill.template_scan` for quarantine/deactivation. Instance AI config mutations append `admin.ai.provider_*`, `admin.ai.model_*`, `admin.ai.task_*`, `admin.ai.default.*` and `admin.ai.course_task_*` rows; resources are IDs/task names, never key material. Domain reads/writes (materials, notes, chat) are **not** audited (that's health's §17 extension). No API endpoint edits or deletes audit rows; the trail can only be erased by direct database access or backup-retention expiry. |
| Admin surface | Server: the **first registered user becomes admin** (transactional first-row check in `StudyUserStore.create`, with Default profile). The anonymous first-admin window is closed: a fresh server instance refuses tokenless remote registration, the first claim needs an expiring one-time `SA_SETUP_TOKEN` or a loopback caller, and after one user exists `/auth/register` is refused by default (`SA_REGISTRATION_CLOSED_AFTER_SETUP=true`). The first-admin claim is atomic across processes (`instance_settings` bootstrap row). Afterwards only admins promote/demote (`PATCH /api/v1/admin/users/{id}`; guard rails: no self-demotion/self-deactivation, no demoting the last admin, `token_version` bump on change). Instance (system) AI configuration is admin-only: provider/model/task writes, provider list/detail, setup, set-default, budgets, connection tests, local detect and remote-model discovery on `/api/v1/ai/*` answer `403 admin access required` to non-admins (family AI-config scope rule; system admin mutations also require a fresh `AI_CONFIG` step-up proof after target-row hidden-404 resolution); user-safe effective `/tasks`, `/tasks/defaults`, `/models` and `/providers/presets` reads remain. Personal account AI overrides live on owner-implicit `/api/v1/me/ai/*` routes available to every authenticated session with no admin requirement or step-up: rows are keyed by the caller's `users.id` (shared across that account's profiles), lookups are owner-scoped (foreign/cross-user and system ids are hidden 404s, including for admins calling their own `/me/ai`), setup is preset-only with no custom/local endpoint or personal embeddings, and `/me/ai` rides the AI rate-limit bucket with a 64 KiB body cap. Every config mutation appends an `admin.ai.*` audit row in the same transaction (IDs/task names only — never key material); personal writes record user-scoped audit actions. Admin user role/activation, password-reset and force-logout mutations use the auth-kit transactional seam (`StudyUserStore.apply_user_mutation` + `StudyAuditSink.record_in_session`): the change, `ver` bump, last-active-admin guard and audit row commit or roll back together. Admin user role/activation, password-reset and force-logout mutations now require a fresh password step-up proof bound to the sign-in session family and one action (`POST /api/v1/auth/step-up`, 10-minute TTL); a familyless session is refused rather than silently allowed. Desktop `open`: the implicit local owner (`owner@local`, password-less until `open → authenticated`) is the admin. Blast radius: reset any password, force-logout anyone, deactivate accounts, and flip instance `auth_mode` (with the admin's own password re-verification). |
| Skill templates | Every DB-authored skill template renders through the restricted `{{var}}` dialect (`app/services/platform/template_render.py`): allowlisted variables only, no expressions/loops/includes/attribute traversal, 8 KiB template / 16 KiB rendered caps, strict save-time validation and no raw-template fallback (a legacy invalid row falls back to a valid version or the code-owned seed). `system` and `course_type` authoring/activation/restore/import are admin-only; `course` is course-owner-or-admin resolved from `Course.profile_id → Profile.user_id` with hidden-404 for foreign ids. Active templates are re-validated at boot; an invalid row is only deactivated when a valid same-scope replacement exists, and the restore map is written to `skill-template-scan.json` in the data dir. |
| Deployment exposure | **Desktop:** `127.0.0.1` on a random port + boot-bound HttpOnly shell/desktop-CSP marker cookies; the OS user's data dir is the security boundary. **Web:** `docker-compose.standalone.yml` (db + app + nginx + optional `pg_dump` backup sidecar), `SA_HOST=0.0.0.0` behind nginx; the shipped `nginx.conf` is **HTTP-only** (loopback/VPN/dev) — internet-facing deployments must use `nginx-TLS.conf` (certbot ACME + HSTS) and set `SA_COOKIE_SECURE=true`; `SA_TRUSTED_PROXY_COUNT` must match the proxy chain or per-IP rate limits key on the proxy. **Datastore:** PostgreSQL 16 `neuronection_study` with owner (migrations) / app (runtime) roles; backups are unencrypted `pg_dump -Fc` + data tars (`scripts/backup.sh`/`restore.sh`, restore drill in `docker/README.md`) — protect the backups directory like the database. **Demo:** `SA_DEMO_MODE` is init-only and admits one fixed credential-free `demo` principal via `POST /auth/demo` while enabled; the production entrypoint refuses demo configuration, and the demo stack (S8) is isolated and never production. |

Known gaps (documented, not papered over): the rate-limit ceilings are
install-time code defaults (`AuthConfig`) with no `SA_RATELIMIT_*` env
knobs yet; and the web Docker image ships no keyring backend (slim base,
no D-Bus), so BYOK key writes raise "no usable OS keyring backend" there
— keyless local providers work, keyed providers need a keyring backend
added to the image or the family's DB-config path implemented. (Closed
since the §20 pass: Bearer session access works on enforced routes —
kit §9; WS topics are owner-scoped per subscriber.
hardening); error details are sanitized before persist/emit.)

## AI-specific notes

The AI trust boundary is documented in the repository: model output is
untrusted input. Deterministic validators (math equivalence chain, prompt
contracts, import validators) gate everything the model produces before it can
affect grading, storage, or tool execution. Reportable issues include any path
where model output reaches deterministic grading, the tool sandbox, or file
exports without passing those gates. Provider keys are read from the OS
keyring only at the moment of an outbound gateway call (see
[docs/dev/security.md](docs/dev/security.md) and
[docs/dev/ai.md](docs/dev/ai.md)).

## Supported versions

The latest `main` and the most recent release tag receive security fixes.
