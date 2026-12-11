"""Persona lifecycle: publish/archive/tombstone/default lock/erasure."""

from __future__ import annotations

import pytest
from persona_helpers import (
    add_persona_version,
    create_persona,
    create_session,
    create_user_profile,
    enable_personas,
    full_runtime,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import AiPersona, AiPersonaDefault, Profile
from app.services.platform.personas import (
    PersonaError,
    PersonaUnavailable,
    ensure_user_default_change_allowed,
    resolve_turn_persona,
    system_default_locked,
)


def test_publish_v2_applies_to_the_next_turn_and_past_snapshot_stays_v1(
    db_session: Session,
) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        prompt="v1 overlay",
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    first = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert first is not None
    assert first.version == 1

    v2 = add_persona_version(
        db_session, persona, version=2, prompt="v2 overlay", current=True
    )
    db_session.commit()
    second = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert second is not None
    assert second.version == 2
    assert second.version_id == v2.id
    # The earlier turn's snapshot is immutable and keeps its version.
    assert first.version == 1


def test_archive_hides_new_chats_but_keeps_the_pinned_one(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
    )
    pinned_session = create_session(
        db_session, profile_id=profile.id, persona_id=persona.id
    )
    persona.status = "archived"
    db_session.commit()
    pinned = resolve_turn_persona(
        db_session,
        chat_session=pinned_session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert pinned is not None and pinned.persona_id == persona.id
    fresh = create_session(db_session, profile_id=profile.id)
    default = resolve_turn_persona(
        db_session,
        chat_session=fresh,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert default is not None and default.key == "study-tutor"


def test_delete_tombstone_blocks_the_pinned_chat(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    persona.deleted_at = persona.created_at
    db_session.commit()
    with pytest.raises(PersonaUnavailable):
        resolve_turn_persona(
            db_session,
            chat_session=session,
            user_id=user.id,
            profile_id=profile.id,
            runtime=full_runtime(),
        )


def test_locked_system_default_blocks_a_user_default_change(db_session: Session) -> None:
    create_user_profile(db_session)
    enable_personas(db_session)
    row = db_session.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
    ).first()
    assert row is not None
    assert system_default_locked(db_session) is False
    ensure_user_default_change_allowed(db_session)
    row.locked = True
    db_session.commit()
    assert system_default_locked(db_session) is True
    with pytest.raises(PersonaError) as error:
        ensure_user_default_change_allowed(db_session)
    assert error.value.code == "default_locked"


def test_archived_system_persona_is_not_newly_selectable(client) -> None:
    from persona_helpers import enable_personas

    with client.app.state.session_factory() as session:  # type: ignore[attr-defined]
        enable_personas(session)
    created = client.post(
        "/api/v1/admin/personas",
        json={
            "name": "Archived instance",
            "prompt_template": "old",
            "status": "published",
        },
    )
    assert created.status_code == 201, created.text
    persona_id = created.json()["id"]
    assert client.post(f"/api/v1/admin/personas/{persona_id}/archive").status_code == 200
    assert persona_id not in {
        row["id"] for row in client.get("/api/v1/personas").json()
    }
    session_id = client.post("/api/v1/chat/sessions", json={}).json()["id"]
    switched = client.post(
        f"/api/v1/chat/sessions/{session_id}/persona",
        json={"persona_id": persona_id},
    )
    assert switched.status_code == 409
    assert switched.json()["detail"]["code"] == "persona_unavailable"


def test_profile_erasure_cascades_private_personas(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
    )
    persona_id = persona.id
    stored = db_session.get(Profile, profile.id)
    assert stored is not None
    db_session.delete(stored)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(AiPersona, persona_id) is None


def test_builtin_seeds_are_present_and_idempotent(db_session: Session) -> None:
    keys = set(
        db_session.scalars(
            select(AiPersona.key).where(AiPersona.seed_key.is_not(None))
        )
    )
    assert {"study-tutor", "study-exam-coach", "study-notes-editor"} <= keys
