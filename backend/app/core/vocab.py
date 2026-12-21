from enum import StrEnum


class StrVocab(StrEnum):
    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)

    @classmethod
    def parse(cls, value: str) -> "StrVocab":
        try:
            return cls(value)
        except ValueError:
            allowed = ", ".join(m.value for m in cls)
            raise ValueError(f"unknown {cls.__name__} '{value}' (allowed: {allowed})") from None


class LanguagePolicy(StrVocab):
    CONTENT_FIRST = "content_first"
    PREFERENCE_FIRST = "preference_first"
    NONE = "none"


class TaskScopePolicy(StrVocab):
    SYSTEM_ONLY = "system_only"
    USER_OVERRIDABLE = "user_overridable"


class JobStatus(StrVocab):
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"
    DONE = "done"
    CANCELLED = "cancelled"

    @classmethod
    def active(cls) -> tuple["JobStatus", "JobStatus"]:
        return (cls.QUEUED, cls.RUNNING)


class DegradedReason(StrVocab):
    """Structured lexical-fallback reason (family retrieval contract)."""

    PROVIDER_UNASSIGNED = "provider_unassigned"
    EMBED_FAILED = "embed_failed"
    INDEX_MISSING = "index_missing"
    SPACE_MISMATCH = "space_mismatch"
    OVER_CAP = "over_cap"


class JobType(StrVocab):
    INGEST = "ingest"
    POSTPROCESS = "postprocess"
    CHAT_TURN = "chat_turn"
    DRAWING_OCR = "drawing_ocr"
    IMAGE_OCR = "image_ocr"
    GENESIS = "genesis"
    URL_IMPORT = "url_import"
    COMPOSE = "compose"
    ARTIFACT_RENDER = "artifact_render"
    LECTURE_TRANSCRIBE = "lecture_transcribe"
    # Family retrieval-operations contract (plan 51 Q0): the names are the
    # exact `retrieval_ops.VECTOR_JOB_TYPES` tokens, uppercase by contract.
    VECTOR_REINDEX = "VECTOR_REINDEX"
    VECTOR_MAINTENANCE = "VECTOR_MAINTENANCE"
    VECTOR_CUTOVER = "VECTOR_CUTOVER"


class QuestionType(StrVocab):
    SINGLE = "single"
    MULTI = "multi"
    TRUEFALSE = "truefalse"
    TEXT = "text"
    NUMERIC = "numeric"
    EQUATION = "equation"
    NUMBERLINE = "numberline"
    TABLE_FILL = "table_fill"
    COMPOSITE = "composite"
    GRAPH_READ = "graph_read"
    CODE = "code"
    MATCHING = "matching"
    ORDERING = "ordering"
    CLOZE = "cloze"
    ESSAY = "essay"


class ExerciseKind(StrVocab):
    MULTI_STEP = "multi_step"
    CARD_BASIC = "card_basic"
    CARD_REVERSE = "card_reverse"
    CARD_CLOZE = "card_cloze"
    MATCHING = "matching"
    ORDERING = "ordering"
    CATEGORIZE = "categorize"
    FILL_BLANK = "fill_blank"
    EXPLAIN = "explain"
    ERROR_SPOT = "error_spot"
    CORRECT_SOLUTION = "correct_solution"
    DIAGRAM_LABEL = "diagram_label"


class FlashcardKind(StrVocab):
    CARD_BASIC = "card_basic"
    CARD_CLOZE = "card_cloze"
    CARD_REVERSE = "card_reverse"


class ToolEntryKind(StrVocab):
    TOOL = "tool"
    CAPABILITY = "capability"


class McpTransport(StrVocab):
    STDIO = "stdio"
    HTTP = "http"
    SSE = "sse"


class ChatProposalStatus(StrVocab):
    PROPOSED = "proposed"
    APPROVED = "approved"
    DISMISSED = "dismissed"
    EXECUTED = "executed"
    STALE = "stale"
    CONFLICT = "conflict"

    @classmethod
    def resolvable(cls) -> tuple["ChatProposalStatus", ...]:
        return (cls.PROPOSED, cls.CONFLICT)

    @classmethod
    def resolved(cls) -> tuple["ChatProposalStatus", ...]:
        return (cls.APPROVED, cls.DISMISSED, cls.EXECUTED, cls.STALE, cls.CONFLICT)


class ProposalTargetKind(StrVocab):
    NOTE = "note"
    MATERIAL = "material"
    CONCEPT = "concept"
    LINK = "link"


class ProposalAnchorOp(StrVocab):
    REPLACE = "replace"
    APPEND = "append"
    PREPEND = "prepend"


class QuizVerdict(StrVocab):
    CORRECT = "correct"
    INCORRECT = "incorrect"


class DiscoveryKind(StrVocab):
    VIDEO = "video"
    COURSE = "course"
    ARTICLE = "article"
    EXERCISE = "exercise"
    PAPER = "paper"
    DATASET = "dataset"
    REFERENCE = "reference"
    OTHER = "other"


class CitationKind(StrVocab):
    ARTICLE = "article"
    BOOK = "book"
    CHAPTER = "chapter"
    CONFERENCE = "conference"
    PREPRINT = "preprint"
    THESIS = "thesis"
    REPORT = "report"
    DATASET = "dataset"
    OTHER = "other"


class BibliographyFormat(StrVocab):
    BIBTEX = "bibtex"
    RIS = "ris"


class SuggestionStatus(StrVocab):
    SUGGESTED = "suggested"
    SAVED = "saved"
    DISMISSED = "dismissed"


class ExternalSourceKind(StrVocab):
    RSS = "rss"
    YOUTUBE_CHANNEL = "youtube_channel"
    YOUTUBE_PLAYLIST = "youtube_playlist"
    SITE_SEARCH = "site_search"
    WEBDAV_FOLDER = "webdav_folder"
    CLOUD_FOLDER = "cloud_folder"
    ZOTERO_COLLECTION = "zotero_collection"
    ANKI_DECK = "anki_deck"


class AuthKind(StrVocab):
    TOKEN = "token"
    OAUTH2 = "oauth2"
    NONE = "none"


class SourcePreset(StrVocab):
    FOLDER = "folder"
    VAULT = "vault"


class MaterialKind(StrVocab):
    PDF = "pdf"
    IMAGE = "image"
    MD = "md"
    TXT = "txt"
    DOC = "doc"
    DOCX = "docx"
    PPTX = "pptx"
    EPUB = "epub"
    HTML = "html"
    AUDIO = "audio"
    VIDEO = "video"
    LINK = "link"
    CODE = "code"
    NOTEBOOK = "notebook"


class MaterialStatus(StrVocab):
    PENDING = "pending"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
    MISSING = "missing"


class CaptureKind(StrVocab):
    UPLOAD = "upload"
    CAMERA = "camera"
    CLIPBOARD = "clipboard"
    DROP = "drop"
    SHARE = "share"
    CLIPPER = "clipper"


class CaptureStatus(StrVocab):
    STAGED = "staged"
    COMMITTED = "committed"
    DISCARDED = "discarded"
    EXPIRED = "expired"


class AnchorKind(StrVocab):
    TEXT_RANGE = "text_range"
    PDF_QUAD = "pdf_quad"
    IMAGE_REGION = "image_region"
    TIME_RANGE = "time_range"
    TRANSCRIPT_SPAN = "transcript_span"
    CARD_REF = "card_ref"
    CODE_RANGE = "code_range"
    CELL_RANGE = "cell_range"


class SourceFormat(StrVocab):
    CODE = "code"
    NOTEBOOK = "notebook"


class SourceProjectionStatus(StrVocab):
    PENDING = "pending"
    READY = "ready"
    REFUSED = "refused"


class SourceRefusalCode(StrVocab):
    UNSUPPORTED_FORMAT = "unsupported_format"
    FILE_TOO_LARGE = "file_too_large"
    BINARY_OR_UNDECODABLE = "binary_or_undecodable"
    UNSAFE_TEXT = "unsafe_text"
    MALFORMED_NOTEBOOK = "malformed_notebook"
    DUPLICATE_KEY = "duplicate_key"
    DEPTH_EXCEEDED = "depth_exceeded"
    TOO_MANY_CELLS = "too_many_cells"
    CELL_TOO_LARGE = "cell_too_large"
    LINE_INDEX_EXCEEDED = "line_index_exceeded"
    PROJECTED_TOO_LARGE = "projected_too_large"
    NOTEBOOK_TIMEOUT = "notebook_timeout"
    PROJECTION_FAILED = "projection_failed"


class SourceUnitKind(StrVocab):
    CODE = "code"
    NOTEBOOK_CODE = "notebook_code"
    NOTEBOOK_MARKDOWN = "notebook_markdown"
    NOTEBOOK_RAW = "notebook_raw"


class AnchorSource(StrVocab):
    USER = "user"
    AI = "ai"
    IMPORT = "import"


class CaptureScope(StrVocab):
    STAGE = "capture:stage"
    CLIP = "capture:clip"


class ExtractionMode(StrVocab):
    AUTO = "auto"
    TEXT = "text"
    OCR = "ocr"


EXTRACTION_MODES: tuple[str, ...] = tuple(mode.value for mode in ExtractionMode)


def applicable_extraction_modes(kind: MaterialKind) -> tuple[ExtractionMode, ...]:
    if kind == MaterialKind.PDF:
        return (ExtractionMode.AUTO, ExtractionMode.TEXT, ExtractionMode.OCR)
    if kind == MaterialKind.IMAGE:
        return (ExtractionMode.AUTO, ExtractionMode.OCR)
    if kind in (MaterialKind.CODE, MaterialKind.NOTEBOOK):
        return (ExtractionMode.AUTO, ExtractionMode.TEXT)
    return (ExtractionMode.AUTO,)


class AttemptMode(StrVocab):
    PRACTICE = "practice"
    EXAM = "exam"


class ActivationEvent(StrVocab):
    ONBOARDING_STEP = "onboarding_step"
    FIRST_FILE_INGESTED = "first_file_ingested"
    FIRST_REVIEW = "first_review"
    FIRST_QUIZ = "first_quiz"
    FIRST_AI_CALL = "first_ai_call"
    FIRST_CAPTURE = "first_capture"
    UPDATE_INSTALLED = "update_installed"
    HIGHLIGHT_TO_CARD = "highlight_to_card"
    BRIEF_PLAYED_50PCT = "brief_played_50pct"
    SOLVE_COMPLETED = "solve_completed"
    PAPER_SAT = "paper_sat"
    DEVICE_LINKED = "device_linked"
    FEATURE_OPENED = "feature_opened"
    TIP_DISMISSED = "tip_dismissed"


class ActivationStep(StrVocab):
    COMPLETE = "complete"
    MATERIALS = "materials"
    REVIEW = "review"
    EXAM = "exam"
    PRACTICE = "practice"
    PROVIDER = "provider"
    LIBRARY_SPLIT_VIEW = "library-split-view"
    REVIEW_BUTTONS = "review-buttons"
    PRACTICE_SEGMENTS = "practice-segments"


class ActivationSurface(StrVocab):
    HOME = "home"
    COURSE = "course"
    REVIEW = "review"
    QUIZ = "quiz"
    QUICK_CAPTURE = "quick_capture"
    PROBLEM_DESK = "problem_desk"
    LECTURE_MOMENT = "lecture_moment"
    LECTURE_MOMENT_BATCH = "lecture_moment_batch"
    HOME_COACH = "home_coach"
    ONE_TIME_TIP = "one_time_tip"


class LectureStatus(StrVocab):
    RECORDING = "recording"
    PAUSED = "paused"
    UPLOADING = "uploading"
    TRANSCRIBING = "transcribing"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"


class LectureRetention(StrVocab):
    AUDIO_AND_TEXT = "audio_and_text"
    TEXT_ONLY = "text_only"


class MediaSegmentSource(StrVocab):
    STT = "stt"
    IMPORT = "import"
    MANUAL = "manual"


class ArtifactKind(StrVocab):
    AUDIO_BRIEF = "audio_brief"
    SLIDE_DECK = "slide_deck"
    HANDOUT = "handout"
    INFOGRAPHIC = "infographic"
    EXAM_PAPER = "exam_paper"


class ArtifactStatus(StrVocab):
    PENDING = "pending"
    RENDERING = "rendering"
    READY = "ready"
    FAILED = "failed"
    STALE = "stale"


class StudioArtifactKind(StrVocab):
    SLIDE_DECK = "slide_deck"
    HANDOUT = "handout"


class SolveInputKind(StrVocab):
    TYPED = "typed"
    PASTED = "pasted"
    PHOTO = "photo"
    HANDWRITTEN = "handwritten"


class SolveIntent(StrVocab):
    SIMPLIFY = "simplify"
    EVALUATE = "evaluate"
    SOLVE = "solve"
    DIFFERENTIATE = "differentiate"
    INTEGRATE = "integrate"
    LIMIT = "limit"
    FACTOR = "factor"
    EXPAND = "expand"
    GRAPH = "graph"
    UNSUPPORTED = "unsupported"


class PaperSource(StrVocab):
    BANK = "bank"
    DOCUMENT = "document"


class ReviewSource(StrVocab):
    REVIEW = "review"
    CRAM_PREVIEW = "cram_preview"
    EXTERNAL = "external"
    BACKFILL = "backfill"


class ReviewOrder(StrVocab):
    DUE = "due"
    OLDEST = "oldest"
    MIXED = "mixed"


class StudyLeechAction(StrVocab):
    TAG = "tag"
    SUSPEND = "suspend"
    NONE = "none"


class StudySessionKind(StrVocab):
    FOCUS = "focus"
    QUIZ = "quiz"
    EXERCISE = "exercise"
    REVIEW = "review"
    READ = "read"
    NOTE = "note"


class StudySessionSource(StrVocab):
    TIMER = "timer"
    AUTO = "auto"
    MANUAL = "manual"


class GoalUnit(StrVocab):
    ANSWERS = "answers"
    MINUTES = "minutes"


class ComposeKind(StrVocab):
    STUDY_GUIDE = "study_guide"
    SUMMARY_SHEET = "summary_sheet"
    PRACTICE_SET = "practice_set"
    ERROR_RECAP = "error_recap"
    MINDMAP = "mindmap"
    FORMULA_SHEET = "formula_sheet"
    CHEAT_SHEET = "cheat_sheet"
    NODE_REVIEW = "node_review"


class Capability(StrVocab):
    TEXT = "text"
    VISION = "vision"
    EMBEDDINGS = "embeddings"
    STT = "stt"
    TTS = "tts"
    DECISION = "decision"


class ProviderScope(StrVocab):
    SYSTEM = "system"
    USER = "user"


class DecisionCapability(StrVocab):
    TOOL_DISPATCH = "tool-dispatch"
    BOOLEAN_GATE = "boolean-gate"
    CHOICE = "choice"
    SCORE = "score"
    OPEN_ARGS = "open-args"


class DecisionTransport(StrVocab):
    SYSTEMONE = "systemone"


class SystemOneErrorKind(StrVocab):
    AUTH = "auth"
    RATE_LIMIT = "rate-limit"
    OVERLOADED = "overloaded"
    VALIDATION = "validation"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"


class ProviderErrorCode(StrVocab):
    INVALID_KEY = "invalid_key"
    INSUFFICIENT_CREDIT = "insufficient_credit"
    NEW_USER_QUOTA = "new_user_quota"
    REGION_UNAVAILABLE = "region_unavailable"
    TIMEOUT = "timeout"
    LOCAL_NOT_RUNNING = "local_not_running"
    UNKNOWN = "unknown"


class DeriveOutcome(StrVocab):
    CREATED = "created"
    DEDUPED = "deduped"
    SKIPPED = "skipped"


class ProvenanceKind(StrVocab):
    AI_COMPOSED = "ai-composed"
    DERIVED = "derived"
    CONVERTED = "converted"
    TRANSCRIBED = "transcribed"
    ARTIFACT = "artifact"


class ConceptRelation(StrVocab):
    PREREQ_OF = "prereq-of"
    PART_OF = "part-of"
    RELATED_TO = "related-to"


class ReviewFindingKind(StrVocab):
    GAP = "gap"
    ORDERING = "ordering"
    ORPHAN = "orphan"
    COVERAGE = "coverage"


class StudyStatus(StrVocab):
    UNREAD = "unread"
    READING = "reading"
    STUDIED = "studied"


class RecommendationKind(StrVocab):
    REVIEW = "review"
    READ = "read"
    DRILL = "drill"
    CHALLENGE = "challenge"
    TEACHBACK = "teachback"


class SpeedLabel(StrVocab):
    RUSHING = "rushing"
    SLOW = "slow"
    NORMAL = "normal"


class SpeedQuadrant(StrVocab):
    FLUENT = "fluent"
    RUSHING = "rushing"
    EFFORTFUL = "effortful"
    STRUGGLING = "struggling"


class ItemFlag(StrVocab):
    OK = "ok"
    REVIEW = "review"
    ELO_OUTLIER = "elo_outlier"


class AnalyticsExportFormat(StrVocab):
    CSV = "csv"
    JSON = "json"


class PreprocessMode(StrVocab):
    AUTO = "auto"
    OFF = "off"


class CourseOrigin(StrVocab):
    MANUAL = "manual"
    GENESIS = "genesis"
    IMPORT = "import"
    SCRATCH = "scratch"


class PlanItemKind(StrVocab):
    STUDY = "study"
    PRACTICE = "practice"
    REVIEW = "review"
    MILESTONE = "milestone"
    EXAM = "exam"
    DEADLINE = "deadline"


PLAN_ITEM_KINDS: tuple[str, ...] = tuple(kind.value for kind in PlanItemKind)


class PlanItemOrigin(StrVocab):
    MANUAL = "manual"
    DRAFT = "draft"
    GENERATED = "generated"
    CALENDAR = "calendar"


class CalendarDirection(StrVocab):
    """How a calendar link moves data (ADR-0052 §6)."""

    PUSH = "push"
    PULL = "pull"
    TWO_WAY = "two-way"


class CalendarStatus(StrVocab):
    """Account/sync state; the family vocabulary plus the two auth states."""

    OK = "ok"
    DEGRADED = "degraded"
    FAILING = "failing"
    STALE = "stale"
    NEEDS_AUTH = "needs-auth"
    NEEDS_SECRET = "needs-secret"


class NotificationKind(StrVocab):
    """The boot-seeded family retrieval alerts (plan 51 Q1c/Q3c3a)."""

    RETRIEVAL_COVERAGE_LOW = "retrieval.coverage_low"
    RETRIEVAL_REINDEX_FAILED = "retrieval.reindex_failed"
    RETRIEVAL_REINDEX_STALLED = "retrieval.reindex_stalled"
    RETRIEVAL_QUALITY_GATE = "retrieval.quality_gate"
    RETRIEVAL_QUERY_SLO = "retrieval.query_slo"
    RETRIEVAL_DEGRADED_RATE = "retrieval.degraded_rate"
    RETRIEVAL_PROVIDER_UNASSIGNED = "retrieval.provider_unassigned"
    RETRIEVAL_INDEX_MISSING = "retrieval.index_missing"
    RETRIEVAL_BUDGET_EXHAUSTED = "retrieval.budget_exhausted"
    RETRIEVAL_SPACE_DROP_PENDING = "retrieval.space_drop_pending"


class NotificationSeverity(StrVocab):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ProfileLinkKind(StrVocab):
    """The closed set of account-profile link kinds (plan 85 / ADR-0081)."""

    LINKEDIN = "linkedin"
    GITHUB = "github"
    PORTFOLIO = "portfolio"
    WEBSITE = "website"
    OTHER = "other"


class WsTopic:
    @staticmethod
    def jobs(job_id: str) -> str:
        return f"jobs:{job_id}"

    @staticmethod
    def chat(session_id: str) -> str:
        return f"chat:{session_id}"

    @staticmethod
    def source(source_id: str) -> str:
        return f"source:{source_id}"

    @staticmethod
    def externalsource(source_id: str) -> str:
        return f"externalsource:{source_id}"

    @staticmethod
    def note(note_id: str) -> str:
        return f"note:{note_id}"

    @staticmethod
    def material(material_id: str) -> str:
        return f"material:{material_id}"

    @staticmethod
    def inbox() -> str:
        return "inbox"


class UsageSource(StrVocab):
    """How the token counts on one AI call were obtained."""

    PROVIDER = "provider"
    ESTIMATED = "estimated"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


class PriceSource(StrVocab):
    """Where the recorded cost came from (plan 58)."""

    USER = "user"
    BUILTIN = "builtin"
    LOCAL = "local"
    UNKNOWN = "unknown"


class PersonaScope(StrVocab):
    """Study implements the system and user scopes only (ADR-0083 §2)."""

    SYSTEM = "system"
    USER = "user"


class PersonaStatus(StrVocab):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class PersonaTemplateEngine(StrVocab):
    """`restricted` is the authorable dialect; `jinja_sandboxed` is seed-only."""

    RESTRICTED = "restricted"
    JINJA_SANDBOXED = "jinja_sandboxed"


class PersonaToolMode(StrVocab):
    """Persona tool intent; the runtime intersection stays the authority."""

    INHERIT = "inherit"
    ALLOW = "allow"
    DENY = "deny"


class PersonaMediaKind(StrVocab):
    AVATAR = "avatar"
    TAG = "tag"


class SkillActivation(StrVocab):
    """Skills v1 accepts everything in the contract; study's API narrows to always|off."""

    ALWAYS = "always"
    AVAILABLE = "available"
    MANUAL = "manual"
    OFF = "off"


class ContentLocaleStatus(StrVocab):
    DRAFT = "draft"
    PUBLISHED = "published"
    SUPERSEDED = "superseded"


class ContentLocaleSource(StrVocab):
    AUTHORED = "authored"
    MACHINE = "machine"


class EvidenceKind(StrVocab):
    MATERIAL = "material"
    NOTE = "note"
    PASTE = "paste"
    RECEIPT = "receipt"
    ATTACHMENT = "attachment"


class EvidenceRetention(StrVocab):
    EXCERPT = "excerpt"
    REFERENCE_ONLY = "reference_only"
    REDACTED = "redacted"


class VerificationState(StrVocab):
    EXACT = "exact"
    NORMALIZED = "normalized"
    UNVERIFIED = "unverified"


class EvidenceCreatedVia(StrVocab):
    STUDY_UI = "study_ui"
    DESKTOP = "desktop"
    EXTERNAL_HARNESS = "external_harness"


class TurnMode(StrVocab):
    CONTINUE = "continue"
    FRESH = "fresh"


class TurnIntent(StrVocab):
    ASK = "ask"
    EXPLAIN = "explain"
    QUIZ = "quiz"
    THEORY = "theory"


class OperationStatus(StrVocab):
    COMPLETED = "completed"
    FAILED = "failed"


class OperationResultKind(StrVocab):
    EVIDENCE = "evidence"
    NOTE = "note"
    CARD = "card"
    CHAT_MESSAGE = "chat_message"


class McpScope(StrVocab):
    """Closed Study MCP binding scopes (plan 258; stage/propose H1-gated)."""

    READ = "study.read"
    STAGE = "study.stage"
    PROPOSE = "study.propose"


class McpClientKind(StrVocab):
    """Closed client kinds for a local Study MCP binding."""

    HARNESS = "harness"
    DESKTOP = "desktop"
    CLI = "cli"
    OTHER = "other"


class McpAuditVia(StrVocab):
    """How an MCP call or management action entered the service."""

    STDIO = "stdio"
    HTTP = "http"
    LOCAL_IPC = "local_ipc"
    MANAGEMENT = "management"
    EXCHANGE = "exchange"


class McpAuditOutcome(StrVocab):
    """Closed outcome vocabulary for redacted MCP audit rows."""

    OK = "ok"
    DENIED = "denied"
    ERROR = "error"


class McpRevocationKind(StrVocab):
    """Closed revocation marker kinds (bindings/epoch/restore artifacts)."""

    BINDING = "binding"
    TOKEN = "token"
    EPOCH = "epoch"
    FAMILY = "family"
    RECEIPT = "receipt"
    PAYLOAD = "payload"
    REPLAY = "replay"


class StudyProposalKind(StrVocab):
    """Closed external-harness proposal kinds (plan 243 H1A)."""

    NOTE = "note"
    CARD = "card"


class StageIntent(StrVocab):
    """Closed staged-selection intents (plan 243 H1B)."""

    EXPLAIN = "explain"
    QUIZ = "quiz"
    QUOTE = "quote"
    THEORY = "theory"


class StageSelectionKind(StrVocab):
    """Closed staged-selection kinds (plan 243 H1B)."""

    TEXT = "text"
    CODE = "code"
    CELL = "cell"


class ContextReceiptStatus(StrVocab):
    """Closed durable staged-selection receipt lifecycle (plan 243 H1B)."""

    STAGED = "staged"
    CLAIMED = "claimed"
    CONSUMED = "consumed"
    DISCARDED = "discarded"
    EXPIRED = "expired"
    REVOKED = "revoked"


class ContextReceiptReason(StrVocab):
    """Closed reasons a staged-selection receipt stopped being usable."""

    TTL_EXPIRED = "ttl_expired"
    PAYLOAD_UNAVAILABLE = "payload_unavailable"
    BINDING_REVOKED = "binding_revoked"
    BINDING_EXPIRED = "binding_expired"
    BINDING_EPOCH_CHANGED = "binding_epoch_changed"
    SESSION_ENDED = "session_ended"
    STAGE_DISABLED = "stage_disabled"


class ContextReceiptRetention(StrVocab):
    """Closed retention choices stored on a consumed staged receipt."""

    EXCERPT = "excerpt"
    REFERENCE_ONLY = "reference_only"
    REDACTED = "redacted"


class StudyProposalStatus(StrVocab):
    """Closed proposal lifecycle statuses."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    STALE = "stale"


class StudyProposalStaleReason(StrVocab):
    """Closed reasons a proposal left ``pending`` without approval."""

    TTL_EXPIRED = "ttl_expired"
    BINDING_REVOKED = "binding_revoked"
    BINDING_EXPIRED = "binding_expired"
    BINDING_EPOCH_CHANGED = "binding_epoch_changed"
    EVIDENCE_MISSING = "evidence_missing"
    EVIDENCE_RETENTION_CHANGED = "evidence_retention_changed"
    TARGET_INVALID = "target_invalid"
    DUPLICATE_CARD = "duplicate_card"
