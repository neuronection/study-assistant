"""Persona response-language default and the second-system-message placement."""

from __future__ import annotations

from typing import Any

from persona_helpers import (
    create_persona,
    create_session,
    create_user_profile,
    enable_personas,
    full_runtime,
)
from sqlalchemy.orm import Session

from app.ai.language import LanguageSelection, apply_language, effective_selection
from app.ai.types import Message
from app.services.platform.personas import (
    persona_language,
    prompt_hash,
    render_persona_overlay,
    resolve_turn_persona,
)


def _messages() -> list[Message]:
    return [
        Message(role="system", content="stable base"),
        Message(role="user", content="Explain limits"),
    ]


def _persona_snapshot(
    db: Session,
    *,
    user_id: str,
    profile_id: str,
    response_language: str = "auto",
    language_notes: str = "",
) -> Any:
    persona, _ = create_persona(
        db,
        scope="user",
        user_id=user_id,
        profile_id=profile_id,
        prompt="Persona overlay",
        response_language=response_language,
        language_notes=language_notes,
    )
    session = create_session(db, profile_id=profile_id, persona_id=persona.id)
    return resolve_turn_persona(
        db,
        chat_session=session,
        user_id=user_id,
        profile_id=profile_id,
        runtime=full_runtime(),
    )


def test_persona_default_only_applies_when_the_turn_is_auto(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    snapshot = _persona_snapshot(
        db_session, user_id=user.id, profile_id=profile.id, response_language="es"
    )
    assert snapshot is not None
    assert persona_language(None, snapshot).tag == "es"
    assert persona_language(LanguageSelection.auto("content"), snapshot).tag == "es"
    # An explicit course/request selection wins over the persona default.
    assert persona_language(LanguageSelection.fixed("fr", "course"), snapshot).tag == "fr"
    assert persona_language(LanguageSelection.fixed("de", "request"), snapshot).tag == "de"
    # Profile fixed is content-first for chat (existing behavior), so the
    # persona default is the next seed.
    profile_fixed = LanguageSelection.fixed("it", "profile")
    assert persona_language(profile_fixed, snapshot).tag == "es"


def test_directive_stays_the_second_system_message(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    snapshot = _persona_snapshot(
        db_session, user_id=user.id, profile_id=profile.id, response_language="es"
    )
    assert snapshot is not None
    selection = persona_language(None, snapshot)
    applied = apply_language(_messages(), task="chat", language=selection)
    assert len(applied) == 3
    assert applied[0].content == "stable base"
    assert applied[1].role == "system"
    assert "Spanish (es)" in str(applied[1].content)
    assert applied[2].role == "user"
    assert sum(message.role == "system" for message in applied) == 2


def test_no_persona_is_byte_identical_to_the_existing_language_layer() -> None:
    selection = persona_language(None, None)
    assert selection == effective_selection("chat", None)
    assert apply_language(_messages(), task="chat", language=selection) == apply_language(
        _messages(), task="chat"
    )


def test_unsupported_stored_tag_falls_back_to_auto_with_a_warning(
    db_session: Session,
) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    snapshot = _persona_snapshot(
        db_session, user_id=user.id, profile_id=profile.id, response_language="ar"
    )
    assert snapshot is not None
    assert snapshot.response_language is None
    assert "response_language_invalid" in snapshot.warnings
    assert snapshot.fallback_from == "response_language_invalid"
    assert persona_language(None, snapshot).tag is None


def test_language_notes_are_a_hint_not_a_replacement_directive(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    snapshot = _persona_snapshot(
        db_session,
        user_id=user.id,
        profile_id=profile.id,
        response_language="el",
        language_notes="Prefer Greek examples.",
    )
    assert snapshot is not None
    rendered = render_persona_overlay(snapshot)
    assert "Prefer Greek examples." in rendered.text
    selection = persona_language(None, snapshot)
    applied = apply_language(_messages(), task="chat", language=selection)
    assert "Greek (el)" in str(applied[1].content)


def test_prompt_hash_covers_the_language_directive(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    snapshot = _persona_snapshot(
        db_session, user_id=user.id, profile_id=profile.id, response_language="es"
    )
    assert snapshot is not None
    without = prompt_hash(_messages())
    with_directive = prompt_hash(
        apply_language(_messages(), task="chat", language=persona_language(None, snapshot))
    )
    assert without != with_directive
    assert with_directive == prompt_hash(
        apply_language(_messages(), task="chat", language=persona_language(None, snapshot))
    )
