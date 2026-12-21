"""Product-local loopback machine route for local-harness stage forwarding.

Plan 243 H1B T2a: always mounted and extracted as an exact ``machine`` route.
An outer pre-auth middleware hides it on server/web/unavailable topology
before auth-kit; this handler checks local/desktop availability, the shared
flag boot snapshot live match, ``mcp_store_ready`` and the binding's
``study.stage`` grant, then lazily loads the T2b stage service (no T2b import
at module import time). The response is the closed Study stage plain-dict
result/error with ``Cache-Control: no-store``.
"""

from __future__ import annotations

import importlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from ..core.vocab import McpScope
from ..services.mcp.bindings import McpError, verify_binding_token
from ..services.mcp.local_stage_client import (
    LOCAL_STAGE_MAX_BODY_BYTES,
    parse_strict_json_object,
)
from ..services.mcp.local_stage_discovery import (
    ALLOWED_LOOPBACK_HOSTS,
    canonical_json_bytes,
    is_supported_platform,
    loopback_host_header_allowed,
    loopback_peer_allowed,
)
from ..services.mcp.stage_flag import read_live_stage_flag_snapshot

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/local", tags=["local-mcp-stage"])

STAGE_TOOL_NAME = "study_stage_selection"
MAX_CANONICAL_ARGUMENT_BYTES = 65536
NO_STORE_HEADERS = {"Cache-Control": "no-store"}

_ERROR_STATUS: dict[str, int] = {
    "invalid_request": 422,
    "unauthorized": 401,
    "forbidden_scope": 403,
    "forbidden_profile": 403,
    "not_found": 404,
    "operation_conflict": 409,
    "expired": 410,
    "rate_limited": 429,
    "stage_unavailable": 503,
    "epoch_unavailable": 503,
    "internal_error": 500,
}


def _json_response(status: int, content: dict[str, Any]) -> Response:
    return Response(
        content=json.dumps(content, ensure_ascii=False).encode("utf-8"),
        status_code=status,
        media_type="application/json",
        headers=NO_STORE_HEADERS,
    )


def _stage_error(code: str) -> Response:
    status = _ERROR_STATUS.get(code, 503)
    if code not in _ERROR_STATUS:
        code = "stage_unavailable"
    return _json_response(status, {"error": code})


def _hidden_not_found() -> Response:
    return _json_response(404, {"detail": "Not found"})


def _load_stage_service() -> Any:
    return importlib.import_module("app.services.study.stage_selection")


def _local_desktop_available(request: Request) -> str | None:
    state = request.app.state
    settings = getattr(state, "settings", None)
    raw_mode = getattr(settings, "identity_mode", "")
    identity_mode = str(getattr(raw_mode, "value", raw_mode)).lower()
    if identity_mode != "desktop":
        return "hidden"
    if not is_supported_platform():
        return "unsupported"
    host = getattr(state, "stage_ipc_host", None)
    port = getattr(state, "stage_ipc_port", None)
    capability = getattr(state, "stage_ipc_capability", None)
    boot_id = getattr(state, "stage_ipc_boot_id", None)
    pid = getattr(state, "stage_ipc_pid", None)
    started_at = getattr(state, "stage_ipc_started_at", None)
    executable = getattr(state, "stage_ipc_executable", None)
    if (
        host not in ALLOWED_LOOPBACK_HOSTS
        or not isinstance(port, int)
        or isinstance(port, bool)
        or not isinstance(capability, str)
        or not capability
        or not isinstance(boot_id, str)
        or not boot_id
        or not isinstance(pid, int)
        or isinstance(pid, bool)
        or not isinstance(started_at, str)
        or not isinstance(executable, str)
        or not executable
    ):
        return "hidden"
    peer = request.scope.get("client")
    if not loopback_peer_allowed(peer):
        return "hidden"
    if not loopback_host_header_allowed(request.headers.get("host")):
        return "hidden"
    return None


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization", "")
    if authorization[:7].lower() == "bearer " and authorization[7:].strip():
        return authorization[7:].strip()
    return None


async def _handle_local_stage(request: Request) -> Response:
    scope_state = request.scope.get("state")
    if not isinstance(scope_state, dict) or scope_state.get("nx_local_stage_preauthed") is not True:
        return _hidden_not_found()
    availability = _local_desktop_available(request)
    if availability == "hidden":
        return _hidden_not_found()
    if availability == "unsupported":
        return _stage_error("stage_unavailable")
    token = _bearer_token(request)
    if token is None:
        return _stage_error("unauthorized")
    state = request.app.state
    snapshot = getattr(state, "mcp_stage_flag_snapshot", None)
    if not getattr(state, "mcp_store_ready", False):
        return _stage_error("stage_unavailable")
    try:
        with state.session_factory() as session:
            live = read_live_stage_flag_snapshot(session)
            if snapshot is None or live is None or live != snapshot:
                return _stage_error("stage_unavailable")
            if snapshot[0] != "1":
                return _stage_error("forbidden_scope")
            try:
                binding = verify_binding_token(
                    session,
                    token,
                    required_scope=McpScope.STAGE.value,
                    touch=False,
                    stage_snapshot=snapshot,
                )
            except McpError as error:
                return _stage_error(error.code)
            try:
                raw = await request.body()
            except Exception:
                return _stage_error("invalid_request")
            if len(raw) > LOCAL_STAGE_MAX_BODY_BYTES:
                return _stage_error("invalid_request")
            try:
                envelope = parse_strict_json_object(raw)
            except ValueError:
                return _stage_error("invalid_request")
            if (
                set(envelope) != {"v", "tool", "arguments"}
                or envelope.get("v") != 1
                or isinstance(envelope.get("v"), bool)
                or envelope.get("tool") != STAGE_TOOL_NAME
                or not isinstance(envelope.get("arguments"), dict)
            ):
                return _stage_error("invalid_request")
            arguments = envelope["arguments"]
            try:
                canonical_arguments = canonical_json_bytes(arguments)
            except (TypeError, ValueError):
                return _stage_error("invalid_request")
            if len(canonical_arguments) > MAX_CANONICAL_ARGUMENT_BYTES:
                return _stage_error("invalid_request")
            try:
                service = _load_stage_service()
            except ImportError:
                return _stage_error("stage_unavailable")
            executor = getattr(service, "execute_stage_selection", None)
            if not callable(executor):
                return _stage_error("stage_unavailable")
            now = datetime.now(UTC)
            session.info["stage_store"] = getattr(state, "stage_selections", None)
            session.info["stage_snapshot"] = snapshot
            try:
                result = executor(
                    session,
                    binding=binding,
                    arguments=arguments,
                    now=now,
                )
            except McpError as error:
                session.rollback()
                return _stage_error(error.code)
            except SQLAlchemyError:
                session.rollback()
                logger.warning("local_stage_store_failed")
                return _stage_error("stage_unavailable")
            except Exception as error:
                session.rollback()
                logger.error(
                    "local_stage_failed error_class=%s",
                    type(error).__name__,
                )
                return _stage_error("internal_error")
            if not isinstance(result, dict):
                session.rollback()
                return _stage_error("internal_error")
            error_code = result.get("error")
            if isinstance(error_code, str):
                session.commit()
                return _stage_error(error_code)
            session.commit()
            return _json_response(200, result)
    except SQLAlchemyError:
        logger.warning("local_stage_store_unavailable")
        return _stage_error("stage_unavailable")


@router.post("/mcp-stage")
async def local_mcp_stage(request: Request) -> Response:
    return await _handle_local_stage(request)


__all__ = ["router"]
