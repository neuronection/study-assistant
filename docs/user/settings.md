# Settings reference

Settings has top-level tabs — **General**, **Account**, **AI**, **Tools**,
**Data**, **Developer** and, for admins only, **Instance AI**, **Users** and
**Instance personas**. Every tab is URL-addressable, so you can bookmark or
share a deep link (for example `/settings?tab=tools&section=web-search`). The
personal **AI** tab (`/settings?tab=ai`) is available to every signed-in
account; admin tabs hidden from non-admins cannot be opened by direct URL
(`/settings?tab=ai-admin`, `/settings?tab=users`,
`/settings?tab=personas-admin`). In the desktop app the implicit local owner is
an administrator and sees both the personal **AI** tab and **Instance AI**; the
web-only admin tabs (**Users**, **Instance personas**) and the Developer
storage section stay hidden and cannot be opened by direct URL. This page
explains what each tab does. For the study features themselves, see the
[user guide overview](README.md).

## General

- **Language** — switch the interface between English, Ελληνικά, Deutsch and Español;
  it applies instantly (see [Language](language.md)).
- **Reminders** — opt in to browser notifications for due reviews. The browser
  asks for permission the first time; if it is denied, the app says so and the
  in-app due badges keep working regardless.
- **Interface & features** — show or hide the optional navigation surfaces:
  the Home **Continue** card, the palette **Recent** section, the course
  **Jump back in** strip, and the resume meta on course cards. These are
  per-machine display preferences and apply immediately.

## AI (personal account settings)

The **AI** tab applies to your account across all of your study profiles and
has three sections: **Providers**, **Models** and **Tasks**. Tasks without a
personal override use the instance configuration. Admins also have the separate
**Instance AI** tab (`/settings?tab=ai-admin`) for instance-wide defaults;
shared embeddings are always managed there.

### Providers

Where you connect AI providers for your account. **Add provider** opens a
guided setup:

- Pick a provider preset tile (OpenAI, Google Gemini, OpenRouter, Anthropic,
  Groq, Mistral, DeepSeek); custom and local endpoints are not offered in the
  personal tab in this release and belong to **Instance AI**.
- Paste the API key — it goes straight into your **operating system's
  keyring** under an account-scoped entry, never the database or a file. **Set
  up automatically** validates the key against the provider's real catalog,
  then asks you to choose **defaults** (the curated model capabilities they
  fill) without overwriting anything you already set. Finish with **Continue
  to task assignments**, which opens the Tasks section for your account. If no
  default could be set, the step asks for a chat model and can be finished
  later. A rejected or wrong-vendor key stores nothing, and error messages are
  sanitized so URLs and key material are not echoed.
- Providers added from a preset keep a **Set up automatically** button so you
  can re-run setup later with the stored key.
- Existing personal providers can be renamed, enabled/disabled or re-keyed
  from their edit button; the endpoint stays fixed by the preset.

Keys are shown masked (for example `••••1234`). See
[Local AI](local-ai.md) for a fully offline setup (managed in **Instance AI**)
and [Privacy and security](privacy-and-security.md) for where keys live.

### Models

Lists your account's models per provider. **Add model** opens the provider's
live catalog inline: searchable, with capability filters and **Add all N**.
Each catalog row shows *guessed* capabilities that you can correct before
adding. Use a model's edit button to rename it, fix its capabilities or set
reasoning effort; the trash button removes it. Only your own models are
listed; **embeddings** are shared and managed in **Instance AI** (the personal
Models section does not offer the embeddings capability).

### Tasks

Set one **personal default model per capability** (text, vision,
speech-to-text, text-to-speech) at the top; every task without a custom model
inherits its capability default, and empty rows fall back to Instance AI
Configuration. Per-task overrides — specialist tasks and the decision kinds —
live under **Advanced — per-task overrides**, collapsed by default; open it
only when a task must use a different model than its default. Notes:

- **OCR** and **notes OCR** require a vision-capable model — the dropdown only
  offers those.
- **Transcribe** requires a speech-to-text model.
- **System-only tasks** (today shared embeddings and the MCP tool-call audit
  ledger) cannot be overridden personally or per course: the personal Tasks
  section hides the embeddings task and slot and shows **Shared embeddings are
  managed in Instance AI Configuration**; without an instance embeddings model,
  search
  falls back to keyword-only and still works.
- Inherited rows say whether the shown model comes from **Instance AI
  Configuration** or your personal settings.
- Personal overrides affect model selection only; spending budgets, cost views
  and interaction totals remain instance-wide (see
  [Usage and cost](usage-and-cost.md)).

## Instance AI (admin)

Admin-only tab (`/settings?tab=ai-admin`; the desktop implicit local owner
also sees it alongside personal **AI**): configure instance-wide AI
providers, models, task assignments/defaults and budgets for every account
that has not overridden them personally. Its three sections are **Providers**
(including **Custom** OpenAI-compatible endpoints and **Local engines**
detection for Ollama, llama.cpp and LM Studio), **Models** (including
embeddings models) and **Tasks** (capability defaults, task overrides,
decision slots, embedding defaults and budgets). API keys are stored in the
system keyring; system admin changes ask for a fresh password step-up. Shared
embeddings are always managed here, even when a user has a personal
configuration. The tab also links back to your personal **AI** settings.

## Tools

The Tools tab gathers every web-facing and indexing surface:

- **Web search** — configure the web search used by chat research and
  discovery. Multiple providers can be ordered (Tavily, SearXNG, Brave, Exa,
  Serper, Google PSE); the first enabled provider that answers wins. API keys
  are stored in the keyring.
- **Discovery** — choose which discovery providers feed suggestions: web
  search, YouTube, site-filtered presets and external MCP connectors.
- **Web sources** — manage external web sources (RSS/Atom feeds, YouTube
  channels/playlists, site-filtered searches) that suggest new material on a
  schedule.
- **Integrations** — connect external MCP servers to bring their tools into
  discovery and import. Each server row shows its health at a glance
  (healthy / degraded / stale / incomplete configuration) and discloses, in
  plain language, that an MCP server runs as a separate process that opens
  its own network connections. Servers are disabled until you refresh and
  enable individual tools; each tool declares a contract (discovery or parse)
  and, for parse tools, a URL pattern. Failures are recorded honestly on the
  row. See the [features overview](features.md) for the guide list. The
  MCP resource server itself is managed in **Connected clients** below; this
  card only links there.
- **Connected clients** — pair local MCP harnesses or desktop clients for the
  local MCP server (`python -m studyassistant mcp`). Each row shows client
  kind/id, profile, scopes, course/node limits, expiry, last use and
  active/expired/revoked/stale (or legacy local-only) state. **Connect client**
  issues a one-time pairing code with a loopback exchange hint (the browser
  never exchanges it; copy it once), lets you choose **Read study data**
  (`study.read`) and/or **Propose notes and cards for approval**
  (`study.propose`) — at least one scope is required and propose-only is
  allowed. When the canonical descriptor reports `stage_enabled=true` from the
  boot snapshot and `stage_platform_supported=true` (Linux/macOS), **Stage
  selections to claim in Study** (`study.stage`) is also offered with the
  disclosure *Allow this client to stage selections for you to claim in Study
  (no model calls, no notes/cards)*; when the shared flag is off (default) or
  the descriptor is loading/unavailable, the stage checkbox is not offered at
  all and read/propose UX is unchanged. On an unsupported platform (Windows v1),
  the dialog shows the localized **Stage selection is not supported on this
  platform** status instead of the checkbox, and the **Staged selections** page
  shows that same localized state; while the descriptor is loading or
  unavailable, `/selections` shows distinct localized checking/unavailable
  states and does not issue list/detail/claim requests until platform support is
  confirmed.
  Proposal-enabled clients can only create pending note/card proposals with
  evidence references; you review, approve or reject them on the **Client
  proposals** page (`/proposals`). Stage-enabled clients can only send bounded
  selections for you to claim, preview inertly, save as evidence or discard on
  the **Staged selections** page (`/selections`); no model runs, no notes/cards
  are created automatically and the payload stays in app memory for 10 minutes
  (not in backups unless you save it as evidence). Neither path writes or
  schedules anything until you confirm in Study. **Rotate token** and
  **Revoke** require confirmation and reveal a new token once, and the redacted
  audit shows only tool (Stage selection is labelled), outcome, time and client
  label. There is **no admin settings page or HTTP route** for the stage flag:
  the owner toggles `instance_settings.mcp_stage_enabled` through the
  documented ops/SQL runbook and must restart Study Assistant; restore forces
  it off, clears staged payloads and requires re-enabling with a restart.
  Platform/host support: Linux validates the app process via `/proc`; macOS
  uses the capability/HMAC loopback fallback without process-identity
  validation; Windows v1 does not support stage selection (the harness receives
  `stage_unavailable`/platform copy). Discovery is written only for exact
  loopback bind hosts `127.0.0.1`/`::1`; `SA_HOST=localhost`, `0.0.0.0`, `::` or
  a LAN host disables discovery and returns `stage_unavailable`; browser mode
  uses its actual loopback bind host. If Study isn't running, the harness sees
  **Open Study Assistant to stage a selection**; after a restore-marker/epoch
  mismatch on child startup, read/propose/stage stay unavailable
  (`epoch_unavailable`) until Study boots/resets. This path is local-only;
  remote MCP stays off (`SA_MCP_REMOTE_ENABLED=false`) with no hosted OAuth or
  Cloudflare/Desktop support. See [Chat with your
  tutor](chat.md).
- **Search & OCR** — semantic search on/off, the OCR image-size cap and local
  AI engine detection. Admin accounts also get the **Indexing** controls
  (reindex, embedding spaces, cutover, maintenance and the quality compare)
  and a read-only **Retrieval observation** card for the active space, runs,
  quality, query health, structured failures and embed usage. The observation
  card never writes: every action stays in the controls above it. See
  [Retrieval operations](../dev/retrieval-ops.md).
- **Skills** — the prompt library; see [Skills & prompt library](skills.md).
- **Personas** — personal behavior presets for chat, shown as a card grid
  with search, scope/status/tag filters and paging. Create one, duplicate a
  copyable persona, or leave the default. A persona can narrow the tools you
  already have but cannot unlock new ones; it only applies from the next
  message. Cards show avatars, icons, tags and state badges; instance personas
  open read-only with **View** (hidden Edit/Delete). Avatars and tag logos can
  be uploaded from the file picker, dropped, pasted, cropped/zoomed and removed;
  uploads are validated and re-encoded by the server (PNG/JPEG/WebP, 5 MiB raw
  limit, server-capped sizes) and stored as content-addressed media, while
  older inline data URLs keep working; only when uploads are unavailable
  (offline/missing endpoint) or explicitly disabled by the
  `ai.personas_media_upload_enabled` / `ai.personas_media_enabled` flags (typed
  503 `media_upload_disabled` / `media_disabled`) does the editor fall back to
  local encoding, while generic server failures, non-API failures, validation,
  permission and rate-limit errors are shown instead of bypassing the server.
  The single-page editor keeps a focused identity block (avatar tile, name,
  read-only key/ID, description counter and source indicator, inline tag chips),
  a read-only note that the persona uses your configured chat model/task
  assignment with a link to **AI settings** (personas never choose an LLM), the
  prominent instructions field with **Compare revision** against the saved
  version, compact expandable **Languages & locales / Tools / Tool rules /
  Skills / Generation** rows with current-value summaries, `+N` overflow and
  `#persona-section-…` hash deep links that scroll/open, a collapsed **Preview
  JSON** row showing the schema v1 `persona-pack` contract preview with
  placeholders for server-assigned fields and Copy (uppercase runtime tool keys
  are lowercased for the closed schema, so the preview hash covers that
  contract projection), and a sticky footer with
  **Save & Create** / **Save** / **Publish** (admin), reset confirmation and
  clear unsaved/saved/error/conflict states. The editor uses the shared
  avatar/tag/icon/accent pickers, the full icon vocabulary, an accessible
  reply-language picker, and a dropdown localized-versions editor
  (name/description/language notes at 40/120/500) with an editable **source
  language** and add/remove locale controls. Machine-translated rows keep
  their provenance and can be marked reviewed; the **Skills** row is a
  disclosure that says skills are not configurable in this release and lists
  any preserved saved skill keys (it is not an editable section). When the
  operator enables the `persona_localize` task (`ai.personas_localize_enabled`,
  off by default), **Generate from `<source language>`** opens a target-locale
  selector (up to five, excluding the source), sends only the source name,
  description and language notes to the configured provider, and fills the
  chosen rows as unsaved `machine` drafts marked **AI-generated — review**.
  The source row is never overwritten, existing localized rows require an
  explicit overwrite confirmation, errors appear per locale with retry, and
  generation never saves or publishes; publishing unreviewed machine locales
  requires the acknowledgement checkbox in the publish dialog. Disabled or
  unassigned states explain why generation is unavailable. User-authored
  fields use automatic text direction and mixed-direction strings are isolated
  with `bdi`. See [Chat with your tutor](chat.md).

## Instance personas (admin)

Admin-only web tab (`/settings?tab=personas-admin`; hidden and URL-blocked in
the desktop app): a card grid of instance
personas where you can create, edit, duplicate (as a new draft), publish,
archive, delete (typed confirmation), set the default, and open version
history/diff to compare or restore a version. Draft updates stay staged and
the card/editor show **Draft pending** until published; **Discard draft**
reverts to the published baseline without touching history. Publishing requires
a change note and a reviewed prompt/identity/locale diff, is blocked while
edits are unsaved, and reports stale-hash conflicts so you can reopen and
review the new diff. Moving to draft copies the live version into a new draft
and keeps every historical version intact: new chats fall back to the instance
default, while conversations already using the persona keep their last
published version. Non-admins cannot open the tab, even by URL, and never see a
private profile persona here.

Settings routes render one focused settings navigation: the product sidebar
and mobile drawer are replaced by the settings rail with a **Back to app**
control that returns to the previous non-settings route (including its query)
and falls back to the home page. Persona and section deep links keep the
existing `?tab=…&section=…` grammar, plus an optional `persona` parameter for
the full-page editor.

## Account and users

Your account card lists the devices signed in to your account. Each row shows
the device/client label, IP address, device/user-agent and last-seen time when
available (missing legacy values render as `—`), alongside sign-in and expiry
times; the device you are using is marked as the current session. **Sign out**
asks for confirmation and signs that one device out; signing out the current
session signs you out here. **Sign out other sessions** asks for confirmation
and ends every other active session (not revoked or expired) while keeping the
current device signed in and refetching the list; it is only available when
there is at least one other active (unrevoked, unexpired) session, and is
disabled with a hint otherwise. Admins manage users and their sessions from the
admin **Users** tab rather than from this card. Sessions you have already
signed out stay in the list with a **Signed out** badge and offer no **Sign out**
button.

Session device facts are personal data: the IP address and user-agent are
captured at sign-in and cleared when the session is revoked. For an expired
session that was not revoked, the IP address, user-agent and last-seen time are
cleared the next time the session list is loaded (lazy expiry). The last-seen
time is updated at most every few minutes and stays on the revoked-family
record until that transient session row is purged. Session list responses are
sent with private no-store caching headers so browsers and proxies do not cache
them. See [Privacy and security](privacy-and-security.md) for where keys live.

## Users

Admin-only web tab (appears for admin accounts; hidden and URL-blocked in the
desktop app): manage the instance's users, sessions and admin rights.

## Data

- **Working directory** — desktop only; where your database, blobs, cache and
  backups live. The path is read-only until you choose **Change folder…** (the
  system folder picker). The change is stored in a pointer file and **applies on
  the next app start**; a banner shows while it is pending, with Undo. See
  [Getting started](getting-started.md#changing-the-working-directory).
- **Automatic backups** — enable/disable, set the interval, and set how many
  daily and weekly backups to keep. Optionally copy each backup to a sync
  folder for off-machine redundancy. You can also create a backup on demand,
  download one, or restore a stored backup. See [In-app backups, trash & restore](backup.md).
- **Export & import** — download a full archive, or restore from an uploaded
  one.
- **Trash** — deleted materials and topics sit here before they are purged;
  restore or empty as needed.

## Developer

Diagnostics and developer tools, including the WebKitGTK/rendering check used
to confirm the desktop shell's web engine works on this machine. The
admin-only **Storage** section is a web surface and is hidden (including
direct URLs) in the desktop app. Most people never need this tab.
