"""External-harness Study proposals service (plan 243 H1A).

A scoped MCP binding may propose a bounded note or flashcard with owned
evidence references. Proposals are persisted pending for seven days and are
approved or rejected only through the native session API; approval creates the
note/card through the native create semantics and links the evidence.

Idempotency is keyed by ``(binding_id, client_operation_id)`` with a SHA-256
digest of the canonical request bytes; identical replays return the same
proposal, changed bytes conflict. No raw proposal content enters audit/log
payloads.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, false, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...ai.parsing import blocks_to_md
from ...core.vocab import (
    McpRevocationKind,
    McpScope,
    OperationResultKind,
    StudyProposalKind,
    StudyProposalStaleReason,
    StudyProposalStatus,
)
from ...domain.models import (
    Course,
    Exercise,
    ExerciseStep,
    McpBinding,
    McpEpoch,
    McpGrant,
    Note,
    StudyEvidence,
    StudyProposal,
    StudyProposalEvidence,
    TreeNode,
)
from ...domain.payloads import StudyProposalPayload
from ...pipelines.flashcards import validate_card
from ..content.drawings import EMBEDDED_MD, md_to_blocks, note_search_text
from ..content.notes import (
    NoteBodyError,
    normalize_tags,
    validate_note_drawing_blocks,
)
from ..mcp.bindings import (
    McpConflict,
    McpError,
    McpInvalidRequest,
    McpNotFound,
    ResolvedBinding,
    is_epoch_revoked,
    is_revoked,
)
from ..platform.evidence import (
    EvidenceError,
    EvidenceNotFound,
    link_card_evidence,
    link_note_evidence,
    link_proposal_evidence,
    load_owned_evidence,
    load_owner_evidence_links,
)
from .cards import create_card_exercise

PROPOSAL_TTL = timedelta(days=7)
NOTE_TITLE_MAX_CHARS = 300
NOTE_BODY_MAX_CHARS = 20000
CARD_TEXT_MAX_CHARS = 2000
MAX_TAGS = 20
MAX_EVIDENCE_IDS = 10
PREVIEW_MAX_CHARS = 4000
CURSOR_MAX_CHARS = 512
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 100
MAX_CLIENT_OPERATION_ID_CHARS = 120
TAG_MAX_CHARS = 60
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069\u206a\u206b\u206c\u206d\u206e\u206f"
)

PROPOSE_NOTE_TOOL = "study_propose_note"
PROPOSE_CARD_TOOL = "study_propose_card"
GET_PROPOSAL_TOOL = "study_get_proposal"
PROPOSE_TOOL_NAMES = frozenset({PROPOSE_NOTE_TOOL, PROPOSE_CARD_TOOL})
GET_PROPOSAL_TOOL_NAMES = frozenset({GET_PROPOSAL_TOOL})
PROPOSAL_TOOL_NAMES = PROPOSE_TOOL_NAMES | GET_PROPOSAL_TOOL_NAMES

_FORBIDDEN_ARG_NAMES = frozenset(
    {"profile_id", "user_id", "tenant_id", "subject_id", "profile", "user"}
)

_NOTE_ALLOWED_ARGS = frozenset(
    {
        "course_id",
        "node_id",
        "title",
        "body_md",
        "tags",
        "evidence_ids",
        "client_operation_id",
    }
)
_CARD_ALLOWED_ARGS = frozenset(
    {
        "course_id",
        "node_id",
        "kind",
        "front_md",
        "back_md",
        "evidence_ids",
        "client_operation_id",
    }
)
_GET_ALLOWED_ARGS = frozenset({"proposal_id"})


class ProposalActionError(Exception):
    """Native proposal action failure with a structured code/status."""

    def __init__(
        self,
        code: str,
        status: int,
        message: str,
        *,
        persist: bool = False,
    ) -> None:
        self.code = code
        self.status = status
        self.message = message
        self.persist = persist
        super().__init__(message)


def _now(now: datetime | None = None) -> datetime:
    return now if now is not None else datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _sha256_hex(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def canonical_operation_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _canonical_uuid(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw or len(raw) > 64:
        return None
    try:
        return str(UUID(raw))
    except (AttributeError, TypeError, ValueError):
        return None


def approval_path(proposal_id: str) -> str:
    return f"/proposals?proposal={proposal_id}"


def _invalid(message: str = "invalid_request") -> McpInvalidRequest:
    return McpInvalidRequest(message)


def _require_text(
    args: Mapping[str, Any],
    field: str,
    *,
    max_chars: int,
    required: bool = True,
    default: str | None = None,
) -> str | None:
    if field not in args or args.get(field) is None:
        if required:
            raise _invalid(f"{field} required")
        return default
    value = args.get(field)
    if not isinstance(value, str) or len(value) > max_chars:
        raise _invalid(f"{field} invalid")
    if required and (not value.strip() or len(value) < 1):
        raise _invalid(f"{field} required")
    return value


def _validate_evidence_ids(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw or len(raw) > MAX_EVIDENCE_IDS:
        raise _invalid("evidence_ids must contain 1-10 ids")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not item or len(item) > 64:
            raise _invalid("evidence_ids invalid")
        if item in seen:
            raise _invalid("duplicate evidence id")
        seen.add(item)
        cleaned.append(item)
    return cleaned


def _validate_tag(tag: Any) -> str:
    if not isinstance(tag, str) or len(tag) > TAG_MAX_CHARS:
        raise _invalid("tags invalid")
    for char in tag:
        if char in _BIDI_CONTROLS or unicodedata.category(char) in {"Cc", "Cs"}:
            raise _invalid("tags invalid")
    return tag


def _validate_client_operation_id(args: Mapping[str, Any]) -> str:
    value = _require_text(args, "client_operation_id", max_chars=MAX_CLIENT_OPERATION_ID_CHARS)
    assert value is not None
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        raise _invalid("client_operation_id invalid")
    return value


def _reject_forbidden_and_unknown(args: Mapping[str, Any], allowed: frozenset[str]) -> None:
    if _FORBIDDEN_ARG_NAMES.intersection(args):
        raise _invalid("request-selected identity is not allowed")
    unknown = set(args) - allowed
    if unknown:
        raise _invalid("unknown argument")


def _parse_note_args(
    args: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[str], str]:
    _reject_forbidden_and_unknown(args, _NOTE_ALLOWED_ARGS)
    course_id = _require_text(args, "course_id", max_chars=64)
    title = _require_text(args, "title", max_chars=NOTE_TITLE_MAX_CHARS)
    body_md = _require_text(
        args,
        "body_md",
        max_chars=NOTE_BODY_MAX_CHARS,
        required=False,
        default="",
    )
    assert course_id is not None and title is not None and body_md is not None
    if EMBEDDED_MD.search(body_md):
        raise _invalid("drawing or image references are not allowed")
    node_raw = args.get("node_id")
    if node_raw is not None and (not isinstance(node_raw, str) or len(node_raw) > 64):
        raise _invalid("node_id invalid")
    node_id = node_raw if isinstance(node_raw, str) and node_raw else None
    tags_raw = args.get("tags")
    if tags_raw is None:
        tags_list: list[str] = []
    elif isinstance(tags_raw, list) and len(tags_raw) <= MAX_TAGS:
        tags_list = [_validate_tag(tag) for tag in tags_raw]
    else:
        raise _invalid("tags invalid")
    evidence_ids = _validate_evidence_ids(args.get("evidence_ids"))
    client_operation_id = _validate_client_operation_id(args)
    canonical_payload: dict[str, Any] = {
        "course_id": course_id,
        "node_id": node_id,
        "title": title,
        "body_md": body_md,
        "tags": tags_list,
    }
    stored_payload: dict[str, Any] = {
        "course_id": course_id,
        "node_id": node_id,
        "title": title.strip(),
        "body_md": body_md,
        "tags": normalize_tags(tags_list),
    }
    return stored_payload, canonical_payload, evidence_ids, client_operation_id


def _parse_card_args(
    args: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[str], str]:
    _reject_forbidden_and_unknown(args, _CARD_ALLOWED_ARGS)
    course_id = _require_text(args, "course_id", max_chars=64)
    kind = _require_text(args, "kind", max_chars=30)
    front_md = _require_text(args, "front_md", max_chars=CARD_TEXT_MAX_CHARS)
    back_md = _require_text(args, "back_md", max_chars=CARD_TEXT_MAX_CHARS)
    assert course_id is not None and kind is not None
    assert front_md is not None and back_md is not None
    node_raw = args.get("node_id")
    if node_raw is not None and (not isinstance(node_raw, str) or len(node_raw) > 64):
        raise _invalid("node_id invalid")
    node_id = node_raw if isinstance(node_raw, str) and node_raw else None
    evidence_ids = _validate_evidence_ids(args.get("evidence_ids"))
    client_operation_id = _validate_client_operation_id(args)
    problems = validate_card({"kind": kind, "front_md": front_md, "back_md": back_md}, 0)
    if problems:
        raise _invalid("invalid card proposal")
    canonical_payload: dict[str, Any] = {
        "course_id": course_id,
        "node_id": node_id,
        "card_kind": kind,
        "front_md": front_md,
        "back_md": back_md,
    }
    return dict(canonical_payload), canonical_payload, evidence_ids, client_operation_id


def _request_digest(kind: str, payload: Mapping[str, Any], evidence_ids: Sequence[str]) -> str:
    return _sha256_hex(
        canonical_operation_bytes(
            {
                "kind": kind,
                "payload": dict(payload),
                "evidence_ids": list(evidence_ids),
            }
        )
    )


def _evidence_digest(rows: Sequence[tuple[int, str, str]]) -> str:
    return _sha256_hex(
        canonical_operation_bytes(
            {
                "links": [
                    {"ordinal": ordinal, "evidence_id": evidence_id, "retention": retention}
                    for ordinal, evidence_id, retention in rows
                ]
            }
        )
    )


def _owned_course(session: Session, *, profile_id: str, course_id: str) -> Course:
    cid = _canonical_uuid(course_id)
    if cid is None:
        raise McpNotFound("course not found")
    course = session.get(Course, cid)
    if course is None or course.profile_id != profile_id:
        raise McpNotFound("course not found")
    return course


def _placement_node(session: Session, *, course: Course, node_id: str | None) -> TreeNode:
    if node_id is not None:
        nid = _canonical_uuid(node_id)
        if nid is None:
            raise McpNotFound("node not found")
        node = session.get(TreeNode, nid)
        if node is None or node.course_id != course.id:
            raise McpNotFound("node not found")
        return node
    root = session.scalar(
        select(TreeNode).where(
            TreeNode.course_id == course.id,
            TreeNode.is_root.is_(True),
        )
    )
    if root is None:
        raise McpNotFound("node not found")
    return root


def _ensure_binding_bounds(
    session: Session,
    binding: ResolvedBinding,
    *,
    course: Course,
    node: TreeNode,
) -> None:
    if binding.allowed_course_ids is not None and course.id not in binding.allowed_course_ids:
        raise McpNotFound("course not found")
    if binding.allowed_node_ids is None:
        return
    allowed = set(binding.allowed_node_ids)
    current: TreeNode | None = node
    seen: set[str] = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.id in allowed:
            return
        if not current.parent_id:
            break
        current = session.get(TreeNode, current.parent_id)
    raise McpNotFound("node not found")


def _load_evidence_for_profile(
    session: Session, *, profile_id: str, evidence_ids: list[str]
) -> list[StudyEvidence]:
    try:
        return load_owned_evidence(session, profile_id=profile_id, evidence_ids=evidence_ids)
    except EvidenceNotFound as error:
        raise McpNotFound("evidence not found") from error
    except EvidenceError as error:
        raise _invalid("evidence_ids invalid") from error


def _find_by_operation(
    session: Session, *, binding_id: str | None, client_operation_id: str
) -> StudyProposal | None:
    if binding_id is None:
        return None
    return session.scalar(
        select(StudyProposal).where(
            StudyProposal.binding_id == binding_id,
            StudyProposal.client_operation_id == client_operation_id,
        )
    )


def acquire_store_write_lock(session: Session) -> None:
    """Start a SQLite write transaction before reads (no-op on PostgreSQL)."""
    if session.get_bind().dialect.name == "sqlite":
        session.execute(update(StudyProposal).where(false()).values(id=StudyProposal.id))


def _conditional_decide(
    session: Session,
    row: StudyProposal,
    *,
    values: Mapping[str, Any],
) -> bool:
    result = session.execute(
        update(StudyProposal)
        .where(
            StudyProposal.id == row.id,
            StudyProposal.profile_id == row.profile_id,
            StudyProposal.status == StudyProposalStatus.PENDING.value,
        )
        .values(**dict(values))
    )
    changed = int(getattr(result, "rowcount", 0) or 0) == 1
    session.refresh(row)
    return changed


def _lock_owned_proposal(session: Session, *, profile_id: str, proposal_id: str) -> StudyProposal:
    pid = _canonical_uuid(proposal_id)
    if pid is None:
        raise ProposalActionError("proposal_not_found", 404, "proposal not found")
    acquire_store_write_lock(session)
    statement = select(StudyProposal).where(
        StudyProposal.id == pid,
        StudyProposal.profile_id == profile_id,
    )
    if session.get_bind().dialect.name == "postgresql":
        statement = statement.with_for_update()
    row = session.scalar(statement.execution_options(populate_existing=True))
    if row is None:
        raise ProposalActionError("proposal_not_found", 404, "proposal not found")
    return row


def _claim_pending_proposal(session: Session, row: StudyProposal, *, now: datetime) -> bool:
    result = session.execute(
        update(StudyProposal)
        .where(
            StudyProposal.id == row.id,
            StudyProposal.profile_id == row.profile_id,
            StudyProposal.status == StudyProposalStatus.PENDING.value,
        )
        .values(updated_at=now)
    )
    claimed = int(getattr(result, "rowcount", 0) or 0) == 1
    session.refresh(row)
    return claimed


def _lock_course_for_approval(session: Session, course_id: str) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(
        select(Course.id).where(Course.id == course_id).with_for_update()
    ).scalar_one_or_none()


def _create_proposal(
    session: Session,
    *,
    binding: ResolvedBinding,
    kind: StudyProposalKind,
    stored_payload: dict[str, Any],
    request_digest: str,
    evidence: list[StudyEvidence],
    course: Course,
    node_id: str | None,
    client_operation_id: str,
    now: datetime,
) -> StudyProposal:
    initial_digest = _evidence_digest(
        [(ordinal, row.id, row.retention) for ordinal, row in enumerate(evidence)]
    )
    try:
        with session.begin_nested():
            row = StudyProposal(
                profile_id=binding.profile_id,
                binding_id=binding.binding_id,
                client_id=binding.client_id,
                client_kind=binding.client_kind,
                created_via="external_harness",
                kind=kind.value,
                status=StudyProposalStatus.PENDING.value,
                client_operation_id=client_operation_id,
                request_digest=request_digest,
                payload=cast(StudyProposalPayload, stored_payload),
                course_id=course.id,
                node_id=_canonical_uuid(node_id) if node_id is not None else None,
                evidence_count=len(evidence),
                evidence_digest=initial_digest,
                expires_at=now + PROPOSAL_TTL,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            links = link_proposal_evidence(
                session,
                profile_id=binding.profile_id,
                proposal_id=row.id,
                evidence_ids=[item.id for item in evidence],
            )
            row.evidence_count = len(links)
            row.evidence_digest = _evidence_digest(
                [(link.ordinal, str(link.evidence_id), str(link.retention)) for link in links]
            )
            session.flush()
            return row
    except IntegrityError:
        existing = _find_by_operation(
            session,
            binding_id=binding.binding_id,
            client_operation_id=client_operation_id,
        )
        if existing is None:
            raise McpError(
                "idempotent proposal could not be completed",
                code="operation_unavailable",
                status=503,
            ) from None
        if existing.request_digest != request_digest:
            raise McpConflict(
                "client_operation_id was reused with different request bytes"
            ) from None
        return existing
    except EvidenceNotFound as error:
        raise McpNotFound("evidence not found") from error
    except EvidenceError as error:
        raise _invalid("evidence_ids invalid") from error


def _binding_invalid_reason(
    session: Session, row: StudyProposal, *, now: datetime
) -> StudyProposalStaleReason | None:
    if row.binding_id is None:
        return StudyProposalStaleReason.BINDING_REVOKED
    binding = session.get(McpBinding, row.binding_id)
    if binding is None or binding.profile_id != row.profile_id:
        return StudyProposalStaleReason.BINDING_REVOKED
    if binding.revoked_at is not None or is_revoked(
        session, McpRevocationKind.BINDING.value, binding.id
    ):
        return StudyProposalStaleReason.BINDING_REVOKED
    if _as_utc(binding.expires_at) <= now:
        return StudyProposalStaleReason.BINDING_EXPIRED
    epoch_row = session.get(McpEpoch, "current")
    if (
        epoch_row is None
        or binding.epoch != epoch_row.epoch
        or is_epoch_revoked(session, binding.epoch)
    ):
        return StudyProposalStaleReason.BINDING_EPOCH_CHANGED
    if McpScope.PROPOSE.value not in (binding.scopes or []):
        return StudyProposalStaleReason.BINDING_REVOKED
    grant = session.scalar(
        select(McpGrant)
        .where(
            McpGrant.binding_id == binding.id,
            McpGrant.scope == McpScope.PROPOSE.value,
        )
        .limit(1)
    )
    if grant is None or grant.revoked_at is not None or grant.profile_id != row.profile_id:
        return StudyProposalStaleReason.BINDING_REVOKED
    if grant.expires_at is not None and _as_utc(grant.expires_at) <= now:
        return StudyProposalStaleReason.BINDING_EXPIRED
    if is_revoked(session, McpRevocationKind.TOKEN.value, binding.token_hash):
        return StudyProposalStaleReason.BINDING_REVOKED
    return None


def _expire_pending_row(session: Session, row: StudyProposal, *, now: datetime) -> bool:
    if row.status != StudyProposalStatus.PENDING.value:
        return False
    reason: StudyProposalStaleReason | None = None
    if _as_utc(row.expires_at) <= now:
        reason = StudyProposalStaleReason.TTL_EXPIRED
    else:
        reason = _binding_invalid_reason(session, row, now=now)
    if reason is None:
        return False
    return _conditional_decide(
        session,
        row,
        values={
            "status": StudyProposalStatus.EXPIRED.value,
            "stale_reason": reason.value,
            "decided_at": now,
            "updated_at": now,
        },
    )


def expire_proposals_for_profile(
    session: Session, *, profile_id: str, now: datetime | None = None
) -> int:
    current = _now(now)
    rows = list(
        session.scalars(
            select(StudyProposal).where(
                StudyProposal.profile_id == profile_id,
                StudyProposal.status == StudyProposalStatus.PENDING.value,
            )
        )
    )
    changed = 0
    for row in rows:
        if _expire_pending_row(session, row, now=current):
            changed += 1
    return changed


def _propose(
    session: Session,
    binding: ResolvedBinding,
    *,
    kind: StudyProposalKind,
    args: Mapping[str, Any],
    now: datetime | None = None,
) -> StudyProposal:
    current = _now(now)
    if not isinstance(args, Mapping):
        raise _invalid("invalid arguments")
    if kind is StudyProposalKind.NOTE:
        stored_payload, canonical_payload, evidence_ids, client_operation_id = _parse_note_args(
            args
        )
    else:
        stored_payload, canonical_payload, evidence_ids, client_operation_id = _parse_card_args(
            args
        )
    digest = _request_digest(kind.value, canonical_payload, evidence_ids)
    existing = _find_by_operation(
        session,
        binding_id=binding.binding_id,
        client_operation_id=client_operation_id,
    )
    if existing is not None:
        if existing.request_digest != digest:
            raise McpConflict("client_operation_id was reused with different request bytes")
        _expire_pending_row(session, existing, now=current)
        return existing
    course = _owned_course(
        session, profile_id=binding.profile_id, course_id=str(canonical_payload["course_id"])
    )
    node = _placement_node(
        session,
        course=course,
        node_id=cast(str | None, canonical_payload.get("node_id")),
    )
    _ensure_binding_bounds(session, binding, course=course, node=node)
    evidence = _load_evidence_for_profile(
        session, profile_id=binding.profile_id, evidence_ids=evidence_ids
    )
    return _create_proposal(
        session,
        binding=binding,
        kind=kind,
        stored_payload=stored_payload,
        request_digest=digest,
        evidence=evidence,
        course=course,
        node_id=cast(str | None, canonical_payload.get("node_id")),
        client_operation_id=client_operation_id,
        now=current,
    )


def propose_note(
    session: Session,
    binding: ResolvedBinding,
    args: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> StudyProposal:
    return _propose(session, binding, kind=StudyProposalKind.NOTE, args=args, now=now)


def propose_card(
    session: Session,
    binding: ResolvedBinding,
    args: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> StudyProposal:
    return _propose(session, binding, kind=StudyProposalKind.CARD, args=args, now=now)


def get_bound_proposal(
    session: Session,
    binding: ResolvedBinding,
    proposal_id: str,
    *,
    now: datetime | None = None,
) -> StudyProposal:
    current = _now(now)
    pid = _canonical_uuid(proposal_id)
    if pid is None:
        raise McpNotFound("not_found")
    row = session.scalar(
        select(StudyProposal).where(
            StudyProposal.id == pid,
            StudyProposal.profile_id == binding.profile_id,
            StudyProposal.binding_id == binding.binding_id,
        )
    )
    if row is None:
        raise McpNotFound("not_found")
    _expire_pending_row(session, row, now=current)
    return row


def _mcp_propose_response(row: StudyProposal) -> dict[str, Any]:
    return {
        "proposal_id": row.id,
        "kind": row.kind,
        "status": row.status,
        "expires_at": _as_utc(row.expires_at).isoformat(),
        "approval_path": approval_path(row.id),
    }


def _mcp_get_response(row: StudyProposal) -> dict[str, Any]:
    result: dict[str, Any] = {
        "proposal_id": row.id,
        "kind": row.kind,
        "status": row.status,
        "expires_at": _as_utc(row.expires_at).isoformat(),
    }
    if row.result_kind is not None:
        result["result_kind"] = row.result_kind
    if row.result_id is not None:
        result["result_id"] = row.result_id
    return result


def execute_mcp_tool(
    session: Session,
    binding: ResolvedBinding,
    tool_name: str,
    args: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = _now(now)
    if not isinstance(args, dict):
        raise _invalid("invalid arguments")
    if tool_name == PROPOSE_NOTE_TOOL:
        row = propose_note(session, binding, args, now=current)
        return _mcp_propose_response(row)
    if tool_name == PROPOSE_CARD_TOOL:
        row = propose_card(session, binding, args, now=current)
        return _mcp_propose_response(row)
    if tool_name == GET_PROPOSAL_TOOL:
        _reject_forbidden_and_unknown(args, _GET_ALLOWED_ARGS)
        proposal_id = _require_text(args, "proposal_id", max_chars=64)
        assert proposal_id is not None
        row = get_bound_proposal(session, binding, proposal_id, now=current)
        return _mcp_get_response(row)
    raise _invalid("unknown tool")


def _fetch_owned_proposal(
    session: Session, *, profile_id: str, proposal_id: str, now: datetime
) -> StudyProposal:
    pid = _canonical_uuid(proposal_id)
    if pid is None:
        raise ProposalActionError("proposal_not_found", 404, "proposal not found")
    row = session.scalar(
        select(StudyProposal).where(
            StudyProposal.id == pid,
            StudyProposal.profile_id == profile_id,
        )
    )
    if row is None:
        raise ProposalActionError("proposal_not_found", 404, "proposal not found")
    return row


def get_proposal(
    session: Session, *, profile_id: str, proposal_id: str, now: datetime | None = None
) -> StudyProposal:
    current = _now(now)
    row = _fetch_owned_proposal(
        session, profile_id=profile_id, proposal_id=proposal_id, now=current
    )
    _expire_pending_row(session, row, now=current)
    return row


def _encode_cursor(row: StudyProposal) -> str:
    raw = json.dumps(
        {"created_at": row.created_at.isoformat(), "id": row.id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    if not isinstance(cursor, str) or not cursor or len(cursor) > CURSOR_MAX_CHARS:
        raise ProposalActionError("invalid_cursor", 422, "invalid cursor")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        raw_created = data.get("created_at")
        raw_id = data.get("id")
        if not isinstance(raw_created, str) or not isinstance(raw_id, str):
            raise ValueError
        moment = datetime.fromisoformat(raw_created)
        pid = _canonical_uuid(raw_id)
        if pid is None:
            raise ValueError
        return moment, pid
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError):
        raise ProposalActionError("invalid_cursor", 422, "invalid cursor") from None


def list_proposals(
    session: Session,
    *,
    profile_id: str,
    status: str | None = None,
    kind: str | None = None,
    course_id: str | None = None,
    node_id: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    cursor: str | None = None,
    now: datetime | None = None,
) -> tuple[list[StudyProposal], str | None]:
    current = _now(now)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > MAX_LIST_LIMIT:
        raise ProposalActionError("validation_error", 422, "invalid limit")
    try:
        status_enum = StudyProposalStatus(status) if status else None
        kind_enum = StudyProposalKind(kind) if kind else None
    except ValueError as error:
        raise ProposalActionError("validation_error", 422, "invalid filter") from error
    course_filter: str | None = None
    if course_id:
        course_filter = _canonical_uuid(course_id)
        if course_filter is None:
            raise ProposalActionError("validation_error", 422, "invalid course_id")
    node_filter: str | None = None
    if node_id:
        node_filter = _canonical_uuid(node_id)
        if node_filter is None:
            raise ProposalActionError("validation_error", 422, "invalid node_id")
    expire_proposals_for_profile(session, profile_id=profile_id, now=current)
    statement = select(StudyProposal).where(StudyProposal.profile_id == profile_id)
    if status_enum is not None:
        statement = statement.where(StudyProposal.status == status_enum.value)
    if kind_enum is not None:
        statement = statement.where(StudyProposal.kind == kind_enum.value)
    if course_filter is not None:
        statement = statement.where(StudyProposal.course_id == course_filter)
    if node_filter is not None:
        statement = statement.where(StudyProposal.node_id == node_filter)
    if cursor:
        moment, last_id = _decode_cursor(cursor)
        statement = statement.where(
            or_(
                StudyProposal.created_at < moment,
                and_(StudyProposal.created_at == moment, StudyProposal.id < last_id),
            )
        )
    statement = statement.order_by(StudyProposal.created_at.desc(), StudyProposal.id.desc()).limit(
        limit + 1
    )
    rows = list(session.scalars(statement))
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1]) if has_more and rows else None
    return rows, next_cursor


def _evidence_links_for_approval(
    session: Session, row: StudyProposal, *, now: datetime
) -> tuple[list[StudyEvidence] | None, StudyProposalStaleReason | None]:
    if row.kind not in {StudyProposalKind.NOTE.value, StudyProposalKind.CARD.value}:
        return None, StudyProposalStaleReason.TARGET_INVALID
    links = list(
        session.scalars(
            select(StudyProposalEvidence)
            .where(
                StudyProposalEvidence.proposal_id == row.id,
                StudyProposalEvidence.profile_id == row.profile_id,
            )
            .order_by(StudyProposalEvidence.ordinal, StudyProposalEvidence.id)
        )
    )
    if len(links) != row.evidence_count or not links:
        return None, StudyProposalStaleReason.EVIDENCE_MISSING
    if (
        _evidence_digest(
            [(link.ordinal, str(link.evidence_id), str(link.retention)) for link in links]
        )
        != row.evidence_digest
    ):
        return None, StudyProposalStaleReason.EVIDENCE_MISSING
    evidence_ids = [str(link.evidence_id) for link in links]
    try:
        evidences = load_owned_evidence(
            session, profile_id=row.profile_id, evidence_ids=evidence_ids
        )
    except EvidenceNotFound:
        return None, StudyProposalStaleReason.EVIDENCE_MISSING
    except EvidenceError:
        return None, StudyProposalStaleReason.EVIDENCE_MISSING
    by_id = {item.id: item for item in evidences}
    ordered: list[StudyEvidence] = []
    for link in links:
        evidence = by_id.get(str(link.evidence_id))
        if evidence is None:
            return None, StudyProposalStaleReason.EVIDENCE_MISSING
        if str(evidence.retention) != str(link.retention):
            return None, StudyProposalStaleReason.EVIDENCE_RETENTION_CHANGED
        ordered.append(evidence)
    return ordered, None


def _target_for_approval(session: Session, row: StudyProposal) -> tuple[Course, TreeNode] | None:
    course = session.get(Course, row.course_id)
    if course is None or course.profile_id != row.profile_id:
        return None
    if row.node_id is not None:
        node = session.get(TreeNode, row.node_id)
        if node is None or node.course_id != course.id:
            return None
        return course, node
    root = session.scalar(
        select(TreeNode).where(
            TreeNode.course_id == course.id,
            TreeNode.is_root.is_(True),
        )
    )
    if root is None:
        return None
    return course, root


def _card_duplicate_exists(
    session: Session,
    *,
    profile_id: str,
    course_id: str,
    node_id: str,
    card_kind: str,
    front_md: str,
    back_md: str,
) -> bool:
    target_front = front_md.strip()
    target_back = back_md.strip()
    rows = session.execute(
        select(Exercise, ExerciseStep)
        .join(ExerciseStep, ExerciseStep.exercise_id == Exercise.id)
        .where(
            Exercise.profile_id == profile_id,
            Exercise.course_id == course_id,
            Exercise.node_id == node_id,
            Exercise.kind == card_kind,
            ExerciseStep.order_idx == 0,
        )
    ).all()
    for _exercise, step in rows:
        front = blocks_to_md(cast(Any, step.prompt)).strip()
        expected = step.expected or {}
        back = blocks_to_md(cast(Any, expected.get("back") or [])).strip()
        if front == target_front and back == target_back:
            return True
    return False


def _mark_stale(
    session: Session, row: StudyProposal, reason: StudyProposalStaleReason, *, now: datetime
) -> bool:
    return _conditional_decide(
        session,
        row,
        values={
            "status": StudyProposalStatus.STALE.value,
            "stale_reason": reason.value,
            "result_kind": None,
            "result_id": None,
            "decided_at": now,
            "updated_at": now,
        },
    )


def _create_note_for_proposal(
    session: Session,
    row: StudyProposal,
    *,
    course: Course,
    node: TreeNode,
    evidence: list[StudyEvidence],
) -> str:
    payload = row.payload or {}
    title = str(payload.get("title", "")).strip()[:NOTE_TITLE_MAX_CHARS]
    body_md = str(payload.get("body_md", ""))
    raw_tags = payload.get("tags") or []
    tags = normalize_tags([str(tag) for tag in raw_tags]) if isinstance(raw_tags, list) else []
    note = Note(
        profile_id=row.profile_id,
        course_id=course.id,
        node_id=node.id,
        owner_type="standalone",
        owner_id=None,
        title=title,
        body=md_to_blocks(body_md),
        tags=tags,
    )
    if any(block.get("type") == "image_ref" for block in note.body or []):
        raise NoteBodyError("image reference is not allowed")
    validate_note_drawing_blocks(session, note)
    note.search_text = note_search_text(note)
    session.add(note)
    session.flush()
    link_note_evidence(
        session,
        profile_id=row.profile_id,
        note_id=note.id,
        evidence_ids=[item.id for item in evidence],
    )
    return str(note.id)


def _create_card_for_proposal(
    session: Session,
    row: StudyProposal,
    *,
    course: Course,
    node: TreeNode,
    evidence: list[StudyEvidence],
) -> str:
    payload = row.payload or {}
    card_kind = str(payload.get("card_kind", ""))
    front_md = str(payload.get("front_md", ""))
    back_md = str(payload.get("back_md", ""))
    card = create_card_exercise(
        session,
        profile_id=row.profile_id,
        course_id=course.id,
        node_id=node.id,
        kind=card_kind,
        front=[{"type": "text", "md": front_md}],
        back=[{"type": "text", "md": back_md}],
        source="proposal",
        source_ref=row.id,
    )
    link_card_evidence(
        session,
        profile_id=row.profile_id,
        card_id=card.id,
        evidence_ids=[item.id for item in evidence],
    )
    return str(card.id)


class _ClaimLost(Exception):
    pass


def _approve_resolution(
    session: Session, row: StudyProposal, *, persist: bool = False
) -> StudyProposal:
    session.refresh(row)
    if row.status == StudyProposalStatus.APPROVED.value:
        return row
    if row.status == StudyProposalStatus.REJECTED.value:
        raise ProposalActionError(
            "proposal_rejected", 409, "proposal was rejected", persist=persist
        )
    if row.status == StudyProposalStatus.EXPIRED.value:
        raise ProposalActionError("proposal_expired", 409, "proposal expired", persist=persist)
    if row.status == StudyProposalStatus.STALE.value:
        raise ProposalActionError("proposal_stale", 409, "proposal is stale", persist=persist)
    raise ProposalActionError("proposal_conflict", 409, "proposal state changed", persist=persist)


def _reject_resolution(
    session: Session, row: StudyProposal, *, persist: bool = False
) -> StudyProposal:
    session.refresh(row)
    if row.status == StudyProposalStatus.REJECTED.value:
        return row
    if row.status == StudyProposalStatus.APPROVED.value:
        raise ProposalActionError(
            "proposal_conflict", 409, "proposal is already approved", persist=persist
        )
    if row.status == StudyProposalStatus.EXPIRED.value:
        raise ProposalActionError("proposal_expired", 409, "proposal expired", persist=persist)
    if row.status == StudyProposalStatus.STALE.value:
        raise ProposalActionError("proposal_stale", 409, "proposal is stale", persist=persist)
    raise ProposalActionError("proposal_conflict", 409, "proposal state changed", persist=persist)


def approve_proposal(
    session: Session, *, profile_id: str, proposal_id: str, now: datetime | None = None
) -> StudyProposal:
    current = _now(now)
    row = _lock_owned_proposal(session, profile_id=profile_id, proposal_id=proposal_id)
    expired_changed = _expire_pending_row(session, row, now=current)
    if row.status == StudyProposalStatus.APPROVED.value:
        return row
    if row.status == StudyProposalStatus.REJECTED.value:
        raise ProposalActionError(
            "proposal_rejected", 409, "proposal was rejected", persist=expired_changed
        )
    if row.status == StudyProposalStatus.EXPIRED.value:
        raise ProposalActionError(
            "proposal_expired", 409, "proposal expired", persist=expired_changed
        )
    if row.status == StudyProposalStatus.STALE.value:
        raise ProposalActionError(
            "proposal_stale", 409, "proposal is stale", persist=expired_changed
        )
    target = _target_for_approval(session, row)
    if target is None:
        if not _mark_stale(session, row, StudyProposalStaleReason.TARGET_INVALID, now=current):
            return _approve_resolution(session, row)
        raise ProposalActionError("proposal_stale", 409, "proposal is stale", persist=True)
    course, node = target
    evidence, stale_reason = _evidence_links_for_approval(session, row, now=current)
    if stale_reason is not None or evidence is None:
        if not _mark_stale(
            session,
            row,
            stale_reason or StudyProposalStaleReason.EVIDENCE_MISSING,
            now=current,
        ):
            return _approve_resolution(session, row)
        raise ProposalActionError("proposal_stale", 409, "proposal is stale", persist=True)
    if row.kind == StudyProposalKind.CARD.value:
        _lock_course_for_approval(session, str(course.id))
        payload = row.payload or {}
        card_kind = str(payload.get("card_kind", ""))
        front_md = str(payload.get("front_md", ""))
        back_md = str(payload.get("back_md", ""))
        if _card_duplicate_exists(
            session,
            profile_id=row.profile_id,
            course_id=str(course.id),
            node_id=str(node.id),
            card_kind=card_kind,
            front_md=front_md,
            back_md=back_md,
        ):
            if not _mark_stale(session, row, StudyProposalStaleReason.DUPLICATE_CARD, now=current):
                return _approve_resolution(session, row)
            raise ProposalActionError("proposal_stale", 409, "proposal is stale", persist=True)
    if not _claim_pending_proposal(session, row, now=current):
        return _approve_resolution(session, row)
    try:
        with session.begin_nested():
            if row.kind == StudyProposalKind.NOTE.value:
                result_kind = OperationResultKind.NOTE.value
                result_id = _create_note_for_proposal(
                    session,
                    row,
                    course=course,
                    node=node,
                    evidence=evidence,
                )
            elif row.kind == StudyProposalKind.CARD.value:
                result_kind = OperationResultKind.CARD.value
                result_id = _create_card_for_proposal(
                    session,
                    row,
                    course=course,
                    node=node,
                    evidence=evidence,
                )
            else:
                raise _ClaimLost
            claimed = _conditional_decide(
                session,
                row,
                values={
                    "status": StudyProposalStatus.APPROVED.value,
                    "result_kind": result_kind,
                    "result_id": result_id,
                    "stale_reason": None,
                    "decided_at": current,
                    "updated_at": current,
                },
            )
            if not claimed:
                raise _ClaimLost
    except _ClaimLost:
        return _approve_resolution(session, row)
    except NoteBodyError:
        if not _mark_stale(session, row, StudyProposalStaleReason.TARGET_INVALID, now=current):
            return _approve_resolution(session, row)
        raise ProposalActionError(
            "proposal_stale", 409, "proposal is stale", persist=True
        ) from None
    except EvidenceNotFound:
        if not _mark_stale(session, row, StudyProposalStaleReason.EVIDENCE_MISSING, now=current):
            return _approve_resolution(session, row)
        raise ProposalActionError(
            "proposal_stale", 409, "proposal is stale", persist=True
        ) from None
    except EvidenceError:
        if not _mark_stale(session, row, StudyProposalStaleReason.EVIDENCE_MISSING, now=current):
            return _approve_resolution(session, row)
        raise ProposalActionError(
            "proposal_stale", 409, "proposal is stale", persist=True
        ) from None
    return row


def reject_proposal(
    session: Session, *, profile_id: str, proposal_id: str, now: datetime | None = None
) -> StudyProposal:
    current = _now(now)
    row = _lock_owned_proposal(session, profile_id=profile_id, proposal_id=proposal_id)
    expired_changed = _expire_pending_row(session, row, now=current)
    if row.status == StudyProposalStatus.REJECTED.value:
        return row
    if row.status == StudyProposalStatus.APPROVED.value:
        raise ProposalActionError(
            "proposal_conflict", 409, "proposal is already approved", persist=expired_changed
        )
    if row.status == StudyProposalStatus.EXPIRED.value:
        raise ProposalActionError(
            "proposal_expired", 409, "proposal expired", persist=expired_changed
        )
    if row.status == StudyProposalStatus.STALE.value:
        raise ProposalActionError(
            "proposal_stale", 409, "proposal is stale", persist=expired_changed
        )
    claimed = _conditional_decide(
        session,
        row,
        values={
            "status": StudyProposalStatus.REJECTED.value,
            "decided_at": current,
            "updated_at": current,
        },
    )
    if not claimed:
        return _reject_resolution(session, row)
    return row


def proposal_preview(
    row: StudyProposal, *, max_chars: int | None = PREVIEW_MAX_CHARS
) -> dict[str, Any]:
    payload = row.payload or {}
    if row.kind == StudyProposalKind.NOTE.value:
        body_md = str(payload.get("body_md", ""))
        body = body_md if max_chars is None else body_md[:max_chars]
        truncated = max_chars is not None and len(body_md) > max_chars
        tags = payload.get("tags") or []
        return {
            "kind": StudyProposalKind.NOTE.value,
            "title": str(payload.get("title", "")),
            "body_md": body,
            "body_truncated": truncated,
            "tags": list(tags) if isinstance(tags, list) else [],
            "card_kind": None,
            "front_md": None,
            "back_md": None,
            "front_truncated": False,
            "back_truncated": False,
        }
    front_md = str(payload.get("front_md", ""))
    back_md = str(payload.get("back_md", ""))
    front = front_md if max_chars is None else front_md[:max_chars]
    back = back_md if max_chars is None else back_md[:max_chars]
    return {
        "kind": StudyProposalKind.CARD.value,
        "title": None,
        "body_md": None,
        "body_truncated": False,
        "tags": [],
        "card_kind": str(payload.get("card_kind", "")),
        "front_md": front,
        "back_md": back,
        "front_truncated": max_chars is not None and len(front_md) > max_chars,
        "back_truncated": max_chars is not None and len(back_md) > max_chars,
    }


def proposal_evidence_links(
    session: Session, row: StudyProposal
) -> list[tuple[StudyProposalEvidence, StudyEvidence]]:
    return list(
        load_owner_evidence_links(
            session,
            link_table="study_proposal_evidence",
            owner_id=row.id,
            profile_id=row.profile_id,
        )
    )


def expire_pending_for_bindings_sql(
    session: Session,
    *,
    binding_id: str | None,
    reason: StudyProposalStaleReason,
    now: datetime,
) -> None:
    statement = update(StudyProposal).where(
        StudyProposal.status == StudyProposalStatus.PENDING.value
    )
    if binding_id is not None:
        statement = statement.where(StudyProposal.binding_id == binding_id)
    session.execute(
        statement.values(
            status=StudyProposalStatus.EXPIRED.value,
            stale_reason=reason.value,
            decided_at=now,
            updated_at=now,
        )
    )


__all__ = [
    "CARD_TEXT_MAX_CHARS",
    "CURSOR_MAX_CHARS",
    "DEFAULT_LIST_LIMIT",
    "GET_PROPOSAL_TOOL",
    "MAX_CLIENT_OPERATION_ID_CHARS",
    "MAX_EVIDENCE_IDS",
    "MAX_LIST_LIMIT",
    "MAX_TAGS",
    "NOTE_BODY_MAX_CHARS",
    "NOTE_TITLE_MAX_CHARS",
    "PREVIEW_MAX_CHARS",
    "PROPOSAL_TOOL_NAMES",
    "PROPOSAL_TTL",
    "PROPOSE_CARD_TOOL",
    "PROPOSE_NOTE_TOOL",
    "PROPOSE_TOOL_NAMES",
    "TAG_MAX_CHARS",
    "ProposalActionError",
    "acquire_store_write_lock",
    "approval_path",
    "approve_proposal",
    "canonical_operation_bytes",
    "execute_mcp_tool",
    "expire_pending_for_bindings_sql",
    "expire_proposals_for_profile",
    "get_bound_proposal",
    "get_proposal",
    "list_proposals",
    "proposal_evidence_links",
    "proposal_preview",
    "propose_card",
    "propose_note",
    "reject_proposal",
]
