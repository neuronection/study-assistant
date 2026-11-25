from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ai.language import effective_selection, resolve_output_language
from app.core.vocab import LanguagePolicy
from app.pipelines.quizgen import QuizgenService


def test_course_language_precedence() -> None:
    inherited = resolve_output_language(None, course_value=None, profile_value="en")
    assert inherited.tag == "en"
    assert inherited.source == "profile"

    course = resolve_output_language(None, course_value="es", profile_value="en")
    assert course.tag == "es"
    assert course.source == "course"

    request = resolve_output_language("de", course_value="es", profile_value="en")
    assert request.tag == "de"
    assert request.source == "request"
    assert request.tag != "es"

    forced_auto = resolve_output_language("auto", course_value="es", profile_value="en")
    assert forced_auto.mode is LanguagePolicy.CONTENT_FIRST
    assert forced_auto.source == "request"


def test_course_auto_short_circuits_the_profile() -> None:
    selection = resolve_output_language(None, course_value="auto", profile_value="es")
    assert selection.mode is LanguagePolicy.CONTENT_FIRST
    assert selection.tag is None
    assert selection.source == "course"


def test_unknown_stored_course_language_falls_back_to_the_profile() -> None:
    selection = resolve_output_language(None, course_value="zz", profile_value="es")
    assert selection.tag == "es"
    assert selection.source == "profile"


def test_course_fixed_tag_survives_content_first_tasks() -> None:
    selection = resolve_output_language(None, course_value="es", profile_value="en")
    effective = effective_selection("description", selection)
    assert effective.tag == "es"


def test_course_language_patch_validates_and_normalizes(client: TestClient) -> None:
    course = client.post("/api/v1/courses", json={"title": "Language course"}).json()
    patched = client.patch(f"/api/v1/courses/{course['id']}", json={"language": "es"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["language"] == "es"

    for value in ("zz", "not a tag", "ar"):
        response = client.patch(
            f"/api/v1/courses/{course['id']}", json={"language": value}
        )
        assert response.status_code == 422, (value, response.text)

    cleared = client.patch(f"/api/v1/courses/{course['id']}", json={"language": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["language"] is None


def test_quiz_generation_uses_the_course_override(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course = client.post("/api/v1/courses", json={"title": "Course override"}).json()
    patched = client.patch(f"/api/v1/courses/{course['id']}", json={"language": "es"})
    assert patched.status_code == 200, patched.text

    captured: dict[str, Any] = {}

    def fake_generate(self: QuizgenService, activity: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return [], []

    monkeypatch.setattr(QuizgenService, "generate", fake_generate)
    response = client.post("/api/v1/quiz/generate", json={"course_id": course["id"]})
    assert response.status_code == 201, response.text
    language = captured["language"]
    assert language.tag == "es"
    assert language.source == "course"

    explicit = client.post(
        "/api/v1/quiz/generate",
        json={"course_id": course["id"], "output_language": "de"},
    )
    assert explicit.status_code == 201, explicit.text
    assert captured["language"].tag == "de"
    assert captured["language"].source == "request"
