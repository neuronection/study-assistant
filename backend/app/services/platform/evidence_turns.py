"""Shared backend logic for selection-only turns, previews and Find-theory."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...ai.gateway import LLMGateway, TaskUnassigned, provider_chain_digest
from ...ai.parsing import blocks_to_md
from ...core.vocab import EvidenceRetention, TurnIntent, TurnMode, VerificationState
from ...domain.models import (
    ChatMessage,
    ChatMessageEvidence,
    ChatSession,
    Chunk,
    Concept,
    Course,
    Extraction,
    Material,
    MaterialLink,
    NodeConcept,
    Profile,
    SourceRevision,
    SourceUnit,
    StudyEvidence,
    TreeNode,
)
from ..knowledge.context import ContextError, ContextResolver, ContextScope, ContextSpec
from ..source.errors import SourceError
from ..source.locate import source_locator
from ..source.revisions import revision_is_current
from ..source.service import unit_integrity_valid
from .evidence import (
    EVIDENCE_HISTORY_MESSAGE_WINDOW,
    ISOLATED_INTENT_INSTRUCTIONS,
    EvidenceError,
    EvidenceNotFound,
    EvidencePromptPlan,
    EvidenceTooLarge,
    IsolatedPassageInput,
    evidence_binding_snapshot,
    get_owned_evidence,
    load_message_evidence_links,
    plan_isolated_evidence_prompt,
    sanitize_safe_label,
    truncate_utf8_bytes,
    validate_evidence_label,
    validate_evidence_text,
    verify_quote_text,
)
from .evidence_approvals import (
    THEORY_MAX_PASSAGES,
    THEORY_MAX_QUERY_CHARS,
    THEORY_PASSAGE_MAX_BYTES,
    THEORY_PREVIEW_EXCERPT_CHARS,
    ApprovalStale,
)

CHAT_TURN_ACTION = "chat.turn.create"
_PASSAGE_HANDLE_RE = re.compile(r"^p(\d+)$")


class EvidenceFlowError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass
class ResolvedEvidenceInput:
    input_snapshot: dict[str, Any]
    preview: dict[str, Any]
    selection_label: str
    selection_quote: str
    existing_evidence: StudyEvidence | None = None


@dataclass
class HistoryDisclosure:
    mode: str
    inherited_turns: int
    inherited_evidence_count: int
    disclosure_code: str
    history_digest: str | None


@dataclass
class TheoryPassageData:
    handle: str
    chunk_id: str
    material_id: str
    title: str
    safe_label: str
    locator: dict[str, Any]
    text: str
    excerpt: str
    truncated: bool
    verification_state: str
    linked_nodes: list[dict[str, str]] = field(default_factory=list)
    linked_concepts: list[dict[str, str]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "chunk_id": self.chunk_id,
            "material_id": self.material_id,
            "title": self.title,
            "safe_label": self.safe_label,
            "locator": self.locator,
            "excerpt": self.excerpt,
            "truncated": self.truncated,
            "verification_state": self.verification_state,
            "linked_nodes": self.linked_nodes,
            "linked_concepts": self.linked_concepts,
        }

    def binding(self) -> dict[str, Any]:
        return {
            "handle": self.handle,
            "chunk_id": self.chunk_id,
            "material_id": self.material_id,
            "title": self.title,
            "safe_label": self.safe_label,
            "locator": self.locator,
            "text": self.text,
            "truncated": self.truncated,
            "verification_state": self.verification_state,
            "linked_nodes": self.linked_nodes,
            "linked_concepts": self.linked_concepts,
        }


@dataclass
class TheoryRetrievalResult:
    retrieval_status: str
    degraded_reason: str | None
    excluded_count: int
    passages: list[TheoryPassageData] = field(default_factory=list)


def _validated_uuid_str(raw: str) -> str | None:
    try:
        return str(UUID(raw))
    except (AttributeError, TypeError, ValueError):
        return None


def validated_uuid_str(raw: str) -> str | None:
    return _validated_uuid_str(raw)


def _evidence_snapshot(row: StudyEvidence) -> dict[str, Any]:
    return evidence_binding_snapshot(row)


def _resolved_from_row(row: StudyEvidence) -> ResolvedEvidenceInput:
    quote = row.quote or ""
    snapshot: dict[str, Any] = {"kind": "evidence_id", "evidence_id": row.id}
    snapshot.update(_evidence_snapshot(row))
    preview = {
        "source": "evidence_id",
        "existing_evidence_id": row.id,
        "safe_label": row.safe_label,
        "retention": row.retention,
        "quote": quote,
        "quote_bytes": len(quote.encode("utf-8")),
    }
    return ResolvedEvidenceInput(
        input_snapshot=snapshot,
        preview=preview,
        selection_label=row.safe_label,
        selection_quote=quote,
        existing_evidence=row,
    )


def resolve_evidence_input(
    session: Session,
    *,
    profile_id: str,
    kind: str,
    text: str | None = None,
    label: str | None = None,
    evidence_id: str | None = None,
    material_id: Any = None,
    revision_id: Any = None,
    unit_key: Any = None,
    start_byte: Any = None,
    end_byte: Any = None,
    blobs: Any = None,
    settings: Any = None,
) -> ResolvedEvidenceInput:
    if kind == "text":
        if not isinstance(text, str):
            raise EvidenceFlowError(422, "validation_error", "text input is required")
        try:
            validate_evidence_text(text)
            effective_label = validate_evidence_label(label)
        except EvidenceTooLarge as error:
            raise EvidenceFlowError(
                413, "evidence_too_large", "text exceeds 65536 UTF-8 bytes"
            ) from error
        except EvidenceError as error:
            raise EvidenceFlowError(422, "validation_error", str(error)) from error
        snapshot = {"kind": "text", "text": text, "label": effective_label}
        preview = {
            "source": "text",
            "existing_evidence_id": None,
            "safe_label": effective_label,
            "retention": EvidenceRetention.EXCERPT.value,
            "quote": text,
            "quote_bytes": len(text.encode("utf-8")),
        }
        return ResolvedEvidenceInput(
            input_snapshot=snapshot,
            preview=preview,
            selection_label=effective_label,
            selection_quote=text,
        )
    if kind == "evidence_id":
        if not isinstance(evidence_id, str):
            raise EvidenceFlowError(422, "validation_error", "evidence_id is required")
        try:
            row = get_owned_evidence(session, evidence_id=evidence_id, profile_id=profile_id)
        except EvidenceNotFound as error:
            raise EvidenceFlowError(404, "evidence_not_found", "evidence not found") from error
        if row.retention != EvidenceRetention.EXCERPT.value:
            raise EvidenceFlowError(
                422,
                "retention_requires_excerpt",
                "only excerpt evidence can be used for inference",
            )
        if not row.quote:
            raise EvidenceFlowError(422, "validation_error", "evidence does not contain an excerpt")
        return _resolved_from_row(row)
    if kind == "source_selection":
        return _resolve_source_selection_input(
            session,
            profile_id=profile_id,
            material_id=material_id,
            revision_id=revision_id,
            unit_key=unit_key,
            start_byte=start_byte,
            end_byte=end_byte,
            blobs=blobs,
            settings=settings,
        )
    raise EvidenceFlowError(422, "validation_error", "unsupported evidence input")


def _resolve_source_selection_input(
    session: Session,
    *,
    profile_id: str,
    material_id: Any,
    revision_id: Any,
    unit_key: Any,
    start_byte: Any,
    end_byte: Any,
    blobs: Any,
    settings: Any,
) -> ResolvedEvidenceInput:
    from ..source.selection import resolve_source_selection

    try:
        resolved = resolve_source_selection(
            session,
            blobs=blobs,
            settings=settings,
            profile_id=profile_id,
            material_id=material_id,
            revision_id=revision_id,
            unit_key=unit_key,
            start_byte=start_byte,
            end_byte=end_byte,
        )
    except SourceError as error:
        raise EvidenceFlowError(error.status_code, error.error_code, error.message) from error
    snapshot = {
        "kind": "source_selection",
        "material_id": resolved.material_id,
        "revision_id": resolved.revision_id,
        "revision_key": resolved.revision_key,
        "unit_key": resolved.unit_key,
        "start_byte": resolved.start_byte,
        "end_byte": resolved.end_byte,
        "quote": resolved.quote,
        "source_digest": resolved.source_digest,
        "locator": resolved.locator,
    }
    preview = {
        "source": "source_selection",
        "existing_evidence_id": None,
        "safe_label": resolved.safe_label,
        "retention": EvidenceRetention.EXCERPT.value,
        "quote": resolved.quote,
        "quote_bytes": len(resolved.quote.encode("utf-8")),
        "locator": resolved.locator,
        "source_digest": resolved.source_digest,
        "revision_key": resolved.revision_key,
    }
    return ResolvedEvidenceInput(
        input_snapshot=snapshot,
        preview=preview,
        selection_label=resolved.safe_label,
        selection_quote=resolved.quote,
    )


def validate_approval_input(
    session: Session,
    *,
    profile_id: str,
    input_snapshot: dict[str, Any],
    kind: str,
    text: str | None = None,
    label: str | None = None,
    evidence_id: str | None = None,
    material_id: Any = None,
    revision_id: Any = None,
    unit_key: Any = None,
    start_byte: Any = None,
    end_byte: Any = None,
    blobs: Any = None,
    settings: Any = None,
) -> ResolvedEvidenceInput:
    expected_kind = input_snapshot.get("kind")
    if expected_kind != kind:
        raise ApprovalStale("approval input changed")
    if kind == "source_selection":
        resolved = resolve_evidence_input(
            session,
            profile_id=profile_id,
            kind="source_selection",
            material_id=material_id,
            revision_id=revision_id,
            unit_key=unit_key,
            start_byte=start_byte,
            end_byte=end_byte,
            blobs=blobs,
            settings=settings,
        )
        if resolved.input_snapshot != input_snapshot:
            raise ApprovalStale("approval input changed")
        return resolved
    if kind == "text":
        resolved = resolve_evidence_input(
            session, profile_id=profile_id, kind="text", text=text, label=label
        )
        if resolved.input_snapshot != input_snapshot:
            raise ApprovalStale("approval input changed")
        return resolved
    if kind == "evidence_id":
        if not isinstance(evidence_id, str):
            raise EvidenceFlowError(422, "validation_error", "evidence_id is required")
        try:
            row = get_owned_evidence(session, evidence_id=evidence_id, profile_id=profile_id)
        except EvidenceNotFound as error:
            raise ApprovalStale("approval evidence changed") from error
        if row.id != input_snapshot.get("evidence_id"):
            raise ApprovalStale("approval input changed")
        if row.retention != EvidenceRetention.EXCERPT.value:
            raise EvidenceFlowError(
                422,
                "retention_requires_excerpt",
                "only excerpt evidence can be used for inference",
            )
        if not row.quote:
            raise ApprovalStale("approval evidence changed")
        current = {"kind": "evidence_id", "evidence_id": row.id}
        current.update(_evidence_snapshot(row))
        if current != input_snapshot:
            raise ApprovalStale("approval evidence changed")
        return _resolved_from_row(row)
    raise ApprovalStale("approval input changed")


def _active_message_path(session: Session, chat_session: ChatSession) -> list[ChatMessage]:
    rows = list(
        session.scalars(
            select(ChatMessage)
            .where(ChatMessage.session_id == chat_session.id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
        )
    )
    if not rows:
        return []
    by_id = {row.id: row for row in rows}
    children: dict[str | None, list[ChatMessage]] = {}
    for row in rows:
        children.setdefault(row.parent_id, []).append(row)
    current: ChatMessage | None = None
    if (
        chat_session.active_root_id is not None
        and chat_session.active_root_id in by_id
        and by_id[chat_session.active_root_id].parent_id is None
    ):
        current = by_id[chat_session.active_root_id]
    elif children.get(None):
        current = max(children[None], key=lambda row: (row.created_at, row.id))
    path: list[ChatMessage] = []
    while current is not None:
        path.append(current)
        nxt: ChatMessage | None = None
        if current.active_child_id is not None and current.active_child_id in by_id:
            nxt = by_id[current.active_child_id]
        else:
            siblings = [row for row in rows if row.parent_id == current.id]
            if siblings:
                nxt = max(siblings, key=lambda row: (row.created_at, row.id))
        current = nxt
    return path


def compute_history_disclosure(
    session: Session,
    chat_session: ChatSession,
    *,
    mode: str,
) -> HistoryDisclosure:
    from .chat.service import HISTORY_TURNS

    path = _active_message_path(session, chat_session)
    if mode == TurnMode.FRESH.value:
        return HistoryDisclosure(
            mode=TurnMode.FRESH.value,
            inherited_turns=0,
            inherited_evidence_count=0,
            disclosure_code="fresh_no_history",
            history_digest=None,
        )
    history_messages = list(path[-HISTORY_TURNS:])
    rendered_history = [
        {
            "id": row.id,
            "role": row.role,
            "markdown": blocks_to_md(row.blocks),
        }
        for row in history_messages
        if not (row.state and row.state.get("turn_failed"))
    ]
    earlier_user_ids = [row.id for row in reversed(path) if row.role == "user"][
        : max(0, EVIDENCE_HISTORY_MESSAGE_WINDOW - 1)
    ]
    evidence_snapshots: list[dict[str, Any]] = []
    distinct_evidence: set[str] = set()
    if earlier_user_ids:
        order = {message_id: index for index, message_id in enumerate(earlier_user_ids)}
        rows = list(
            session.execute(
                select(ChatMessageEvidence, StudyEvidence)
                .join(
                    StudyEvidence,
                    and_(
                        StudyEvidence.id == ChatMessageEvidence.evidence_id,
                        StudyEvidence.profile_id == ChatMessageEvidence.profile_id,
                    ),
                )
                .where(
                    ChatMessageEvidence.message_id.in_(earlier_user_ids),
                    ChatMessageEvidence.profile_id == chat_session.profile_id,
                    StudyEvidence.profile_id == chat_session.profile_id,
                    StudyEvidence.retention == EvidenceRetention.EXCERPT.value,
                    StudyEvidence.quote.is_not(None),
                )
            ).all()
        )
        rows.sort(
            key=lambda pair: (
                order.get(pair[0].message_id, len(earlier_user_ids)),
                pair[0].ordinal,
                pair[0].handle,
                pair[0].id,
            )
        )
        for link, evidence in rows:
            distinct_evidence.add(evidence.id)
            evidence_snapshots.append(
                {
                    "message_id": link.message_id,
                    "evidence_id": link.evidence_id,
                    "handle": link.handle,
                    "safe_label": evidence.safe_label,
                    "retention": evidence.retention,
                    "quote": evidence.quote,
                }
            )
    canonical = json.dumps(
        {"history": rendered_history, "evidence": evidence_snapshots},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    disclosure_code = "continue_history_inherited" if history_messages else "continue_no_history"
    return HistoryDisclosure(
        mode=TurnMode.CONTINUE.value,
        inherited_turns=len(history_messages),
        inherited_evidence_count=len(distinct_evidence),
        disclosure_code=disclosure_code,
        history_digest=digest,
    )


def build_theory_query(selection_text: str, question: str) -> str:
    selection_ws = " ".join((selection_text or "").split())[:280]
    question_ws = " ".join((question or "").split())[:219]
    return (" ".join((selection_ws, question_ws)).strip())[:THEORY_MAX_QUERY_CHARS]


def theory_set_digest(passages: list[dict[str, Any]]) -> str:
    entries = []
    for passage in passages:
        entries.append(
            {
                "handle": passage.get("handle"),
                "chunk_id": passage.get("chunk_id"),
                "material_id": passage.get("material_id"),
                "title": passage.get("title"),
                "safe_label": passage.get("safe_label"),
                "locator": passage.get("locator"),
                "text": passage.get("text"),
                "truncated": passage.get("truncated"),
                "verification_state": passage.get("verification_state"),
                "linked_nodes": passage.get("linked_nodes") or [],
                "linked_concepts": passage.get("linked_concepts") or [],
            }
        )
    canonical = json.dumps(
        entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _linked_nodes_and_concepts(
    session: Session, *, course_id: str, material_id: str
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    nodes = list(
        session.scalars(
            select(TreeNode)
            .join(MaterialLink, MaterialLink.node_id == TreeNode.id)
            .where(
                MaterialLink.material_id == material_id,
                MaterialLink.course_id == course_id,
                TreeNode.course_id == course_id,
            )
            .order_by(TreeNode.sort_path, TreeNode.id)
            .limit(3)
        )
    )
    seen_nodes: set[str] = set()
    linked_nodes: list[dict[str, str]] = []
    for node in nodes:
        if node.id in seen_nodes:
            continue
        seen_nodes.add(node.id)
        linked_nodes.append(
            {"id": str(node.id), "title": sanitize_safe_label(node.title, fallback="Node")}
        )
    if not linked_nodes:
        return linked_nodes, []
    concept_rows = list(
        session.scalars(
            select(Concept)
            .join(NodeConcept, NodeConcept.concept_id == Concept.id)
            .where(
                NodeConcept.node_id.in_([entry["id"] for entry in linked_nodes]),
                Concept.course_id == course_id,
            )
            .order_by(Concept.name, Concept.id)
        )
    )
    seen_concepts: set[str] = set()
    linked_concepts: list[dict[str, str]] = []
    for concept in concept_rows:
        if concept.id in seen_concepts:
            continue
        seen_concepts.add(concept.id)
        linked_concepts.append(
            {
                "id": str(concept.id),
                "name": sanitize_safe_label(concept.name, fallback="Concept"),
            }
        )
        if len(linked_concepts) >= 5:
            break
    return linked_nodes, linked_concepts


def _theory_passage_from_chunk(
    session: Session,
    *,
    profile_id: str,
    course_id: str,
    chunk_dict: dict[str, Any],
) -> TheoryPassageData | None:
    raw_chunk_id = chunk_dict.get("chunk_id")
    if not isinstance(raw_chunk_id, str):
        return None
    chunk_id = _validated_uuid_str(raw_chunk_id)
    if chunk_id is None:
        return None
    chunk = session.get(Chunk, chunk_id)
    if chunk is None:
        return None
    extraction = session.get(Extraction, chunk.extraction_id)
    if extraction is None:
        return None
    material = session.get(Material, extraction.material_id)
    if material is None:
        return None
    if material.profile_id != profile_id or material.course_id != course_id:
        return None
    latest_id = session.scalar(
        select(Extraction.id)
        .where(Extraction.material_id == material.id)
        .order_by(Extraction.version.desc(), Extraction.id.desc())
        .limit(1)
    )
    if latest_id is None or str(latest_id) != str(extraction.id):
        return None
    text_full = chunk.text or ""
    if not text_full.strip():
        return None
    stored_text, omitted = truncate_utf8_bytes(text_full, THEORY_PASSAGE_MAX_BYTES)
    truncated = omitted > 0
    try:
        validate_evidence_text(stored_text)
    except EvidenceError:
        return None
    safe_label = sanitize_safe_label(material.title, fallback="Course passage")
    locator = {"coordinate_space": "chunk", "chunk_id": str(chunk.id)}
    linked_nodes, linked_concepts = _linked_nodes_and_concepts(
        session, course_id=course_id, material_id=material.id
    )
    return TheoryPassageData(
        handle="",
        chunk_id=str(chunk.id),
        material_id=str(material.id),
        title=safe_label,
        safe_label=safe_label,
        locator=locator,
        text=stored_text,
        excerpt=stored_text[:THEORY_PREVIEW_EXCERPT_CHARS],
        truncated=truncated,
        verification_state=(
            VerificationState.NORMALIZED.value if truncated else VerificationState.EXACT.value
        ),
        linked_nodes=linked_nodes,
        linked_concepts=linked_concepts,
    )


def _classify_empty_theory(
    diagnostics: dict[str, Any], excluded_count: int
) -> TheoryRetrievalResult:
    if diagnostics.get("fts_failed"):
        return TheoryRetrievalResult(
            retrieval_status="unavailable",
            degraded_reason="keyword_index_unavailable",
            excluded_count=excluded_count,
            passages=[],
        )
    if diagnostics.get("embedding_warning"):
        return TheoryRetrievalResult(
            retrieval_status="empty",
            degraded_reason="embeddings_unavailable",
            excluded_count=excluded_count,
            passages=[],
        )
    return TheoryRetrievalResult(
        retrieval_status="empty",
        degraded_reason=None,
        excluded_count=excluded_count,
        passages=[],
    )


def retrieve_theory_passages(
    session: Session,
    *,
    profile_id: str,
    course_id: str,
    node_id: str | None,
    query: str,
    exclude_chunk_ids: list[str],
    embedder: Any,
    use_embeddings: bool,
) -> TheoryRetrievalResult:
    course = session.get(Course, course_id)
    if course is None or course.profile_id != profile_id:
        raise EvidenceFlowError(404, "course_not_found", "course not found")
    if node_id is not None:
        node = session.get(TreeNode, node_id)
        if node is None or node.course_id != course_id:
            raise EvidenceFlowError(404, "course_not_found", "course not found")
    exclude_set: set[str] = set()
    for raw in exclude_chunk_ids:
        exclude_set.add(raw)
        normalized = _validated_uuid_str(raw)
        if normalized is not None:
            exclude_set.add(normalized)
    spec = ContextSpec(
        course_id=course_id,
        node_id=node_id,
        scope=ContextScope.subtree,
        query=query,
        max_chunks=min(32, THEORY_MAX_PASSAGES + len(exclude_chunk_ids)),
    )
    diagnostics: dict[str, Any] = {}
    try:
        bundle = ContextResolver(session, embedder.embed).resolve(
            spec,
            use_embeddings=use_embeddings,
            diagnostics=diagnostics,
        )
    except ContextError as error:
        if "course not found" in str(error):
            raise EvidenceFlowError(404, "course_not_found", "course not found") from error
        raise EvidenceFlowError(
            422, "validation_error", "invalid theory retrieval scope"
        ) from error
    except SQLAlchemyError:
        return TheoryRetrievalResult(
            retrieval_status="unavailable",
            degraded_reason="retrieval_unavailable",
            excluded_count=0,
            passages=[],
        )
    if not bundle.materials:
        return TheoryRetrievalResult(
            retrieval_status="empty",
            degraded_reason=None,
            excluded_count=0,
            passages=[],
        )
    candidates: list[dict[str, Any]] = []
    excluded_count = 0
    seen: set[str] = set()
    for chunk in bundle.chunks:
        chunk_id = chunk.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        if chunk_id in exclude_set:
            excluded_count += 1
            continue
        candidates.append(chunk)
    if not candidates:
        return _classify_empty_theory(diagnostics, excluded_count)
    valid: list[TheoryPassageData] = []
    for chunk in candidates:
        passage = _theory_passage_from_chunk(
            session,
            profile_id=profile_id,
            course_id=course_id,
            chunk_dict=chunk,
        )
        if passage is not None:
            valid.append(passage)
            if len(valid) >= THEORY_MAX_PASSAGES:
                break
    if not valid:
        return _classify_empty_theory(diagnostics, excluded_count)
    for index, passage in enumerate(valid, start=1):
        passage.handle = f"p{index}"
    degraded_reason: str | None = None
    if diagnostics.get("fts_failed"):
        degraded_reason = "keyword_index_unavailable"
    elif diagnostics.get("embedding_warning"):
        degraded_reason = "embeddings_unavailable"
    return TheoryRetrievalResult(
        retrieval_status="ok",
        degraded_reason=degraded_reason,
        excluded_count=excluded_count,
        passages=valid,
    )


def plan_theory_for_preview(
    *,
    selection_label: str,
    selection_quote: str,
    passages: list[TheoryPassageData],
) -> tuple[EvidencePromptPlan, list[TheoryPassageData]]:
    inputs = [
        IsolatedPassageInput(
            handle=passage.handle,
            label=passage.safe_label,
            quote=passage.text,
            locator=passage.locator,
        )
        for passage in passages
    ]
    plan = plan_isolated_evidence_prompt(
        selection_label=selection_label,
        selection_quote=selection_quote,
        passages=inputs,
    )
    included_handles = plan.included_passage_handles
    by_handle = {passage.handle: passage for passage in passages}
    included = [by_handle[handle] for handle in included_handles if handle in by_handle]
    for index, passage in enumerate(included, start=1):
        passage.handle = f"p{index}"
    return plan, included


def validate_theory_passages_at_send(
    session: Session,
    *,
    profile_id: str,
    course_id: str,
    passages: list[dict[str, Any]],
    approved_digest: str | None,
) -> None:
    if not passages or approved_digest is None:
        raise ApprovalStale("approved theory passages are missing")
    if theory_set_digest(passages) != approved_digest:
        raise ApprovalStale("approved theory set changed")
    for passage in passages:
        chunk_id_raw = passage.get("chunk_id")
        if not isinstance(chunk_id_raw, str):
            raise ApprovalStale("approved passage changed")
        chunk_id = _validated_uuid_str(chunk_id_raw)
        if chunk_id is None:
            raise ApprovalStale("approved passage changed")
        chunk = session.get(Chunk, chunk_id)
        if chunk is None:
            raise ApprovalStale("approved passage changed")
        extraction = session.get(Extraction, chunk.extraction_id)
        if extraction is None:
            raise ApprovalStale("approved passage changed")
        material = session.get(Material, extraction.material_id)
        if material is None:
            raise ApprovalStale("approved passage changed")
        if material.profile_id != profile_id or material.course_id != course_id:
            raise ApprovalStale("approved passage changed")
        latest_id = session.scalar(
            select(Extraction.id)
            .where(Extraction.material_id == material.id)
            .order_by(Extraction.version.desc(), Extraction.id.desc())
            .limit(1)
        )
        if latest_id is None or str(latest_id) != str(extraction.id):
            raise ApprovalStale("approved passage changed")
        stored_text, omitted = truncate_utf8_bytes(chunk.text or "", THEORY_PASSAGE_MAX_BYTES)
        truncated = omitted > 0
        try:
            validate_evidence_text(stored_text)
        except EvidenceError as error:
            raise ApprovalStale("approved passage changed") from error
        expected_label = sanitize_safe_label(material.title, fallback="Course passage")
        expected_locator = {"coordinate_space": "chunk", "chunk_id": str(chunk.id)}
        expected_verification = (
            VerificationState.NORMALIZED.value if truncated else VerificationState.EXACT.value
        )
        if (
            passage.get("material_id") != str(material.id)
            or passage.get("text") != stored_text
            or passage.get("truncated") is not truncated
            or passage.get("locator") != expected_locator
            or passage.get("verification_state") != expected_verification
            or passage.get("title") != expected_label
            or passage.get("safe_label") != expected_label
        ):
            raise ApprovalStale("approved passage changed")


def provider_preview(
    gateway: LLMGateway,
    task: str,
    course_id: str | None,
    *,
    owner_user_id: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    try:
        from ...ai.gateway import owner_kwargs

        chain = gateway.resolve_chain(
            task,
            course_id,
            **owner_kwargs(gateway.resolve_chain, owner_user_id),
        )
    except TaskUnassigned:
        return {"available": False, "reason_code": "provider_not_configured"}, None
    except Exception:
        return {"available": False, "reason_code": "provider_unavailable"}, None
    if not chain:
        return {"available": False, "reason_code": "provider_not_configured"}, None
    digest = provider_chain_digest(chain)
    first = chain[0]
    provider: dict[str, Any] = {"available": True, "label": first.label}
    if first.provider_key is not None:
        provider["provider_key"] = first.provider_key
    return provider, digest


def resolve_send_provider_digest(
    gateway: LLMGateway,
    task: str,
    course_id: str | None,
    *,
    owner_user_id: str | None = None,
) -> str:
    try:
        from ...ai.gateway import owner_kwargs

        chain = gateway.resolve_chain(
            task,
            course_id,
            **owner_kwargs(gateway.resolve_chain, owner_user_id),
        )
    except Exception as error:
        raise EvidenceFlowError(409, "provider_unavailable", "provider is unavailable") from error
    if not chain:
        raise EvidenceFlowError(409, "provider_unavailable", "provider is unavailable")
    return provider_chain_digest(chain)


def canonical_chat_operation_bytes(
    *,
    session_id: str,
    mode: str,
    intent: str,
    content: str,
    input_payload: dict[str, Any] | None,
    retention: str | None,
    approval_token: str | None,
    evidence_ids: list[str] | None,
    attachments: list[dict[str, Any]] | None,
) -> bytes:
    canonical = {
        "session_id": session_id,
        "mode": mode,
        "intent": intent,
        "content": content,
        "input": input_payload,
        "retention": retention,
        "approval_token": approval_token,
        "evidence_ids": list(evidence_ids or []),
        "attachments": list(attachments or []),
    }
    return json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def intent_instruction(intent: str) -> str:
    return ISOLATED_INTENT_INSTRUCTIONS.get(
        intent,
        ISOLATED_INTENT_INSTRUCTIONS[TurnIntent.ASK.value],
    )


def profile_use_embeddings(session: Session, profile_id: str) -> bool:
    profile = session.get(Profile, profile_id)
    if profile is None:
        return True
    prefs = profile.preferences or {}
    return bool(prefs.get("use_embeddings", True))


def _verify_turn_selection_evidence(
    session: Session,
    *,
    selection: StudyEvidence,
    profile_id: str,
) -> None:
    locator = selection.locator if isinstance(selection.locator, dict) else None
    is_external_v3 = selection.locator_schema_version == 3 or (
        locator is not None and locator.get("coordinate_space") == "external"
    )
    is_source_selection = (
        selection.locator_schema_version == 2
        and locator is not None
        and locator.get("coordinate_space") == "source"
    )
    if not is_source_selection:
        if is_external_v3 and selection.quote is not None:
            if (
                not selection.quote_mac
                or not selection.mac_key_version
                or not verify_quote_text(
                    selection.quote, selection.quote_mac, selection.mac_key_version
                )
            ):
                raise ApprovalStale("approved selection evidence is invalid")
            return
        if selection.quote_mac is not None and not verify_quote_text(
            selection.quote or "", selection.quote_mac, selection.mac_key_version or ""
        ):
            raise ApprovalStale("approved selection evidence is invalid")
        return
    if not selection.quote or not selection.quote_mac or not selection.mac_key_version:
        raise ApprovalStale("approved selection evidence is invalid")
    if not verify_quote_text(selection.quote, selection.quote_mac, selection.mac_key_version):
        raise ApprovalStale("approved selection evidence is invalid")
    if not isinstance(locator, dict) or locator.get("coordinate_space") != "source":
        raise ApprovalStale("approved selection evidence is invalid")
    material_id = _validated_uuid_str(str(selection.material_id or ""))
    revision_id = _validated_uuid_str(str(locator.get("revision_id") or ""))
    if material_id is None or revision_id is None:
        raise ApprovalStale("approved selection evidence is invalid")
    material = session.get(Material, material_id)
    if material is None or material.profile_id != profile_id:
        raise ApprovalStale("approved selection evidence is invalid")
    revision = session.get(SourceRevision, revision_id)
    if (
        revision is None
        or revision.profile_id != profile_id
        or revision.material_id != material.id
        or revision.format_id != locator.get("format_id")
        or revision.revision_key != locator.get("revision_key")
        or selection.format_id != revision.format_id
    ):
        raise ApprovalStale("approved selection evidence is invalid")
    if not revision_is_current(material, revision):
        raise ApprovalStale("approved source selection is stale")
    unit_key = locator.get("unit_key")
    unit_kind = locator.get("unit_kind")
    source_digest = locator.get("source_digest")
    start_byte = locator.get("start_byte")
    end_byte = locator.get("end_byte")
    if (
        not isinstance(unit_key, str)
        or not unit_key
        or len(unit_key) > 64
        or not isinstance(unit_kind, str)
        or not isinstance(source_digest, str)
        or isinstance(start_byte, bool)
        or isinstance(end_byte, bool)
        or not isinstance(start_byte, int)
        or not isinstance(end_byte, int)
        or start_byte < 0
        or end_byte <= start_byte
    ):
        raise ApprovalStale("approved selection evidence is invalid")
    unit = session.scalar(
        select(SourceUnit).where(
            SourceUnit.revision_id == revision.id,
            SourceUnit.unit_key == unit_key,
        )
    )
    if (
        unit is None
        or unit.profile_id != profile_id
        or not unit_integrity_valid(unit)
        or unit.kind != unit_kind
        or unit.source_digest != source_digest
    ):
        raise ApprovalStale("approved selection evidence is invalid")
    try:
        recomputed = source_locator(
            format_id=revision.format_id,
            revision_id=revision.id,
            revision_key=revision.revision_key,
            unit_key=unit.unit_key,
            unit_kind=unit.kind,
            source_digest=unit.source_digest,
            text=unit.text,
            start_byte=start_byte,
            end_byte=end_byte,
        )
        unit_bytes = unit.text.encode("utf-8", errors="strict")
        expected_quote = unit_bytes[start_byte:end_byte].decode("utf-8", errors="strict")
    except (UnicodeEncodeError, UnicodeDecodeError, ValueError) as error:
        raise ApprovalStale("approved selection evidence is invalid") from error
    if recomputed != locator or selection.quote != expected_quote:
        raise ApprovalStale("approved selection evidence is invalid")
    try:
        validate_evidence_text(selection.quote)
    except EvidenceError as error:
        raise ApprovalStale("approved selection evidence is invalid") from error


def validate_turn_evidence(
    session: Session,
    *,
    message: ChatMessage,
    chat_session: ChatSession,
) -> None:
    profile_id = chat_session.profile_id
    rows = load_message_evidence_links(session, message_id=message.id, profile_id=profile_id)
    selection = next(
        (evidence for link, evidence in rows if link.handle == "sel"),
        None,
    )
    if selection is None or not selection.quote:
        raise ApprovalStale("approved selection evidence is missing")
    _verify_turn_selection_evidence(session, selection=selection, profile_id=profile_id)
    if message.intent != TurnIntent.THEORY.value:
        return
    passages = [
        (link, evidence) for link, evidence in rows if _PASSAGE_HANDLE_RE.match(link.handle)
    ]
    if not passages:
        raise ApprovalStale("approved theory passages are missing")
    course_id = chat_session.course_id
    if course_id is None:
        raise ApprovalStale("approved theory passages are missing")
    for _link, evidence in passages:
        if (
            evidence.retention != EvidenceRetention.EXCERPT.value
            or not evidence.quote
            or evidence.material_id is None
            or not isinstance(evidence.locator, dict)
        ):
            raise ApprovalStale("approved passage evidence is invalid")
        if evidence.quote_mac is not None and not verify_quote_text(
            evidence.quote, evidence.quote_mac, evidence.mac_key_version or ""
        ):
            raise ApprovalStale("approved passage evidence is invalid")
        chunk_id_raw = evidence.locator.get("chunk_id")
        if not isinstance(chunk_id_raw, str):
            raise ApprovalStale("approved passage evidence is invalid")
        chunk_id = _validated_uuid_str(chunk_id_raw)
        if chunk_id is None:
            raise ApprovalStale("approved passage evidence is invalid")
        chunk = session.get(Chunk, chunk_id)
        if chunk is None:
            raise ApprovalStale("approved passage evidence is invalid")
        extraction = session.get(Extraction, chunk.extraction_id)
        material = session.get(Material, extraction.material_id) if extraction is not None else None
        if extraction is None or material is None:
            raise ApprovalStale("approved passage evidence is invalid")
        if material.profile_id != profile_id or material.course_id != course_id:
            raise ApprovalStale("approved passage evidence is invalid")
        latest_id = session.scalar(
            select(Extraction.id)
            .where(Extraction.material_id == material.id)
            .order_by(Extraction.version.desc(), Extraction.id.desc())
            .limit(1)
        )
        if latest_id is None or str(latest_id) != str(extraction.id):
            raise ApprovalStale("approved passage evidence is invalid")
        stored_text, omitted = truncate_utf8_bytes(chunk.text or "", THEORY_PASSAGE_MAX_BYTES)
        truncated = omitted > 0
        expected_label = sanitize_safe_label(material.title, fallback="Course passage")
        expected_verification = (
            VerificationState.NORMALIZED.value if truncated else VerificationState.EXACT.value
        )
        if (
            evidence.quote != stored_text
            or evidence.safe_label != expected_label
            or evidence.verification_state != expected_verification
            or str(evidence.material_id) != str(material.id)
        ):
            raise ApprovalStale("approved passage evidence is invalid")
