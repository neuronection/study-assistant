"""Skill-change audit rows (plan 88a §4.4 / task 6).

Save, activate, restore, course-type changes and pack import append an
`audit_events` row in the mutation transaction.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.domain.models import AuditEvent


def actions(app: FastAPI) -> set[str]:
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        return {row.action for row in session.scalars(select(AuditEvent))}


def test_skill_changes_are_audited(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    saved = client.post(
        "/api/v1/skills/tutor.hint/versions",
        json={"scope_type": "system", "system_template": "Audited {{hint_level}}"},
    )
    assert saved.status_code == 201, saved.text
    version = saved.json()

    versions = client.get("/api/v1/skills/tutor.hint/versions").json()
    first_id = min(versions, key=lambda row: row["version"])["id"]
    activated = client.post(f"/api/v1/skills/tutor.hint/versions/{first_id}/activate")
    assert activated.status_code == 200, activated.text

    restored = client.post("/api/v1/skills/tutor.hint/restore")
    assert restored.status_code == 200, restored.text

    created = client.post(
        "/api/v1/skills/course-types",
        json={"key": "audited", "name": "Audited type"},
    )
    assert created.status_code == 201, created.text
    patched = client.patch(
        f"/api/v1/skills/course-types/{created.json()['id']}",
        json={"key": "audited", "name": "Renamed type"},
    )
    assert patched.status_code == 200, patched.text

    pack = {
        "format": "sa-skills/v1",
        "skills": [
            {
                "task": "tutor",
                "key": "audit.imported",
                "name": "Imported skill",
                "description": None,
                "is_system": False,
                "versions": [
                    {
                        "version": 1,
                        "system_template": "Imported {{hint_level}}",
                        "user_template": "",
                        "params": None,
                        "contract": None,
                        "is_active": True,
                    }
                ],
            }
        ],
    }
    imported = client.post(
        "/api/v1/skills/packs/import", params={"dry_run": "false"}, json=pack
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] == ["audit.imported"]

    found = actions(app)
    assert {
        "skill.version_save",
        "skill.version_activate",
        "skill.restore",
        "skill.course_type_create",
        "skill.course_type_update",
        "skill.pack_import",
    } <= found
    assert version["id"]


def test_audit_row_is_written_in_the_same_commit(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        before = len(session.scalars(select(AuditEvent)).all())
    saved = client.post(
        "/api/v1/skills/chat.answer/versions",
        json={"scope_type": "system", "system_template": "Commit audit {{user_question}}"},
    )
    assert saved.status_code == 201, saved.text
    with app.state.session_factory() as session:  # type: ignore[attr-defined]
        after = len(session.scalars(select(AuditEvent)).all())
        rows = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "skill.version_save")
        ).all()
    assert after == before + 1
    assert rows and rows[-1].resource.startswith("chat.answer:")
