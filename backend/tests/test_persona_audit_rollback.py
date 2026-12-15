"""Audit-failure rollback coverage for every persona admin mutation."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from persona_helpers import enable_personas
from sqlalchemy import select

from app.domain.models import (
    AiPersona,
    AiPersonaDefault,
    AiPersonaDraft,
    AiPersonaLocale,
    AuditEvent,
)


def _enable(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    with app.state.session_factory() as session:
        enable_personas(session)


def _published(client: TestClient, name: str) -> str:
    api = "/api/v1/admin/personas"
    created = client.post(api, json={"name": name, "prompt_template": "v1"})
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    diff = client.get(f"{api}/{persona_id}/versions/1/diff").json()
    published = client.post(
        f"{api}/{persona_id}/publish",
        json={"change_note": "v1", "confirm_diff_hash": diff["diff_hash"]},
    )
    assert published.status_code == 200, published.text
    return str(persona_id)


def test_every_persona_admin_mutation_rolls_back_when_audit_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable(client)
    api = "/api/v1/admin/personas"
    from app.api import personas_admin

    pid = _published(client, "Rollback target")
    patched = client.patch(
        f"{api}/{pid}",
        json={
            "prompt_template": "v2 draft",
            "locales": [{"locale": "de", "name": "Entwurf"}],
        },
    )
    assert patched.status_code == 200, patched.text
    second = _published(client, "Rollback default")
    diff = client.get(f"{api}/{pid}/versions/2/diff").json()

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit sink down")

    calls: list[tuple[str, str, dict[str, object] | list[dict[str, str]] | None]] = [
        ("patch", f"{api}/{pid}", {"description": "changed"}),
        ("put", f"{api}/{pid}/locales", [{"locale": "de", "name": "Changed"}]),
        ("post", f"{api}/{pid}/locales/de/review", None),
        (
            "post",
            f"{api}/{pid}/publish",
            {"change_note": "v2", "confirm_diff_hash": diff["diff_hash"]},
        ),
        ("post", f"{api}/{pid}/versions/1/restore", None),
        ("post", f"{api}/{pid}/draft/discard", None),
        ("post", f"{api}/{pid}/draft", None),
        ("post", f"{api}/{pid}/archive", None),
        ("post", f"{api}/{pid}/duplicate", {"name": "Rolled back copy"}),
        ("put", f"{api}/default?scope=system", {"persona_id": second}),
        ("put", f"{api}/default/lock", {"locked": True}),
        ("delete", f"{api}/{pid}", None),
    ]
    with monkeypatch.context() as scoped:
        scoped.setattr(personas_admin, "record_persona_audit", boom)
        for method, path, body in calls:
            kwargs: dict[str, object] = {}
            if body is not None:
                kwargs["json"] = body
            with pytest.raises(RuntimeError, match="audit sink down"):
                getattr(client, method)(path, **kwargs)

    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        persona = session.get(AiPersona, pid)
        assert persona is not None
        assert persona.deleted_at is None
        assert persona.status == "published"
        assert persona.description == ""
        assert persona.current_version_id is not None
        draft = session.scalars(
            select(AiPersonaDraft).where(AiPersonaDraft.persona_id == pid)
        ).first()
        assert draft is not None
        assert draft.revision == 1
        versions = session.scalars(select(AiPersona).where(AiPersona.key == "study-tutor")).all()
        assert versions
        locales = session.scalars(
            select(AiPersonaLocale).where(AiPersonaLocale.locale == "de")
        ).all()
        assert [row.name for row in locales] == ["Entwurf"]
        assert locales[0].reviewed_at is None
        rolled_back = session.scalars(
            select(AiPersona).where(AiPersona.name == "Rolled back copy")
        ).first()
        assert rolled_back is None
        default_row = session.scalars(
            select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
        ).first()
        assert default_row is None or default_row.persona_id != second
        assert default_row is None or default_row.locked is False
        audits = session.scalars(
            select(AuditEvent).where(AuditEvent.action.like("persona.%"))
        ).all()
        # Only the successful setup actions (create/publish/patch) wrote rows.
        assert len(audits) >= 4
