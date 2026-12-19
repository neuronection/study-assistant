# Settings reference

Settings has six user-facing top-level tabs — **General**, **AI**, **Tools**,
**Data**, **Users** and **Developer** — plus the admin-only **Instance
personas** tab. Every tab is URL-addressable, so you can bookmark or share a
deep link (for example `/settings?tab=tools&section=web-search`). This page
explains what each tab does. For the study features themselves, see the [user
guide overview](README.md).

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

## AI

The AI tab has three sections: **Providers**, **Models** and **Tasks**.

### Providers

Where you connect AI providers. **Add provider** opens a guided setup:

- Pick a preset tile (OpenAI, Google Gemini, OpenRouter, Anthropic, Groq,
  Mistral, DeepSeek, Ollama) or **Custom** for any OpenAI-compatible endpoint.
- Paste the API key — it goes straight into your **operating system's
  keyring**, never the database or a file. **Set up automatically** validates
  the key against the provider's real catalog, then asks you to choose
  **defaults** (the curated models and the chat/vision/speech-to-text/
  embeddings/decision slots they fill) without overwriting anything you
  already set. Finish with **Continue to task assignments**, which opens the
  Tasks section for the same scope. If no default could be set, the step asks
  for a chat model and can be finished later. A rejected or wrong-vendor key
  stores nothing and tells you why.
- Providers added from a preset keep a **Set up automatically** button so you
  can re-run setup later with the stored key.
- Existing providers can be renamed or re-keyed from their edit button.

Keys are shown masked (for example `••••1234`). See
[Local AI](local-ai.md) for a fully offline setup and
[Privacy and security](privacy-and-security.md) for where keys live.

### Models

Lists the models you have enabled per provider. **Add model** opens the
provider's live catalog inline: searchable, with capability filters (text,
vision, tools, embeddings, audio) and **Add all N**. Each catalog row shows
*guessed* capabilities that you can correct before adding. Use a model's edit
button to rename it, fix its capabilities or set reasoning effort; the trash
button removes it.

### Tasks

Set one **default model per capability** (text, vision, embeddings,
speech-to-text, text-to-speech) at the top; every task without a custom model
inherits its capability default. Per-task overrides — specialist tasks and the
decision kinds — live under **Advanced — per-task overrides**, collapsed by
default; open it only when a task must use a different model than its
default. Notes:

- **OCR** and **notes OCR** require a vision-capable model — the dropdown only
  offers those.
- **Transcribe** requires a speech-to-text model.
- **Embeddings** enables semantic search; without it, search falls back to
  keyword-only and still works.
- A cost summary and per-task assignment info help you see what is inherited
  and what is overridden.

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
  row. See the [feature catalog](features.md) for details. The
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
  allowed — while **Stage study plan** is shown disabled and is never offered
  (stage selection is not implemented yet). Proposal-enabled clients can only
  create pending note/card proposals with evidence references; you review,
  approve or reject them on the **Client proposals** page (`/proposals`), and
  nothing is written or scheduled until you approve. **Rotate token** and
  **Revoke** require confirmation and reveal a new token once, and the redacted
  audit shows only tool, outcome, time and client label. This path is
  local-only; remote MCP stays off (`SA_MCP_REMOTE_ENABLED=false`) with no
  hosted OAuth or Cloudflare/Desktop support. See [Chat with your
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

Admin-only tab (`/settings?tab=personas-admin`): a card grid of instance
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

Your account card lists the devices signed in to your account. The
device you are using is marked; **Sign out** asks for confirmation and
signs that one device out, and **Sign out everywhere** is the admin
view. Sessions you have already signed out stay in the list with a
**Signed out** badge and offer no **Sign out** button. See
[Privacy and security](privacy-and-security.md) for where keys live.

## Users

Admin-only (appears for admin accounts): manage the instance's users,
sessions and admin rights.

## Data

- **Working directory** — desktop only; where your database, blobs, cache and
  backups live. The path is read-only until you choose **Change folder…** (the
  system folder picker). The change is stored in a pointer file and **applies on
  the next app start**; a banner shows while it is pending, with Undo. See
  [Getting started](getting-started.md#changing-the-working-directory).
- **Automatic backups** — enable/disable, set the interval, and set how many
  daily and weekly backups to keep. Optionally copy each backup to a sync
  folder for off-machine redundancy. You can also create a backup on demand,
  download one, or restore a stored backup. See [Backups, trash & restore](backup.md).
- **Export & import** — download a full archive, or restore from an uploaded
  one.
- **Trash** — deleted materials and topics sit here before they are purged;
  restore or empty as needed.

## Developer

Diagnostics and developer tools, including the WebKitGTK/rendering check used
to confirm the desktop shell's web engine works on this machine. Most people
never need this tab.
