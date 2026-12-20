# Privacy and security

Study Assistant is built local-first: your material, notes, answers and
database stay on your own machine, and there is no account, no telemetry and no
Neuronection server involved. This page explains what that means in practice
and the guardrails around the AI features. For the implementation-level model,
see the [developer security page](../dev/security.md).

## Where your data lives

Everything is stored under your data directory — `~/.local/share/StudyAssistant/`
on Linux (the platform equivalent on Windows/macOS), or wherever you point the
desktop **working directory** in Settings → Data. In web/server deployments the
data root is configured by the operator, not by a signed-in user:

| Item | Where |
|---|---|
| Database (courses, materials, notes, answers, settings) | `app.db` (SQLite) |
| Original files | `blobs/` (content-addressed, never modified) |
| Cache and thumbnails | `cache/`, `thumbnails/` |
| Automatic backups | `backups/` |

Deleting that folder resets the app; deleted materials and topics go to the
in-app **trash** first. See [Backups, trash & restore](backup.md).

Account-profile avatar images also live in `blobs/` (content-addressed) and are
served only to the signed-in account. Replacing or removing your avatar, or
deleting your account, removes your reference and reclaims the image bytes when
no other profile or document references the same content.

## What leaves your machine

Only the AI calls you configure. When the app runs OCR, generates a quiz, or
answers a chat message, it sends the relevant content to the provider you
connected (for example Google, OpenAI, or your own local server). Nothing else
is transmitted — no analytics, no crash reports, no sync.

If you want **zero** external traffic, run a local provider (Ollama, LM Studio,
llama.cpp) and assign local models to every task. See
[Local AI — fully offline setup](local-ai.md).

## How API keys and connected accounts are protected

- Keys are stored in your **operating system's keyring** (the same secure store
  your desktop uses for passwords) — never in the database, a config file or an
  environment block.
- API keys are scoped to their owner: system/instance providers use
  `provider:<id>` slots and personal account providers use
  `user:<user-id>:provider:<id>` slots. Personal AI settings are tied to your
  account and shared across your study profiles; an admin cannot read or
  change another account's personal settings or keys through system routes,
  and shared embeddings stay instance-managed.
- The app shows only a masked form of a key (for example `••••1234`); the full
  value is used only for the outbound provider call. Provider errors are
  sanitized so URLs, query parameters and key material are not stored or
  returned; Google requests send the key in an `x-goog-api-key` header.
- If your keyring is unavailable, the app refuses to save the key rather than
  falling back to an insecure store.
- Backups and exports never contain API keys or keyring entries, and restoring
  a backup does not restore secrets — keys stay in the operating system
  keyring. Deleting a provider requests keyring deletion after the database
  change commits; that deletion is best-effort, so a failed secret-store delete
  can leave an unreferenced keyring entry to remove manually (the operator
  runbook is in the [developer security page](../dev/security.md)). Downgrading
  the database migration that introduced personal AI scope also does not
  delete keyring entries.

Connected sources follow the same rule. Token-auth sources (for example
WebDAV/Nextcloud) store their app password in the keyring slot the source
declares. OAuth sources (Google Drive, Dropbox, OneDrive) use a loopback
authorization-code flow with PKCE: your browser opens the provider's consent
page, the app listens once on `127.0.0.1` for the callback, and the access and
refresh tokens are sealed (`enc::`) in the keyring through the same at-rest
cipher as API keys. Disconnecting a source wipes its slots.

The connect screen renders the source charter's secret-slot disclosure
verbatim:

> Secret values are stored only in your operating system's keyring. They never
> enter the database, a config file, an environment block or a model prompt.

OAuth has one honest limit: because the redirect is loopback-only, the browser
and the app must run on the same machine. Providers that cannot meet that bar
stay out-of-process connector recipes rather than in-app accounts.

## Connected clients (local MCP)

Paired local harnesses use a profile-bound token from Settings → Tools →
Connected clients. A binding chooses read (`study.read`) and/or propose
(`study.propose`) scopes — at least one — optional course/node limits, expiry
and revocation; the stage scope is not offered and stage selection is not
implemented. Study stores tokens hashed, and a paired client can only read its
allowed scope or create pending note/card proposals with evidence you already
own. Proposals are untrusted until you approve them on the Client proposals
page (`/proposals`); approval re-checks evidence and target and is the only way
a note or card is created. Proposal evidence caches are scrubbed when evidence
retention is downgraded, so offline or remounted views do not show cleared
quotes. Revoking a binding (or a restore/epoch change) expires its pending
proposals. Terminal (approved, rejected, expired or stale) proposal content is
not purged separately: it stays stored until the profile/course is deleted or a
backup replaces the store, and backups keep their copies. Remote
MCP/OAuth/Cloudflare is off by default and this build adds no remote or Desktop
support.

## The AI trust boundary

Model output is treated as a suggestion, not a fact:

- **Grading is deterministic.** Math answers are compared by the app's own
  equivalence engine, not by the model's opinion — `2x` and `x*2` both count as
  correct.
- **Hints never reveal answers** — the hint ladder is enforced by code, not by
  prompt promises.
- **Edits are proposals.** When the chat offers to change a note or material, it
  shows a review card with a diff; nothing is written until you approve it, and
  the target is re-checked at approval time. Client-proposed notes and cards
  follow the same rule on the Client proposals page: a paired client cannot
  approve, spend model budget or change your review schedule, and card creation
  waits for your explicit approval.
- **Fetched content is untrusted.** Pages imported from the web are converted to
  plain markdown; scripts are never executed.

## Code and notebook source files

Code files and Jupyter notebooks (`.ipynb`) can be viewed read-only inside Study
when the operator enables the source-format flags (both default off):
`SA_SOURCE_CODE_ENABLED` and `SA_SOURCE_NOTEBOOK_ENABLED`.

- **No execution or active content.** Opening a source file runs only local
  parsing; Study does not execute code or notebook cells, connect to a kernel,
  run a language server or load remote content. Notebook cells render as plain
  source text; HTML, SVG, Markdown and attachments are never rendered, and
  notebook outputs, `execution_count`, metadata and original cell IDs are not
  shown or selectable. The exact notebook notice is **“Outputs are hidden for privacy. Output selection is not available in this preview.”**
- **Whole-file notebook storage.** Uploading a notebook stores the entire file
  — including outputs and attachments — in the content-addressed blob store and
  in backups/exports, because there is no local stripping step yet. Study
  discloses this before upload and asks you to confirm; cancelling stops the
  upload. Only cell source is projected for display, search and citations.
  Redacting or deleting evidence does not erase the stored original notebook
  blob or its copies in backups/exports.
- **What is stored for source views.** The app stores bounded source-only
  projections (`source_units.text` — code bytes without a leading UTF-8 BOM, or
  each cell's source text) with digests and line indexes so citations and
  slices are exact and can be rebuilt. Those projections never include
  notebook outputs, attachments, metadata, `execution_count` or original cell
  IDs; notebook unit keys are local cell numbers (`cell-0000`, …). Leak-marker
  tests check that planted outputs do not appear in stored projections,
  extraction, search, chat previews, database dumps or export metadata, while
  the original whole-file blob (and backup/export `blobs/`) intentionally keeps
  the uploaded bytes.
- **Selection and retention.** Selecting code or cell source sends only the
  material, revision, cell/unit and byte range; the server resolves the quote,
  label, locator and keyed verification MAC. Evidence kept as an excerpt stores
  the quote and locator (with the selection MAC); reference-only keeps the
  locator without the quote or selection MAC; redacted clears the quote,
  locator and MAC from the active stored row. As elsewhere, backups, exports,
  trash snapshots and independent copies are not erased by retention changes.
  Existing legacy chunk/text locators remain readable unchanged and are never
  reinterpreted as source offsets; chips for legacy locators are shown honestly
  without automatic relinking.
- **Isolation and honest limits.** Notebook parsing runs locally in a separate
  bounded child process with a wall-clock timeout (plus memory/CPU rlimits where
  the platform supports them), scrubbed environment and discarded stderr; it
  performs no network or code execution. That
  isolation is process-grade — the host's shared process baseline does not
  kernel-deny network. The viewer is read-only (badge **Read-only · Study
  view**); “Open in VS Code”/“Open in Jupyter” are disabled local-only actions
  and no Desktop intake, external MCP, repository/git support or automatic
  relinking is provided.

## Network exposure

The backend binds to `127.0.0.1` (loopback) only. In the Docker deployment it
sits behind nginx; use the TLS configuration for anything internet-facing (see
the [developer deployment guide](../dev/deployment.md)). There is no remote API
and no user authentication because there is no remote surface.

## Practical tips

- Keep your data directory on an encrypted disk if your material is sensitive.
- Use the **sync folder** backup option only with a location you trust.
- When using a cloud AI provider, remember that the content you send is subject
  to that provider's policy — this is why local models are a first-class option.
