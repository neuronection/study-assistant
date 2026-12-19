"""Native Study proposal approval API (plan 243 H1A).

Session-only routes under ``/api/v1/proposals``: list/get pending and decided
proposals for the bound profile, approve (create the native note/card and link
evidence) or reject. Machine/device bearer credentials are refused by the
route-class middleware (403), anonymous requests get 401, unsafe methods need
the session CSRF token, and foreign proposals/profiles resolve as hidden 404s.

Every response (success and error) is ``Cache-Control: no-store``. List responses
carry a bounded preview (``StudyProposalPreviewOut`` truncated at 4,000 chars
with ``*_truncated`` flags); single-proposal detail and decision responses carry
the complete stored body/front/back for review with truncation flags false.
Proposal credentials/tokens never appear in the payload.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.vocab import (
    EvidenceCreatedVia,
    McpClientKind,
    OperationResultKind,
    StudyProposalKind,
    StudyProposalStaleReason,
    StudyProposalStatus,
)
from ..domain.models import Course, StudyProposal, TreeNode
from ..services.mcp.bindings import McpStoreUnavailable
from ..services.platform.profiles import ensure_default_profile
from ..services.study import proposals as proposal_service
from .api_errors import raise_api_error
from .deps import get_session
from .evidence import EVIDENCE_LINK_PREVIEW_MAX_BYTES, EvidenceOut, evidence_out

router = APIRouter(prefix="/proposals", tags=["proposals"])


def _require_store_ready(request: Request) -> None:
    if not getattr(request.app.state, "mcp_store_ready", False):
        raise McpStoreUnavailable("mcp proposal store not ready")


class StudyProposalPreviewOut(BaseModel):
    kind: StudyProposalKind
    title: str | None = None
    body_md: str | None = None
    body_truncated: bool = False
    tags: list[str] = Field(default_factory=list)
    card_kind: str | None = None
    front_md: str | None = None
    back_md: str | None = None
    front_truncated: bool = False
    back_truncated: bool = False


class StudyProposalEvidenceLinkOut(BaseModel):
    handle: str
    ordinal: int
    evidence_id: str
    evidence: EvidenceOut


class StudyProposalOut(BaseModel):
    id: str
    kind: StudyProposalKind
    status: StudyProposalStatus
    created_via: EvidenceCreatedVia
    client_id: str
    client_kind: McpClientKind
    binding_id: str | None = None
    course_id: str
    course_title: str | None = None
    node_id: str | None = None
    node_title: str | None = None
    preview: StudyProposalPreviewOut
    evidence_links: list[StudyProposalEvidenceLinkOut]
    approval_path: str
    result_kind: OperationResultKind | None = None
    result_id: str | None = None
    stale_reason: StudyProposalStaleReason | None = None
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None


class StudyProposalListOut(BaseModel):
    items: list[StudyProposalOut]
    next_cursor: str | None = None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _course_title(session: Session, row: StudyProposal) -> str | None:
    course = session.get(Course, row.course_id)
    if course is None or course.profile_id != row.profile_id:
        return None
    return course.title


def _node_title(session: Session, row: StudyProposal, course_title: str | None) -> str | None:
    if row.node_id is None or course_title is None:
        return None
    node = session.get(TreeNode, row.node_id)
    if node is None or node.course_id != row.course_id:
        return None
    return node.title


def _proposal_out(
    session: Session, row: StudyProposal, *, full_content: bool = False
) -> StudyProposalOut:
    course_title = _course_title(session, row)
    node_title = _node_title(session, row, course_title)
    links = proposal_service.proposal_evidence_links(session, row)
    preview = StudyProposalPreviewOut(
        **proposal_service.proposal_preview(
            row, max_chars=None if full_content else proposal_service.PREVIEW_MAX_CHARS
        )
    )
    evidence_links = [
        StudyProposalEvidenceLinkOut(
            handle=link.handle,
            ordinal=link.ordinal,
            evidence_id=evidence.id,
            evidence=evidence_out(evidence, max_quote_bytes=EVIDENCE_LINK_PREVIEW_MAX_BYTES),
        )
        for link, evidence in links
    ]
    return StudyProposalOut(
        id=row.id,
        kind=StudyProposalKind(row.kind),
        status=StudyProposalStatus(row.status),
        created_via=EvidenceCreatedVia(row.created_via),
        client_id=row.client_id,
        client_kind=McpClientKind(row.client_kind),
        binding_id=row.binding_id,
        course_id=row.course_id,
        course_title=course_title,
        node_id=row.node_id,
        node_title=node_title,
        preview=preview,
        evidence_links=evidence_links,
        approval_path=proposal_service.approval_path(row.id),
        result_kind=OperationResultKind(row.result_kind) if row.result_kind else None,
        result_id=row.result_id,
        stale_reason=StudyProposalStaleReason(row.stale_reason) if row.stale_reason else None,
        created_at=_as_utc(row.created_at),
        expires_at=_as_utc(row.expires_at),
        decided_at=_as_utc(row.decided_at) if row.decided_at else None,
    )


def _parse_limit(raw: str | None) -> int:
    if raw is None:
        return proposal_service.DEFAULT_LIST_LIMIT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise proposal_service.ProposalActionError(
            "validation_error", 422, "invalid limit"
        ) from None
    if value < 1 or value > proposal_service.MAX_LIST_LIMIT:
        raise proposal_service.ProposalActionError("validation_error", 422, "invalid limit")
    return value


@router.get("", response_model=StudyProposalListOut)
def list_proposals(
    request: Request,
    response: Response,
    status: str | None = Query(default=None, max_length=20),
    kind: str | None = Query(default=None, max_length=20),
    course_id: str | None = Query(default=None, max_length=64),
    node_id: str | None = Query(default=None, max_length=64),
    limit: str | None = Query(default=None, max_length=8),
    cursor: str | None = Query(default=None, max_length=proposal_service.CURSOR_MAX_CHARS),
    session: Session = Depends(get_session),
) -> StudyProposalListOut:
    _require_store_ready(request)
    proposal_service.acquire_store_write_lock(session)
    profile = ensure_default_profile(session)
    try:
        parsed_limit = _parse_limit(limit)
        rows, next_cursor = proposal_service.list_proposals(
            session,
            profile_id=profile.id,
            status=status,
            kind=kind,
            course_id=course_id,
            node_id=node_id,
            limit=parsed_limit,
            cursor=cursor,
        )
    except proposal_service.ProposalActionError as error:
        raise_api_error(request, error.status, error.code, error.message)
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return StudyProposalListOut(
        items=[_proposal_out(session, row) for row in rows],
        next_cursor=next_cursor,
    )


@router.get("/{proposal_id}", response_model=StudyProposalOut)
def get_proposal(
    proposal_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> StudyProposalOut:
    _require_store_ready(request)
    proposal_service.acquire_store_write_lock(session)
    profile = ensure_default_profile(session)
    try:
        row = proposal_service.get_proposal(session, profile_id=profile.id, proposal_id=proposal_id)
    except proposal_service.ProposalActionError as error:
        raise_api_error(request, error.status, error.code, error.message)
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _proposal_out(session, row, full_content=True)


@router.post("/{proposal_id}/approve", response_model=StudyProposalOut)
def approve_proposal(
    proposal_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> StudyProposalOut:
    _require_store_ready(request)
    proposal_service.acquire_store_write_lock(session)
    profile = ensure_default_profile(session)
    try:
        row = proposal_service.approve_proposal(
            session, profile_id=profile.id, proposal_id=proposal_id
        )
    except proposal_service.ProposalActionError as error:
        if error.persist:
            session.commit()
        else:
            session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _proposal_out(session, row, full_content=True)


@router.post("/{proposal_id}/reject", response_model=StudyProposalOut)
def reject_proposal(
    proposal_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> StudyProposalOut:
    _require_store_ready(request)
    proposal_service.acquire_store_write_lock(session)
    profile = ensure_default_profile(session)
    try:
        row = proposal_service.reject_proposal(
            session, profile_id=profile.id, proposal_id=proposal_id
        )
    except proposal_service.ProposalActionError as error:
        if error.persist:
            session.commit()
        else:
            session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _proposal_out(session, row, full_content=True)


__all__ = [
    "StudyProposalEvidenceLinkOut",
    "StudyProposalListOut",
    "StudyProposalOut",
    "StudyProposalPreviewOut",
    "router",
]
