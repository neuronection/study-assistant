# AI layer

Nothing is hardcoded to a vendor. Providers, models, and per-task assignment are
configured in **Settings**; Gemini is just one example. **Everything can run
fully local** — llama.cpp, LM Studio, Ollama and whisper-class servers are
presets, the instance admin wizard/settings auto-detects running local engines,
and API keys are optional for local engines (no in-process ML models, ever).
Personal account settings are preset-only (no custom/local endpoints in v1);
local engines, custom endpoints and shared embeddings are managed in Instance
AI Configuration. See `../user/local-ai.md`.

## Concepts

| Concept | Where | Notes |
|---|---|---|
| **Provider** | Settings → Providers | An account/endpoint: `google`, `openai_compatible` (covers OpenAI, Ollama, LM Studio, vLLM, OpenRouter, Groq…), or `anthropic`. Local presets: Ollama (`localhost:11434/v1`), llama.cpp (`localhost:8080/v1`), LM Studio (`localhost:1234/v1`) — all keyless; `GET /providers/detect-local` probes these ports (shape-validated, localhost-only) for the wizard/settings detection. API key → OS keyring only. |
| **Model** | Settings → Models | Auto-discovered from the provider (`/models` endpoints); capability heuristics (text/vision/tools/embeddings/audio/speech) pre-fill, always user-overridable; vanished models flagged `missing` so assignments aren't destroyed. `audio` is inferred for Whisper-class ids (`whisper`, `transcribe`) and every `gemini` model (audio input on `generateContent`); `speech` is inferred for TTS-class ids (`tts`, e.g. `tts-1`, `gpt-4o-mini-tts`, Gemini TTS previews). |
| **Task** | Settings → Tasks | Fixed registry (`app/ai/tasks.py`): `ocr`*, `notes_ocr`*, `description`, `outline`, `concepts`, `quizgen`, `exgen`, `tutor`, `grade`, `chat`, `flashcards`, `embeddings`, `material_compose`, `material_translate`, `persona_localize`, `editor_transform`, `transcribe`**, `tts`†, and the `mcp_tool_call` audit ledger row. * = hard-requires a vision-capable model, ** = hard-requires a speech-to-text (audio) model, † = hard-requires a text-to-speech (speech) model (all enforced at assignment time, UI and API). Each task: assigned model + optional fallback, or **"(Inherit default)"** — a per-capability **default model** (`text`/`vision`/`embeddings`/`stt`/`tts`/`decision`, `default_task_assignments`) supplies any task without a custom model; a custom model on a task is an override that shadows the default. |

### Task scope policy (plan 260 T5)

Every `TaskDef` must declare `scope_policy` (required keyword-only field, no
default) as `system_only` or `user_overridable` (`TaskScopePolicy`):

| Policy | Tasks | Behavior |
|---|---|---|
| `system_only` | `embeddings`, `mcp_tool_call` (MCP client invocation audit ledger; no gateway model call) | Resolution ignores every personal/course layer and any stray user/course row (effective owner/course `None`), resolving only system task/default rows. Omitted from `/api/v1/me/ai/tasks`, `/api/v1/me/ai/tasks/defaults`, course task/default lists, and rejected with 422 on personal/course task/default/provider set-default writes and personal provider setup binding/capability/model creation. Callers run with system scope. Embeddings vector spaces are unchanged. |
| `user_overridable` | the other 17 tasks (`ocr`, `notes_ocr`, `description`, `outline`, `quizgen`, `exgen`, `concepts`, `tutor`, `grade`, `chat`, `flashcards`, `material_compose`, `material_translate`, `persona_localize`, `editor_transform`, `transcribe`, `tts`) and all decision defaults/kinds | Full chain below: course override > course default > user task > user default > system task > system default > unassigned. Personal/course surfaces show and accept overrides. |

Capability-default slots inherit the policy of their requiring tasks
(`default_scope_policy`): only `embeddings` is system-only today; decision
default/kind slots have no task row and are `user_overridable`. `persona_localize`
is user_overridable for the user route (owner scope) while the admin system
persona route passes no owner so personal overrides never affect system persona
metadata. `mcp_tool_call` is a registered system-only ledger task written by
`audit_mcp_invocation`; it is not resolved through the gateway.

### Account and per-course overrides

Every generation call carries an optional `course_id` into the gateway. Scope
is owner-aware: Study has no tenant layer, so personal AI settings are keyed by
`users.id` (shared across all profiles of an account) and course work resolves
its account through the course owner (`courses.profile_id → profiles.user_id`).
The resolution chain for an ordinary task is (lowest → highest priority):

1. **system capability default** (`default_task_assignments`)
2. **system task assignment** (`task_assignments`)
3. **user capability default** (`user_default_task_assignments`)
4. **user task override** (`user_task_assignments`)
5. **per-course capability default** (`course_default_task_assignments`) — set in the workspace root Settings tab's *Default models* card
6. **per-course task override** (`course_task_assignments`) — the Tasks list below it

Each slot (model / fallback) is resolved independently; an unset level never
blocks a lower one except by a higher level setting that slot. `system_only`
tasks (currently `embeddings` plus the `mcp_tool_call` ledger row) short-circuit
every personal/course layer and ignore stray rows; personal models/tasks cannot
declare or assign them. Decision capabilities use the same scope chain over
decision kind rows and the `decision` default slot (all `user_overridable`);
the personal defaults view reports inherited scope from the actual selected
layer (user vs system default), not a guessed label. Threading covers all course-scoped generators —
quiz/exercise/flashcard generation, compose, chat, tutor hints, rubric grading,
drills, pattern discovery, outline, organizer, concepts, note drafting/actions,
material index cards and OCR — while embeddings stay global (search
infrastructure). Course deletion purges both course tables; deleting a model
nulls it out of every row.

**Personal `/api/v1/me/ai` surface.** Account-scoped provider/model/task
settings live behind owner-implicit routes (no admin requirement and no
step-up; every lookup is restricted to the authenticated account, cross-user
and system ids are hidden-404, and an admin sees only their own personal rows
here). Personal setup is preset-only; personal models/catalogs never accept
system-only capabilities (`embeddings`) and personal/course task/default
surfaces omit and reject `system_only` tasks by policy. System-scoped `/api/v1/providers`, `/api/v1/models` and
`/api/v1/tasks` administration stays admin-only with a fresh `AI_CONFIG`
step-up proof (including `PUT /providers/{id}/set-default`), resolving the
target row/404 before the proof challenge; admin system routes cannot address
personal rows. Every request-supplied `course_id` is validated against the
bound profile before AI resolution (hidden 404), and an explicit `owner_user_id`
that differs from the course owner is rejected in `resolution.effective_scope`
as defense in depth. Personal `/api/v1/me/ai/*` requests ride the AI rate-limit
bucket. Provider errors surfaced by setup/test/discovery/remote-model routes
are bounded and sanitized (URL query/userinfo, bearer/API-key shapes and the
live key stripped); Google outbound requests carry the key in
`x-goog-api-key` rather than a query parameter. The decision resolver cache
holds key-free resolutions only (resolved per call, bounded LRU, invalidated on
provider/model/task/user mutations and restore). Course task/default DTOs
expose `is_owner`, `has_override`, override and global scope fields so the
course settings UI can label inherited personal vs instance models and redact
foreign-admin owner-personal overrides; a course owner (including an admin
owner) may select personal models/defaults, while a foreign admin sees only
system models and null owner-personal metadata except `has_override`.

## Context engine (`app/services/context.py` — Phase 10A)

One resolver assembles **what any AI task sees**. A `ContextSpec`
(`course_id`, `node_id`, `scope: node|subtree|course`, `include/exclude_material_ids`,
`note_ids`, `concept_ids`, `hint`, retrieval query + budgets) resolves to a
`ContextBundle`:

- **Scope → material set**: direct links (node), subtree roll-up (subtree — the
  default; the course root degrades to unfiltered course scope), or whole course;
  include/exclude applied on top, all validated intra-course (422 otherwise).
- **Retrieval**: chunk-level **hybrid** search — FTS ranking RRF-fused with
  sqlite-vec chunk vectors when a query embedding exists (graceful FTS-only
  fallback). This fixed the pre-Phase-10 gap where chunk retrieval ignored
  embeddings entirely.
- **Manifest + prompt render**: numbered sections (study scope + objectives,
  AI instructions, materials with index-card summaries `[M#]`, focus concepts
  `[C#]`, attached notes `[N#]`, **structure in scope** — parent/siblings/
  current/children as `[T#] title (relation) — summary`, cap 24
  and numbered source excerpts) with per-section budgets — one implementation
  shared by quizgen/exgen/flashcards.
- **AI hints**: `tree_nodes.ai_hint` (root = course-level guidance) is inherited
  from every ancestor of the scope node (most-specific last) plus the one-off
  `hint` from the request. Edited in the workspace overview.

`POST /ai/context/preview` returns the same bundle's stats + rendered prompt (no
LLM call) — this powers the generate dialog's "exactly what will be sent"
preview. Chat keeps its own context assembly for now (deferred slice 10E).

## Entity mentions (Phase 11A)

The manifest handles are a **two-way protocol**: the model may *use* the handles
in its output and the app resolves + renders them as clickable cards.

- **Registry** (`app/ai/mentions.py`): per-call from the bundle
  (`ContextBundle.mentions()` — materials `[M#]`, notes `[N#]`, concepts `[C#]`,
  scope node + children `[T#]`; `Q#`/`E#` reserved for quiz/exercise contexts).
  Handles are real ids, so they are stable. **Chat accumulates the registry over
  the session** (`chat_sessions.mention_registry`): a handle assigned once never
  changes meaning between turns; chat also offers the session's scoped material
  titles (cap 30) regardless of per-turn retrieval.
- **Parsing**: regex over model output; only registered handles resolve (stored
  on `chat_messages.mentions`; unknown/out-of-course handles stay literal text —
  never an error). Quiz explanations and exercise step/context blocks carry
  `mentions` on their text blocks; they surface in answer feedback and render as
  cards.
- **User attachments (composer "+")**: `POST /chat/sessions/{id}/messages`
  accepts `attachments: [{kind, id}]` (`material|note|quiz|exercise|node|course`,
  ≤10). The service resolves each to a registry entry (title + summary: index
  card for materials, note excerpt, question/step counts for quiz/exercises,
  description for courses — `course` maps to its root node as a `[T#]` ref),
  merges them into the **session registry** before the turn, and stores them on
  the user message (rendered as chips). The model-visible user turn gains an
  explicit "The student attached these items" line with the handles. Chat file
  uploads ride the normal material pipeline (upload → *Chat uploads* folder →
  ingest), so an uploaded file becomes a READable `[M#]` once processed.
- **Contract**: `mentions_in_range` is **advisory** in the chat contract —
  violations never block or repair, but are logged (`mentions_advisory` via
  structlog) as the rollout signal for tightening it later.
- **Frontend**: one `EntityMention` chip component (`features/ai/`) used
  everywhere — chat bubbles, block rendering (inline in markdown via
  `mention:`-protocol links + the standalone `mention` block type). Routing:
  M → library, N → note page, C → workspace concepts tab, T → node workspace,
  Q/E → runner/player.

## Chat on-demand context (Phase 11B)

Chat is now **manifest-first** and shares the Phase-10 context pipeline:

- Course-bound sessions build a `ContextSpec` (subtree scope at the session
  node, the user message as retrieval query) and resolve it through
  `ContextResolver` — so chat retrieval is the same **hybrid** FTS ⊕ sqlite-vec
  fusion as every other task (the FTS-only gap is closed), scoped to the
  session's subtree materials. 4–6 chunks still seed the prompt for grounding
  and citations. Unbound sessions call the hybrid retrieval directly.
- The prompt carries the **referenceable-items manifest** (registry with
  index-card summaries) *before* the sources: materials, notes, the scope node.
- **Course-structure block**: the prompt opens with the tree
  neighborhood of the attached node — a `Location:` breadcrumb, the parent
  node, siblings and children as `[T<id>] title — summary` entries (≤8 per
  group, summaries capped at 80 chars; course-level sessions list the root's
  chapters instead). All rendered nodes are **registered as `T#` handles**,
  so the model can READ neighbors and target them (tools, proposals) —
  placement questions ("would this fit better in a sibling?") are answerable
  without extra context.
- **`READ <handle>` tool**: deterministic fetch of an offered item's content
  (latest material extraction markdown / note body incl. drawing OCR / concept
  description / node summary+objectives **plus registered children and
  placed-material handles** / **quiz** title + questions with
  options and correct answers / **exercise** title + steps with expected
  answers), char-budgeted at 4k. READ has its own budget (**3 per turn**)
  separate from the 2 math-tool rounds; unknown or out-of-scope handles return
  an error line to the model instead of content. Materials that are still
  ingesting return a "still being processed" note (not recorded as a read).
  READ results are model-only — tool logs are never part of the stored answer;
  what was read is recorded per message (`chat_messages.reads`, migration
  0023) and shown as read indicators in the UI. `tool_round` stream events
  carry a `phase` (`read`/`math`/`mixed`) so the UI can say what is happening.
- **`STATE <widget_id>` tool**: deterministic read of an interactive widget's
  state the tutor showed earlier in the conversation (checklist/slider/choice/
  numberline/…), returned as JSON, model-only (never stored in the answer).
  State is written by `PATCH /chat/messages/{id}/state` (RFC-6902 JSON-Patch,
  the D `apply_patch` reducer) into `chat_messages.state`; STATE has its
  own 3-per-turn budget and an unknown-widget error line.
- **Tool doc single source**: the chat system prompt's tool documentation is
  generated from `CHAT_TOOL_CATALOG` (`build_tool_doc`), which also feeds
  `GET /ai/tools` — the prompt and the Tools dialog cannot drift.
- **Context panel** (`GET /chat/sessions/{id}/context`): session scope node,
  auto-context (latest-notes slot), and the accumulated mention registry —
  rendered as the collapsible "What the AI sees" panel in the chat sidebar.

## HITL proposals (Phase 11C)

The model may end a chat turn with **up to three** fenced action proposals
(raised the cap from one; each is an independent row and card):

    ```proposal
    {"action": "create_note", "title": …, "body_md": …, "node_id": int|null}
    ```

- **Whitelist + validation** (`app/ai/proposals.py`): one pydantic schema per
  action, registered in `PROPOSAL_ACTIONS` (payload model + prompt grammar line
  + flags) — the system-prompt grammar is assembled from the registry, and a
  completeness test locks every action to an executor (`services/platform/
  proposal_actions.py` `EXECUTORS`) or an `api_executed` marker. The
  `proposal_valid` contract also checks `node_id` payloads against the
  session course's tree at proposal creation (`prep.context`
  carries `course_node_ids`) — an invented node id triggers a repair round
  instead of an approve-time stale surprise. **`attach_link`
  {url, title?, node_id?}** is the chat path to
  material: the payload validator requires an http(s) URL at proposal
  creation, approval executes `MaterialsService.create_link` (per-course
  normalized-URL dedupe, optional node placement), and the card previews
  title + domain — there is no other chat-to-material path (no auto-import,
  no auto-attach). 11C2 adds
  `assign_material` {material_id, node_id}, `cover_concept`
  {concept_id, node_id}, `set_node_ai_hint` {node_id, hint}, `generate_quiz`
  {topic?, count, difficulty?, node_id?}, `generate_exercise`
  {topic?, steps, difficulty?, node_id?}. **Anchored edits** add the content-edit
  actions `edit_note` {note_id, new_body_md, reason?} and `append_note`
  {note_id, markdown, heading?}: at proposal creation the server captures the
  target note's current markdown into the payload (`original_md`, via
  `capture_proposal_snapshot` — the model never supplies originals), the card
  renders the change as a formatted diff review (see below), and approve-time
  execution
  refuses when the note's current body no longer matches the snapshot
  (status `stale`). Edits/ appends go through `services/content/notes.py`
  `save_note_body` — the same versioned path the notes PATCH endpoint uses
  (`NoteVersion` rows, cause `ai-edit`). slice C extends the same
  pattern to materials: `edit_material` {material_id, new_markdown, reason?}
  and `append_material` {material_id, markdown, heading?} snapshot the latest
  extraction's markdown, execute through `MaterialsService.edit_extraction`
  (new extraction version + rechunk + FTS), enqueue a `postprocess` job, and
  the approve endpoint wakes the job runner. Slice D makes generation
  proposals context-aware: `generate_quiz`/`generate_exercise` payloads gain
  `material_ids`/`note_ids` (≤10 each), `instructions`, and quiz-only
  `question_types` (validated against the `QUESTION_TYPES` vocabulary, now
  single-sourced in `core/vocab.py`) + `shuffle`; the `proposal_valid`
  contract additionally cross-checks those id lists against the turn's
  offered mention refs (`validate_proposal_context` — unoffered ids trigger a
  repair round), and approve hands the full payload to the generator dialog
  which pre-seeds context materials, notes, instructions and quiz options.
  Slice E adds `generate_flashcards` {material_id?|note_id?, count} (open-dialog
  dispatch like the other generate actions; the card passes the source into the
  flashcards dialog), plus the create actions `create_material` {title,
  body_md, node_id?} — executed through `MaterialsService.create_text` +
  standard ingest + AI-proposal node link, previewed as markdown on the card —
  and `create_concept` {name, description?, node_id?} — idempotent
  concept-create + optional node coverage link. Slice F adds the `FIND` tool:
  course-scoped local search over materials (hybrid FTS/vector via
  `services/search/materials.hybrid_search`) and notes (`search_text` match),
  returning up to 10 titled handles that are registered into the mention
  registry so `READ` can fetch them — "find my notes on X, then READ" works in
  one turn. Budget 2/turn; wired into both engines and the degraded prompt
  grammar. Slice G extends the read tools: `NODE_CONCEPTS` (promoted from
  MCP-only), `NODE_FLASHCARDS` (counts + due fronts, never backs), and three
  course-scoped tools — `MISTAKES` (recent wrong answers + top error tags +
  active discovered patterns), `PLAN` (exam date, open plan items, overdue
  count, readiness via the shared `exam_status` reader with its honest
  not-enough-data state) and `DUE` (due-card overview). Resource tools gained
  a `course` argument kind resolved from the chat session; the MCP server
  exposes the same five additions. **`NODE_MATERIALS`** joins the
  chat toolset (materials placed at a node, direct links only in chat; the
  MCP server tool keeps the children variant) — results register `M#`
  handles so a follow-up `READ` opens the material. Slices H+I close the organize/planner
  gaps: `move_to_node` {kind: note|quiz|exercise|material, id, node_id}
  reuses the placement-node moves, `tag_note` {note_id, add[]} normalizes and
  merges tags, `set_exam_date` {exam_date} writes the course exam date,
  `generate_plan` executes the deterministic planner (refuses honestly when
  no exam date exists yet), and `add_plan_items` {items: [{title, due_date |
  days_ahead, kind}]} inserts manual plan items with kinds from the
  `PLAN_ITEM_KINDS` vocabulary. Payloads stay JSON-serializable
  (`model_dump_json` round-trip) so dates persist as ISO strings.
  At creation the server also enriches every diff/create payload with display
  info (`resolve_proposal_target` in `proposal_actions.py`):
  `target_kind` (note|material|concept), `target_name` (note title / material
  title / title-name), and — when the payload carries a course
  `node_id` — `target_node_id` + `target_node_path` (course-rooted title
  breadcrumb). The card renders this as a target row under the header so the
  user always sees **which file and which section** a proposal touches, and an
  executed material proposal links to `/library/$materialId` (result
  `material_id`). Diff reviews (`edit/append_note`, `edit/append_material`)
  render **formatted by default**: the library `MarkdownDiffView`
  (`markdown-diff-view` shim) compares markdown blocks and renders each through
  the chat-markdown surface, so math/headings/tables read as they will after
  approval; a Raw toggle switches to the source-precise `TextDiffView`.
  The `proposal_valid` contract
  constraint (blocking, course-bound chats only) checks fence count (≤3),
  JSON, action whitelist, and payload shape — violations trigger the normal
  repair loop; anything still invalid after repair is stripped from the stored
  message. Proposal blocks are removed from the stored markdown; the card is
  the UI.
- **Storage** (`chat_proposals`, migration 0024): message, action, payload,
  status `proposed|approved|dismissed|executed|stale|conflict` (the
  `ChatProposalStatus` vocabulary), result, timestamps. Surfaced
  on the messages API (`ProposalOut` cards per message).
- **Conflict re-diff instead of stale**: when an
  edit-in-place proposal is approved after its target changed, the approve
  endpoint refreshes the snapshot, re-resolves anchored `text_edits` against
  the current content (anchors that no longer match → honest `stale`), flips
  the card to `conflict` with an explanatory result note, and shows the
  recomputed diff — the user approves again to apply the refreshed change
  (approving twice in a row means the content moved twice; each refresh is
  re-reviewed). Full-body proposals replace the moved content on the second
  consent; anchored ones preserve the user's interim edits. Target-gone is
  still terminal `stale`.
- **Resolution feedback**: the next turn's system
  prompt carries a structured `PROPOSAL OUTCOMES` block — action, status and
  target for every card resolved since the model last acted (tracked via the
  session context's `proposal_feedback_ids`, capped), with the rule "do not
  re-propose the same change unprompted"; this complements the existing
  dismissal-count note.
- **Rendered previews**: content-bearing cards are
  readable at a glance — a Preview (eye) button and a clickable card subject
  open `ProposalPreviewModal` (`features/ai/`, library `PanelModal` +
  `MarkdownSurface`), rendering the create's `body_md`, the edit's resolved
  result, or the append's merged preview through the same math/mermaid/table
  surface the chat and viewers use; create-note cards also gained the inline
  rendered body create-material cards already had. Generation proposals
  (`generate_*`, compose) honestly have no preview — their content does not
  exist until the student approves and the generator dialog runs.
- **Cross-session surface**: `GET /chat/proposals`
  (status filter + id-cursor pagination, profile-scoped via the
  proposal→message→session join, rows carry `session_id`/`message_id` for
  deep links) makes pending cards resolvable outside the transcript; the
  computed `GET /notifications` aggregate gains `pending_proposals` (no new
  tables), the bell lists the count linking to `/chat`, and the chat rail
  entry shows a badge (sharing the bell's query cache). One shared card
  serializer (`proposal_out`) feeds the WS event, the message payloads and
  the list — no hand-synced shapes.
- **Execution is click-gated**: `POST /chat/proposals/{id}/approve` is the only
  path that executes — `create_note` places a real note through the same
  placement rules as the notes API (`TreeService.placement_node`), tagged
  `ai-proposal`, audited to `ai_interactions` (`context_type=proposal`).
  `assign_material`/`cover_concept`/`set_node_ai_hint` run through
  `services/proposal_actions.py` with **execute-time revalidation**: targets
  are re-checked against current state at click time; already-satisfied actions
  complete as `executed` with a no-op note; invalid targets (node deleted,
  cross-course id) mark the card **`stale`** with the reason — never a silent
  failure. `generate_quiz`/`generate_exercise` never auto-run: approve marks
  the card `approved` and returns `open_dialog` params; the UI opens the
  GenerateDialog **prefilled** — the Generate click inside the dialog is the
  real approval. Approve on a non-`proposed` card is a 409; execution never
  happens without the click. `POST /chat/proposals/{id}/dismiss` records
  dismissal; after **2 dismissals** in a session the system prompt gains a
  "the user dismissed earlier proposals" note (more conservative proposals).
- **Anchored text edits**: `edit_note`/`edit_material`
  payloads accept an optional `text_edits` list —
  `{op: "replace"|"append"|"prepend", find?, text}` (≤10 ops, ≤2000 chars
  each) — as the targeted alternative to full-body replacement
  (`new_body_md`/`new_markdown` and `text_edits` are mutually exclusive; the
  prompt grammar steers the model to anchored edits for targeted changes).
  Ops resolve **server-side at proposal creation** (in `finalize_turn`, right
  after `capture_proposal_snapshot`): they apply in order, each anchored
  against the previous result, a `replace` anchor must match the current
  content **exactly once** (`anchor_mismatch` / `anchor_ambiguous` drop
  codes otherwise; both instructions at once is `conflicting_edit`), and the
  resolved body is stored as the payload's `new_body_md`/`new_markdown` — so
  the approve path, snapshot staleness, version creation and the formatted
  diff are all reused unchanged; only the diff is now surgical. The raw ops
  stay in `payload.text_edits` (audit + the card's "Suggested changes"
  summary rows). No migration (payload JSON).
- **Frontend**: `ProposalCard` (`features/ai/`) — status badge (incl. stale +
  its explanation), expandable payload preview, Approve/Dismiss with pending
  state, deep-link to the created note, "Open generator" for approved
  generate-* cards (mounts the shared GenerateDialog prefilled).
- **Capability discovery + drop visibility**:
  the tools catalog lists the proposal families as first-class **capabilities**
  — `PROPOSE_EDITS` and `PROPOSE_GENERATIONS` (`ai/tools.py`
  `CHAT_CAPABILITY_CATALOG`, `kind: "capability"` + `hitl: true`, the
  `ToolEntryKind` vocabulary) — so the Tools dialog shows that the tutor can
  *propose*, with the library `ChatToolsCatalog` warning-tone "HITL action"
  badge. Capabilities are excluded from the executable grammar
  (`build_tool_doc`, `native_tool_schemas`, `TOOL_LINE_RE`) and
  `run_tool_line` refuses them; the `/ai/tools` endpoint is the single
  registry-driven source. Proposals that never survive validation are no
  longer invisible: `extract_proposals_with_drops` returns one stable reason
  code per dropped fence (`invalid_json`, `not_object`, `unknown_action`,
  `schema`, `cap`), finalize appends a human summary line to the message
  warnings ("N suggested action(s) dropped (…: …)") and persists the codes in
  `trace.proposals_dropped`.
- **Full grounding gate**: every singular target id is
  checked against the offered manifest at contract time — `ProposalActionSpec`
  carries declarative `context_ids` (field → ref-kind) for
  edit/append/tag/assign/flashcards payloads, `move_to_node` checks its
  kind-conditional `id`, and invented ids trigger the repair round instead of
  approve-time stale surprises (`cover_concept` stays exempt: concept ids come
  from NODE_CONCEPTS tool results, which are not registry handles, and
  approve-time revalidation covers them). On top, edit-in-place actions — the
  snapshot-bearing `edit_note`/`append_note`/`edit_material`/`append_material`
  — are **read-before-edit gated**: the target's full content must have been
  READ this turn (`grounded_refs` accumulates successful READ tool results
  across repair rounds; `validate_proposal_grounding` enforces it in the
  contract with an `unread_target` violation that names the exact
  `READ [N#]` call, and `filter_ungrounded` drops still-ungrounded proposals
  at finalize with the `ungrounded` drop code instead of creating cards
  doomed to stale). `PROPOSAL_DOC` teaches the READ-first rule.

## AI-composed material (`material.compose` — Phase 11D)

New `material_compose` task (text-capable; seeded TaskAssignment + skill
`material.compose`). The AI writes **real study documents** — indexed,
searchable, citable, assignable, printable — not throwaway artifacts.

- **Pipeline** (`app/pipelines/compose.py` on `TaskRunner.run_text` — new
  markdown variant of the uniform runner with the same repair loop + audit):
  brief (kind, title, instructions, optional extra material) + a
  `ContextBundle` → markdown draft → deterministic validators (length
  400–60k chars, mention handles in range) → repair loop (2 rounds) →
  `MaterialsService.create_text` (`.md` material) → **standard ingest
  pipeline** (chunks/FTS/embeddings/index card — the material is queued like
  any upload) → auto-assign to the scope node with an "AI-composed" rationale.
- **Self-exclusion by construction**: `ContextSpec.exclude_ai_composed` —
  compositions resolve context with `provenance IS NULL` materials only, so a
  composition never grounds on a prior composition (compounding-hallucination
  guard). Chat retrieval keeps composed materials: they are your study docs.
- **Provenance** (`materials.provenance` JSON, migration 0025):
  `{source: "ai-composed", kind, model}` plus optional `coverage` and
  `needs_review` (below) — surfaced on material payloads and
  rendered as the `AiBadge` in the library grid and workspace material rows.
  (Not-AI provenance sources exist too: `{source: "derived",
  from_material_id, from_version}` marks a user-triggered "Save as material"
  extraction copy — which carries no AI badge.)
- **Math lint is advisory + sampled**: up to 5 LaTeX spans per document are
  parse-checked (`parse_math`); failures are logged, never blocking.
- **Coverage accounting + `needs_review` gate**:
  retrieval coverage is measured deterministically — `ContextBundle.coverage`
  reports `{total, covered, missing_ids}` over the manifest's candidate
  materials (covered = ≥1 retrieved chunk carries the material's id; zero LLM
  involvement). When a scope holds **≥ 8 candidate materials** and the first
  round covers **< 50 %**, the resolver runs one **diversified second round**
  (query = node title + the node's concept names + first objectives; deduped
  by the opaque chunk-id **string**, never numeric coercion; total capped at
  `max_chunks × 2`) before giving up. Compose
  records the post-round coverage in `provenance.coverage` and the context
  audit stats, and sets `provenance["needs_review"] = true` when coverage is
  still < 50 % at ≥ 8 materials — the flag `formula_sheet` already used, now
  surfaced **generally**: the GenerateDialog result state names the shortfall
  ("Built from 8 of 14 materials — 6 weren't retrieved.") and shows a review
  warning whenever `needs_review` is set (finally giving formula_sheet's
  dormant flag a UI consumer). Regenerating with recovered coverage clears
  the stale flag; never LLM self-assessment.
- **Orphan-material awareness**: `ContextSpec.include_unassigned`
  (default off) merges course materials with **no placement anywhere** — the
   definition (`services/knowledge/placement.unassigned_materials`:
  ready material visible at no node by direct link and not a folder member) —
  into the node/subtree candidate set; course scope already includes
  everything and ignores the flag. `POST /materials/compose` accepts
  `include_unassigned`; the GenerateDialog's compose task queries
  `GET /courses/{id}/materials/unassigned` at node/subtree scope and shows an
  opt-in notice (checkbox off by default) with a link to the course Materials
  tab for placing them properly. Chat's `compose_material` proposal is
  untouched.
- **Kinds**: study guide, summary sheet, practice set, error recap, mindmap
  (a markdown outline rendered as an interactive, collapsible mindmap via
  `markmap` in `MindmapViewer`). Mindmap branches are selectable and open an
  `EntityActionMenu` (generate/ask/note/course-section/CRUD) — the selected node's
  label becomes the generation `topic` and an LLM hint carries the whole mindmap
  (capped) plus the selected node through `context_hint`. Every AI (or manual)
  mindmap edit saves a new extraction version — restorable from the viewer's
  History dialog (restore = one more version, never destructive).
- **`formula_sheet`**: deterministic collector first — math spans
  from course notes (incl. drawing OCR) and latest material extractions,
  whitespace-normalized dedupe, trivial arithmetic dropped, grouped by source
  node (cap 40/node); 422 when the course has no formulas yet. The LLM only
  organizes/titles/hints with copy-exactly rules; the output is then **stripped
  of any formula not in the collected set** (no invented formulas, guaranteed)
  and flagged `needs_review` in provenance when >20 % was stripped. Root
  study-launcher entry; one live sheet per course root (below).
- **`practice_set` through deterministic validators**:
  composing a practice set no longer trusts freeform markdown. The model
  authors **structured JSON items** (`stem_md`, `answer_kind`, `answer`,
  `choices?`, `solution_steps?`) restricted to the server-verifiable kinds
  (`single`, `multi`, `truefalse`, `numeric`, `equation` — client-executed
  kinds like `code` stay out), through `run_json` with the
  `PracticeSetOut` schema, the `material.compose_practice` skill (seeded;
  skills-version edits apply) and the same 2-round repair loop with validator
  feedback (exhaustion → `ComposeError` → 422). Validation is deterministic:
  the quizgen-derived answer-validation chain
  (`services/study/answer_validation.py` — shape/sanity per kind, distractor ≠
  answer via the SymPy equivalence chain, extracted mechanically so quizgen's
  golden-set contract is unchanged), plus stems non-empty, 1–30 items, and
  SymPy parseability for equation answers. Validated items render to the same
  markdown contract as before (numbered problems, **Answers** section at the
  end — the reader/ingest path is unchanged) and the structured items +
  per-item checks ride `provenance["practice_items"]` (free for future
  interactive practice; still no migration).
- **Compose as a cancellable job**: `make_compose_handler`
  (`pipelines/compose.py`, registered as the `compose` job type) runs the same
  `ComposeService.compose` path behind the job infra — progress
  (10 context → 30 compose → 90 persist → 100), cancellation checkpoints at
  job start, post-resolve and post-compose (mid-LLM-call cancel is unsupported,
  same granularity as genesis), and honest run-time re-resolution of the
  live-artifact/regenerate decision (a material created between enqueue and
  run fails the job honestly instead of silently duplicating; no material id is
  frozen in the payload — the request body is the only state, and the resulting
  `material_id` is written into the payload on success so `JobOut` surfaces
  it). **`POST /materials/compose/async`** takes the same `ComposeIn` body,
  pre-validates the context with `max_chunks=0` (fail-fast 422 without
  generating) and the live-artifact 409 at enqueue, then enqueues and returns
  `{job_id}`; the sync endpoint keeps its exact contract (chat-approve and
  programmatic callers). Supporting endpoints: **`GET /jobs/{job_id}`** (single
  job status — previously only list/summary/types existed) and
  **`POST /jobs/{job_id}/cancel`** (queued jobs claim-cancel directly; running
  jobs set the cooperative flag; finished jobs 409). The GenerateDialog now
  always composes through the async path: submit → poll the job (progress line,
  cancel button) → on success fetch the material and show the slice-A result
  state; chat-approve stays synchronous.
- **`cheat_sheet` / `node_review` (organizer artifacts)**:
  the Phase 8E organizer outputs persist as real materials with provenance
  kinds `cheat_sheet` / `node_review`. Cheat sheets follow the **one-live-artifact
  rule**; review reports are **dated** ("… — Review YYYY-MM-DD", same-day rerun
  updates that day's report — the trend is the value). `node_review` is
  **excluded from AI retrieval** (`RETRIEVAL_EXCLUDED_KINDS` — filtered from the
  materials manifest and chunk candidates in every scope branch) so meta-content
  ("no material covers X") never leaks into quiz/tutor context; cheat sheets
  participate normally.
- **`lesson` (course genesis)**: an **expository lesson**
  on the node's topic — definitions → explanation → worked example → common
  pitfalls, no fabricated citations. Unlike the revision kinds above, a
  lesson's **source is model knowledge**: the ContextSpec rides with whatever
  material the node already has (none at genesis time) and the prompt says so
  explicitly; retrieval posture is unchanged (`RETRIEVAL_EXCLUDED_KINDS`
  untouched — lessons are study content, quotable by the tutor). The
  one-live-artifact rule applies per (node, `lesson`); regenerating revises the
  user's edits via the `{existing}` revision slot. Genesis generates
  one lesson per depth-1 node through this kind.
- **One live artifact per (node, kind)**: `POST /materials/compose` looks for a
  material of the same kind at the placement node — found without `regenerate` →
  **409** (no silent duplicates); with `regenerate: true` → the output is saved
  as a **new extraction version on the same material** (restore history free)
  and the existing markdown — including the user's manual edits — is injected
  into the prompt as *revision context* ("revise, keep their valid additions").
  The GenerateDialog surfaces the existing artifact as a banner (Open existing /
  Regenerate). Same-node regenerate + one-live rule also governs the cheatsheet
  endpoint; `GET /nodes/{id}/artifacts` exposes the live sheet, review history
  and (with `?kind=`) any kind.
- **Entry points**: workspace overview "Compose study material" (GenerateDialog
  `compose` preset — kind selector, title, instructions, scope picker, context
  preview), the study launcher's kind grid, and the chat `compose_material`
  proposal (approve composes synchronously with the session's scope). A related
  deterministic sibling — the exercise-completion **session summary note** — lives
  on the exercise session endpoint (11E), not the LLM compose path.

**Rubric-graded exercise steps**: free-form kinds (`explain`,
`error_spot`, `correct_solution`) run deterministic checks first (line picks,
exact fixes) and only fall through to the `grade.freeform` skill — verdict
(correct/partial/incorrect) + score + per-row rationale, validated and
audited like every task; the rationale is stored as step feedback and the
stage line is marked AI-graded.

`notes_ocr` (handwriting OCR) now also resolves through
`SkillService` (`notes.transcribe`) rather than a hardcoded prompt (11E).
The seed prompt is **extraction-only and subject-agnostic**: output exactly the text
written in the image (LaTeX for any math that is present, plain text otherwise, in
reading order), never describe the image, empty output when nothing is legible.
The page-OCR prompt (`ocr.page` / `ocr` task) uses the same conditional rule
("if the page contains mathematics, render it as LaTeX") — neither prompt assumes
the content is math. The OCR engine now *resolves*
this seeded skill — `SkillService.resolve("ocr.page")` once per ingest job,
threaded into `GatewayOcr` as the system prompt (same hardcoded text as the
seed as fallback; always win when a version is active), and the document
title is threaded as page `context` (`Transcribe this page. Document: {title}`).
Editing `ocr.page` in Settings changes page OCR; the notes/drawing paths
(`notes.transcribe`) are unchanged.

**OCR payload efficiency**: every image sent to a vision task
passes through `app/ocr/imaging.prepare_ocr_image` at the engine boundary — the
long edge is capped (profile preference `ocr_image_max_edge`: Off / 1024 /
**1568 default** / 2048 px, edited in Settings → Tools → Search & OCR) with a LANCZOS
downscale, then the image is re-encoded as flattened-RGB **WebP q85** (JPEG
fallback). It applies uniformly to drawings, quiz-answer recognition, uploaded
images and rasterized PDF pages; stored blobs keep their original quality, and a
decode/encode failure passes the original bytes through.

**Drawing OCR is a background job**: `POST/PUT …/drawings` and `…/reocr` save the
drawing, enqueue a `drawing_ocr` job and return immediately (no more blocking on
the vision model, no more 502s — failures are retriable jobs in the activity
rail). The handler transcribes from the stored PNG, bumps `ocr_version`, refreshes
note search text / material FTS and clears `ocr_job_id`; the UI shows a
"Transcribing…" placeholder and picks the transcript up over the `jobs:{id}` WS
topic. `ocr_job_id` is serialized only while its job is queued/running, so a
crashed backend can never leave a stuck pending state, and re-OCR returns 409
while a job is live.

**Material drawings**: text/markdown materials carry drawings
(`material_drawings`) referenced from the extraction markdown with
`![drawing](sa-drawing://{id})`. Their OCR text joins the material's FTS and is
appended to the **chunk source** in `edit_extraction`/ingest, so hybrid retrieval
(and therefore quiz/exercise/chat generation context) can quote handwriting in
materials exactly as it does for notes. The same `notes_ocr` engine transcribes
material-drawing PNGs through the material drawing endpoints.

## Course genesis

Topic → studyable course, scaffold-then-generate (never a one-shot blob):

1. **Draft** — `POST /courses/genesis/draft` (`{topic, level?, ground?}`, level ∈
   `school | university-intro | university-advanced`) runs the existing
   `outline` task (per-course/task model resolution) with the
   `course.genesis` system prompt and deterministic validators (shape, ≤2
   levels, ≤30 chapters × ≤15 sections, 1–3 one-line objectives per section,
   title/subject/goals normalization). No DB writes — the draft goes back to
   the dialog for review. With `ground: true` **and** a configured web search
   provider, three deterministic SEARCH queries (`<topic> overview / key
   concepts / curriculum`) feed titled excerpts into the outline prompt and the
   source URLs return on the draft; commit appends a
   "Drafted with sources: …" footer to the course description. Search
   failures degrade silently to an ungrounded draft.
2. **Review** — the `GenesisDialog` (step 2) lets the user edit course title
   and every chapter/section title before anything is created.
3. **Commit** — `POST /courses/genesis` (`{draft, lessons, quizzes,
   flashcards}`) creates the course (`origin=genesis`), a node per chapter and
   section (each node's `ai_hint` carries its objective — feeding every later
   AI task in the subtree), then estimates the task count =
   chapters × selected options and enforces the **budget cap** (profile
   preference `genesis_task_cap`, default 60; 422 over cap). Any selection
   enqueues one cancellable **`genesis` job** (`GenesisPayload`).
4. **Generate** — the `genesis` handler walks depth-1 nodes: `lesson` compose
   (model-knowledge teaching), a 5-question node-scoped quiz and 10
   flashcards (grounded in the lesson markdown when lessons ran). Progress is
   reported per task; **a failed task never blocks the others** (per-task
   try/except with rollback + failed-activity cleanup — all-failed fails the
   job, partial failure completes with the failures in the report stage line).

Everything genesis produces is normal, editable, provenance-tagged app content
(`ai-composed` lessons, ordinary quizzes/flashcards); the workspace keeps
prompting the user to add their own material.

## Generated output language (`app/ai/language.py`)

One policy appends a language directive to every generative gateway call.
`TaskDef.language_policy` classifies each task: `content_first` (chat, tutor,
editor transform, grading), `preference_first` (quizgen, exgen, flashcards,
compose, outline, concepts) or `none` (OCR, transcription, TTS, embeddings).
The policy is resolved at the caller boundary into a `LanguageSelection` and
passed explicitly through `generate`, `generate_structured`, `stream_events`
and `stream`; the gateway never resolves a profile from a ContextVar (job
threads have no request context). Auto mirrors the source/request language;
an explicit fixed target uses the backend base-language registry and rejects
RTL/unknown tags for v1. The directive preserves JSON keys, enums, ids, handles,
code, LaTeX and machine-number formats, treats source excerpts as data (not
instructions), and is appended exactly once; repair rounds rebuild messages but
the gateway copies the list. Chat injects the directive as a second system
message so the cache-marked first system message stays stable. The resolved
`{language, source}` is recorded in `AiInteraction.metadata`.

**Language profiles.** When the resolved selection is a fixed
(base) language, `app/ai/language_profiles.py` appends one more block from
`app/data/ai/language_profiles.json`: a mathematics glossary (English source
term → accepted target term), register (du/tú/εσύ), prose number/date
conventions and script notes. The block is full for prose tasks and compact
(no dates/script) for `grade`/`concepts`/`description`, stays ≤1.2k characters,
and is paid only for a fixed target — Auto and languages without a profile
(English is the glossary source; RTL stays filtered) carry none. Every profile
restates the dot-decimal rule so local prose conventions never leak into JSON,
code, LaTeX or machine-checked numbers. The data loads at import and fails
loud on a malformed file; it is not user-editable in this round.

## Task runner (`app/ai/runner.py` — Phase 10B)

Uniform invocation for structured generation tasks: `run_json(task, prompt,
validate, …)` and `run_text(…)` resolve the skill (course → course_type → system,
seeded fallback), run the repair loop with the caller's deterministic validator,
and write one app-level audit row (model label, `skill_version_id`, token
estimates, measured latency). `stream_text(…)` extends it — the same
repair-loop/audit semantics as a streaming generator that yields `delta`/`repair`
events and carries only the *last* round's text (plus an optional `stop()`
callable the consumer checks between chunks for cancellation).
Quizgen/exgen/flashcards run through it; their duplicated JSON
extraction / loop / audit / prompt-constant code is gone
(`app/ai/parsing.py` holds the shared extract/fence/blocks→markdown/token
helpers). Skill seeding is self-healing: when a seeded system template changes in code,
an **unmodified v1** in an existing DB is refreshed in place on startup/restore
(user-forked versions are never overwritten).

The seeded skill prompts are the single source — the pipeline-local
copies were deleted.

## BYOK one-click setup (`app/ai/providers/`, family §15)

Uniform BYOK provider setup ported from the family contract
(`guidelines/ai-features.md` §15, frozen 2026-09-19; desktop-assistant is
the reference implementation). The providers code lives in the
`app/ai/providers/` package: `presets_data.py` (GENERATED — byte-identical
emission from the family canonical file `contracts/ai-presets.json` via
`scripts/sync-ai-presets.mjs`, never hand-edited), `presets.py`
(hand-written local overlay: canonical `wireType` maps 1:1 to study's
 types; the `gemini` base URL is overridden to drop the `/v1beta`
suffix because study's google fetcher appends it), `service.py` (the
former `providers.py` — Provider/model CRUD + capability-keyed assignment
SQLAlchemy, unchanged), `errors.py` and `setup.py`.

- **Setup semantics** (`POST /providers/{preset_key}/setup`): fetch-first
  key validation (real catalog fetch under a 30 s timeout; a classified
  failure → 422 `{code, suspected_vendor, detail}` and **nothing is
  persisted**), curated allowlists matched exact-or-snapshot-suffix
  (`gpt-5.6-terra` matches `gpt-5.6-terra-2026-09-11`; zero matches under
  the preset's own list falls back to the full catalog with
  `curated_missed`), append-union on re-run (dedupe by wire id, user-added
  models never deleted), gap-fill only into empty or dead-id default slots
  (chat/text always; vision preferrably on the chat-bound model; stt via
  the preset's `stt_model`, e.g. openai `whisper-1` — live assignments
  never clobbered), and `preset_key` stamping with manual-row adoption
  (same type + base_url, earliest first). Options body (snake_case):
  `curated_ids[] / bind_chat / bind_vision / bind_stt / bind_decision`

- **Error routing** (`app/ai/providers/errors.py` →
  `ProviderErrorCode` StrEnum): `invalid_key | insufficient_credit |
  new_user_quota | region_unavailable | timeout | local_not_running |
  unknown`, with `suspected_vendor` mis-paste hints from the
  most-specific-first prefix table (`sk-ant-`, `sk-or-v1-`, `gsk_`, `AIza`,
  bare `sk-`). The settings surface routes the codes through i18n.
- **set-default** (`PUT /providers/{provider_id}/set-default`, body
  `{model_name, task="chat"}`): binds a task by wire-id — unknown ids are
  created as enabled models on that provider; ids owned by another
  provider → 409; capability guards reuse the task registry (`ocr` needs
  vision, `transcribe` needs stt, `tts` needs tts).
- **Capability vocabulary** is `text | vision | tools | stt | tts |
  embeddings | decision` (no `audio`) — `Capability`
  StrEnum drives `DEFAULT_REQUIRES` seeding (the bare `decision`
  capability is model-only; assignment slots are the four
  `decision:*` keys); migration 0064 rewrote stored caps/rows. Local
  engine detection (`GET /providers/detect-local`) remains outside
  the canonical presets (study keeps llama.cpp/LM Studio probes).
- **Decision presets** (presets v2, schema 2): `decision_models[]` +
  `decision_default` ride every preset; presets without them create no
  decision bindings. `bind_decision` gap-fills each **empty**
  `decision:<cap>` slot the transport declares (never `open-args`, never
  a live slot). The **`typesafe` preset** (wire type `decision`) is
  docs-verified and rides `presetOrder` like every preset (the §13.3
  exposure switch flipped 2026-10-13 — a canonical edit, never a
  per-repo one); setup accepts it and validates via the **decision
  probe**, never a catalog fetch. Mixed providers (OpenRouter: pinned
  `typesafe/jev-1.13` + rolling `~typesafe/jev-latest`, systemone
  surface pinned via `base_url_override`) and **keyless local presets**
  (Ollama: `nimble`/`tev1`/`clef`/`clef-flash`, pull-required, v0.35.0+
  — clef models v0.35.1+) keep their chat wire type and gain the
  decision rows on setup; keyless decision resolution carries the
  explicit sentinel key (the official SDK requires a non-empty key).
- **Gates**: `scripts/check-byok-contract.sh` (vendored byte-identical
  from the dev repo; R1 generated-data drift, R2 no `audio` capability
  literals in backend/app, R3 orchestration confined to
  `app/ai/providers/` + API layer, R4 the 12-case contract-test matrix in
  `tests/test_ai_provider_setup_contract.py`, R5 snake_case options) runs
  in CI beside `check-ai-alignment.sh` (`.github/workflows/byok-contract.yml`).

## Decision models (`app/ai/decide/`)

Study is the family's **Python decision reference**: non-chat decision
support beside chat (never replacing it), ported in shape from the desktop
reference (`desktop-assistant src/main/ai/decide/`). A decision model is an
ordinary provider model — `AiModel.caps` gains the sparse **`decision`**
capability (explicit only, never inferred) and `AiModel.decision_transport`
(`systemone` today) is the transport seam; assignment replaces the old
engine enum via four family slots — `decision:tool-dispatch |
decision:boolean-gate | decision:choice | decision:score` — stored as
`DefaultTaskAssignment`/`CourseDefaultTaskAssignment` `requires` rows with
primary + `fallback_model_id` (§3 slot-storage table; `decision:open-args`
is vocabulary-reserved, never assignable).

- **Registry** (`decide/registry.py`): one registration per transport
  (`resolve/create/audit/probe` hooks); resolution reads
  `decision:<cap>` slot → model row → provider row, **capability routing
  enforced** (a slot resolves only through a model whose transport declares
  the capability), `off` is a resolution result (unassigned slot → the
  point does not run — fail-open), fallback chain primary → fallback →
  fall-through, and resolution is cached per assignments-revision
  fingerprint (the study adaptation of desktop's per-config-revision cache;
  `clear_decision_resolution_cache()` is the test seam).
- **Typesafe client** (`decide/systemone/client.py`): `typesafe-sdk`
  behind the `SystemOneClient` seam — typed errors (`TypeSafeError` kinds
  `auth/rate-limit/overloaded/validation/timeout/unavailable`), 8 s default
  timeout + SDK `RetryPolicy` backoff, base URL from the provider row with
  the preset's `base_url_override` winning and chat-style `/v1` suffixes
  stripped. The SDK import is confined to `app/ai/decide/` (alignment-gate
  SDK_RE; gate R1 sanctions the whole `app/ai` layer for it).
- **Projection** (`decide/systemone/projection.py`): tool dispatch as a
  TypeSafe question set — a `__tool__` Choice that always carries a
  `__none__` out, plus a question per closed-set/boolean argument; typed
  questions (`noul`/`choice`/`score`) pass through natively.
- **Funnel** (`decide/funnel.py` → `run_decision`): resolve → create →
  decide → audit → band (`act ≥ 0.85 / confirm ≥ 0.5 / refuse`, the desktop
  defaults — study ships no behavior surface yet, so callers may override
  the thresholds). One audit row per invocation lands in `ai_interactions`
  (`context_type='decision'`, `task='decision'`, resolved model, token
  usage, latency); every non-`decided` status means fall through.
- **Probe** (`decide/systemone/probe.py`): the decision-only-provider
  validation (§15/D13/D18) — one minimal typed question under the family
  10 s abort timeout; classified failure persists nothing.
- **Conformance** (`tests/test_decide_conformance.py`): the shared suite
  every shipping transport passes (bounded confidence, one audit row, empty
  input never throws, transport mocked — no network/keyring), plus slot
  resolution, D2b routing, caching, and probe cases. Slot separation is
  enforced both directions at assignment time (`decision`-cap models only
  satisfy `decision:*` slots and vice versa; matrix cases 19–20).

## Gateway (`app/ai/gateway.py`)

One entrypoint for all model calls. Resolves task → model → provider at call time
(edits apply instantly, no restart), reads the key from the keyring per call, and
speaks the provider families through **LangChain chat models** (A /
`app/ai/chat_models.py`), behind an unchanged `LLMGateway` surface:

- **google** — `ChatGoogleGenerativeAI` (`generateContent` / `streamGenerateContent?alt=sse`)
- **openai_compatible** — `ChatOpenAI` (`chat/completions` + SSE streaming; also covers
  Ollama's `openai_compatible` preset and `embeddings`). The token cap rides
  the endpoint's wire parameter: api.openai.com gets
  `max_completion_tokens`, every other base URL keeps `max_tokens` via
  `CompatibleCaChatOpenAI` — the SDK's unconditional rename is bypassed, never
  decided by model id. A model row's `chat_transport='responses'` opts that
  row into the Responses API (OpenAI endpoint only, store-less)
  for families that reject tools + reasoning_effort on completions (gpt-6)
- **anthropic** — `ChatAnthropic` (`messages` with system + content blocks, SSE streaming)

Messages are typed (`system`/`user`/`assistant` with text or image parts); the gateway
maps them to LangChain message types per provider. Provider HTTP/transport failures are
wrapped in a typed `ProviderError` (status + body snippet + "check the API key in
Settings → Providers" hint on 401/403) and mapped to **502** by every in-request AI
route (quiz/exercise/flashcard generate, note actions, OCR, outline/concepts/organizer)
— never a raw 500. Transient failures (status ≥500/429 or an `httpx` cause) are
**retried** (2 attempts, exponential backoff; streams retry only before the first
chunk), and the task's `fallback_model_id` is tried next when the primary fails — the
`ai_interactions` ledger and chat trace are attributed to the model that actually
answered. **Resolution order:** a task's explicit `model_id`/`fallback_model_id`
win; any unset slot falls back to its capability's **default** (`default_task_assignments`
keyed by `requires`), so "inherit default" tasks resolve to the default and partial
overrides keep the default fallback. Token counts come from the provider's real
`usage_metadata`; when a call has no usage (offline/mock or the embedding
endpoint), the `app/ai/tokenizers/accounting.py` seam counts locally with the
effective embedding tokenizer — the bundled exact `cl100k_base` for curated
OpenAI embedding models, or the conservative heuristic labelled
`exact=False`. The character-divisor estimate is gone. **Native tool calling (37B):** a
`tools`-capable model gets the chat tool schemas bound via `.bind_tools()` — schemas generated
from the same catalogs as the prompt — and the stream surfaces each complete structured call as
a `tool_call` event; the chat service runs the same deterministic tool implementations and
feeds results back as real `ToolMessage`s. Text-only/local models keep the prompt-line grammar
(`TOOL_LINE_RE`) unchanged. If a `tools`-capped model's endpoint rejects the bound-tools
payload, the turn **auto-degrades to the prompt grammar for that model** (remembered in-memory
per provider+model; the Settings `tools` override is the durable fix). A provider failure
before the first streamed chunk surfaces as a `flow_failed` event (frontend
banner), never an empty
message. Models carry an optional **`reasoning_effort`** setting (Settings → Providers → edit
model) passed to `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI` — set `none` on OpenAI
reasoning models that reject `tools` to re-enable native function calling, or
`low/medium/high` (Anthropic: `max/xhigh/high/medium/low`; Google: `minimal/low/medium/high`)
to tune reasoning depth. Values are **filtered to the provider's accepted vocabulary** (38A):
an out-of-set value (e.g. Anthropic's `max` stored on a Gemini model) is dropped to the
provider default instead of failing model construction. **Structured generation (37C):** `generate_structured`
wraps `.with_structured_output()` (cap-gated on `tools`) as a fast path for the JSON-generating
tasks (quizgen/exgen/flashcards/rubric/pattern.discover) — permissive Pydantic schemas guide
shape, the deterministic validators still gate content, and any schema-unsupported error
degrades to the plain generate path. Since it calls `.with_structured_output(include_raw=True)`
so the ledger bills **real `usage_metadata` tokens** for structured
tasks, and it **pre-gates the fast path on the model profile**
(`model.profile["structured_output"]`): a profile that confidently says "unsupported" skips
the round trip and falls through to the next model, while unknown-profile endpoints keep the
error-based degrade as the safety net (38B/38C). **Prompt caching (37D):** the chat turn's
first system block (the invariant prefix) gets an Anthropic `cache_control` ephemeral hint and
OpenAI's automatic prefix caching is accounted via `input_token_details.cache_read`; the
`ai_interactions` ledger records `cached_input_tokens` (migration 0037) and discounts cached
input at 0.1×. **Query embeddings can be disabled** (Settings → Tools → Search & OCR semantic-search toggle +
per-chat ✦ toggle in the chat header, migration 0039): when off, chat retrieval is FTS keyword
search only and the live query-embedding call is skipped (query text stays local); when it
runs, the caller tags it `space_id`/`kind=query`/`view` on the ledger. Since the
`ai_interactions` ledger also carries caller-supplied embedding tags
(`metadata`: `space_id`/`kind`/`view`/`chunk_index`) with a schema-version sibling; the gateway
writes only what the caller passes and never prompt/document/query text. The suite
runs with sockets blocked (a conftest guard) so no test can touch the network.

## Chat-turn graph engine (`app/ai/graphs/` — family AI-alignment Phase 5)

The chat turn runs as **one engine**: the LangGraph chat-turn graph
(`app/ai/graphs/chat_turn.py`, / Phase 5). The
former legacy loop and the `SA_CHAT_ENGINE` flag were removed in
(user decision: no legacy items); the graph engine is checkpointed:

    retrieve → contract_guard → agent_round ⇄ (tool rounds) → validate_repair → finalize

A custom StateGraph (not `create_agent`): the turn interleaves **two tool modes**
(native `.bind_tools()` plus the degraded prompt-line grammar, remembered
in-memory per model), per-kind budgets (math 2 / READ 3 / STATE 3 / resource 5
per turn), and the deterministic contract repair loop — none of which agent
middleware can host. Single-call tasks stay on `TaskRunner` by design.

- **Shared helpers, one home**: context assembly, contract selection, and
  persistence live in `ChatService.prepare_turn_context` /
  `prepare_turn_contract` / `finalize_turn`, called by the graph nodes —
  the external contract (WS events, proposal cards, message rows,
  `ai_interactions` ledger) is stable and pinned by the chat API/e2e tests.
- **Transaction boundaries (2026-10-13 incident fix)**: a turn must never
  hold the SQLite write transaction across a slow await — a provider call
  that hangs or retries for minutes would otherwise block every concurrent
  write (each request touches `profiles.last_used_at`) and turn one bad
  turn into app-wide `database is locked` 500s. The handler commits the
  pre-engine writes (message chaining) before `turn_engine.run`;
  `prepare_turn_context`'s one write (the mention-registry refresh)
  commits immediately instead of flushing into a transaction that would
  stay open until `contract_guard`; finalize and the failure path commit
  their own writes. Pinned by `tests/test_chat_turn_lock_scope.py`
  (blocked-model, blocked-prepare, and retry-window probes from a second
  connection).
- **Nodes call the gateway only** for model I/O; retrieval, deterministic
  tools, contracts, and persistence are plain code called from nodes. Node
  bodies run via `asyncio.to_thread` (LangGraph node timeouts require async
  nodes; the thread hop also preserves the callback context that feeds
  token streaming).
- **Streaming**: the adapter (`graphs/chat_turn_adapter.py`) consumes the raw
  stable streaming API `astream(stream_mode=["updates", "messages"])` on the
  app's event loop (integrator ruling 2026-09-04 — `astream_events(version=
  "v3")` is still beta on the pinned langgraph; swapping it in later is a
  one-file change confined to the adapter): `messages` tuples
  (`AIMessageChunk`, metadata) map onto throttled `delta` events
   (tool lines filtered at round boundaries), text and reasoning in
   exact arrival order — the pump's buffers are shared across the node
   worker thread and the event loop, so all mutations run under an RLock
   and teardown flushes the pending line (2026-09-30 tail-loss fix);
   `updates` flush the pending line at round boundaries
   and carry the `finalize` node's persisted event payload (emitted after the
   stream ends so deltas always precede it on the wire) plus the reserved
   `__interrupt__` mapping point for `interrupt()`-based proposals (today's
   proposals remain the fence protocol — external contract frozen).
   `flow_started`/`node_started`/`tool_call` carry turn-semantic payloads with
   no LangGraph projection, so nodes emit them through the same `Emitter` the
   job handler wires. `thread_id` = chat session id.
- **Checkpointer** (dual-mode): dialect-picked in `graphs/checkpointer.py` —
  `AsyncSqliteSaver` on `data_dir/checkpoints.db` (desktop) or
  `AsyncPostgresSaver` (server mode, URI required). It is opened once in the
  app lifespan (never per request), `setup()` runs at boot, and boot-time
  pruning deletes threads whose latest checkpoint is older than
  `SA_CHECKPOINT_TTL_DAYS` (default 14) — checkpoints grow unboundedly
  otherwise. Checkpoint state is resumable runtime state only; chat messages
  stay in `app.db`.
- **Fault tolerance**: `set_node_defaults` layers a per-node hang-guard timeout
  and a retry policy that only retries raw transport leaks (`httpx.HTTPError`)
  over the gateway's own retries — `ProviderError` (already retried with
  fallback inside the gateway) is never double-retried. Failures bubble to the
  job handler, which emits `flow_failed`.

## Chat stream vocabulary (family §5)

Chat turns emit the **family event vocabulary natively** on the
`chat:{session_id}` WS topic — one vocabulary, no legacy names, no
dual-emit. Event names are the closed `FlowEvent` StrEnum
(`core/vocab.py`); payload fields follow the frozen §5 table
(`ai/flow_events.py` builders, unit-pinned by `tests/test_family_events.py`
including the vocabulary wall: every event type on the chat topic must be
a family event):

- `flow_started` — flow `chat`, `run_id`, canonical steps
  thinking/tools/answer
- `node_started` — `node` id only (thinking / repairing / reading /
  plotting / computing); labels are applied client-side (i18n)
- `delta` — `text` chunk, `kind: reasoning` when reasoning
- `tool_call` — `id` (`{name}@{start_ms}`), `name`, `status`, `args`,
  optional `result` / `title` / `duration_ms`; a projection of the
  persisted tool entry (`chat_messages.tool_calls` keeps its own storage
  shape with `argument`/`phase`/`start_ms`/`quiz`)
- `flow_finished` — `run_id`, `result_ref` (message id), optional
  `model` / `total_ms` / `tool_count`
- `flow_interrupted` — terminal server-broadcast stop
  (`reason: user | server`, `partial`); replaces the legacy
  `stream_interrupted` which no consumer could render — the library
  reducer maps it to `status: interrupted, stopped: true`
- `flow_failed` — `code` (`turn_error` | `ai_not_configured`), `message`,
  `retryable: true` (the regenerate affordance)

The frontend consumes these directly (`features/chat/chatTransport.ts`)
with per-turn run-id gating; the persisted turn `trace` block and REST
message shapes are unchanged — history renders from the DB, the live
events only feed the streaming tail.

## Features built on the gateway

| Feature | Task | Flow |
|---|---|---|
| **OCR** | `ocr` | Scanned PDFs rasterized (150 dpi) per page, images directly → markdown with LaTeX/tables/Mermaid; every image is first preprocessed (long-edge cap + WebP q85 re-encode, `ocr_image_max_edge` preference); failures mark the material `failed` with a clear message |
| **Index cards** | `description` | Post-ingest job fills summary/topics/key terms/difficulty; best-effort — never fails ingestion |
| **Embeddings** | `embeddings` | Chunks embedded (batches of 32) into sqlite-vec; hybrid search fuses BM25 + cosine via RRF(k=60); FTS-only fallback when unassigned |
| **Outline** | `outline` | Drafts a 2-level outline (policy) committed as depth-1/2 tree nodes + material allocation from index cards; server-side validation (ids exist/unique, counts clamped); **draft → review → commit** — never commits blindly |
| **Chat RAG** | `chat` | Course-scoped chunk retrieval → numbered sources → streamed answer with `[n]` citations; contract-validated with a repair loop. Sessions bound to an open quiz attempt ("ask about this question") run under the `no_answer_reveal` wrapper until that question is answered |
| **Quizgen** | `quizgen` | Blueprint → JSON questions → deterministic validators (metadata completeness, answer sanity, distractors ≠ answer via the equivalence chain; numberline answers validated as region payloads — domain bounds, interval ordering, at least one marker; table_fill grids validated per cell — alignment, kinds, parseable values, ≥1 fillable cell; composite parts validated per type with follow-through relations proven to parse, reference only prior parts, reproduce the declared value and survive a perturbed substitution; graph_read drafts validated as parseable expressions finite over the plotted domain with the expected reading **computed by the backend**, never the model; code questions validated for 1–10 runnable test cases with a stored reference solution — executed only in the student's browser, never on the server) → repair loop (max 2). Context via the Phase-10 resolver (scope/material opt-in-out/notes/concepts/hints). **Difficulty targeting (51-H)**: when a concept/skill focus is set without an explicit difficulty, the generation target derives from the student's Elo rating for that cell (`rating → difficulty`), so focused practice adapts without config. The `numberline` (51-A), `table_fill` (51-F), `composite` (51-E), `graph_read` (51-G) and `code` (51-D) types let the model author richer answer surfaces whose grading and expected values are deterministic — the model authors the stimulus, never grades |
| **Exgen** | `exgen` | Multi-step exercise generation: JSON draft → validators (every expected answer parses via the chain, numeric tolerances sane, `expected_kind: numberline` answers validated as region payloads) → repair loop; refuses to persist an invalid exercise. Same pipeline powers **similar exercises** (isomorphic variant: same step structure, answers proven non-equivalent to the source), **error-pattern drills** (patterns resolve from the course type's `error_patterns` taxonomy; since drills are **error-spotting exercises**: both solution versions are returned and the chain proves exactly one line wrong — with detector-seeded flaws additionally matching `sign_slip`/`dropped_factor` transformations — before banking), and generated **error_spot** exercises under the same flaw-proof validators. Context via the resolver |
| **Pattern discovery** | `description` | `POST /exercises/drills/propose` digests the course's 30 most recent wrong answers + existing patterns → `pattern.discover` skill (contract-validated `{key, name, description, example}` proposals, max 5) → approve/dismiss HITL cards; approved rows become `error_patterns` (`source=discovered`). Detection of `sign_slip`/`dropped_factor` is deterministic (equivalence chain at grade time, no LLM) |
| **Tutor** | `tutor` | 5-level hint ladder under the leak-guard contract; audited per hint. P5b reuses the same machinery per quiz question (practice attempts only; exam mode refuses help server-side) |
| **Notes OCR** | `notes_ocr`* | Handwritten work (drawing canvas PNG) → extracts only the written text (LaTeX for any math present; plain text otherwise); no image descriptions. Strokes stay the source of truth, OCR is re-runnable per drawing with a version counter and can be skipped per save (toggle). **Runs as a background `drawing_ocr` job**: saving a drawing returns immediately, the transcript appears when the job finishes; failures are retriable activity-rail jobs. Also powers quiz-answer recognition (C18): `/quiz/recognize` returns candidates — the student confirms, only confirmed LaTeX is graded |
| **Flashcards** | `flashcards` | basic/cloze/reverse cards from notes (incl. OCR'd handwriting), material extractions, or the mistake notebook; validators (cloze deletion present, non-empty sides, duplicate fronts rejected) + repair loop; audited. Receives AI hints/notes as extra context (Phase 10) |
| **Note actions** | `description` | P9: summarize/cleanup/explain/expand a note (text + drawings' OCR) under a max-words contract; audited as `note_action` |
| **Document translation** | `material_translate` | `POST /materials/{id}/translate` with an explicit target language runs the translation-only system prompt through the gateway (fixed-target directive; structure, math, code and citation markers preserved; the source is data, never instructions). The result is written as a new `extractions` version (`reviewed=false`, `edited_by_user=false`, `language=tag`) with `translated_from {material_id, version, language}` + `needs_review` in `materials.provenance`; chunks/FTS refresh like any edit and the original version stays in history. v1 covers text materials; quiz/note translation is a follow-up |
| **Persona metadata localization** | `persona_localize` | Opt-in (`ai.personas_localize_enabled`, default off) stateless `POST /api/v1/personas/localize` and admin `/api/v1/admin/personas/localize` draft localized `name`/`description`/`language_notes` only (never prompts, policies, tools, skills or tags). Source metadata is sent as JSON data inside a code-owned prompt, structured output is validated for exact target-locale membership, lengths, plain text and no extra fields, with at most one repair retry; the response tags rows `source:"machine"` and writes no persona/locale/version rows. Typed errors cover disabled/unassigned (409), rate/budget (429), provider/timeout (502) and invalid/unsafe output (422); no raw source/generated text appears in errors, logs or audit (audit action `persona.localize` carries locale codes, count, request id, model and outcome only). The editor populates unsaved machine drafts with an AI-generated review badge, and publishing unreviewed machine locales requires explicit acknowledgement |
| **Note compose** | `description` | Post-1.0: `POST /notes/compose` resolves the `ContextResolver` scope and writes a self-contained note via the `notes.compose` skill (max-words contract) — placed at the node, opened in the drawer; audited as `note_compose` |
| **Inline editor AI** | `editor_transform` | the shared rich editor's ✨ `AiHelperPopover` calls `POST /ai/editor/transform` (transform presets explain/answer/compact/expand/rewrite/simplify/grammar/structure/bullets/markdown/translate or a free-form prompt; **Context** = selection + bounded surrounding doc text; **Course material** = optional grounding via the ContextResolver, node/course scope) → a job streams `editor_delta` on `ai-editor:{job_id}` (WS) with repair re-streams, cancel and a poll fallback. Contracts enforced by `TaskRunner`'s repair loop: no-preamble, ≤8k chars, compact ≤ input, answer needs a sentence, markdown fence/math balance. Audited as `editor_transform`. Results are transient — the user inserts them explicitly (replace selection / at cursor / insert below) |
| **AI block fixer** | `editor_transform` | broken mermaid/math blocks in the editor get a ✨ **Fix with AI** affordance (failed-block fallback + both edit dialogs) backed by two new transform presets, `fix_mermaid`/`fix_math`, plus an additive `diagnostic` request field carrying the renderer's parse error into the prompt. Tier-0 is a deterministic repairer (`lib/mermaidRepair.ts` — quotes unquoted node labels containing parens/colons, the known extractor sin) that runs before the model and shows as an instant "Fixed without AI" proposal. The deterministic gate lives client-side: `mermaid.parse` / KaTeX `throwOnError` must accept the proposal or Apply stays disabled. A free-form ask box rides the same instruction channel — fix presets always keep their repair directive and append the user's request (`Additional user request: …`). Proposals review as a diff (`TextDiffView`) inside the block's own dialog; Apply writes the node attribute — nothing reaches the document without explicit user action. Repair-round streaming now resets the buffer on `editor_repair` (previously concatenated the failed attempt) |
| **Dictation (STT)** | `transcribe` | the shared editor's 🎤 toolbar button and the chat composer's mic record a clip in the browser (`MediaRecorder`, webm/opus → ogg → mp4 fallback), then `POST /ai/transcribe` (multipart, ≤25 MB, optional ISO `language`) → `{text, model}`, inserted at the cursor/draft caret. Provider-native: `openai_compatible` → `POST {base}/audio/transcriptions` (Whisper-class, incl. local whisper.cpp/faster-whisper servers); `google` → `generateContent` inline audio guided by the `transcribe.audio` seed skill (verbatim transcript, dictated math as LaTeX); `anthropic` → unsupported. Sync endpoint (short clips; blocking call off the event loop), errors mapped 409 unassigned / 429 budget / 502 provider. Audio is **ephemeral** — never persisted, only the `ai_interactions` ledger row remains (prompt field carries `[audio N bytes mime]`). A live meter/timer/cancel strip shows recording state; same UI in the editor toolbar and the chat composer |
| **Read-aloud (TTS)** | `tts` | `POST /ai/speak` `{text ≤10k chars, voice?}` → ephemeral audio bytes (`audio/mpeg` / `audio/wav`) with the model label in `X-Speech-Model`. Provider-native: `openai_compatible` → `POST {base}/audio/speech` (mp3); `google` → `generateContent` with `responseModalities: ["AUDIO"]` + prebuilt voice (raw L16/PCM is wrapped in a WAV header server-side); `anthropic` → unsupported. Errors mapped 409 unassigned / 429 budget / 502 provider; audio is **never persisted** — only the `ai_interactions` ledger row (prompt field `[tts N chars]`). The frontend's zero-config fallback is the browser's `speechSynthesis` behind a **voice-availability gate** (`getVoices` after the `voiceschanged` settle — API presence alone is not enough on WebKitGTK); the provider task is the quality option, resolved through the normal chain (task assignment → speech-capability default → course overrides) |

## Skills & prompt library (`app/services/skills.py` + `app/ai/skills/`)

Behavior is organized as **skills** (task → named behavior = Jinja templates +
contract), seeded from code and stored in `skills` / `skill_versions`
(DB is the live runtime source; code is the reset point). Resolution:
**course → course_type → system** (most specific wins). Templates render
server-side only. Every `ai_interactions` row logs `skill_version_id`, so any
prompt + contract + model + result is reproducible. The same contract validators
run in pipelines and the sandbox UI. See [skills](../user/skills.md).

## Contracts engine (`app/ai/contracts/`)

Machine-checkable constraints on AI output, deterministic where required:

| Constraint | Enforces |
|---|---|
| `citation_if_context` | Retrieved material present → answer must carry `[n]` citations |
| `citations_in_range` | Citation indices must reference provided sources |
| `max_words` / `max_blocks` | Length budgets (hint budgets scale with ladder level) |
| `no_answer_reveal` | **Hint-leak guard** — see [math-verification.md](math-verification.md); also accepts `expected_candidates` and `forbidden_texts` (choice questions: the correct option may not be quoted verbatim) |

Violations trigger a repair loop (the violations are fed back to the model, max 2
rounds for quizgen/tutor, 1 for chat); unresolved quiz questions are flagged
`review` instead of entering play silently. Every AI call is logged to
`ai_interactions` (model, estimated tokens, latency, direction).

## Tools (chat math verification)

The chat system prompt teaches single-line tools the model may emit:

- `CALC <expr>` — sandboxed numeric evaluation (math-function namespace, empty
  builtins, dunder guard, non-finite rejected)
- `SYMPY <action> <expr>` — deterministic `solve | simplify | diff | integrate |
  expand | factor | limit` via SymPy (`x` as default variable)
- `STATE <widget_id>` — deterministic read of an interactive widget's state the
  tutor showed earlier (D), returned as JSON, model-only, 3-per-turn budget
- `PLOT <expr>` — deterministic plot of a function of x (F): SymPy
  `lambdify` sampling over [-10, 10] returns a compact plotly scatter JSON the
  model wraps in a ` ```chart ` fence to render an interactive chart.
- `SEARCH <query>` — web search over the configured provider: Tavily-compatible `POST {base}/search` or SearXNG JSON API behind
  one adapter (`app/search/provider.py`, flavor preference + keyring key,
  Settings → Providers → Web search). Up to 5 titled results with URLs;
  2-per-turn budget. Unconfigured → an honest error line the model can relay.
- `DISCOVER <query|here>` — external material discovery over the
  provider registry: web + YouTube + site presets
  with provider badges, up to 5 results, 2-per-turn budget.**
  **Scholarly discovery** adds three key-free providers beside the YouTube
  class — arXiv (Atom), OpenAlex and Crossref (DOI metadata, OpenAlex
  preferred, Crossref the fallback) — whose rows carry typed
  `DiscoveryKind.paper|dataset|reference` values and citation metadata
  (doi/authors/year/container/kind) in the suggestion's `meta`. Every request
  crosses the vendored polite perimeter; provider failures are reported per
  provider, never as a failed search. **Preset sites** add Wikipedia (`en.wikipedia.org`), MIT OpenCourseWare (`ocw.mit.edu`)
  and OpenStax (`openstax.org`) beside Khan Academy — data in
  `DEFAULT_SITE_PRESETS`, exposed as profile defaults and selectable per
  search (they ride the configured web-search provider; zero new runtime
  path). `DISCOVER here`
  builds its query **deterministically** from the session's study context —
  node title + summary + `ai_hint` + up to 4 node concepts, falling back to
  the course title + description on course-level sessions; a session with no
  course at all returns an honest error the model can relay. Results are
  model-only (never persisted, never auto-imported — the student saves via
  the Discover dialog); discovered URLs feed the same citation-chip advisory
  as SEARCH.
- `FETCH <url>` — fetch a page as readable markdown via the html
  converter (≤4000 chars, direct fetch not crawler, robots-unaware by design);
  1-per-turn budget.
- `QUIZ {.}` — quiz-me mode only: the model passes
  the question + either `choices`+`expected_index` or
  `expected_latex`/`expected_text` (+ pre-authorized `accept` synonyms). The
  server stores the question as the session's pending quiz, renders an
  interactive card, and grades the student's answer **deterministically**
  (exact choice match / the math equivalence chain / normalized text + accept
  variants). The tool result and every prompt payload carry **no expected
  answer** — the model can't leak what it never sees. 2-per-turn budget.

SEARCH/FETCH excerpts are **model-only and never persisted** beyond the
message's `tool_calls` summary line (READ-tool precedent); the retrieved URLs
feed the **advisory** `sources_cited_when_search_used` contract — when a turn
used them but the answer cites none of the sources (URL or registrable domain),
the violation is logged (`validation.advisories`), never blocking. The frontend
renders SEARCH results as citation chips (source domains) on the tool card.

Tool lines are extracted, executed, results injected as a system message for the next
round (max 2 rounds), and stripped from the stored answer. Chat answers may also carry
fenced ` ```chart ` (plotly figure) and ` ```widget ` (`{widget,id,props}`) blocks —
`parse_answer_blocks` splits them into `chat_messages.blocks` so the frontend renders
charts and interactive widgets inline. The widget grammar (names + props) is
**single-sourced** in `app/ai/widgets.py` (`WIDGET_SPECS` → `build_widget_doc`); it is
injected into the chat system prompt (`CHAT_WIDGET_DOC`) and the exgen prompt
(`EXGEN_WIDGET_DOC`), so the model always knows every widget and its props and the
prompt cannot drift from the validator.

`GET /ai/tools` serves the machine-readable catalog of these chat tools
(`CHAT_TOOL_CATALOG` in `app/ai/tools.py`) and the MCP resource tools
(introspected live from the MCP server's registry — name, description, JSON-schema
arguments, scope). The chat panel's wrench button renders it as tool cards.

## MCP client bridge — custom connectors

User-registered **external** MCP servers (stdio, Streamable HTTP or SSE)
become discovery and parse connectors, invoked **deterministically by
services** — the agent is never the gatekeeper. Config is machine-local
profile preferences (`mcp.servers`: name, transport (`stdio` command + args
or `http`/`sse` URL), timeout 5-120 s, max 1-8 parallel calls per server) —
auth tokens (remote servers; sent as `Authorization: Bearer`) and stdio env
maps live in the **OS keyring** (`mcp:<id>:token` / `mcp:<id>:env`, isolated
through `app/core/secrets.py`; the API exposes only `has_token`/`has_env`
booleans and delete clears them). Posture:
servers **disabled by default**; tool lists arrive only through an explicit
**Refresh** (`POST /mcp/servers/{id}/refresh`), and a refresh never
auto-enables; each tool carries a user-assigned **contract** —
`discovery` (returns normalized rows: `title` + http(s) `url` required,
invalid rows dropped with a logged warning) or `parse` (takes `{url}`,
returns `{title, markdown, metadata?}`, keyed by a user-declared URL
pattern like `coursera.org/learn/*` and executed by the url_import job like
any built-in parser). Tool invocations run through the bridge in
`app/ai/mcp_client.py` (`mcp` SDK imports confined to `app/ai` per the
alignment gate; servers launched lazily per call and reaped immediately —
the launch environment preserves PATH semantics for frozen builds), carry a
per-call timeout (honest timeout/transport errors, never silence), and are
**audited** as `mcp_tool_call` ledger rows. Enabled discovery tools appear
as providers named `mcp.<server>.<tool>` in the Discover dialog and behind
`DISCOVER`; contract violations in the parse path fail the job honestly.
`Settings → Integrations` hosts the **MCP connectors** card (add/refresh/
delete, per-tool enable + contract + URL pattern).

## MCP resource server (`python -m studyassistant mcp`, plan 258 T3.1; plan 243 H1A proposals, H1B staged selections)

Binding-bound **stdio** adapter (`app/ai/mcp_resources.py` over
`app/services/mcp/{bindings,service,tool_registry}.py`) exposing an explicit
allowlist/registry of fifteen tools by default (sixteen while the stage flag
is on): twelve read resources (`list_courses`,
`get_node_overview/materials/concepts/exercises/quizzes/notes/flashcards`,
`get_course_mistakes/plan/due` and **`get_node_context`** — the deep one:
`get_node_context(node_id, scope='subtree', query?, max_chunks=12)` runs the
same `ContextResolver` as the in-app AI (FTS-only — no embeddings dependency;
`query` triggers hybrid retrieval, capped at 500 chars) and returns the
budgeted manifest `POST /ai/context/preview` renders) plus the three Class-B
proposal tools `study_propose_note`, `study_propose_card` and
`study_get_proposal`. Read tools require `study.read`; proposal/get tools
require `study.propose`; local pairing/exchange accepts `study.read` and
`study.propose` (including propose-only bindings) and accepts `study.stage`
only when the effective shared `instance_settings.mcp_stage_enabled` flag is
on (flag-off rejects it). `study_propose_note`/`study_propose_card` create pending
note/card proposals with 1–10 owned evidence references, a 7-day TTL and
`(binding_id, client_operation_id)` idempotency; `study_get_proposal` reports
status and result references. `study_stage_selection` (plan 243 H1B) is the
sixteenth registry/allowlist tool, requires `study.stage`, and is exposed/
accepted only when the shared `instance_settings.mcp_stage_enabled` boot
snapshot is enabled (default off; any change requires app restart and fails
closed until then). It accepts one bounded closed `nxctx`-equivalent selection/
locator/question (65,536 UTF-8 bytes frozen canonical cap, UUIDv4
`client_operation_id`, raw supplied `approved_until` MAC'd, optional
`course_id`/`node_id` validated as display-only target hints), never calls a
model, writes notes/cards/exercises/quizzes/FSRS/evidence, or reads course
content; it returns only `{receipt_id, status, expires_at, claim_path}`.
Because the stdio MCP command is a separate child process, `study_stage_selection`
is forwarded over the authenticated product-local loopback route
`POST /api/v1/local/mcp-stage` (exact-machine, hidden 404/403 before auth on
server/web, same-connection capability/HMAC discovery handshake) to the running
Study app process; the child's direct `execute_tool`/`execute_bound_tool` guard
blocks it before DB/audit and the app writes the single `local_ipc` audit row
(ids/enums/lengths/keyed digests only; unknown args never inspected). Payloads
live only in the app process's volatile `StageSelectionStore` (10-minute draft
TTL, 24 h tombstone, per-binding 10/min and capacity/byte caps, keyed/versioned
claim nonce/session hashes, redacted repr, cleanup on terminal/expiry/revoke/
logout/session-revocation/profile-delete/flag-off/restore). The native
session-only `/api/v1/staged-selections` API and `/selections` UI claim preview
(inert plain text, no active HTML/markdown/links, display-only target hints,
disclosure that the payload is memory-only and not in backups unless saved as
evidence), choose retention (`excerpt` default, `reference_only`, `redacted`)
and consume into one `study_evidence` row (`evidence_kind=receipt`,
`created_via=external_harness`, `client_binding_id`, v3 external/unresolved
locator with revision + optional cell unit id, verification unverified; quote +
quote MAC only for excerpt), or discard with no artifact; repeat consume with
the same session/nonce/retention returns the stored result, including after the
evidence row was deleted, and a different retention/nonce conflicts. Evidence
v3 locators are shown external/unresolved, never v1 and never source jump/relink
queries; evidence provenance chips resolve the binding label via
`client_binding_id` and fall back to `created_via`/“Client unavailable” when the
binding is missing (never a raw token). Restore forces the stage flag off,
purges receipts and the volatile store, bumps epoch/revokes artifacts and records
one `mcp.stage.restore_reset` audit row (typed `reason`/`receipts_deleted`/
`payloads_cleared` string details computed from actual pre-mutation state;
restore commit-then-best-effort audit, boot/epoch audit savepoint). Child
startup exits `epoch_unavailable` on restore-marker/epoch mismatch or
`row is None` with surviving artifacts (read/propose unavailable until the app
boots/resets). Host matrix: discovery only for exact loopback `127.0.0.1`/`::1`;
`SA_HOST=localhost`/`0.0.0.0`/`::`/LAN writes none and stage returns
`stage_unavailable`; browser mode uses the actual loopback bind host. Platform
matrix: Linux `/proc` start-time/executable validation, macOS capability/HMAC
fallback without process validation, Windows unsupported in v1. No admin HTTP
settings route/UI; the owner-only ops/SQL runbook with mandatory restart is in
[deployment.md](deployment.md); remote MCP/OAuth/Cloudflare/Desktop and real
harness support remain out of scope. There are no raw write, approve, inference
or budget tools and no MCP approve tool; `study.stage` remains default-off. No
tool accepts a profile/user/tenant argument: the subject,
profile, scopes and optional course/node allowlists come only from a verified
local binding token (`SA_MCP_BINDING_TOKEN`), checked on every call, with
redacted audit rows (ids/enums/lengths/digests only, never proposal content)
and epoch/restore fail-closed checks. Local pairing is
`POST /api/v1/me/mcp-clients/pair` (session management) plus exact loopback
`POST /api/v1/me/mcp-clients/exchange` (`bootstrap` `exchange`); bindings
rotate/revoke/audit under `/api/v1/me/mcp-clients`. `GET
/api/v1/mcp-server/descriptor` is the exact session descriptor (`stage_enabled`
reflects the boot-snapshot flag and `stage_platform_supported` reports local
stage IPC platform support — Linux/macOS supported, Windows v1 unsupported,
probe failures fail closed as false);
`GET /api/v1/ai/mcp` is its deprecated alias (headers + alias telemetry).
Node-limited bindings reject `scope='course'`, restrict materials, chunks,
notes, concepts, hints, related nodes and breadcrumb to the allowed subtree,
hide other courses from the listing, and require an explicit course allowlist
for course-scoped aggregate tools (`get_course_mistakes/plan/due`);
`SA_MCP_REMOTE_ENABLED=true` fails boot and no hosted OAuth/remote MCP routes
are mounted (remote default-off). Backup restore invalidates restored auth
sessions/refresh families (revoked families + token-version bump), clears
bindings/grants/replay/pairing/receipt/payload artifacts and fails closed if
recovery raises after the DB swap.

External proposal output is untrusted input: approval is native and
session-only under `/api/v1/proposals` (list with filters/cursor/limit, detail,
approve, reject; machine bearer 403, anonymous 401, CSRF, hidden foreign 404,
no-store, `503` while MCP restore recovery is not ready). List previews are
bounded (4,000 chars with truncation flags) while detail/decision responses
carry the complete note body or card front/back. Approval atomically claims the
proposal and serializes duplicate-card checks per profile/course before
creating the native note or card with the existing evidence links, never
creates `FsrsState`, is idempotent on repeat, and marks stale (`409
proposal_stale`) on missing/retention-changed evidence, invalid target,
rejected/revoked propose grant or an exact normalized duplicate card in the
same profile/course/node/kind; reject is idempotent and binding
revoke/expiry/epoch bump/restore expire pending proposals. Terminal proposal
payloads are never purged on decision: they remain until the proposal/profile/
course is deleted or a backup replaces the store, while linked evidence rows
cascade with evidence deletion (no terminal purge/redaction; accepted
residual). Proposal note tags are rejected (not truncated) over 60 chars or
containing control/bidi/surrogate characters; note proposals reject internal
embedded `sa-drawing://`/`sa-image://` references at parsing, and drawing blocks
are validated before creating notes (tampered drawings mark the proposal stale).
The `/proposals` UI page shows pending/all filters, cursor-paginated lists
(`limit=50`, `next_cursor` **Load more** with busy/error-retry and preserved
filter/deep link), `?proposal=<id>` deep links, safe inert previews, evidence
chips/inspector, complete note/card detail in bounded scroll containers before
approval, confirmation dialogs and result links; proposal list/detail evidence
caches are fail-closed and rewritten/purged on retention downgrade so offline or
remounted views cannot serve cleared quotes/locators. `/notifications` lazily
expires proposals before counting pending client proposals. The stdio adapter keeps the
plain-dict H0 proposal result/error shape (`{proposal_id, kind, status,
expires_at, approval_path}` / `{proposal_id, kind, status, expires_at,
result_kind?, result_id?}` / `{error: code}`); alignment with the closed family
MCP result/error envelope remains a pending contract item. No remote
MCP/OAuth/DPoP/Cloudflare/Desktop support is added and flags stay
unchanged/default-off.

## Setup workflow and advanced overrides

`ProviderSetupModal` is ordered connect → choose defaults → task
assignments, scoped to either the personal `/me/ai` user scope or the admin
system scope. The connect step binds nothing; the review step selects curated
models and fills capability defaults (text, vision, stt, decision default
only — no per-kind binding; the system scope also fills embeddings, while the
personal scope never offers embeddings). When no model/default is
available the finish panel asks for a chat model and links to **Models**;
`Continue to task assignments` closes the modal and opens the scope's Tasks
section (`?tab=ai&section=tasks` personal, `?tab=ai-admin&section=tasks`
instance). The Tasks surface keeps **Default models** visible and places
decision kinds plus specialist task overrides under a collapsed **Advanced**
disclosure; the personal Tasks view hides `system_only` tasks/slots (currently
embeddings) as well as personal budgets and cost views.
