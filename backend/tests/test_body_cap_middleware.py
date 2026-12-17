import asyncio
import json
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.middleware import (
    BODY_CAP_MAX_CHUNKS,
    EVIDENCE_REQUEST_MAX_BYTES,
    PersonaBodyCapMiddleware,
)


def _run_middleware(
    scope: dict[str, Any],
    events: list[dict[str, Any]],
    inner_calls: list[str],
) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    pending = list(events)

    async def receive() -> dict[str, Any]:
        if pending:
            return pending.pop(0)
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def inner(scope: dict[str, Any], receive: Any, send: Any) -> None:
        inner_calls.append(str(scope.get("path", "")))
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.request":
                body.extend(event.get("body", b""))
                if not event.get("more_body", False):
                    break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": bytes(body)})

    asyncio.run(PersonaBodyCapMiddleware(inner)(scope, receive, send))
    return sent


def _scope(
    *,
    path: str = "/api/v1/evidence",
    headers: list[tuple[bytes, bytes]] | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": headers or [],
        "client": ("127.0.0.1", 1234),
    }
    if state is not None:
        scope["state"] = state
    return scope


def _response_json(sent: list[dict[str, Any]]) -> dict[str, Any]:
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    return dict(json.loads(body.decode("utf-8")))


def test_body_cap_413_has_security_headers_and_consumes_rate_limit(tmp_path: Any) -> None:
    app = create_app(Settings(data_dir=tmp_path, log_level="WARNING", ratelimit_default=1))
    with TestClient(app) as client:
        oversized = {"text": "x" * 600_000}
        first = client.post("/api/v1/evidence/", json=oversized)
        assert first.status_code == 413, first.text
        assert first.json()["detail"]["code"] == "payload_too_large"
        assert first.headers["x-content-type-options"] == "nosniff"
        assert first.headers["x-frame-options"] == "DENY"
        assert first.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "content-security-policy" in first.headers
        second = client.post("/api/v1/evidence", json=oversized)
        assert second.status_code == 429, second.text
        assert "retry-after" in second.headers


def test_body_cap_request_id_and_chunk_limits() -> None:
    inner: list[str] = []
    sent = _run_middleware(
        _scope(
            headers=[(b"content-length", str(EVIDENCE_REQUEST_MAX_BYTES + 1).encode())],
            state={"request_id": "req-123"},
        ),
        [],
        inner,
    )
    assert inner == []
    assert sent[0]["status"] == 413
    payload = _response_json(sent)
    assert payload["detail"] == {
        "code": "payload_too_large",
        "message": "evidence request body exceeds 512 KiB",
        "request_id": "req-123",
    }

    inner_plain: list[str] = []
    sent_plain = _run_middleware(
        _scope(headers=[(b"content-length", str(EVIDENCE_REQUEST_MAX_BYTES + 1).encode())]),
        [],
        inner_plain,
    )
    assert inner_plain == []
    assert sent_plain[0]["status"] == 413
    assert "request_id" not in _response_json(sent_plain)["detail"]

    flood = [
        {"type": "http.request", "body": b"", "more_body": True}
        for _ in range(BODY_CAP_MAX_CHUNKS + 1)
    ]
    inner_flood: list[str] = []
    sent_flood = _run_middleware(_scope(), flood, inner_flood)
    assert inner_flood == []
    assert sent_flood[0]["status"] == 413
    assert _response_json(sent_flood)["detail"]["code"] == "payload_too_large"
    assert "chunk limit exceeded" in _response_json(sent_flood)["detail"]["message"]

    oversize_stream = [
        {
            "type": "http.request",
            "body": b"x" * EVIDENCE_REQUEST_MAX_BYTES,
            "more_body": True,
        },
        {"type": "http.request", "body": b"x", "more_body": False},
    ]
    inner_stream: list[str] = []
    sent_stream = _run_middleware(_scope(), oversize_stream, inner_stream)
    assert inner_stream == []
    assert sent_stream[0]["status"] == 413
    assert (
        _response_json(sent_stream)["detail"]["message"] == "evidence request body exceeds 512 KiB"
    )

    inner_ok: list[str] = []
    sent_ok = _run_middleware(
        _scope(),
        [
            {"type": "http.request", "body": b'{"text":"', "more_body": True},
            {"type": "http.request", "body": b'ok"}', "more_body": False},
        ],
        inner_ok,
    )
    assert inner_ok == ["/api/v1/evidence"]
    assert sent_ok[0]["status"] == 200
    assert sent_ok[-1]["body"] == b'{"text":"ok"}'
