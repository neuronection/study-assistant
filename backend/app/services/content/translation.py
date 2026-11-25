from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, cast

import structlog
from sqlalchemy.orm import Session

from ...ai.gateway import LLMGateway, Message, ProviderError, TaskUnassigned
from ...ai.language import LanguageSelection
from ...ai.skills import MATERIAL_TRANSLATE_SYSTEM
from ...domain.models import Material, Profile
from ...domain.payloads import MaterialProvenance
from .materials import MaterialsService

logger = structlog.get_logger(__name__)

MAX_TRANSLATE_CHARS = 60_000
MIN_TRANSLATION_RATIO = 0.35
_REFERENCE_RE = re.compile(r"sa-(?:drawing|image)://[A-Za-z0-9-]+")
TRANSLATE_TASK = "material_translate"


class TranslationError(ValueError):
    pass


class TranslationConflict(TranslationError):
    pass


@dataclass(frozen=True)
class TranslationResult:
    material: Material
    extraction_id: str
    replaced_chunk_ids: list[str]


def _strip_wrapping_fence(markdown: str) -> str:
    text = markdown.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if len(lines) < 3 or lines[-1].strip() != "```":
        return text
    opening = lines[0].strip()[3:].strip().lower()
    inner = "\n".join(lines[1:-1])
    if opening in {"", "markdown", "md", "gfm"} or "\n#" in inner:
        return inner.strip()
    return text


class MaterialTranslationService:
    def __init__(self, session: Session, gateway: LLMGateway, blobs: Any) -> None:
        self._session = session
        self._gateway = gateway
        self._blobs = blobs

    def _model_label(self, course_id: str) -> str | None:
        try:
            return self._gateway.resolve(TRANSLATE_TASK, course_id).label
        except Exception:
            return None

    def translate(
        self,
        *,
        profile: Profile,
        material: Material,
        language: LanguageSelection,
    ) -> TranslationResult:
        if language.tag is None:
            raise TranslationError("a target language is required")
        services = MaterialsService(self._session, self._blobs)
        extraction = services.latest_extraction(material.id)
        if extraction is None or not extraction.markdown.strip():
            raise TranslationError("this material has no text to translate")
        source = extraction.markdown.strip()
        if len(source) > MAX_TRANSLATE_CHARS:
            raise TranslationError(
                f"this document is too large to translate in one pass "
                f"({len(source)} characters, limit {MAX_TRANSLATE_CHARS})"
            )
        messages = [
            Message(role="system", content=MATERIAL_TRANSLATE_SYSTEM),
            Message(role="user", content=source),
        ]
        try:
            output = self._gateway.generate_with_language(
                TRANSLATE_TASK,
                messages,
                course_id=material.course_id,
                language=language,
            )
        except (TaskUnassigned, ProviderError):
            raise
        translated = _strip_wrapping_fence(output)
        if not translated:
            raise TranslationError("the model returned an empty translation")
        if len(translated) < len(source) * MIN_TRANSLATION_RATIO:
            raise TranslationError(
                "the translation looks truncated or incomplete; try again or "
                "translate a shorter document"
            )
        missing = set(_REFERENCE_RE.findall(source)) - set(
            _REFERENCE_RE.findall(translated)
        )
        if missing:
            raise TranslationError(
                "the translation dropped a drawing or image reference; try again"
            )
        latest = services.latest_extraction(material.id)
        if latest is None or latest.id != extraction.id:
            raise TranslationConflict(
                "the document changed while it was being translated; try again"
            )

        source_language = extraction.language or material.language
        source_version = extraction.version
        try:
            extraction, replaced_chunk_ids = services.edit_extraction(
                material,
                translated,
                language=language.tag,
                reviewed=False,
                edited_by_user=False,
            )
        except ValueError as error:
            raise TranslationError(f"the translation could not be applied: {error}") from error
        provenance = dict(material.provenance or {})
        provenance.update(
            {
                "language": language.audit_value,
                "language_source": "request",
                "needs_review": True,
                "model": self._model_label(material.course_id),
                "translated_from": {
                    "material_id": str(material.id),
                    "version": source_version,
                    "language": source_language,
                },
            }
        )
        material.provenance = cast(MaterialProvenance, provenance)
        material.language = language.tag
        self._session.flush()
        logger.info(
            "material_translated",
            material_id=str(material.id),
            profile_id=str(profile.id),
            language=language.tag,
            source_version=source_version,
        )
        return TranslationResult(
            material=material,
            extraction_id=extraction.id,
            replaced_chunk_ids=replaced_chunk_ids,
        )
