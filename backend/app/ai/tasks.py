from dataclasses import dataclass

from ..core.vocab import LanguagePolicy


@dataclass(frozen=True)
class TaskDef:
    task: str
    description: str
    requires: str
    language_policy: LanguagePolicy = LanguagePolicy.CONTENT_FIRST


TASK_DEFS: list[TaskDef] = [
    TaskDef(
        "ocr",
        "Page & handwriting OCR → markdown (LaTeX for math, tables)",
        "vision",
        LanguagePolicy.NONE,
    ),
    TaskDef(
        "notes_ocr",
        "Handwritten notes & answers → markdown blocks",
        "vision",
        LanguagePolicy.NONE,
    ),
    TaskDef("description", "Material index cards: summary, topics, key terms", "text"),
    TaskDef(
        "outline",
        "Course outline & material allocation drafts",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "quizgen",
        "Quiz question generation",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "exgen",
        "Exercise & drill generation (multi-step)",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "concepts",
        "Concept extraction & linking from material",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef("tutor", "Guided tutoring & hint ladder", "text"),
    TaskDef("grade", "Answer grading & feedback", "text"),
    TaskDef("chat", "Course-scoped RAG chat", "text"),
    TaskDef(
        "flashcards",
        "Flashcard generation",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "embeddings",
        "Chunk embeddings for semantic search",
        "embeddings",
        LanguagePolicy.NONE,
    ),
    TaskDef(
        "material_compose",
        "AI-composed study documents (guides, summaries)",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "material_translate",
        "Translate an existing study document into a target language",
        "text",
        LanguagePolicy.PREFERENCE_FIRST,
    ),
    TaskDef(
        "persona_localize",
        "Translate persona metadata (name, description, language notes) into target locales",
        "text",
        LanguagePolicy.NONE,
    ),
    TaskDef(
        "editor_transform",
        "Inline AI text transforms for the rich editor (explain, compact, rewrite…)",
        "text",
    ),
    TaskDef(
        "transcribe",
        "Speech-to-text dictation (Whisper-class models)",
        "stt",
        LanguagePolicy.NONE,
    ),
    TaskDef(
        "tts",
        "Text-to-speech read-aloud (natural voices)",
        "tts",
        LanguagePolicy.NONE,
    ),
]

TASKS_BY_NAME = {task_def.task: task_def for task_def in TASK_DEFS}
