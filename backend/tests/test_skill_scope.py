"""Skill authoring scope matrix and IDOR cases (plan 88a §4.1).

`system` and `course_type` are admin-only; `course` is owner-or-admin and
ownership is resolved from `Course.profile_id → Profile.user_id`, never a
raw client header. Foreign ids answer hidden-404.
"""

from __future__ import annotations

from typing import Any

from conftest import AnonymousTestClient, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.domain.models import Course, Profile, Skill, SkillVersion, User


def plain_client(app: FastAPI, email: str, *, is_admin: bool = False) -> tuple[TestClient, str]:
    cookie, csrf, profile = mint_session(app, email=email, is_admin=is_admin)
    client = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-CSRF-Token": csrf, "X-Profile-Id": profile},
    )
    return client, profile


def course_for(app: FastAPI, profile_id: str, title: str = "Owned course") -> str:
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        course = Course(profile_id=profile_id, title=title)
        session.add(course)
        session.commit()
        return str(course.id)


def system_version(
    client: TestClient, template: str = "System tutor {{hint_level}}"
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/skills/tutor.hint/versions",
        json={"scope_type": "system", "system_template": template},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_non_admin_cannot_write_or_read_instance_scopes(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    admin_version = system_version(client, "Admin base {{hint_level}}")
    plain, plain_profile = plain_client(app, "scope-plain@study.local")

    # save at system/course_type
    for scope in ("system", "course_type"):
        denied = plain.post(
            "/api/v1/skills/tutor.hint/versions",
            json={
                "scope_type": scope,
                "scope_ref": "ignored" if scope == "course_type" else None,
                "system_template": "Nope",
            },
        )
        assert denied.status_code == 403, denied.text

    # read paths: no system/course_type template leaks
    versions = plain.get("/api/v1/skills/tutor.hint/versions")
    assert versions.status_code == 200
    assert all(row["scope_type"] == "course" for row in versions.json())
    assert all(row["id"] != admin_version["id"] for row in versions.json())

    # activation of an instance-scope version
    denied = plain.post(
        f"/api/v1/skills/tutor.hint/versions/{admin_version['id']}/activate"
    )
    assert denied.status_code == 403, denied.text

    # resolution without an owned course exposes no instance-scope metadata
    bare = plain.get("/api/v1/skills/tutor.hint/resolution")
    assert bare.status_code == 200
    assert bare.json() == {"chain": {}, "active": None}

    # admin-only authoring utilities
    assert (
        plain.post("/api/v1/skills/test-run", json={"skill_key": "tutor.hint"}).status_code
        == 403
    )
    assert plain.post("/api/v1/skills/export", json={"keys": ["tutor.hint"]}).status_code == 403
    assert (
        plain.post("/api/v1/skills/packs/import", json={"format": "sa-skills/v1", "skills": []})
        .status_code
        == 403
    )
    assert (
        plain.post(
            "/api/v1/skills/course-types",
            json={"key": "owned", "name": "Owned"},
        ).status_code
        == 403
    )
    assert (
        plain.post("/api/v1/skills/tutor.hint/restore").status_code == 403
    )
    assert plain_profile


def test_course_owner_can_write_own_course_and_foreign_is_hidden(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    owner, owner_profile = plain_client(app, "scope-owner@study.local")
    other, other_profile = plain_client(app, "scope-other@study.local")
    own_course = course_for(app, owner_profile)
    other_course = course_for(app, other_profile)

    saved = owner.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "course",
            "scope_ref": own_course,
            "system_template": "Own course {{hint_level}}",
        },
    )
    assert saved.status_code == 201, saved.text
    version = saved.json()
    assert version["scope_type"] == "course"
    assert version["scope_ref"] == own_course

    # foreign course write is a hidden-404
    denied = owner.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "course",
            "scope_ref": other_course,
            "system_template": "Foreign",
        },
    )
    assert denied.status_code == 404, denied.text

    # foreign course activation is hidden-404 (version belongs to it)
    other_version = other.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "course",
            "scope_ref": other_course,
            "system_template": "Other {{hint_level}}",
        },
    ).json()
    hidden = owner.post(
        f"/api/v1/skills/tutor.hint/versions/{other_version['id']}/activate"
    )
    assert hidden.status_code == 404, hidden.text

    # read paths hide the foreign course template
    owner_versions = owner.get("/api/v1/skills/tutor.hint/versions").json()
    assert {row["scope_ref"] for row in owner_versions} == {own_course}

    # diff also hides it
    denied_diff = owner.post(
        f"/api/v1/skills/tutor.hint/diff/{version['id']}/{other_version['id']}"
    )
    assert denied_diff.status_code == 404, denied_diff.text

    # resolution on a foreign course is hidden-404
    assert (
        owner.get(
            "/api/v1/skills/tutor.hint/resolution", params={"course_id": other_course}
        ).status_code
        == 404
    )
    owned_resolution = owner.get(
        "/api/v1/skills/tutor.hint/resolution", params={"course_id": own_course}
    )
    assert owned_resolution.status_code == 200
    assert set(owned_resolution.json()["chain"]) == {"course"}
    assert owned_resolution.json()["chain"]["course"].startswith("v")

    # admin may manage either course
    admin_saved = client.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "course",
            "scope_ref": other_course,
            "system_template": "Admin on someone else's course",
        },
    )
    assert admin_saved.status_code == 201, admin_saved.text


def test_multi_profile_owner_owns_course_on_second_profile(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    user_client, default_profile = plain_client(app, "scope-multi@study.local")
    factory = app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        user = session.scalars(select(User).where(User.email == "scope-multi@study.local")).one()
        second = Profile(user_id=user.id, name="Second", is_default=False)
        session.add(second)
        session.commit()
        second_profile = str(second.id)
    assert second_profile != default_profile
    course_id = course_for(app, second_profile, "Second-profile course")

    saved = user_client.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "course",
            "scope_ref": course_id,
            "system_template": "Second profile {{hint_level}}",
        },
    )
    assert saved.status_code == 201, saved.text
    resolution = user_client.get(
        "/api/v1/skills/tutor.hint/resolution", params={"course_id": course_id}
    )
    assert resolution.status_code == 200


def test_activate_target_version_must_belong_to_the_skill(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    tutor_version = system_version(client)
    # A version id from tutor.hint routed under another skill key is 404.
    response = client.post(
        f"/api/v1/skills/chat.answer/versions/{tutor_version['id']}/activate"
    )
    assert response.status_code == 404, response.text
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        chat = session.scalars(select(Skill).where(Skill.key == "chat.answer")).one()
        version = session.get(SkillVersion, tutor_version["id"])
        assert version is not None and version.skill_id != chat.id
