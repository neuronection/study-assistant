from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NoReturn

from fastapi import HTTPException, Request


def request_id_for(request: Request) -> str | None:
    state: Any = getattr(request, "state", None)
    raw = getattr(state, "request_id", None) if state is not None else None
    if raw is None:
        scope_state = request.scope.get("state")
        if isinstance(scope_state, dict):
            raw = scope_state.get("request_id")
    return str(raw) if raw is not None else None


def api_error_detail(request: Request, code: str, message: str) -> dict[str, Any]:
    detail: dict[str, Any] = {"code": code, "message": message}
    request_id = request_id_for(request)
    if request_id is not None:
        detail["request_id"] = request_id
    return detail


def raise_api_error(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    *,
    extra_headers: Mapping[str, str] | None = None,
) -> NoReturn:
    headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
    if extra_headers:
        headers.update(extra_headers)
    raise HTTPException(
        status_code=status_code,
        detail=api_error_detail(request, code, message),
        headers=headers,
    )
