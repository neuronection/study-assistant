"""Persona audit rows: ids only, same transaction, selection/denial/fallback."""

from __future__ import annotations

from uuid import uuid4

import pytest
from persona_helpers import (
    create_persona,
    create_session,
    create_user_profile,
    enable_personas,
    full_runtime,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import AiPersona, AuditEvent
from app.services.platform.personas import (
    PERSONA_FALLBACK_ACTION,
    PERSONA_SELECT_ACTION,
    PERSONA_TOOL_DENIED_ACTION,
    attribution_fields,
    audit_persona_selection,
    record_persona_audit,
    record_persona_tool_denial,
    resolve_turn_persona,
    trace_persona,
)


def test_selection_audit_is_ids_only_and_never_stores_prompt_text(
    db_session: Session,
) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        prompt="TOP SECRET PROMPT TEXT",
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    snapshot = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert snapshot is not None
    audit_persona_selection(
        db_session, snapshot=snapshot, session_id=session.id, actor=user.id
    )
    row = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == PERSONA_SELECT_ACTION)
    ).first()
    assert row is not None
    assert session.id in row.resource
    assert persona.id in row.resource
    assert "SECRET" not in row.resource
    assert "SECRET" not in row.outcome
    assert "SECRET" not in row.action


def test_fallback_audit_names_the_fallback_not_the_prompt(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    session = create_session(db_session, profile_id=profile.id)
    snapshot = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
        override=str(uuid4()),
    )
    assert snapshot is not None
    assert snapshot.fallback_from == "override"
    audit_persona_selection(
        db_session, snapshot=snapshot, session_id=session.id, actor=user.id
    )
    row = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == PERSONA_FALLBACK_ACTION)
    ).first()
    assert row is not None
    assert row.outcome == "system_default"
    assert "override" not in row.resource


def test_tool_denial_audit_has_session_and_key_only(db_session: Session) -> None:
    record_persona_tool_denial(
        db_session, session_id="sess-9", tool_key="CALC", actor="user-1"
    )
    row = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == PERSONA_TOOL_DENIED_ACTION)
    ).first()
    assert row is not None
    assert row.resource == "sess-9:CALC"
    assert row.outcome == "tool_not_available"


def test_injected_audit_failure_rolls_back_the_mutation(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = uuid4().hex[:8]
    persona = AiPersona(
        key=f"audit-{suffix}",
        seed_key=None,
        scope="system",
        user_id=None,
        scope_ref=None,
        name=f"Audit {suffix}",
        name_normalized=f"audit {suffix}",
        description="",
        status="published",
    )
    db_session.add(persona)
    db_session.flush()
    persona_id = persona.id

    def boom() -> None:
        raise RuntimeError("audit sink down")

    monkeypatch.setattr(db_session, "flush", boom)
    with pytest.raises(RuntimeError):
        record_persona_audit(
            db_session,
            action="persona.create",
            resource=persona_id,
            actor="user-1",
        )
    db_session.rollback()
    monkeypatch.undo()
    assert db_session.get(AiPersona, persona_id) is None


def test_admin_mutation_audit_carries_ids_not_prompt_text(client) -> None:
    from app.domain.models import AiPersona

    created = client.post(
        "/api/v1/admin/personas",
        json={
            "name": "Audited instance",
            "prompt_template": "TOP SECRET ADMIN PROMPT",
            "status": "draft",
        },
    )
    assert created.status_code == 201, created.text
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        rows = list(
            session.scalars(
                select(AuditEvent).where(AuditEvent.action == "persona.create")
            )
        )
        persona = session.get(AiPersona, created.json()["id"])
    assert persona is not None
    assert any(persona.id in (row.resource or "") for row in rows)
    assert all("SECRET" not in str(row.resource) for row in rows)
    assert all("SECRET" not in (row.outcome or "") for row in rows)


def test_injected_audit_failure_rolls_back_admin_create(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import personas_admin

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit sink down")

    monkeypatch.setattr(personas_admin, "record_persona_audit", boom)
    with pytest.raises(RuntimeError):
        client.post(
            "/api/v1/admin/personas",
            json={"name": "Rolled back", "prompt_template": "x"},
        )
    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        from app.domain.models import AiPersona

        assert (
            session.scalars(
                select(AiPersona).where(AiPersona.name == "Rolled back")
            ).first()
            is None
        )


def test_attribution_and_trace_payloads_are_ids_and_hashes_only(
    db_session: Session,
) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        prompt="NEVER STORE THIS PROMPT",
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    snapshot = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert snapshot is not None
    fields = attribution_fields(snapshot, prompt_sha="sha-1", skill_version_ids=["s1"])
    trace = trace_persona(snapshot, prompt_sha="sha-1")
    assert fields["persona_id"] == persona.id
    assert fields["prompt_hash"] == "sha-1"
    assert "NEVER" not in str(fields)
    assert "NEVER" not in str(trace)
    assert trace["id"] == persona.id
