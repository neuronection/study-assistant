"""Cross-profile read isolation (plan 81 E, ADR-201).

Every user-data table is profile-scoped by FK or a documented derivation.
This is the request-boundary proof: a second profile sees none of the first
profile's courses, notes, materials, exercises, plan items, chat history or
trash — list endpoints are filtered and direct reads are 404.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.domain.models import (
    Activity,
    Answer,
    Attempt,
    Course,
    CourseType,
    ErrorPattern,
    Question,
)
from app.services.mcp import service as mcp_service
from app.services.mcp.service import ResourceError


def _second_profile(client: TestClient) -> dict[str, str]:
    created = client.post("/api/v1/profiles", json={"name": "Other learner"})
    assert created.status_code == 201, created.text
    return {"X-Profile-Id": str(created.json()["id"])}


def _ids(payload: object) -> set[str]:
    entries = payload.get("items", []) if isinstance(payload, dict) else payload
    assert isinstance(entries, list)
    return {str(entry["id"]) for entry in entries if isinstance(entry, dict) and "id" in entry}


def test_second_profile_cannot_read_first_profiles_data(client: TestClient) -> None:
    course = client.post("/api/v1/courses", json={"title": "Private calculus"})
    assert course.status_code == 201, course.text
    course_id = str(course.json()["id"])
    root_id = str(client.get(f"/api/v1/courses/{course_id}/tree").json()[0]["id"])

    note = client.post(
        "/api/v1/notes",
        json={"title": "Private note", "course_id": course_id, "node_id": root_id},
    )
    assert note.status_code == 201, note.text
    note_id = str(note.json()["id"])

    exercise = client.post(
        "/api/v1/exercises",
        json={
            "title": "Private exercise",
            "course_id": course_id,
            "steps": [{"prompt_md": "Differentiate $x^2$"}],
        },
    )
    assert exercise.status_code == 201, exercise.text
    exercise_id = str(exercise.json()["id"])

    plan = client.post(
        f"/api/v1/courses/{course_id}/plan",
        json={"title": "Private plan item", "due_date": "2026-12-01"},
    )
    assert plan.status_code == 201, plan.text

    material = client.post(
        "/api/v1/materials",
        params={"course_id": course_id},
        files={"file": ("private.txt", b"private material", "text/plain")},
    )
    assert material.status_code == 200, material.text
    material_id = str(material.json()["material"]["id"])

    chat = client.post("/api/v1/chat/sessions", json={"course_id": course_id})
    assert chat.status_code == 201, chat.text
    chat_id = str(chat.json()["id"])

    other = _second_profile(client)

    assert _ids(client.get("/api/v1/courses", headers=other).json()) == set()
    assert client.get(f"/api/v1/courses/{course_id}", headers=other).status_code == 404
    assert client.get(f"/api/v1/courses/{course_id}/tree", headers=other).status_code == 404
    assert client.get(f"/api/v1/courses/{course_id}/plan", headers=other).json() == []

    assert _ids(client.get("/api/v1/notes", headers=other).json()) == set()
    assert client.get(f"/api/v1/notes/{note_id}", headers=other).status_code == 404

    assert client.get(f"/api/v1/materials/{material_id}", headers=other).status_code == 404
    assert _ids(client.get("/api/v1/materials", headers=other).json()) == set()

    assert client.get(f"/api/v1/exercises/{exercise_id}", headers=other).status_code == 404
    assert _ids(client.get("/api/v1/exercises", headers=other).json()) == set()

    assert _ids(client.get("/api/v1/chat/sessions", headers=other).json()) == set()
    assert client.get(f"/api/v1/chat/sessions/{chat_id}/messages", headers=other).status_code == 404

    assert client.get("/api/v1/deleted-items", headers=other).json() == []
    assert _ids(client.get("/api/v1/plan/upcoming?days=400", headers=other).json()) == set()

    assert course_id in _ids(client.get("/api/v1/courses").json())
    assert note_id in _ids(client.get("/api/v1/notes").json())


def test_two_profile_mcp_service_never_leaks_answers_notes_patterns_or_context(
    client: TestClient,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    first_profile = str(client.get("/api/v1/profiles").json()[0]["id"])
    second = client.post("/api/v1/profiles", json={"name": "MCP other learner"})
    assert second.status_code == 201
    second_profile = str(second.json()["id"])
    second_headers = {"X-Profile-Id": second_profile}

    course_a = client.post("/api/v1/courses", json={"title": "Profile A course"})
    assert course_a.status_code == 201
    course_a_id = str(course_a.json()["id"])
    root_a = str(client.get(f"/api/v1/courses/{course_a_id}/tree").json()[0]["id"])
    note_a = client.post(
        "/api/v1/notes",
        json={"title": "Profile A secret note", "course_id": course_a_id, "node_id": root_a},
    )
    assert note_a.status_code == 201

    course_b = client.post(
        "/api/v1/courses", json={"title": "Profile B course"}, headers=second_headers
    )
    assert course_b.status_code == 201
    course_b_id = str(course_b.json()["id"])
    root_b = str(
        client.get(f"/api/v1/courses/{course_b_id}/tree", headers=second_headers).json()[0]["id"]
    )

    with app.state.session_factory() as session:
        shared_type = CourseType(key="mcp-leak-shared", name="Shared type")
        other_type = CourseType(key="mcp-leak-other", name="Other type")
        session.add_all([shared_type, other_type])
        session.flush()
        course_a_row = session.get(Course, course_a_id)
        course_b_row = session.get(Course, course_b_id)
        assert course_a_row is not None and course_b_row is not None
        course_a_row.course_type_id = shared_type.id
        course_b_row.course_type_id = shared_type.id
        session.add_all(
            [
                ErrorPattern(
                    key="mcp-sys-shared",
                    course_type_id=shared_type.id,
                    name="System shared",
                    description="system pattern for the shared type",
                    is_system=True,
                    is_active=True,
                ),
                ErrorPattern(
                    key="mcp-sys-other",
                    course_type_id=other_type.id,
                    name="System other",
                    description="system pattern for another type",
                    is_system=True,
                    is_active=True,
                ),
                ErrorPattern(
                    key="mcp-user-leak",
                    course_type_id=shared_type.id,
                    name="Profile A discovered",
                    description="user-discovered pattern must never cross profiles",
                    is_system=False,
                    is_active=True,
                ),
            ]
        )
        activity = Activity(
            profile_id=first_profile,
            course_id=course_a_id,
            node_id=root_a,
            type="quiz",
            title="Profile A quiz",
        )
        session.add(activity)
        session.flush()
        question = Question(
            activity_id=activity.id,
            type="single",
            stem=[{"type": "text", "md": "Profile A question"}],
            options=[{"type": "text", "md": "A"}],
            answer={"index": 0},
        )
        session.add(question)
        session.flush()
        attempt = Attempt(activity_id=activity.id, mode="practice")
        session.add(attempt)
        session.flush()
        session.add(
            Answer(
                attempt_id=attempt.id,
                question_id=question.id,
                correct=False,
                error_tags=["profile-a-tag"],
            )
        )
        session.commit()

    with app.state.session_factory() as session:
        # Profile B sees only its own course and cannot address A's node/course.
        listed_b = mcp_service.list_courses(session, second_profile)
        assert [entry["id"] for entry in listed_b["courses"]] == [course_b_id]
        with pytest.raises(ResourceError):
            mcp_service.get_node_notes(session, root_a, second_profile)
        with pytest.raises(ResourceError):
            mcp_service.get_node_context(session, root_a, second_profile)
        with pytest.raises(ResourceError):
            mcp_service.get_course_mistakes(session, course_a_id, second_profile)

        mistakes_b = mcp_service.get_course_mistakes(session, course_b_id, second_profile)
        assert mistakes_b["recent_wrong_answer_count"] == 0
        assert mistakes_b["recent_wrong"] == []
        assert mistakes_b["top_error_tags"] == []
        patterns_b = {row["key"] for row in mistakes_b["discovered_patterns"]}
        assert "mcp-user-leak" not in patterns_b
        assert "mcp-sys-other" not in patterns_b
        assert patterns_b == {"mcp-sys-shared"}

        mistakes_a = mcp_service.get_course_mistakes(session, course_a_id, first_profile)
        assert mistakes_a["top_error_tags"] == [("profile-a-tag", 1)]
        # Even the owner's profile never receives a global user-discovered
        # row in H0: only system patterns matching the course type.
        assert {row["key"] for row in mistakes_a["discovered_patterns"]} == {"mcp-sys-shared"}
        notes_b = mcp_service.get_node_notes(session, root_b, second_profile)
        assert notes_b["notes"] == []
