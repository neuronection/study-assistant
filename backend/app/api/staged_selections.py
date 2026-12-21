"""Native Study staged-selection claim/consume/discard API (plan 243 H1B).

Session-only routes under ``/api/v1/staged-selections`` for the active
profile: metadata list/detail (never content), claim preview, consume into a
canonical ``study_evidence`` row, and discard. Machine/mixed bearer credentials
are refused by route-class/auth middleware (403), anonymous requests get 401,
unsafe methods require the session CSRF token, foreign receipts resolve as
hidden 404s, and every success/error response is ``Cache-Control: no-store``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..services.mcp.stage_flag import read_live_stage_flag_snapshot
from ..services.platform.profiles import ensure_default_profile
from ..services.study import stage_selection
from ..services.study.stage_selection import StageActionError
from .api_errors import raise_api_error
from .deps import get_session

router = APIRouter(prefix="/staged-selections", tags=["staged-selections"])

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_NONCE_PATTERN = r"^[A-Za-z0-9_-]{32,128}$"


class ClaimIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_nonce: str = Field(min_length=32, max_length=128, pattern=_NONCE_PATTERN)


class ConsumeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_nonce: str = Field(min_length=32, max_length=128, pattern=_NONCE_PATTERN)
    retention: Literal["excerpt", "reference_only", "redacted"]


class DiscardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StagedSelectionItemOut(BaseModel):
    id: str
    status: str
    expire_reason: str | None = None
    created_via: str
    client_id: str
    client_kind: str
    intent: str
    selection_kind: str
    has_question: bool
    byte_size: int
    suggested_course_id: str | None = None
    suggested_node_id: str | None = None
    claim_path: str
    result_evidence_id: str | None = None
    created_at: datetime
    expires_at: datetime
    claimed_at: datetime | None = None
    decided_at: datetime | None = None


class StagedSelectionListOut(BaseModel):
    items: list[StagedSelectionItemOut]
    next_cursor: str | None = None


class StagedSelectionClientOut(BaseModel):
    client_id: str
    client_kind: str


class StagedSelectionPreviewOut(BaseModel):
    receipt_id: str
    status: str
    expires_at: str
    intent: str
    question: str | None = None
    selection: dict[str, Any]
    client: StagedSelectionClientOut
    suggested_course_id: str | None = None
    suggested_node_id: str | None = None
    created_via: str
    provenance: dict[str, Any]


class StagedSelectionConsumeOut(BaseModel):
    receipt_id: str
    status: str
    result_evidence_id: str | None = None
    retention: str | None = None


class StagedSelectionDiscardOut(BaseModel):
    receipt_id: str
    status: str


def _store_for_request(request: Request) -> Any:
    return getattr(request.app.state, "stage_selections", None)


def _require_store_ready(request: Request) -> None:
    if not getattr(request.app.state, "mcp_store_ready", False):
        raise_api_error(request, 503, "stage_unavailable", "stage store is unavailable")


def _require_stage_enabled(request: Request, session: Session) -> Any:
    state = request.app.state
    snapshot = getattr(state, "mcp_stage_flag_snapshot", None)
    if snapshot is None or snapshot[0] != "1":
        raise_api_error(
            request,
            503,
            "feature_disabled",
            "staged selections are disabled",
        )
    live = read_live_stage_flag_snapshot(session)
    if live is None:
        raise_api_error(request, 503, "stage_unavailable", "stage store is unavailable")
    if live != snapshot:
        raise_api_error(
            request,
            503,
            "feature_disabled",
            "staged selections are disabled",
        )
    return snapshot


def _identity_for_request(
    request: Request, principal: Principal
) -> stage_selection.SessionIdentity:
    try:
        return stage_selection.resolve_claim_session_identity(
            principal, app_state=request.app.state
        )
    except StageActionError as error:
        raise_api_error(request, error.status, error.code, error.message)


def _parse_limit(request: Request, raw: str | None) -> int:
    if raw is None:
        return stage_selection.DEFAULT_LIST_LIMIT
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise_api_error(request, 422, "validation_error", "invalid limit")
    if value < 1 or value > stage_selection.MAX_LIST_LIMIT:
        raise_api_error(request, 422, "validation_error", "invalid limit")
    return value


def _set_no_store(response: Response) -> None:
    for key, value in _NO_STORE.items():
        response.headers[key] = value


@router.get("", response_model=StagedSelectionListOut)
def list_staged_selections(
    request: Request,
    response: Response,
    status: str | None = Query(default=None, max_length=20),
    limit: str | None = Query(default=None, max_length=8),
    cursor: str | None = Query(default=None, max_length=stage_selection.CURSOR_MAX_CHARS),
    session: Session = Depends(get_session),
) -> StagedSelectionListOut:
    _require_store_ready(request)
    try:
        _require_stage_enabled(request, session)
        profile = ensure_default_profile(session)
        parsed_limit = _parse_limit(request, limit)
        rows, next_cursor = stage_selection.list_receipts(
            session,
            profile_id=profile.id,
            status=status,
            limit=parsed_limit,
            cursor=cursor,
            stage_store=_store_for_request(request),
        )
    except StageActionError as error:
        session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    _set_no_store(response)
    return StagedSelectionListOut(
        items=[
            StagedSelectionItemOut(**stage_selection.serialize_receipt_metadata(row))
            for row in rows
        ],
        next_cursor=next_cursor,
    )


@router.get("/{receipt_id}", response_model=StagedSelectionItemOut)
def get_staged_selection(
    receipt_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> StagedSelectionItemOut:
    _require_store_ready(request)
    try:
        _require_stage_enabled(request, session)
        profile = ensure_default_profile(session)
        row = stage_selection.get_receipt(
            session,
            profile_id=profile.id,
            receipt_id=receipt_id,
            stage_store=_store_for_request(request),
        )
    except StageActionError as error:
        session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    _set_no_store(response)
    return StagedSelectionItemOut(**stage_selection.serialize_receipt_metadata(row))


@router.post("/{receipt_id}/claim", response_model=StagedSelectionPreviewOut)
def claim_staged_selection(
    receipt_id: str,
    body: ClaimIn,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StagedSelectionPreviewOut:
    _require_store_ready(request)
    try:
        snapshot = _require_stage_enabled(request, session)
        identity = _identity_for_request(request, principal)
        profile = ensure_default_profile(session)
        preview = stage_selection.claim_receipt(
            session,
            profile_id=profile.id,
            receipt_id=receipt_id,
            claim_nonce=body.claim_nonce,
            identity=identity,
            snapshot=snapshot,
            stage_store=_store_for_request(request),
        )
    except StageActionError as error:
        session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    _set_no_store(response)
    return StagedSelectionPreviewOut(**preview)


@router.post("/{receipt_id}/consume", response_model=StagedSelectionConsumeOut)
def consume_staged_selection(
    receipt_id: str,
    body: ConsumeIn,
    request: Request,
    response: Response,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StagedSelectionConsumeOut:
    _require_store_ready(request)
    try:
        snapshot = _require_stage_enabled(request, session)
        identity = _identity_for_request(request, principal)
        profile = ensure_default_profile(session)
        result = stage_selection.consume_receipt(
            session,
            profile_id=profile.id,
            receipt_id=receipt_id,
            claim_nonce=body.claim_nonce,
            retention=body.retention,
            identity=identity,
            snapshot=snapshot,
            stage_store=_store_for_request(request),
        )
    except StageActionError as error:
        session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    _set_no_store(response)
    return StagedSelectionConsumeOut(**result)


@router.post("/{receipt_id}/discard", response_model=StagedSelectionDiscardOut)
def discard_staged_selection(
    receipt_id: str,
    request: Request,
    response: Response,
    body: DiscardIn,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StagedSelectionDiscardOut:
    del body
    _require_store_ready(request)
    try:
        snapshot = _require_stage_enabled(request, session)
        identity = _identity_for_request(request, principal)
        profile = ensure_default_profile(session)
        result = stage_selection.discard_receipt(
            session,
            profile_id=profile.id,
            receipt_id=receipt_id,
            identity=identity,
            snapshot=snapshot,
            stage_store=_store_for_request(request),
        )
    except StageActionError as error:
        session.rollback()
        raise_api_error(request, error.status, error.code, error.message)
    _set_no_store(response)
    return StagedSelectionDiscardOut(**result)


__all__ = [
    "ClaimIn",
    "ConsumeIn",
    "DiscardIn",
    "StagedSelectionDiscardOut",
    "StagedSelectionItemOut",
    "StagedSelectionListOut",
    "StagedSelectionPreviewOut",
    "router",
]
