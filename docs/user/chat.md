# Tutor chat

The chat sidebar (message icon, bottom-left) answers questions about your material.
**Ask about this node** in a workspace also opens the sidebar, pinned to a chat
bound to that node; the ⤢ button expands it to the full page, and collapsing the
full page (⤡) carries that conversation back into the sidebar.

## Attaching items (the + button)

The **+ button** next to the message box opens an attach menu. Three quick
actions sit above the tabs: **Insert equation…** (LaTeX with live preview,
inserted at the cursor), **Open drawing canvas…** (sketch a problem or diagram —
it uploads to the *Chat uploads* folder and attaches as a material), and
**Capture screenshot…** (pick a window or screen, drag a rectangle, attach the
crop — requires running in a browser, not the desktop shell). Below them, six
tabs:

- **Materials** — your course library (scoped to the chat's course when it has one).
- **Notes**, **Quizzes**, **Exercises** — search by title and pick one.
- **Courses** — attach any course; it resolves to the course itself (title +
  description) so the tutor can discuss it.
- **Upload a file** — pick a file from your computer: it is saved into that
  course's library under a *Chat uploads* folder and ingested like any other
  material (OCR, extraction, indexing). Once processing finishes the tutor can
  read it; before that it will tell you the file isn't ready yet.

Uploads are organized per conversation: each chat gets its own subfolder of
*Chat uploads* named after the session (e.g. `New chat (#4)`), and drawings and
screenshots are numbered per folder (`Drawing 1.png`, `Screenshot 2.png`, …).
The folder is created with the conversation — uploading before sending any
message creates the chat — and if you rename the conversation, the folder is
renamed to match on the next upload.

Attached items show as chips above the input (removable with their ✕). When you
send, the chips are handed to the tutor as reference handles: it sees them in its
offer list, mentions them as clickable cards, and can **READ** any of them in
full — including whole quizzes (questions, options, correct answers) and
exercises (steps with expected answers). Uploads need a course target: a
course-bound chat files into that course; a course-less chat falls back to the
**Unsorted** course (or your only course) and the dialog tells you where the
file lands. With no course to fall back to, uploads, drawing and screenshot are
unavailable.

## Dictation

Instead of typing, click the **🎤 button** in the message box, speak your
question, and click **Insert** — the transcript drops into the composer at the
cursor, ready to edit and send. A small strip with a timer and a live level
meter appears while you speak; **Cancel** (✕) discards the recording without
transcribing. Transcription uses the speech-to-text model assigned to the
*Transcribe* task (Settings → AI → Tasks for your account, or Instance AI →
Tasks for the instance-wide fallback) — the same model the note editor's
dictation uses — and your browser will ask for microphone permission once.
If no speech-to-text model is assigned, the composer shows a dismissible
notice above the input with a link to the task settings instead of the mic.

## Grounded answers with citations

Answers that make claims about your course material cite it: `[1]`, `[2]` markers
map to chips under the answer showing which document (and passage) supports them.
If a chat session is tied to a course, only that course's material is searched.

Answers that could not be grounded in your material are marked
*"Not grounded in your material"* so you know what to trust.

## Clickable item cards

When the tutor refers to something from your course — a document, one of your
notes, a concept, or a course section — the reference appears as a **clickable
chip** with an icon. Click it to jump straight to that item: documents open in
the library, notes in the note editor, concepts in the workspace Concepts tab,
sections in their workspace. Every chip refers to something that actually exists
in the course; the tutor is only allowed to reference items it was shown.

## Action proposals (you approve, then it happens)

When it clearly helps, the tutor can end a reply with a **proposal card** — for
example *create a note* with a summary it just wrote, *assign a material* to
the section you're discussing, *cover a concept* there, set the section's AI
instructions, or *generate a quiz/exercise*. Nothing happens until you click
**Approve**; you can expand the card to preview exactly what would happen, or
**Dismiss** it.

Every card shows **where it will act**: a row under the title names the target
file or note and its place in the course (e.g. *Material · integral-tricks.md ·
Analysis I › Chapter 3*). Edit/append proposals render the change as a
**formatted review** — headings and math render the way they'll read, with
changed paragraphs highlighted — and a **Raw** switch shows the exact markdown
source if you want to inspect it character by character. After approval,
material cards link straight to the created or edited material.

Two special cases:

- **Generate proposals** open the generator dialog **prefilled** with the
  suggested settings when approved — nothing is generated until you click
  Generate in the dialog.
- If the world changed since the proposal (a section was deleted, a material
  removed), approving marks the card **Out of date** with the reason instead
  of doing something wrong.

Approved notes land in the course workspace (tagged as AI-proposed) and the
card links straight to them. If you dismiss a couple of proposals, the tutor
notices and becomes more conservative about proposing.

## Client proposals (connected clients)

Notes and cards proposed by a paired local client wait for your review on the
**Client proposals** page (`/proposals`), also reachable from the notification
bell and `/notifications` (the pending count combines tutor suggestions and
client proposals, with a link to each). The page filters **Pending** or **All
statuses**, loads 50 proposals at a time with **Load more**, supports a
`?proposal=<id>` deep link, and shows a safe preview (remote images and
clickable links are not rendered) plus evidence chips and the evidence
inspector, client kind/origin, course/topic and created/expires times. Opening
a proposal shows the complete note body or card front and back in a scrollable
preview so you can review everything before approving; list rows stay bounded
previews.

Nothing is created until you confirm **Approve** in the dialog; **Reject**
creates nothing. Approval creates the note or card with the shown evidence and
offers a result link (open the note or review); no AI model runs, and approving
a card does not change your review schedule. Expired, out-of-date, rejected and
already-approved proposals show their state and create nothing; stale proposals
explain why (expired window, revoked client binding, changed/missing evidence,
invalid target or an identical card already exists). A paired client can be
granted read-only, propose-only or both scopes; when the owner enables the
stage setting and the canonical descriptor reports
`stage_platform_supported=true` (Linux/macOS; Windows v1 unsupported), **Stage
selections to claim in Study** (`study.stage`) can also be granted (stage-only
or combined), and staged selections wait on the **Staged selections** page
(`/selections`).

## Staged selections (connected clients)

When the server owner has enabled the default-off stage setting (it requires a
Study restart and is never shown in an admin UI), a paired local harness with
`study.stage` can stage one bounded selection/question without calling a model
or creating notes, cards or scripts. Study keeps the content **only in app
memory for 10 minutes**; it is not written to the database, files, logs or
backups unless you explicitly save it as evidence. The notification bell and
`/notifications` show a separate pending staged-selection count linking to
`/selections`; the harness receives a claim path like
`/selections?receipt=<id>` (deep links work; only the opaque receipt id is in
the URL).

The page filters **Pending** or **All statuses**, pages 50 rows at a time with
**Load more**, and shows metadata only (origin client/kind, intent, selection
kind, size, created/expires, status). Opening a pending selection and pressing
**Claim & preview** binds a one-time in-memory claim nonce to this window and
shows an inert plain-text preview: the selection text, optional label/question,
external/unresolved locator details (`snapshot`/`unsaved`, line/column, optional
cell unit), and any optional target hints. Target hints are **display-only**:
Study shows **“Suggested by client — choose target yourself”** and never
auto-selects a course/topic or treats the hint as authority. The preview
displays the disclosure: *“This selection came from {client}. Study has not
checked it against your materials. It stays in memory only until you claim it
or it expires (10 minutes); it is not included in backups unless you save it as
evidence. No model runs and no note or card is created automatically.”*
Remote images, HTML, Markdown and clickable links in selection content are
never rendered or activated.

Choose retention — **Excerpt** (default for non-redacted text), **Reference
only** or **Redacted** — then confirm **Save excerpt**/retention action in a
focus-trapped dialog, or **Discard** to release the payload and create nothing.
A redacted preview shows **Redacted by client** and disables Excerpt; redacted
or empty selection text defaults to **Reference only** so a silent excerpt is
never saved. Saving consumes the
receipt once into one evidence row in your profile (`evidence_kind=receipt`,
external v3 locator, unverified) and shows the result evidence id and a **View
evidence** action; no model runs and no note or card is created. A receipt
shown as already claimed by another window/session cannot be re-claimed here;
the same session can discard it to release the payload so the client can stage
again. Expired or payload-unavailable selections (after restart/logout) explain
that the content is gone and ask the client to stage again; revoked receipts and
conflicts show their honest state without clearing unrelated failures. Deep
links to foreign/unknown receipts show a hidden not-found state.

The **staged scope is only offered** in Settings → Connected clients when the
canonical descriptor reports `stage_enabled=true` from the boot snapshot and
`stage_platform_supported=true`; on an unsupported platform (Windows v1) the
dialog shows the localized platform-unsupported status and the **Staged
selections** page shows that same localized state. When the flag is off (or the
descriptor is loading/unavailable) the stage checkbox is not offered at all and
the read/propose UX is unchanged; on `/selections`, descriptor loading and
unavailable are distinct localized fail-closed states and list/detail/claim
requests wait until `stage_platform_supported=true` is confirmed. Feature-disabled
claim/list routes show **Stage selection is turned off**. There is no admin
settings page/route: the owner toggles the DB flag through the documented
ops/SQL runbook with a mandatory restart; changing the flag live fails closed
until restart, and restore forces it off and clears staged receipts/payloads.

The stdio child forwards staging to the running Study app over an authenticated
product-local loopback route (it fails closed with **Open Study Assistant to
stage a selection** when the app is not running, discovery is stale, or the
same-connection handshake fails). Platform support: Linux validates the app
process via `/proc`; macOS uses the capability/HMAC loopback fallback without
process-identity validation; **Windows is unsupported in v1** (stage selection
is not supported on this platform). Discovery is written only for exact
loopback hosts `127.0.0.1`/`::1`; `SA_HOST=localhost`, `0.0.0.0`, `::` or LAN
hosts disable it and return `stage_unavailable`; browser mode uses its actual
loopback bind host. On child startup a restore-marker/epoch mismatch exits
`epoch_unavailable` and read/propose/stage stay unavailable until the Study app
boots/resets. See [Privacy and security](privacy-and-security.md) and
[In-app backups](backup.md).

## What the AI sees

The **What the AI sees** panel (book icon, under the session picker) shows the
context offered to the tutor: the scope section for course-bound chats, the
notes it automatically considers, and every item it may reference or read.
Nothing is hidden — this is exactly the offer list.

The tutor can **READ** an offered item in full when the retrieved excerpt isn't
enough (a whole document, one of your notes). When it does, an eye-icon chip
appears under the answer marking what was read — the fetched content itself
stays out of the conversation.

## Math verification

The chat can run exact math tools before answering (deriving, solving, simplifying).
Every tool it runs shows as a **tool card** under the reply — a small line naming
the tool (e.g. `CALC`, `SYMPY`, `READ`, `PLOT`) and what it was called with. Click
a card to expand it and see the full argument and (for math tools) the exact result,
computed by a real algebra system rather than guessed.

## Tools

The **wrench button** in the chat header opens the tool catalog: every tool the AI
can use, one card per tool — expand a card to see what it does (with its scope),
its arguments (name, type, required), what it returns, and an example. Two groups:

- **Chat math tools** — CALC (numeric evaluation) and SYMPY (solve, simplify,
  diff, integrate, expand, factor, limit), the sandboxed verifiers the tutor runs
  before asserting math.
- **Reading tools** — READ fetches an offered item's full content on demand
  (up to 3 per turn, char-budgeted).
- **MCP resource tools** — external AI agents can call a local MCP server
  through `python -m studyassistant mcp` after you pair a client in
  Settings → Connected clients and configure `SA_MCP_BINDING_TOKEN`. Twelve
  read tools require `study.read` (course listing, node overview, materials,
  concepts, exercises, quizzes, notes, flashcards, course mistakes, study plan,
  due cards, node context); three proposal tools (`study_propose_note`,
  `study_propose_card`, `study_get_proposal`) require `study.propose`; and
  `study_stage_selection` requires `study.stage`, default off behind the shared
  DB flag. Proposal tools only create pending note/card proposals with owned
  evidence references and read their status — they never write, approve, run
  inference or stage a selection. When enabled, `study_stage_selection` only
  stages a bounded selection/question for you to claim and preview in Study; it
  never runs a model, reads course content or creates notes, cards, exercises,
  quizzes or FSRS state. Access is bound to the paired client's profile and
  optional course/node allowlists; no tool accepts a profile argument. The chat
  itself doesn't call these; they're listed so you can see what a connected
  agent could read, propose or stage. Remote MCP/OAuth/Cloudflare/Desktop
  support is not available and remote MCP stays off
  (`SA_MCP_REMOTE_ENABLED=false`).

## Streaming

Answers stream in token by token with live math rendering; while you wait for
the first words, an animated three-dot indicator shows the tutor is thinking.
The message box grows with your text (Enter sends, Shift+Enter adds a line), and
an empty chat opens with a few starter prompts.

## Sessions

Clicking the chat icon always opens a **new chat**: you can type, attach items
and send right away — the session itself is only created on the backend when
your first message is sent (titled from that message). Nothing is saved if you
just peek and close. Pick up earlier chats from the dropdown, or press **+** to
discard the current draft and start fresh. The **⋯ button** next to the
dropdown renames or deletes the active chat (deleting removes all its
messages).

## When a reply fails

If the tutor's task fails (for example no model is assigned to the *chat* task,
or the provider is unreachable), the panel shows a red **"The tutor failed to
answer"** banner with the underlying error instead of spinning forever — your
message stays in the conversation and you can simply send it again after
fixing the cause (check Settings → AI → Tasks for your account or Instance AI →
Tasks for unassigned instance models). A stalled
turn also times out after 90 seconds with the same banner.

## Quiz-me

Flip the **Quiz-me** toggle in the chat header and the tutor stops answering
and starts **testing you**: it asks exactly one question at a time (multiple
choice with buttons, or free text/math with an answer box), escalates as you
succeed, and briefly explains each miss.

Grading is **deterministic and server-side**: the tutor proposes the question
and its expected answer, but the app grades your reply (exact match, math
equivalence, or accepted variants) and only tells the tutor the verdict — the
tutor literally never sees the expected answer, so it cannot leak it. After
you answer, the verdict card shows whether you were right and the expected
answer. Every graded verdict **counts toward your daily answers** (streaks,
goal ring, XP) just like a quiz answer does. Turn Quiz-me off any time; it is
per-conversation.
