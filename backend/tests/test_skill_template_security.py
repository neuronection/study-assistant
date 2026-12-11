"""Restricted skill-template renderer (plan 88a §4.1 / plan 87 §4.6).

A DB-authored template is never executed as Jinja: only allowlisted
``{{variable}}`` substitution is accepted, unknown variables fail at save,
and a stored row that predates the dialect is never returned raw.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.skills import CONTEXT_VARS, SEEDS
from app.domain.models import Skill, SkillVersion, utcnow
from app.services.platform.skills import SkillsError, SkillService

MALICIOUS = [
    "{{ cycler.__init__.__globals__.os.popen('id').read() }}",
    "{{ ''.__class__.__mro__ }}",
    "{{ config.__class__.__init__.__globals__ }}",
    "{% for x in ().__class__.__base__.__subclasses__() %}{{x}}{% endfor %}",
    "{% raw %}{{...}}{% endraw %}",
    "{{ hint_level | upper }}",
]


@pytest.mark.parametrize("template", MALICIOUS)
def test_malicious_corpus_is_rejected(template: str) -> None:
    # Validation is pure: build the service on the app's session in the
    # dedicated API test below; this case pins the renderer contract alone.
    from app.services.platform.skills import SkillService as Service

    class _Session:
        pass

    service = Service(_Session())  # type: ignore[arg-type]
    with pytest.raises(SkillsError):
        service.validate_templates(template, "")


def test_unknown_variable_and_oversized_template_are_rejected() -> None:
    class _Session:
        pass

    service = SkillService(_Session())  # type: ignore[arg-type]
    with pytest.raises(SkillsError, match="unknown template variable"):
        service.validate_templates("Hello {{not_a_real_variable}}", "")
    with pytest.raises(SkillsError, match="size limit"):
        service.validate_templates("x" * 9000, "")


def test_all_code_owned_seeds_validate() -> None:
    class _Session:
        pass

    service = SkillService(_Session())  # type: ignore[arg-type]
    for seed in SEEDS:
        service.validate_templates(seed.system_prompt, seed.user_template)
    assert CONTEXT_VARS


def test_api_rejects_malicious_and_unknown_templates(client: TestClient) -> None:
    for template in (*MALICIOUS, "Hello {{not_a_real_variable}}"):
        response = client.post(
            "/api/v1/skills/tutor.hint/versions",
            json={"scope_type": "system", "system_template": template},
        )
        assert response.status_code == 422, response.text


def test_api_accepts_restricted_variables(client: TestClient) -> None:
    saved = client.post(
        "/api/v1/skills/tutor.hint/versions",
        json={
            "scope_type": "system",
            "system_template": "Use {{hint_level}} with {{step_prompt}}.",
            "user_template": "Level {{hint_level}}",
        },
    )
    assert saved.status_code == 201, saved.text
    body = saved.json()
    assert body["is_active"] is True

    run = client.post(
        "/api/v1/skills/test-run",
        json={"skill_key": "tutor.hint", "context": {"hint_level": "3"}},
    )
    assert run.status_code == 200, run.text
    assert run.json()["system"] == "Use 3 with ."


def test_scan_deactivates_invalid_version_and_reports_restore_map(
    client: TestClient,
) -> None:
    app = client.app
    data_dir = app.state.settings.data_dir  # type: ignore[attr-defined]
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        skill = session.scalars(select(Skill).where(Skill.key == "chat.answer")).one()
        original = session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == "system",
                SkillVersion.is_active.is_(True),
            )
        ).one()
        for stale in session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == "system",
                SkillVersion.is_active.is_(True),
            )
        ):
            stale.is_active = False
        invalid = SkillVersion(
            skill_id=skill.id,
            scope_type="system",
            scope_ref=None,
            version=100,
            system_template="{{ ''.__class__.__mro__ }}",
            user_template="",
            is_active=True,
            created_at=utcnow(),
        )
        session.add(invalid)
        session.commit()

        report = SkillService(session).scan_active_templates()
        session.commit()
        session.refresh(invalid)
        session.refresh(original)
        assert invalid.is_active is False
        assert original.is_active is True
        assert report["restore"][invalid.id] == original.id
        assert report["scanned"] >= 1

    assert (data_dir / "skill-template-scan.json").is_file()


def test_scan_never_promotes_a_system_version_into_a_course_slot(
    client: TestClient,
) -> None:
    app = client.app
    course = client.post("/api/v1/courses", json={"title": "Scan scope course"}).json()
    course_id = str(course["id"])
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        skill = session.scalars(select(Skill).where(Skill.key == "tutor.hint")).one()
        system_active = session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == "system",
                SkillVersion.is_active.is_(True),
            )
        ).all()
        system_ids = {row.id for row in system_active}
        invalid = SkillVersion(
            skill_id=skill.id,
            scope_type="course",
            scope_ref=course_id,
            version=5,
            system_template=MALICIOUS[0],
            user_template="",
            is_active=True,
            created_at=utcnow(),
        )
        session.add(invalid)
        session.commit()

        report = SkillService(session).scan_active_templates()
        session.commit()
        session.refresh(invalid)
        for row in session.scalars(
            select(SkillVersion).where(SkillVersion.id.in_(system_ids))
        ):
            assert row.is_active is True, "a system row must never be changed by a course scan"
        # No same-scope replacement: keep the invalid row active (render
        # quarantines it) rather than zero-activating the course scope.
        assert invalid.is_active is True
        assert report["deactivated"] == []
        assert any(entry["id"] == invalid.id for entry in report["kept_active"])

        # A valid same-scope version is the only thing the scan may activate.
        valid = SkillVersion(
            skill_id=skill.id,
            scope_type="course",
            scope_ref=course_id,
            version=4,
            system_template="Valid course {{hint_level}}",
            user_template="",
            is_active=False,
            created_at=utcnow(),
        )
        session.add(valid)
        session.commit()
        report = SkillService(session).scan_active_templates()
        session.commit()
        session.refresh(invalid)
        session.refresh(valid)
        assert invalid.is_active is False
        assert valid.is_active is True
        assert report["restore"][invalid.id] == valid.id


def test_invalid_stored_row_never_returns_raw_template(client: TestClient) -> None:
    app = client.app
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        skill = session.scalars(select(Skill).where(Skill.key == "tutor.hint")).one()
        # Simulate a pre-renderer row: an active system version with Jinja
        # syntax that must never be executed or returned raw.
        for stale in session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == "system",
                SkillVersion.is_active.is_(True),
            )
        ):
            stale.is_active = False
        session.add(
            SkillVersion(
                skill_id=skill.id,
                scope_type="system",
                scope_ref=None,
                version=99,
                system_template=MALICIOUS[0],
                user_template="",
                is_active=True,
                created_at=utcnow(),
            )
        )
        session.commit()

        system, user = SkillService(session).render(
            session.scalars(
                select(SkillVersion).where(
                    SkillVersion.skill_id == skill.id,
                    SkillVersion.scope_type == "system",
                    SkillVersion.is_active.is_(True),
                )
            ).one(),
            {"hint_level": "2"},
        )
    assert "popen" not in system
    assert "__class__" not in system
    assert "__globals__" not in system
    assert user == ""
    assert "patient math tutor" in system.lower()
