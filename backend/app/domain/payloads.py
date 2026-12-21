"""Named payload types for every JSON column (plan 81 D, ADR-200).

`PAYLOAD_TYPES` maps each ``table.column`` JSON column to the type alias the
model declares. The schema wall asserts the registry covers exactly the JSON
columns the models carry and that the model annotation names the registered
type — a new JSON column cannot land untyped.

Shapes are deliberately ``total=False``: document-shaped payloads are
extensible by design (canonical content, AI-authored authoring documents,
extension-owned sections). They capture the fields the product reads or
writes; unknown fields survive because the columns stay JSON.
"""

from collections.abc import Mapping
from typing import Any, TypedDict

from ..core.vocab import ActivationStep, ActivationSurface
from .preferences import ProfilePreferences as ProfilePreferences

__all__ = ["PAYLOAD_TYPES", "PAYLOAD_TYPE_NAMES"]


class BlockDict(TypedDict, total=False):
    type: str
    md: str
    drawing_id: str
    image_id: str
    plotly: dict[str, Any]
    widget: str
    id: str
    props: dict[str, Any]


type BlockList = list[BlockDict]


class StrokeDict(TypedDict, total=False):
    points: list[list[float]]
    color: str
    width: float
    tool: str


type StrokeList = list[StrokeDict]

type StringList = list[str]
type TrashPayload = dict[str, Any]


class BundleManifestMap(TypedDict, total=False):
    format: str
    app_version: str
    created_at: str
    course_title: str
    options: dict[str, bool]
    counts: dict[str, int]
    warnings: list[str]


class BundleCourseMap(TypedDict, total=False):
    id: str
    title: str
    description: str | None
    subject: str | None
    level: str | None
    goals: list[str] | None
    tags: list[str] | None
    color: str | None
    exam_date: str | None
    language: str | None


class BundleTreeRow(TypedDict, total=False):
    id: str
    parent_id: str | None
    title: str
    summary: str | None
    objectives: list[str] | None
    ai_hint: str | None
    order_idx: int
    is_root: bool
    depth: int


class BundleConceptRow(TypedDict, total=False):
    id: str
    name: str
    description: str | None
    aliases: list[str] | None


class BundleConceptLinkRow(TypedDict, total=False):
    from_concept_id: str
    to_concept_id: str
    relation: str


class BundleCoverageRow(TypedDict, total=False):
    node_id: str
    concept_id: str
    weight: float | None


class BundleMaterialDrawingRow(TypedDict, total=False):
    id: str
    strokes: list[StrokeDict]
    png_sha: str | None
    view: dict[str, float] | None
    ocr_markdown: str | None
    ocr_blocks: list[BlockDict] | None
    ocr_version: int


class BundleMaterialExtraction(TypedDict, total=False):
    version: int
    extractor: str
    model: str | None
    blocks: list[BlockDict]
    markdown: str
    language: str | None
    reviewed: bool


class BundleMaterialIndexCard(TypedDict, total=False):
    summary: str | None
    topics: list[str] | None
    key_terms: list[str] | None
    reading_minutes: int | None
    difficulty: int | None


class BundleMaterialLinkRow(TypedDict, total=False):
    node_id: str
    rationale: str | None
    auto_assigned: bool
    confidence: float | None


class BundleMaterialRow(TypedDict, total=False):
    id: str
    kind: str
    title: str
    filename: str
    mime: str | None
    pages: int | None
    language: str | None
    blob_sha: str | None
    provenance: Mapping[str, Any] | None
    source_url: str | None
    source_url_norm: str | None
    tags: list[str] | None
    starred: bool
    drawings: list[BundleMaterialDrawingRow]
    extraction: BundleMaterialExtraction | None
    index_card: BundleMaterialIndexCard | None
    folder_path: str | None
    links: list[BundleMaterialLinkRow]


class BundleFolderRow(TypedDict, total=False):
    id: str
    path: str
    name: str


class BundleFolderLinkRow(TypedDict, total=False):
    node_id: str
    folder_path: str
    rationale: str | None
    auto_assigned: bool
    confidence: float | None


class BundleFoldersMap(TypedDict, total=False):
    folders: list[BundleFolderRow]
    links: list[BundleFolderLinkRow]


class BundleHistoryMap(TypedDict, total=False):
    attempts: list[dict[str, Any]]
    answers: list[dict[str, Any]]
    exercise_sessions: list[dict[str, Any]]
    step_attempts: list[dict[str, Any]]
    quiz_help_events: list[dict[str, Any]]


class BundleConceptsMap(TypedDict, total=False):
    concepts: list[BundleConceptRow]
    links: list[BundleConceptLinkRow]
    coverage: list[BundleCoverageRow]


class TurnFailure(TypedDict, total=False):
    code: str
    detail: str


type WidgetStateMap = dict[str, Any]
type ExternalSourceOptions = dict[str, Any]
type ExternalSourceCursor = dict[str, Any]
type DistractorSelection = dict[str, int]
type DistractorMisconceptions = dict[str, str]


class CitationDict(TypedDict, total=False):
    index: int
    chunk_id: str
    material_id: str
    title: str
    quote: str


type CitationList = list[CitationDict]


class MentionDict(TypedDict, total=False):
    ref: str
    kind: str
    id: str
    title: str
    course_id: str | None
    summary: str | None


type MentionList = list[MentionDict]
type MentionRegistryList = list[MentionDict]


class ReadDict(TypedDict, total=False):
    ref: str
    kind: str
    id: str
    title: str
    course_id: str | None
    chars: int


type ReadList = list[ReadDict]


class QuizDict(TypedDict, total=False):
    question: str
    choices: list[str]
    answered: bool
    verdict: str
    student_answer: str
    expected_display: str | None


class ToolCallDict(TypedDict, total=False):
    name: str
    argument: str
    phase: str | None
    result: str | None
    title: str | None
    status: str | None
    start_ms: int | None
    duration_ms: int | None
    quiz: QuizDict


type ToolCallList = list[ToolCallDict]


class HelpEventDict(TypedDict, total=False):
    type: str
    level: int
    rung: int
    at: str
    kind: str
    text: str
    created_at: str


type HelpEventList = list[HelpEventDict]
type FeedbackList = list[dict[str, Any]]


class ActivityConfig(TypedDict, total=False):
    count: int
    topic: str
    imported: bool


class ActivityGeneratedFrom(TypedDict, total=False):
    format: str


class AnswerResponse(TypedDict, total=False):
    value: Any
    input_mode: str
    strokes: StrokeList


class AttemptMeta(TypedDict, total=False):
    site: str
    mcp: bool
    published: str | None


class UserProfileDetails(TypedDict, total=False):
    """Product-owned detail document for study's account profile.

    The family contract pins `schemaVersion`/`product`; everything else is
    study-owned and may grow under a new `schemaVersion`. v1 emits only the
    two required keys.
    """

    schemaVersion: int
    product: str
    goal: str | None
    institution: str | None


class ChatSessionContext(TypedDict, total=False):
    quiz_attempt_id: str
    question_id: str
    exercise_session_id: str
    pending_answer: Any
    proposal_feedback_ids: list[str]


class PresetModelRef(TypedDict, total=False):
    id: str
    name: str
    caps: list[str]


class PresetDecisionModel(PresetModelRef, total=False):
    transport: str
    provisional: bool


class ChatTraceRound(TypedDict, total=False):
    index: int
    streamed: bool
    start_ms: int
    duration_ms: int
    phase: str


class ChatTracePersona(TypedDict, total=False):
    """Per-message persona attribution stored under ``trace["persona"]``."""

    id: str
    version_id: str
    locale: str | None
    locale_id: str | None
    prompt_hash: str
    # Frozen runtime values (no rendered prompt text) for replay/regenerate.
    variable_snapshot: dict[str, Any]


class ChatTrace(TypedDict, total=False):
    run_id: str
    model: str | None
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None
    repair_rounds: int
    rounds: list[ChatTraceRound]
    thinking: str
    interruption: str
    proposals_dropped: list[str]
    turn_failed: bool
    persona: ChatTracePersona


class StudyProposalPayload(TypedDict, total=False):
    """Validated external-harness proposal content (plan 243 H1A)."""

    course_id: str
    node_id: str | None
    title: str
    body_md: str
    tags: list[str]
    card_kind: str
    front_md: str
    back_md: str


class ProposalPayload(TypedDict, total=False):
    title: str
    body_md: str
    node_id: str | None
    note_id: str | None
    material_id: str | None
    new_body_md: str | None
    new_markdown: str | None
    reason: str | None
    markdown: str
    heading: str | None
    name: str
    description: str | None
    url: str
    kind: str
    id: str
    add: list[str]
    exam_date: str
    items: list[dict[str, Any]]
    instructions: str | None
    topic: str | None
    difficulty: int | None
    material_ids: list[str]
    note_ids: list[str]
    question_types: list[str]
    shuffle: bool
    steps: int
    count: int


class ProposalResult(TypedDict, total=False):
    note_id: str | None
    material_id: str | None
    extraction_id: str
    concept_id: str
    node_id: str
    course_id: str
    exam_date: str
    job_id: str
    kind: str
    id: str
    error: str
    conflict: str
    note: str
    draft_count: int
    created: bool | int
    deduped: bool
    replaced_chunk_ids: list[str]
    tags: list[str]
    open_dialog: ProposalPayload


class CoverageReport(TypedDict, total=False):
    total: int
    covered: int
    missing_ids: list[str]


class TranslatedFrom(TypedDict, total=False):
    material_id: str
    version: int
    language: str | None


class MaterialProvenance(TypedDict, total=False):
    generator: str
    source: str
    url: str
    kind: str
    converter: str
    model: str | None
    from_material_id: str
    from_version: int
    coverage: CoverageReport
    needs_review: bool
    practice_items: list[dict[str, Any]]
    source_ref: str | None
    video_id: str
    channel: str
    duration_sec: int
    parse_note: str
    note: str
    language: str | None
    language_source: str
    translated_from: TranslatedFrom


class ExtractionConfidence(TypedDict, total=False):
    pages: list[dict[str, Any]]
    score: float
    mode: str


type ExternalSourceCursorDocument = dict[str, Any]


class CitationAuthor(TypedDict, total=False):
    name: str
    affiliation: str


type AuthorList = list[CitationAuthor]


class NarrationSection(TypedDict, total=False):
    kind: str
    title: str
    script: str
    citations: list[str]
    source_refs: list[str]


class ActivationProps(TypedDict, total=False):
    schema_version: int
    step: ActivationStep
    surface: ActivationSurface
    value: int | float


class ArtifactChapter(TypedDict, total=False):
    title: str
    script: str
    kind: str


class ArtifactSpec(TypedDict, total=False):
    kind: str
    title: str
    length_minutes: int
    voice: str | None
    script: str
    renderer: str
    sections: list[NarrationSection]
    chapters: list[ArtifactChapter]
    model: str | None


class StudioSlide(TypedDict, total=False):
    layout: str
    title: str
    bullets: list[str]
    body_md: str | None
    notes: str | None


class StudioArtifactSpec(TypedDict, total=False):
    kind: str
    title: str
    subtitle: str | None
    theme: str
    slides: list[StudioSlide]
    source_title: str | None


class SolveStep(TypedDict, total=False):
    op: str
    title: str
    before: str
    after: str
    check: str
    verified: bool
    detail: str


class SolveResult(TypedDict, total=False):
    input: str
    normalized: str
    intent: str
    title: str
    answer_latex: str | None
    answer_text: str | None
    steps: list[SolveStep]
    assumptions: list[str]
    verified: bool
    message: str | None


class PaperQuestionMark(TypedDict, total=False):
    question_id: str
    marks: int


class PaperSectionDoc(TypedDict, total=False):
    id: str
    title: str
    instructions: str | None
    marks: int
    questions: list[PaperQuestionMark]


class PaperDocument(TypedDict, total=False):
    sections: list[PaperSectionDoc]
    source: str
    seed: int


class GradeBand(TypedDict, total=False):
    label: str
    min: float


type GradeBandList = list[GradeBand]


class AnchorPayload(TypedDict, total=False):
    """Closed per-kind anchor payload (plan 90-B).

    One document shape keeps the JSON column inventory honest; the kind
    decides which keys are required, and ``validate_anchor`` rejects anything
    outside that kind's contract.
    """

    page: int
    x: float
    y: float
    w: float
    h: float
    shape: str
    points: list[list[float]]
    version_id: str
    start: int
    end: int
    occurrence: int
    start_ms: int
    end_ms: int
    segment_ids: list[str]
    exercise_id: str
    coordinate_space: str
    format_id: str
    revision_id: str
    revision_key: str
    unit_key: str
    source_digest: str
    start_byte: int
    end_byte: int
    start_utf16: int
    end_utf16: int
    line_start: int
    line_end: int
    column_start: int
    column_end: int
    unit_kind: str


class CaptureMeta(TypedDict, total=False):
    """Boundary-validated metadata for a staged capture (plan 90-A).

    Open by design: source-specific hints (client name, page count, clip note)
    are never queried, so they stay in the staging document rather than
    multiplying columns.
    """

    client: str
    page_count: int
    note: str


class SourceSymbol(TypedDict, total=False):
    name: str
    kind: str
    start_line: int
    end_line: int


class SourceUnitEnrichment(TypedDict, total=False):
    symbols: list[SourceSymbol]
    symbols_truncated: bool
    # Notebook projection manifest: total cells in the retained source blob so
    # a deleted trailing unit is detectable without a new schema column.
    cell_count: int


type SourceLineStarts = list[int]


class EvidenceLocator(TypedDict, total=False):
    coordinate_space: str
    page: int
    chunk_id: str
    char_start: int
    char_end: int
    start: int
    end: int
    line: int
    unit_key: str
    cell: str
    format_id: str
    revision_id: str
    revision_key: str
    source_digest: str
    start_byte: int
    end_byte: int
    start_utf16: int
    end_utf16: int
    line_start: int
    line_end: int
    column_start: int
    column_end: int
    unit_kind: str
    revision: str


class SuggestionMeta(TypedDict, total=False):
    site: str
    mcp: bool
    published: str | None
    doi: str
    authors: list[str]
    year: int
    container: str
    citation_kind: str
    source_id: str
    remote_id: str
    remote_name: str
    remote_state: str
    mime: str | None
    size: int
    attachment_url: str
    discovery_kind: str
    material_kind: str
    enclosure_url: str
    enclosure_type: str | None
    enclosure_oversize: bool


class DetectionSpec(TypedDict, total=False):
    type: str
    factors: list[int]


class QuestionAnswer(TypedDict, total=False):
    value: Any
    index: int
    indices: list[int]
    mode: str
    domain: str
    tolerance: float
    kind: str
    back: BlockList
    latex: str
    text: str
    rows: list[dict[str, Any]] | list[list[str]]
    points: list[Any]
    intervals: list[dict[str, Any]]
    parts: list[dict[str, Any]]
    tests: list[dict[str, Any]]
    point_x: float
    expression: str
    accept: list[str]
    pairs: list[dict[str, str]]
    items: list[str]
    answers: list[list[str]]
    prompt_md: str
    rubric: list[dict[str, str]]


class QuestionProvenance(TypedDict, total=False):
    generator: str
    source: str


class QuestionStats(TypedDict, total=False):
    attempts: int
    correct: int
    accuracy: float


class SympyCheck(TypedDict, total=False):
    expected: str
    variables: list[str]


class ExpectedAnswer(TypedDict, total=False):
    kind: str
    value: Any
    tolerance: float
    back: BlockList
    concept: str
    steps: list[str]
    rubric: list[dict[str, Any]]


class RubricDocument(TypedDict, total=False):
    rows: list[dict[str, Any]]
    rubric: list[dict[str, Any]]


class ExerciseContextDocument(TypedDict, total=False):
    topic: str
    difficulty: int
    node_id: str | None
    material_ids: list[str]
    note_ids: list[str]


type ExerciseContextList = list[ExerciseContextDocument]


class ExerciseCreatedFrom(TypedDict, total=False):
    source: str
    generator: str
    kind: str
    pattern: str
    from_exercise_id: str
    source_ref: str | None


class StepResponse(TypedDict, total=False):
    value: Any
    input_mode: str
    strokes: StrokeList


class StepState(TypedDict, total=False):
    hint_level: int
    hint: str
    revealed: bool


class StepFeedbackList(TypedDict, total=False):
    rows: list[dict[str, Any]]


class ProviderStatus(TypedDict, total=False):
    last_tested_at: str
    ok: bool
    error: str | None
    model_count: int | None


class SkillParams(TypedDict, total=False):
    temperature: float
    max_tokens: int
    reasoning_effort: str


class SkillContract(TypedDict, total=False):
    max_words: int | None
    no_answer_reveal: bool
    citation_if_context: bool


# Persona authoring documents (plan 87b, ADR-0083). The schema/config
# aliases are server projections validated at the boundary; v1 stores them
# but does not apply generation_config (S5). The variable snapshot freezes
# runtime values only — never rendered prompt text.
type PersonaVariablesSchema = dict[str, Any]
type PersonaGenerationConfig = dict[str, Any]
type PersonaSkillVariables = dict[str, Any]
type SkillVariablesSchema = dict[str, Any]


class PersonaAvatarDict(TypedDict, total=False):
    data_url: str
    asset_id: str
    url: str


class PersonaTagDict(TypedDict, total=False):
    label: str
    icon: str
    image_url: str
    asset_id: str
    url: str


type PersonaTagList = list[PersonaTagDict]


class PersonaVariableSnapshot(TypedDict, total=False):
    now: str
    user_display_name: str
    course_name: str
    course_type: str
    locale: str
    response_language: str


class TaskParams(TypedDict, total=False):
    monthly_cap_micros: int
    temperature: float
    max_tokens: int
    reasoning_effort: str
    transport: str


class CalendarLinkOptions(TypedDict, total=False):
    """Per-link sync options (ADR-0052): mapping, acceptance and policy."""

    kinds: list[str]
    acceptCategories: list[str]
    acceptAll: bool
    conflictPolicy: str
    deletionPolicy: str
    username: str | None


class JobResult(TypedDict, total=False):
    """The bounded `jobs.result` payload (plan 51 §3.2 run-result contract)."""

    scanned: int
    embedded: int
    skipped: int
    failed: int
    failed_ids: list[str]
    failed_ids_truncated: bool
    gate: str
    action: str
    removed: int
    verified: int
    note: str


class RunProgressDetail(TypedDict, total=False):
    """Bounded live indexing counters (plan 52 T5c) — counts only.

    ``jobs.progress_detail`` carries exactly this shape: the phase, exact
    scan-start document total, cumulative/estimated chunk counters, embedded/
    skipped/failed counts, local-tokenizer tokens and embed calls. It never
    carries document/query text, source ids or failed-id lists.
    """

    phase: str
    processed_documents: int
    total_documents: int
    processed_chunks: int
    pending_chunks: int
    total_chunks: int | None
    chunks_estimated: bool
    embedded_chunks: int
    skipped_chunks: int
    failed_chunks: int
    embedded_documents: int
    skipped_documents: int
    failed_documents: int
    tokens: int | None
    tokens_estimated: bool
    embed_calls: int
    exact_tokenizer: bool
    done: bool


type LatencyHistogram = dict[str, int]

# Caller-supplied embedding tags (plan 51 Q3c3a): space_id/kind/view/
# chunk_index and future open caller keys. Never prompt/document/query text.
AiInteractionMetadata = dict[str, Any]

# One notification event's structured evidence and typed source handle. Both
# carry ids/counts/scores/reasons only (no raw text).
NotificationPayload = dict[str, Any]
NotificationSourceRef = dict[str, Any]


class JobPayload(TypedDict, total=False):
    """The union of every job-type payload (the type column selects the shape)."""

    material_id: str
    blob_sha: str | None
    mode: str
    replaced_chunk_ids: list[str]
    extraction_id: str
    chat_session_id: str
    user_message_id: str
    kind: str
    drawing_id: str
    note_id: str
    image_id: str
    course_id: str
    lessons: bool
    quizzes: bool
    flashcards: bool
    action: str
    profile_id: str | None
    node_id: str | None
    title: str | None
    instructions: str | None
    extra_md: str | None
    scope: str | None
    include_material_ids: list[str] | None
    exclude_material_ids: list[str] | None
    concept_ids: list[str] | None
    context_hint: str | None
    regenerate: bool | None
    include_unassigned: bool | None
    space_id: str | None
    view: str | None
    since: str | None
    force: bool | None
    batch_size: int | None
    limit: int | None
    budget: int | None
    chunk_ids: list[str] | None
    progress_carry: dict[str, Any] | None


class AuditDetails(TypedDict, total=False):
    """Bounded non-secret display metadata on an admin audit row."""

    is_admin: str
    is_active: str
    reason: str
    receipts_deleted: str
    payloads_cleared: str


class McpAuditDetails(TypedDict, total=False):
    """Strictly redacted MCP audit details (ids/refs/enums/hashes only).

    Never carries raw arguments, user content, titles, free text or secrets;
    free-text inputs are represented only by a length and sha256 digest.
    """

    action: str
    client_kind: str
    node_id: str
    course_id: str
    node_id_sha256: str
    course_id_sha256: str
    include_children: bool
    scope: str
    max_chunks: int
    query_length: int
    query_sha256: str
    proposal_id: str
    proposal_id_sha256: str
    proposal_kind: str
    evidence_count: int
    evidence_ids_sha256: str
    client_operation_id_sha256: str
    title_length: int
    title_sha256: str
    body_length: int
    body_sha256: str
    front_length: int
    front_sha256: str
    back_length: int
    back_sha256: str
    tags_count: int
    tags_sha256: str
    client_id_sha256: str
    reason: str
    count: int
    epoch: int
    intent: str
    selection_kind: str
    byte_size: int
    has_question: bool
    question_length: int
    label_length: int
    locator_present: bool
    redacted: bool
    suggested_course_id: str
    suggested_node_id: str
    suggested_course_id_sha256: str
    suggested_node_id_sha256: str


PAYLOAD_TYPE_NAMES: dict[str, str] = {
    "activation_events.props": "ActivationProps",
    "audit_events.details": "AuditDetails",
    "activities.config": "ActivityConfig",
    "ai_interactions.metadata": "AiInteractionMetadata",
    "ai_interactions.bound_tool_keys": "StringList",
    "ai_interactions.skill_version_ids": "StringList",
    "notifications.payload": "NotificationPayload",
    "notifications.recipients": "StringList",
    "step_up_proofs.methods": "StringList",
    "mcp_bindings.scopes": "StringList",
    "mcp_bindings.allowed_course_ids": "StringList",
    "mcp_bindings.allowed_node_ids": "StringList",
    "mcp_grants.allowed_course_ids": "StringList",
    "mcp_grants.allowed_node_ids": "StringList",
    "mcp_pairing_codes.scopes": "StringList",
    "mcp_pairing_codes.allowed_course_ids": "StringList",
    "mcp_pairing_codes.allowed_node_ids": "StringList",
    "study_proposals.payload": "StudyProposalPayload",
    "mcp_audit.details": "McpAuditDetails",
    "notifications.source_ref": "NotificationSourceRef",
    "activities.generated_from": "ActivityGeneratedFrom",
    "exam_papers.document": "PaperDocument",
    "exam_papers.grade_bands": "GradeBandList",
    "solve_entries.result": "SolveResult",
    "studio_artifacts.spec": "StudioArtifactSpec",
    "artifacts.spec": "ArtifactSpec",
    "answers.error_tags": "StringList",
    "answers.feedback": "FeedbackList",
    "answers.help_events": "HelpEventList",
    "answers.response": "AnswerResponse",
    "attempts.meta": "AttemptMeta",
    "chat_messages.blocks": "BlockList",
    "chat_messages.citations": "CitationList",
    "chat_messages.mentions": "MentionList",
    "chat_messages.reads": "ReadList",
    "chat_messages.state": "WidgetStateMap",
    "chat_messages.tool_calls": "ToolCallList",
    "chat_messages.trace": "ChatTrace",
    "chat_messages.warnings": "StringList",
    "chat_proposals.payload": "ProposalPayload",
    "chat_proposals.result": "ProposalResult",
    "chat_proposals.target_node_path": "StringList",
    "chat_proposals.bound_tool_keys": "StringList",
    "chat_proposals.variable_snapshot": "PersonaVariableSnapshot",
    "chat_quiz_pendings.accept": "StringList",
    "chat_quiz_pendings.choices": "StringList",
    "chat_sessions.context": "ChatSessionContext",
    "chat_sessions.mention_registry": "MentionRegistryList",
    "capture_staging.meta": "CaptureMeta",
    "study_evidence.locator": "EvidenceLocator",
    "source_units.line_starts": "SourceLineStarts",
    "source_units.enrichment": "SourceUnitEnrichment",
    "document_anchors.payload": "AnchorPayload",
    "review_filters.kinds": "StringList",
    "calendar_links.options": "CalendarLinkOptions",
    "calendar_links.scopes": "StringList",
    "concepts.aliases": "StringList",
    "courses.goals": "StringList",
    "courses.tags": "StringList",
    "deleted_items.payload": "TrashPayload",
    "error_patterns.detection": "DetectionSpec",
    "exercise_steps.expected": "ExpectedAnswer",
    "exercise_steps.hints_pregenerated": "BlockList",
    "exercise_steps.prompt": "BlockList",
    "exercise_steps.rubric": "RubricDocument",
    "exercises.context": "ExerciseContextList",
    "exercises.created_from": "ExerciseCreatedFrom",
    "external_sources.cursor": "ExternalSourceCursorDocument",
    "external_sources.options": "ExternalSourceOptions",
    "extractions.blocks": "BlockList",
    "extractions.confidence": "ExtractionConfidence",
    "item_stats.distractor_selection": "DistractorSelection",
    "jobs.payload": "JobPayload",
    "jobs.progress_detail": "RunProgressDetail",
    "jobs.result": "JobResult",
    "material_drawings.ocr_blocks": "BlockList",
    "material_drawings.strokes": "StrokeList",
    "material_index_cards.key_terms": "StringList",
    "material_index_cards.topics": "StringList",
    "material_sources.include_globs": "StringList",
    "material_suggestions.meta": "SuggestionMeta",
    "materials.citation_authors": "AuthorList",
    "materials.provenance": "MaterialProvenance",
    "materials.tags": "StringList",
    "mistakes.concept_ids": "StringList",
    "mistakes.error_tags": "StringList",
    "models.caps": "StringList",
    "note_drawings.ocr_blocks": "BlockList",
    "note_drawings.strokes": "StrokeList",
    "note_versions.body": "BlockList",
    "note_versions.tags": "StringList",
    "notes.body": "BlockList",
    "notes.tags": "StringList",
    "profiles.preferences": "ProfilePreferences",
    "providers.status": "ProviderStatus",
    "questions.answer": "QuestionAnswer",
    "questions.concept_ids": "StringList",
    "questions.distractor_misconceptions": "DistractorMisconceptions",
    "questions.explanation": "BlockList",
    "questions.input_modes": "StringList",
    "questions.options": "BlockList",
    "questions.provenance": "QuestionProvenance",
    "questions.source_refs": "StringList",
    "questions.stats": "QuestionStats",
    "questions.stem": "BlockList",
    "questions.sympy_check": "SympyCheck",
    "questions.tags": "StringList",
    "retrieval_query_rollups.latency_histogram": "LatencyHistogram",
    "skill_versions.contract": "SkillContract",
    "skill_versions.params": "SkillParams",
    "skill_versions.tool_keys": "StringList",
    "skill_versions.variables_schema": "SkillVariablesSchema",
    "ai_persona_drafts.avatar": "PersonaAvatarDict",
    "ai_persona_drafts.tags": "PersonaTagList",
    "ai_persona_versions.variables_schema": "PersonaVariablesSchema",
    "ai_persona_versions.generation_config": "PersonaGenerationConfig",
    "ai_persona_skill_defaults.variables": "PersonaSkillVariables",
    "ai_personas.avatar": "PersonaAvatarDict",
    "ai_personas.tags": "PersonaTagList",
    "step_attempts.feedback": "FeedbackList",
    "step_attempts.response": "StepResponse",
    "step_attempts.state": "StepState",
    "task_assignments.params": "TaskParams",
    "tree_nodes.objectives": "StringList",
    "user_profiles.details": "UserProfileDetails",
}

PAYLOAD_TYPES: dict[str, object] = {
    "ActivationProps": ActivationProps,
    "ActivityConfig": ActivityConfig,
    "ActivityGeneratedFrom": ActivityGeneratedFrom,
    "McpAuditDetails": McpAuditDetails,
    "AnswerResponse": AnswerResponse,
    "CalendarLinkOptions": CalendarLinkOptions,
    "AttemptMeta": AttemptMeta,
    "BlockList": BlockList,
    "ChatSessionContext": ChatSessionContext,
    "ChatTrace": ChatTrace,
    "PresetDecisionModel": PresetDecisionModel,
    "PresetModelRef": PresetModelRef,
    "ChatTraceRound": ChatTraceRound,
    "CitationList": CitationList,
    "DetectionSpec": DetectionSpec,
    "DistractorMisconceptions": DistractorMisconceptions,
    "DistractorSelection": DistractorSelection,
    "ExerciseContextList": ExerciseContextList,
    "ExerciseCreatedFrom": ExerciseCreatedFrom,
    "ExpectedAnswer": ExpectedAnswer,
    "ExternalSourceCursorDocument": ExternalSourceCursorDocument,
    "ExternalSourceOptions": ExternalSourceOptions,
    "ExtractionConfidence": ExtractionConfidence,
    "FeedbackList": FeedbackList,
    "HelpEventList": HelpEventList,
    "JobPayload": JobPayload,
    "RunProgressDetail": RunProgressDetail,
    "CoverageReport": CoverageReport,
    "MaterialProvenance": MaterialProvenance,
    "MentionList": MentionList,
    "MentionRegistryList": MentionRegistryList,
    "ProfilePreferences": ProfilePreferences,
    "ProposalPayload": ProposalPayload,
    "ProposalResult": ProposalResult,
    "StudyProposalPayload": StudyProposalPayload,
    "ProviderStatus": ProviderStatus,
    "QuestionAnswer": QuestionAnswer,
    "QuestionProvenance": QuestionProvenance,
    "QuestionStats": QuestionStats,
    "ReadList": ReadList,
    "RubricDocument": RubricDocument,
    "SkillContract": SkillContract,
    "SkillParams": SkillParams,
    "SkillVariablesSchema": SkillVariablesSchema,
    "PersonaVariablesSchema": PersonaVariablesSchema,
    "PersonaGenerationConfig": PersonaGenerationConfig,
    "PersonaSkillVariables": PersonaSkillVariables,
    "PersonaAvatarDict": PersonaAvatarDict,
    "PersonaTagList": PersonaTagList,
    "PersonaVariableSnapshot": PersonaVariableSnapshot,
    "StepFeedbackList": StepFeedbackList,
    "StepResponse": StepResponse,
    "StepState": StepState,
    "StringList": StringList,
    "StrokeList": StrokeList,
    "SuggestionMeta": SuggestionMeta,
    "SympyCheck": SympyCheck,
    "TaskParams": TaskParams,
    "ToolCallList": ToolCallList,
    "TrashPayload": TrashPayload,
    "UserProfileDetails": UserProfileDetails,
    "BundleConceptsMap": BundleConceptsMap,
    "BundleCourseMap": BundleCourseMap,
    "BundleHistoryMap": BundleHistoryMap,
    "CaptureMeta": CaptureMeta,
    "EvidenceLocator": EvidenceLocator,
    "SourceLineStarts": SourceLineStarts,
    "SourceUnitEnrichment": SourceUnitEnrichment,
    "SourceSymbol": SourceSymbol,
    "AnchorPayload": AnchorPayload,
    "SolveResult": SolveResult,
    "PaperDocument": PaperDocument,
    "PaperSectionDoc": PaperSectionDoc,
    "PaperQuestionMark": PaperQuestionMark,
    "GradeBand": GradeBand,
    "GradeBandList": GradeBandList,
    "ArtifactSpec": ArtifactSpec,
    "ArtifactChapter": ArtifactChapter,
    "NarrationSection": NarrationSection,
    "StudioArtifactSpec": StudioArtifactSpec,
    "StudioSlide": StudioSlide,
    "SolveStep": SolveStep,
    "TurnFailure": TurnFailure,
    "WidgetStateMap": WidgetStateMap,
}
