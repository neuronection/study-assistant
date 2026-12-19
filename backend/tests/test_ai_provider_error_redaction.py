"""Provider error redaction and Google header credential transport."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.providers import RemoteModel, fetch_remote_models
from app.ai.providers.errors import sanitize_provider_error
from app.domain.models import AuditEvent, Provider

SECRET_QUERY = "SECRET_QUERY_ABC123"
SECRET_KEY = "sk-system-secret-value"
PERSONAL_SECRET_KEY = "sk-personal-secret-value"


def _secret_error() -> Exception:
    request = httpx.Request(
        "GET",
        f"https://user:password@api.example.test/v1/models?key={SECRET_QUERY}#frag",
    )
    response = httpx.Response(500, request=request)
    return httpx.HTTPStatusError(
        f"Server error for url '{request.url}' with Bearer {SECRET_KEY}",
        request=request,
        response=response,
    )


def _raise_secret(*args: object, **kwargs: object) -> list[RemoteModel]:
    raise _secret_error()


def _plain_client(app: FastAPI, email: str) -> TestClient:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=False)
    return AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )


def _assert_no_secrets(text: str, *, extra: tuple[str, ...] = ()) -> None:
    for marker in (SECRET_QUERY, "hunter2", SECRET_KEY, PERSONAL_SECRET_KEY, *extra):
        assert marker not in text


def test_fresh_import_order_has_no_circular_import() -> None:
    backend = Path(__file__).resolve().parents[1]
    scripts = (
        "import app.ai.decide; import app.ai.providers",
        "import app.ai.providers; import app.ai.decide",
        (
            "from app.ai.decide.systemone.probe import probe_decision_provider; "
            "from app.ai.providers import setup_provider_from_preset"
        ),
    )
    env = {**os.environ, "SA_APP_ENV": "test"}
    for script in scripts:
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=backend,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, (script, result.stderr)


def test_sanitize_provider_error_strips_url_credentials_and_patterns() -> None:
    raw = (
        f"Client error for url 'https://alice:hunter2@api.example.test/v1/models"
        f"?key={SECRET_QUERY}&pageSize=2#frag' Authorization: Bearer {SECRET_KEY} "
        "x-goog-api-key: AIzaSyAAAAAAAAAAAAAAAAAAAAAA"
    )
    cleaned = sanitize_provider_error(raw, api_key="hunter2")
    _assert_no_secrets(cleaned)
    assert "api.example.test/v1/models" in cleaned
    assert "AIza" not in cleaned
    assert "hunter2" not in cleaned


def test_google_remote_models_sends_key_header_not_query() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "models/gemini-2.5-flash",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            },
        )

    models = fetch_remote_models(
        "google",
        "https://generativelanguage.googleapis.com",
        "AIzaTestKeyValue1234567890",
        transport=httpx.MockTransport(handler),
    )
    assert [model.external_id for model in models] == ["gemini-2.5-flash"]
    assert "key=" not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "AIzaTestKeyValue1234567890"


def test_provider_errors_never_persist_or_return_raw_url_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai.providers import service as service_module
    from app.ai.providers import setup as setup_module
    from app.api import ai_settings as ai_settings_module
    from app.api import my_ai_settings

    monkeypatch.setattr(service_module, "fetch_remote_models", _raise_secret)
    monkeypatch.setattr(ai_settings_module, "fetch_remote_models", _raise_secret)
    monkeypatch.setattr(my_ai_settings, "fetch_remote_models", _raise_secret)
    monkeypatch.setattr(setup_module, "fetch_remote_models", _raise_secret)

    # System create records a sanitized status; test/discover/remote responses
    # and stored status rows never expose the URL query/userinfo/bearer text.
    created = client.post(
        "/api/v1/providers",
        json={
            "name": "Redaction system provider",
            "type": "openai_compatible",
            "base_url": "https://api.example.test/v1",
            "api_key": SECRET_KEY,
        },
    )
    assert created.status_code == 201, created.text
    _assert_no_secrets(created.text)
    provider_id = created.json()["id"]

    tested = client.post(f"/api/v1/providers/{provider_id}/test")
    assert tested.status_code == 200, tested.text
    _assert_no_secrets(tested.text)
    discovered = client.post(f"/api/v1/providers/{provider_id}/models")
    assert discovered.status_code == 502, discovered.text
    _assert_no_secrets(discovered.text)
    remote = client.get(f"/api/v1/providers/{provider_id}/remote-models")
    assert remote.status_code == 502, remote.text
    _assert_no_secrets(remote.text)
    system_setup = client.post(
        "/api/v1/providers/openai/setup",
        json={"api_key": SECRET_KEY},
    )
    assert system_setup.status_code == 422, system_setup.text
    _assert_no_secrets(system_setup.text)

    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        row = session.get(Provider, provider_id)
        assert row is not None and row.status is not None
        _assert_no_secrets(str(row.status))
        audits = session.scalars(select(AuditEvent)).all()
        _assert_no_secrets(
            " ".join(f"{entry.actor} {entry.action} {entry.resource}" for entry in audits)
        )
        visible = client.get("/api/v1/providers")
        _assert_no_secrets(visible.text)

    # Personal setup failure + test/discover/remote stay sanitized too.
    owner = _plain_client(app, "redaction-owner@study.local")
    monkeypatch.setattr(
        setup_module,
        "fetch_remote_models",
        lambda provider_type, base_url, api_key, transport=None: [
            RemoteModel(external_id="gpt-redacted", caps=("text",))
        ],
    )
    setup = owner.post("/api/v1/me/ai/providers/openai/setup", json={"api_key": "ok-key"})
    assert setup.status_code == 200, setup.text
    personal_provider = setup.json()["provider"]["id"]

    monkeypatch.setattr(setup_module, "fetch_remote_models", _raise_secret)
    setup_failed = owner.post(
        "/api/v1/me/ai/providers/openai/setup",
        json={"api_key": PERSONAL_SECRET_KEY},
    )
    assert setup_failed.status_code == 422, setup_failed.text
    _assert_no_secrets(setup_failed.text)

    p_test = owner.post(f"/api/v1/me/ai/providers/{personal_provider}/test")
    assert p_test.status_code == 200, p_test.text
    _assert_no_secrets(p_test.text)
    p_discover = owner.post(f"/api/v1/me/ai/providers/{personal_provider}/models")
    assert p_discover.status_code == 502, p_discover.text
    _assert_no_secrets(p_discover.text)
    p_remote = owner.get(f"/api/v1/me/ai/providers/{personal_provider}/remote-models")
    assert p_remote.status_code == 502, p_remote.text
    _assert_no_secrets(p_remote.text)

    # Backup export carries the sanitized DB rows only.
    exported = client.get("/api/v1/backup/export")
    assert exported.status_code == 200
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        for name in archive.namelist():
            _assert_no_secrets(archive.read(name).decode("utf-8", errors="ignore"))
