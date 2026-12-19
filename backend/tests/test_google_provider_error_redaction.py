"""System Google provider: header keys and sanitized failures across sinks."""

from __future__ import annotations

import hashlib
import time
import zipfile
from io import BytesIO
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.providers import RemoteModel
from app.ai.providers import service as provider_service
from app.core.vocab import JobType
from app.domain.models import AiInteraction, Job
from app.pipelines.retrieval_ops import make_vector_reindex_handler

GOOGLE_SECRET = "AIzaGoogleSystemSecretValue1234567890"
WEBM_HEADER = b"\x1aE\xdf\xa3" + b"\x00" * 8
WEBM_SEGMENT = b"\x18S\x80g" + b"\x00" * 4
WEBM_CLUSTER = b"\x1fC\xb6u" + b"\x00" * 4


def test_google_langchain_chat_uses_key_header_and_sanitizes_errors() -> None:
    from app.ai.gateway import LLMGateway, Message, ProviderError, ResolvedModel

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            400,
            request=request,
            json={
                "error": {
                    "code": 400,
                    "message": (f"API key not valid: {GOOGLE_SECRET} ?key={GOOGLE_SECRET}"),
                }
            },
        )

    gateway = LLMGateway(
        session_factory=None,
        transport=httpx.MockTransport(handler),
        retry_attempts=1,
    )
    model = ResolvedModel(
        provider_id="google-chat",
        provider_type="google",
        base_url="https://generativelanguage.googleapis.com",
        external_id="gemini-2.5-flash",
        label="Gemini",
        caps=["text"],
        api_key=GOOGLE_SECRET,
    )
    with pytest.raises(ProviderError) as raised:
        gateway.generate("chat", [Message(role="user", content="hi")], model=model)
    assert captured
    request = captured[0]
    assert "key=" not in str(request.url)
    assert request.headers.get("x-goog-api-key") == GOOGLE_SECRET
    detail = str(raised.value)
    assert GOOGLE_SECRET not in detail
    assert f"key={GOOGLE_SECRET}" not in detail


def _install_system_google_models(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        provider_service,
        "fetch_remote_models",
        lambda *args, **kwargs: [
            RemoteModel(external_id="gemini-stt", caps=("stt",)),
            RemoteModel(external_id="gemini-embed", caps=("embeddings",)),
            RemoteModel(external_id="gemini-chat", caps=("text", "vision", "tools")),
        ],
    )
    created = client.post(
        "/api/v1/providers",
        json={
            "name": "Google secret provider",
            "type": "google",
            "base_url": "https://generativelanguage.googleapis.com",
            "api_key": GOOGLE_SECRET,
        },
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]
    models = client.get("/api/v1/models", params={"provider_id": provider_id}).json()
    by_external = {model["external_id"]: model["id"] for model in models}
    for external_id in ("gemini-stt", "gemini-embed"):
        enabled = client.patch(f"/api/v1/models/{by_external[external_id]}", json={"enabled": True})
        assert enabled.status_code == 200, enabled.text
    transcribe = client.put(
        "/api/v1/tasks/transcribe", json={"model_id": by_external["gemini-stt"]}
    )
    assert transcribe.status_code == 200, transcribe.text
    embeddings = client.put(
        "/api/v1/tasks/defaults/embeddings", json={"model_id": by_external["gemini-embed"]}
    )
    assert embeddings.status_code == 200, embeddings.text


def _wait_material(client: TestClient, material_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/materials/{material_id}").json()
        if detail["material"]["status"] in {"ready", "failed"}:
            return cast(dict[str, Any], detail)
        time.sleep(0.05)
    raise AssertionError("material never reached a terminal status")


def _wait_lecture_error(client: TestClient, lecture_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        detail = client.get(f"/api/v1/lectures/{lecture_id}").json()
        if detail.get("error") is not None:
            return cast(dict[str, Any], detail)
        time.sleep(0.05)
    raise AssertionError("lecture transcription error was never persisted")


def test_google_transcribe_embeddings_failures_redacted_from_all_sinks(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    _install_system_google_models(client, monkeypatch)

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(401, request=request, json={"error": {"message": "bad key"}})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(app.state.gateway, "_transport", transport)
    monkeypatch.setattr(app.state.embedder, "_transport", transport)

    course = client.post("/api/v1/courses", json={"title": "Google redaction"})
    assert course.status_code == 201, course.text
    course_id = course.json()["id"]

    transcribe = client.post(
        "/api/v1/ai/transcribe",
        files={"file": ("audio.webm", b"fake-audio", "audio/webm")},
    )
    assert transcribe.status_code == 502, transcribe.text
    assert GOOGLE_SECRET not in transcribe.text
    assert "key=" not in transcribe.text

    audio_upload = client.post(
        "/api/v1/materials",
        params={"course_id": course_id},
        files={"file": ("lecture.mp3", b"fake-audio-bytes", "audio/mpeg")},
    )
    assert audio_upload.status_code == 200, audio_upload.text
    audio_detail = _wait_material(client, audio_upload.json()["material"]["id"])
    assert audio_detail["material"]["status"] == "failed"
    failed_jobs = client.get("/api/v1/jobs", params={"status": "failed"}).json()
    ingest_jobs = [job for job in failed_jobs if job["type"] == "ingest"]
    assert ingest_jobs
    for job in ingest_jobs:
        assert GOOGLE_SECRET not in (job.get("error") or "")
        assert "key=" not in (job.get("error") or "")

    lecture = client.post(
        "/api/v1/lectures",
        json={"course_id": course_id, "title": "Google lecture", "consent_confirmed": True},
    ).json()
    chunk = WEBM_HEADER + WEBM_SEGMENT + WEBM_CLUSTER
    uploaded = client.put(
        f"/api/v1/lectures/{lecture['id']}/chunks/0",
        content=chunk,
        headers={
            "X-Chunk-Sha256": hashlib.sha256(chunk).hexdigest(),
            "Content-Type": "application/octet-stream",
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    assert client.post(f"/api/v1/lectures/{lecture['id']}/finalize").status_code == 200
    lecture_detail = _wait_lecture_error(client, lecture["id"])
    assert GOOGLE_SECRET not in str(lecture_detail)
    assert "key=" not in (lecture_detail.get("error") or "")

    search = client.get("/api/v1/search", params={"q": "derivative", "course_id": course_id})
    assert search.status_code == 200, search.text
    assert GOOGLE_SECRET not in search.text
    preview = client.post(
        "/api/v1/ai/context/preview",
        json={"course_id": course_id, "query": "derivative"},
    )
    assert preview.status_code == 200, preview.text
    assert GOOGLE_SECRET not in preview.text

    text_upload = client.post(
        "/api/v1/materials",
        params={"course_id": course_id},
        files={"file": ("notes.md", b"Derivative power rule notes.\n", "text/markdown")},
    )
    assert text_upload.status_code == 200, text_upload.text
    _wait_material(client, text_upload.json()["material"]["id"])

    from app.pipelines import retrieval_ops as retrieval_ops_module

    log_entries: list[tuple[str, dict[str, Any]]] = []

    class _CaptureLogger:
        def warning(self, event: str, **kwargs: Any) -> None:
            log_entries.append((event, kwargs))

    monkeypatch.setattr(retrieval_ops_module, "logger", _CaptureLogger())
    with app.state.session_factory() as session:
        job = Job(
            type=JobType.VECTOR_REINDEX.value,
            payload={"limit": 10},
            status="running",
            progress=0,
        )
        session.add(job)
        session.commit()
        make_vector_reindex_handler(app.state.embedder.embed)(
            session, job, lambda *args, **kwargs: None
        )
    assert any(event == "vector_reindex_embed_failed" for event, _ in log_entries)
    assert GOOGLE_SECRET not in str(log_entries)
    assert "key=" not in str(log_entries)

    captured_output = capsys.readouterr()
    combined_logs = captured_output.out + captured_output.err
    assert GOOGLE_SECRET not in combined_logs
    assert "key=" not in combined_logs

    assert captured
    for request in captured:
        assert "key=" not in str(request.url)
        assert request.headers.get("x-goog-api-key") == GOOGLE_SECRET

    with app.state.session_factory() as session:
        interactions = session.scalars(select(AiInteraction)).all()
        for row in interactions:
            serialized = str(row.__dict__)
            assert GOOGLE_SECRET not in serialized
            assert "key=" not in serialized

    exported = client.get("/api/v1/backup/export")
    assert exported.status_code == 200
    with zipfile.ZipFile(BytesIO(exported.content)) as archive:
        for name in archive.namelist():
            content = archive.read(name)
            assert GOOGLE_SECRET.encode() not in content
