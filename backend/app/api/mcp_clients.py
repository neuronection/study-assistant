"""Study Connected-clients management and local pairing exchange (plan 258 T3.1).

Management routes under ``/api/v1/me/mcp-clients*`` (except exact
``/exchange``) are browser-session-only; the exact exchange route is
``bootstrap`` (loopback peer/Host, same-origin loopback Origin, JSON body,
no session authority) and returns a per-binding opaque token in JSON only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from nx_auth.deps import auth_rate_guard, get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..core.vocab import McpClientKind
from ..domain.models import McpAudit, McpBinding, McpEpoch
from ..services.mcp import bindings as binding_service
from ..services.mcp.bindings import (
    McpError,
    McpInvalidRequest,
    McpStoreUnavailable,
    list_audit,
    list_bindings,
)
from ..services.mcp.stage_flag import effective_stage_flag
from ..services.platform.profiles import (
    get_or_create_default,
    get_owned_profile,
    last_used_profile,
)
from .deps import get_session

router = APIRouter(prefix="/me/mcp-clients", tags=["mcp-clients"])

ClientKind = Literal["harness", "desktop", "cli", "other"]


class McpPairIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=200)
    client_kind: ClientKind
    client_label: str | None = Field(default=None, max_length=200)
    scopes: list[Literal["study.read", "study.stage", "study.propose"]] = Field(
        min_length=1, max_length=3
    )
    allowed_course_ids: list[str] | None = Field(default=None, max_length=100)
    allowed_node_ids: list[str] | None = Field(default=None, max_length=100)
    ttl_seconds: int = Field(default=300, ge=30, le=300)


class McpExchangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=256)
    client_id: str = Field(min_length=1, max_length=200)
    client_kind: ClientKind
    client_key_thumbprint: str | None = Field(default=None, min_length=16, max_length=128)


class McpPairOut(BaseModel):
    code: str
    client_id: str
    client_kind: str
    scopes: list[str]
    expires_at: datetime


class McpTokenOut(BaseModel):
    binding_id: str
    token: str
    client_id: str
    client_kind: str
    profile_id: str
    scopes: list[str]
    expires_at: datetime
    epoch: int


class McpBindingOut(BaseModel):
    id: str
    client_id: str
    client_kind: str
    client_label: str | None
    profile_id: str
    scopes: list[str]
    allowed_course_ids: list[str] | None
    allowed_node_ids: list[str] | None
    expires_at: datetime
    epoch: int
    legacy_local_only: bool  # gate-allow: legacy
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_reason: str | None
    created_at: datetime
    updated_at: datetime
    status: str


class McpAuditOut(BaseModel):
    id: str
    binding_id: str | None
    created_via: str
    tool: str
    outcome: str
    details: dict[str, Any] | None
    created_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _binding_status(session: Session, binding: McpBinding, now: datetime) -> str:
    if binding.revoked_at is not None:
        return "revoked"
    if _as_utc(binding.expires_at) <= now:
        return "expired"
    epoch = session.get(McpEpoch, binding_service.EPOCH_KEY)
    if epoch is not None and (
        (binding.epoch != epoch.epoch) or binding_service.is_epoch_revoked(session, binding.epoch)
    ):
        return "stale"
    return "active"


def _binding_out(session: Session, binding: McpBinding) -> dict[str, Any]:
    return McpBindingOut(
        id=binding.id,
        client_id=binding.client_id,
        client_kind=binding.client_kind,
        client_label=binding.client_label,
        profile_id=binding.profile_id,
        scopes=list(binding.scopes or []),
        allowed_course_ids=list(binding.allowed_course_ids)
        if binding.allowed_course_ids is not None
        else None,
        allowed_node_ids=list(binding.allowed_node_ids)
        if binding.allowed_node_ids is not None
        else None,
        expires_at=_as_utc(binding.expires_at),
        epoch=binding.epoch,
        legacy_local_only=bool(binding.legacy_local_only),  # gate-allow: legacy
        last_used_at=_as_utc(binding.last_used_at) if binding.last_used_at else None,
        revoked_at=_as_utc(binding.revoked_at) if binding.revoked_at else None,
        revoked_reason=binding.revoked_reason,
        created_at=_as_utc(binding.created_at),
        updated_at=_as_utc(binding.updated_at),
        status=_binding_status(session, binding, _now()),
    ).model_dump(mode="json")


def _audit_out(row: McpAudit) -> dict[str, Any]:
    return McpAuditOut(
        id=row.id,
        binding_id=row.binding_id,
        created_via=row.created_via,
        tool=row.tool,
        outcome=row.outcome,
        details=dict(row.details) if isinstance(row.details, dict) else None,
        created_at=_as_utc(row.created_at),
    ).model_dump(mode="json")


def _require_store_ready(request: Request) -> None:
    if not getattr(request.app.state, "mcp_store_ready", False):
        raise McpStoreUnavailable("mcp binding store not ready")


def _stage_enabled_for_request(request: Request, session: Session) -> bool:
    snapshot = getattr(request.app.state, "mcp_stage_flag_snapshot", None)
    try:
        return effective_stage_flag(session, snapshot)
    except Exception:
        return False


def _record_exchange_denial(
    session: Session,
    *,
    client_id: str,
    client_kind: str,
    reason: str,
) -> None:
    """Best-effort bounded denial audit; never records code/thumbprint."""
    try:
        binding_service.record_exchange_denial(
            session,
            client_id=client_id,
            client_kind=client_kind,
            reason=reason,
        )
        session.commit()
    except Exception:
        session.rollback()


def _resolve_pair_profile(
    request: Request,
    session: Session,
    principal: Principal,
    x_profile_id: str | None,
) -> str:
    if x_profile_id:
        profile = get_owned_profile(session, principal.user_id, x_profile_id)
        if profile is None:
            raise HTTPException(status_code=403, detail="profile not allowed")
        return profile.id
    kit = getattr(request.app.state, "auth", None)
    if kit is not None and kit.config.identity_mode == "desktop":
        profile = last_used_profile(session, principal.user_id) or get_or_create_default(
            session, principal.user_id
        )
        return profile.id
    raise HTTPException(status_code=400, detail="X-Profile-Id required")


@router.get("", response_model=list[McpBindingOut])
def get_bindings(
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    _require_store_ready(request)
    bindings = list_bindings(session, user_id=principal.user_id)
    return [_binding_out(session, binding) for binding in bindings]


@router.post("/pair", response_model=McpPairOut)
def pair_client(
    body: McpPairIn,
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    x_profile_id: str | None = Header(default=None),
) -> JSONResponse:
    _require_store_ready(request)
    profile_id = _resolve_pair_profile(request, session, principal, x_profile_id)
    stage_enabled = _stage_enabled_for_request(request, session)
    row, code = binding_service.pair_client(
        session,
        user_id=principal.user_id,
        profile_id=profile_id,
        client_id=body.client_id,
        client_kind=body.client_kind,
        client_label=body.client_label,
        scopes=list(body.scopes),
        allowed_course_ids=body.allowed_course_ids,
        allowed_node_ids=body.allowed_node_ids,
        ttl_seconds=body.ttl_seconds,
        stage_enabled=stage_enabled,
    )
    session.commit()
    payload = McpPairOut(
        code=code,
        client_id=row.client_id,
        client_kind=row.client_kind,
        scopes=list(row.scopes or []),
        expires_at=_as_utc(row.expires_at),
    ).model_dump(mode="json")
    return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})


@router.post("/exchange", response_model=McpTokenOut)
def exchange_pairing_code(
    body: McpExchangeIn,
    request: Request,
    session: Session = Depends(get_session),
) -> JSONResponse:
    _require_store_ready(request)
    kit = getattr(request.app.state, "auth", None)
    if kit is None:
        raise McpStoreUnavailable("mcp binding store not ready")
    try:
        auth_rate_guard(request, kit, with_email=body.client_id)
    except HTTPException:
        session.rollback()
        _record_exchange_denial(
            session,
            client_id=body.client_id,
            client_kind=body.client_kind,
            reason="rate_limited",
        )
        raise
    try:
        stage_enabled = _stage_enabled_for_request(request, session)
        binding, token = binding_service.exchange_pairing_code(
            session,
            code=body.code,
            client_id=body.client_id,
            client_kind=body.client_kind,
            client_key_thumbprint=body.client_key_thumbprint,
            stage_enabled=stage_enabled,
        )
    except McpError as error:
        session.rollback()
        _record_exchange_denial(
            session,
            client_id=body.client_id,
            client_kind=body.client_kind,
            reason=error.code,
        )
        raise
    session.commit()
    payload = McpTokenOut(
        binding_id=binding.id,
        token=token,
        client_id=binding.client_id,
        client_kind=binding.client_kind,
        profile_id=binding.profile_id,
        scopes=list(binding.scopes or []),
        expires_at=_as_utc(binding.expires_at),
        epoch=binding.epoch,
    ).model_dump(mode="json")
    return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})


@router.get("/audit", response_model=list[McpAuditOut])
def get_audit(
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
    binding_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=200),
) -> list[dict[str, Any]]:
    _require_store_ready(request)
    rows = list_audit(session, user_id=principal.user_id, binding_id=binding_id, limit=limit)
    return [_audit_out(row) for row in rows]


@router.post("/{binding_id}/rotate", response_model=McpTokenOut)
def rotate(
    binding_id: str,
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> JSONResponse:
    _require_store_ready(request)
    binding, token = binding_service.rotate_binding(
        session, user_id=principal.user_id, binding_id=binding_id
    )
    session.commit()
    payload = McpTokenOut(
        binding_id=binding.id,
        token=token,
        client_id=binding.client_id,
        client_kind=binding.client_kind,
        profile_id=binding.profile_id,
        scopes=list(binding.scopes or []),
        expires_at=_as_utc(binding.expires_at),
        epoch=binding.epoch,
    ).model_dump(mode="json")
    return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})


@router.post("/{binding_id}/revoke", response_model=McpBindingOut)
def revoke(
    binding_id: str,
    request: Request,
    principal: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> JSONResponse:
    _require_store_ready(request)
    binding = binding_service.revoke_binding(
        session,
        user_id=principal.user_id,
        binding_id=binding_id,
        stage_store=getattr(request.app.state, "stage_selections", None),
    )
    session.commit()
    payload = _binding_out(session, binding)
    return JSONResponse(status_code=200, content=payload, headers={"Cache-Control": "no-store"})


__all__ = [
    "ClientKind",
    "McpAuditOut",
    "McpBindingOut",
    "McpExchangeIn",
    "McpPairIn",
    "McpPairOut",
    "McpTokenOut",
    "router",
]

# Keep the typed service error import referenced for mypy/lint clarity.
_ = (McpError, McpInvalidRequest, McpClientKind)
