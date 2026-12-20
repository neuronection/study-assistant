"""Local stage stdio-child client: discovery, same-connection proof and POST.

Plan 243 H1B. The child rereads the 0600 discovery file on every call, opens
one TCP connection to the exact discovered loopback host, verifies the
server's per-boot capability HMAC proof, then sends the binding bearer token
with a client proof over that same connection. No token, capability or
selection content is logged; any discovery/proof/transport failure fails
closed as ``stage_unavailable`` (or the closed transport error mapping).
"""

from __future__ import annotations

import contextlib
import hmac
import http.client
import json
from pathlib import Path
from typing import Any

from .local_stage_discovery import (
    DISCOVERY_MAX_BYTES,
    StageDiscovery,
    StageDiscoveryError,
    canonical_json_bytes,
    compute_client_proof,
    compute_server_proof,
    new_handshake_nonce,
    read_discovery,
    valid_handshake_token,
)

LOCAL_STAGE_PATH = "/api/v1/local/mcp-stage"
LOCAL_STAGE_MAX_BODY_BYTES = 66560
LOCAL_STAGE_MAX_RESPONSE_BYTES = 131072
LOCAL_STAGE_TIMEOUT_SECONDS = 5.0
CLOSED_STAGE_ERROR_CODES = frozenset(
    {
        "invalid_request",
        "unauthorized",
        "forbidden_scope",
        "forbidden_profile",
        "not_found",
        "rate_limited",
        "expired",
        "operation_conflict",
        "epoch_unavailable",
        "stage_unavailable",
        "internal_error",
    }
)


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate json key")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError(f"invalid json constant {value}")


def parse_strict_json_object(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError("invalid json body") from error
    if not isinstance(parsed, dict):
        raise ValueError("json object required")
    return parsed


def _stage_unavailable() -> dict[str, Any]:
    return {"error": "stage_unavailable"}


def _parse_stage_error_body(raw: bytes) -> str | None:
    if not raw or len(raw) > 4096:
        return None
    try:
        parsed = parse_strict_json_object(raw)
    except ValueError:
        return None
    error = parsed.get("error")
    if isinstance(error, str) and error in CLOSED_STAGE_ERROR_CODES:
        return error
    return None


def _header_values(headers: list[tuple[str, str]], name: str) -> list[str]:
    lowered = name.lower()
    return [value for key, value in headers if key.lower() == lowered]


def _handshake(
    connection: http.client.HTTPConnection,
    discovery: StageDiscovery,
) -> tuple[bool, str | None, str | None, int | None]:
    client_nonce = new_handshake_nonce()
    connection.request(
        "POST",
        LOCAL_STAGE_PATH,
        body=b"",
        headers={
            "X-Stage-Client-Nonce": client_nonce,
            "Cache-Control": "no-store",
        },
    )
    response = connection.getresponse()
    status = int(response.status)
    headers = list(response.getheaders())
    raw = response.read(DISCOVERY_MAX_BYTES + 1)
    will_close = bool(getattr(response, "will_close", False))
    del raw
    if status == 429:
        return False, None, None, status
    if status != 401:
        return False, None, None, status
    if will_close or connection.sock is None:
        return False, None, None, status
    proof_values = _header_values(headers, "x-stage-server-proof")
    nonce_values = _header_values(headers, "x-stage-server-nonce")
    if len(proof_values) != 1 or len(nonce_values) != 1:
        return False, None, None, status
    server_nonce = nonce_values[0]
    proof = proof_values[0]
    if not valid_handshake_token(server_nonce) or len(proof) != 64:
        return False, None, None, status
    expected = compute_server_proof(
        discovery.capability,
        nonce=client_nonce,
        boot_id=discovery.boot_id,
        pid=discovery.pid,
        started_at=discovery.started_at,
        executable=discovery.executable,
    )
    if not hmac.compare_digest(proof, expected):
        return False, None, None, status
    return True, server_nonce, client_nonce, status


def _map_authenticated_response(
    status: int, raw: bytes, headers: list[tuple[str, str]]
) -> dict[str, Any]:
    body_error = _parse_stage_error_body(raw)
    if status == 200:
        if not raw or len(raw) > LOCAL_STAGE_MAX_RESPONSE_BYTES:
            return _stage_unavailable()
        try:
            parsed = parse_strict_json_object(raw)
        except ValueError:
            return _stage_unavailable()
        return parsed
    if status == 400:
        return {"error": "invalid_request"}
    if status == 401:
        has_bearer_challenge = any(_header_values(headers, "www-authenticate"))
        if has_bearer_challenge:
            return {"error": "unauthorized"}
        return _stage_unavailable()
    if status == 403:
        if body_error in {"forbidden_scope", "forbidden_profile"}:
            return {"error": body_error}
        return {"error": "forbidden_scope"}
    if status == 404:
        if body_error == "not_found":
            return {"error": "not_found"}
        return _stage_unavailable()
    if status == 409:
        return {"error": "operation_conflict"}
    if status == 410:
        return {"error": "expired"}
    if status in {413, 422}:
        return {"error": "invalid_request"}
    if status == 429:
        return {"error": "rate_limited"}
    if status == 503:
        if body_error in {"stage_unavailable", "epoch_unavailable"}:
            return {"error": body_error}
        return _stage_unavailable()
    if status >= 500:
        return _stage_unavailable()
    return _stage_unavailable()


def forward_stage_selection(
    binding_token: str,
    arguments: dict[str, Any],
    *,
    data_dir: Path | str,
    timeout: float = LOCAL_STAGE_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    if not isinstance(binding_token, str) or not binding_token:
        return _stage_unavailable()
    if not isinstance(arguments, dict):
        return {"error": "invalid_request"}
    try:
        discovery = read_discovery(data_dir)
    except (StageDiscoveryError, OSError):
        return _stage_unavailable()
    envelope = canonical_json_bytes(
        {
            "v": 1,
            "tool": "study_stage_selection",
            "arguments": arguments,
        }
    )
    if len(envelope) > LOCAL_STAGE_MAX_BODY_BYTES:
        return {"error": "invalid_request"}
    connection: http.client.HTTPConnection | None = None
    try:
        connection = http.client.HTTPConnection(
            discovery.host,
            discovery.port,
            timeout=timeout,
        )
        ok, server_nonce, client_nonce, handshake_status = _handshake(connection, discovery)
        if not ok or server_nonce is None or client_nonce is None:
            if handshake_status == 429:
                return {"error": "rate_limited"}
            return _stage_unavailable()
        socket_before = connection.sock
        if socket_before is None:
            return _stage_unavailable()
        with contextlib.suppress(Exception):
            connection.auto_open = 0
        client_proof = compute_client_proof(
            discovery.capability,
            server_nonce=server_nonce,
            client_nonce=client_nonce,
        )
        if connection.sock is not socket_before:
            return _stage_unavailable()
        try:
            connection.request(
                "POST",
                LOCAL_STAGE_PATH,
                body=envelope,
                headers={
                    "Authorization": f"Bearer {binding_token}",
                    "X-Stage-Client-Proof": client_proof,
                    "Content-Type": "application/json",
                    "Cache-Control": "no-store",
                },
            )
            response = connection.getresponse()
            status = int(response.status)
            response_headers = list(response.getheaders())
            raw = response.read(LOCAL_STAGE_MAX_RESPONSE_BYTES + 1)
        except Exception:
            return _stage_unavailable()
        if len(raw) > LOCAL_STAGE_MAX_RESPONSE_BYTES:
            return _stage_unavailable()
        return _map_authenticated_response(status, raw, response_headers)
    except Exception:
        return _stage_unavailable()
    finally:
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.close()


__all__ = [
    "CLOSED_STAGE_ERROR_CODES",
    "LOCAL_STAGE_MAX_BODY_BYTES",
    "LOCAL_STAGE_MAX_RESPONSE_BYTES",
    "LOCAL_STAGE_PATH",
    "LOCAL_STAGE_TIMEOUT_SECONDS",
    "forward_stage_selection",
    "parse_strict_json_object",
]
