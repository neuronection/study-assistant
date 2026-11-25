import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_quiz_api import QUIZ_JSON, NoAI, QuizGateway, make_course

from app.ai.language import LanguageSelection
from app.api.exercises import _run_exgen
from app.core.config import Settings
from app.domain.models import AiInteraction, Job
from app.main import create_app
from app.pipelines.exgen import ExgenService
from app.pipelines.flashcards import FlashcardsService
from app.pipelines.quizgen import QuizgenService


@pytest.fixture
def client() -> Iterator[TestClient]:
    gateway = QuizGateway([QUIZ_JSON, QUIZ_JSON, QUIZ_JSON, QUIZ_JSON, QUIZ_JSON])
    tmp = Path(tempfile.mkdtemp(prefix="sa-genlang-"))
    app = create_app(
        Settings(data_dir=tmp, log_level="WARNING"),
        gateway=gateway,
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    with TestClient(app) as test_client:
        yield test_client


def _create_note(client: TestClient, course_id: str) -> str:
    response = client.post(
        "/api/v1/notes",
        json={"title": "Limits", "body_md": "A limit describes approach.", "course_id": course_id},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_generation_rejects_a_foreign_course(
    client: TestClient, owner: Any, db_session: Any
) -> None:
    from app.domain.models import Course, Profile

    foreign = Profile(user_id=owner.id, name="Foreign", is_default=True)
    db_session.add(foreign)
    db_session.flush()
    course = Course(profile_id=foreign.id, title="Foreign course")
    db_session.add(course)
    db_session.commit()
    response = client.post(
        "/api/v1/quiz/generate", json={"course_id": str(course.id)}
    )
    assert response.status_code in (404, 422), response.text
    assert "course not found" in response.text


def test_generation_bodies_reject_invalid_language_values(client: TestClient) -> None:
    course_id = make_course(client)
    note_id = _create_note(client, course_id)
    cases = [
        ("/api/v1/quiz/generate", {"course_id": course_id}),
        (
            "/api/v1/flashcards/generate",
            {"course_id": course_id, "source": "note", "note_id": note_id},
        ),
        ("/api/v1/exercises/generate", {"course_id": course_id}),
        ("/api/v1/notes/compose", {"course_id": course_id}),
        ("/api/v1/materials/compose", {"course_id": course_id, "kind": "study_guide"}),
        ("/api/v1/materials/compose/async", {"course_id": course_id, "kind": "study_guide"}),
    ]
    for path, body in cases:
        for value in ("not a tag!", "zz"):
            response = client.post(path, json={**body, "output_language": value})
            assert response.status_code == 422, (path, value, response.text)


def test_validation_error_does_not_echo_the_invalid_value(client: TestClient) -> None:
    course_id = make_course(client)
    secret = "sk-live-secret-value"
    response = client.post(
        "/api/v1/quiz/generate",
        json={"course_id": course_id, "output_language": secret},
    )
    assert response.status_code == 422, response.text
    assert secret not in response.text
    assert "input" not in response.text


def test_quiz_generation_forwards_request_language(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = make_course(client)
    captured: dict[str, Any] = {}
    original = QuizgenService.generate

    def wrapper(self: QuizgenService, activity: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return original(self, activity, **kwargs)

    monkeypatch.setattr(QuizgenService, "generate", wrapper)
    response = client.post(
        "/api/v1/quiz/generate", json={"course_id": course_id, "output_language": "es"}
    )
    assert response.status_code == 201, response.text
    language = captured.get("language")
    assert language is not None
    assert language.tag == "es"
    assert language.source == "request"


def test_flashcards_generation_forwards_request_language(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = make_course(client)
    note_id = _create_note(client, course_id)
    captured: dict[str, Any] = {}

    def fake_generate(self: FlashcardsService, profile_id: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return [], []

    monkeypatch.setattr(FlashcardsService, "generate", fake_generate)
    response = client.post(
        "/api/v1/flashcards/generate",
        json={
            "course_id": course_id,
            "source": "note",
            "note_id": note_id,
            "output_language": "es",
        },
    )
    assert response.status_code == 201, response.text
    language = captured.get("language")
    assert language is not None
    assert language.tag == "es"


def test_exercise_generation_resolves_request_language(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = make_course(client)
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    captured: dict[str, Any] = {}

    def fake_generate(self: ExgenService, profile_id: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return object(), []

    monkeypatch.setattr(ExgenService, "generate", fake_generate)
    shell = cast(Any, client.app)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(gateway=shell.state.gateway))
    )
    with shell.state.session_factory() as session:
        _run_exgen(
            request,  # type: ignore[arg-type]
            session,
            profile_id,
            course_id=course_id,
            node_id=None,
            topic=None,
            difficulty=None,
            step_count=3,
            context=None,
            language=LanguageSelection.fixed("es", "request"),
        )
    language = captured.get("language")
    assert language is not None
    assert language.tag == "es"


def test_compose_async_records_request_language(client: TestClient) -> None:
    course_id = make_course(client)
    response = client.post(
        "/api/v1/materials/compose/async",
        json={"course_id": course_id, "kind": "study_guide", "output_language": "es"},
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    with cast(Any, client.app).state.session_factory() as session:
        job = session.get(Job, job_id)
        assert job is not None
        payload = job.payload or {}
        assert payload.get("output_language") == "es"
        assert payload.get("output_language_source") == "request"


def test_note_compose_records_language_metadata(client: TestClient) -> None:
    course_id = make_course(client)
    response = client.post(
        "/api/v1/notes/compose",
        json={"course_id": course_id, "output_language": "es"},
    )
    assert response.status_code == 201, response.text
    note_id = response.json()["id"]
    with cast(Any, client.app).state.session_factory() as session:
        row = session.scalars(
            select(AiInteraction).where(
                AiInteraction.context_type == "note_compose",
                AiInteraction.context_id == note_id,
            )
        ).first()
        assert row is not None
        metadata = row.metadata_json or {}
        assert metadata.get("language") == "es"
        assert metadata.get("language_source") == "request"
