"""Task registry with explicit scope policy (plan 260 T5).

Every registered task declares whether it is ``system_only`` or
``user_overridable``. ``system_only`` tasks are instance infrastructure
(shared embeddings must never vary per account/course; the MCP client
invocation ledger is not a personal model task) and resolution ignores every
personal/course layer even when a stray row exists. ``user_overridable`` tasks
resolve the full course > user > system chain and appear on the personal and
course settings surfaces.

``scope_policy`` is required (keyword-only, no default) so a future task
cannot be added without a deliberate scope decision. Decision default/kind
slots have no task row and are classified ``user_overridable`` by
``default_scope_policy``.
"""

from dataclasses import dataclass, field

from ..core.vocab import LanguagePolicy, TaskScopePolicy

MCP_TOOL_CALL_TASK = "mcp_tool_call"


@dataclass(frozen=True)
class TaskDef:
    task: str
    description: str
    requires: str
    language_policy: LanguagePolicy = LanguagePolicy.CONTENT_FIRST
    scope_policy: TaskScopePolicy = field(kw_only=True)

    @property
    def system_only(self) -> bool:
        return self.scope_policy is TaskScopePolicy.SYSTEM_ONLY


TASK_DEFS: list[TaskDef] = [
    TaskDef(
        "ocr",
        "Page & handwriting OCR → markdown (LaTeX for math, tables)",
        "vision",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "notes_ocr",
        "Handwritten notes & answers → markdown blocks",
        "vision",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "description",
        "Material index cards: summary, topics, key terms",
        "text",
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "outline",
        "Course outline & material allocation drafts",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "quizgen",
        "Quiz question generation",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "exgen",
        "Exercise & drill generation (multi-step)",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "concepts",
        "Concept extraction & linking from material",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "tutor",
        "Guided tutoring & hint ladder",
        "text",
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "grade",
        "Answer grading & feedback",
        "text",
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "chat",
        "Course-scoped RAG chat",
        "text",
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "flashcards",
        "Flashcard generation",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "embeddings",
        "Chunk embeddings for semantic search",
        "embeddings",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.SYSTEM_ONLY,
    ),
    TaskDef(
        "material_compose",
        "AI-composed study documents (guides, summaries)",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "material_translate",
        "Translate an existing study document into a target language",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "persona_localize",
        "Translate persona metadata (name, description, language notes) into target locales",
        "text",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "editor_transform",
        "Inline AI text transforms for the rich editor (explain, compact, rewrite…)",
        "text",
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "transcribe",
        "Speech-to-text dictation (Whisper-class models)",
        "stt",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        "tts",
        "Text-to-speech read-aloud (natural voices)",
        "tts",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.USER_OVERRIDABLE,
    ),
    TaskDef(
        MCP_TOOL_CALL_TASK,
        "External MCP client tool invocation audit ledger (deterministic; no model call)",
        "text",
        LanguagePolicy.NONE,
        scope_policy=TaskScopePolicy.SYSTEM_ONLY,
    ),
]

TASKS_BY_NAME = {task_def.task: task_def for task_def in TASK_DEFS}


def default_scope_policy(requires: str) -> TaskScopePolicy:
    """Scope policy for a capability-default slot (``text``, ``embeddings``…).

    A capability default is system-only when every registered task requiring
    it is system-only; decision defaults/kinds (no task row) are always
    user-overridable. With today's table only ``embeddings`` is system-only.
    """
    matching = [task.scope_policy for task in TASK_DEFS if task.requires == requires]
    if matching and all(policy is TaskScopePolicy.SYSTEM_ONLY for policy in matching):
        return TaskScopePolicy.SYSTEM_ONLY
    return TaskScopePolicy.USER_OVERRIDABLE


def capability_scope_policy(capability: str) -> TaskScopePolicy:
    """Scope policy for a model capability (used for personal model catalogs)."""
    return default_scope_policy(capability)
