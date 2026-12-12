"""Persona resolution, composition and version/locale fallback (plan 87b T2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from persona_helpers import (
    add_persona_version,
    create_persona,
    create_session,
    create_user_profile,
    enable_personas,
    full_runtime,
    full_tool_keys,
)
from sqlalchemy.orm import Session

from app.ai.mcp_resources import build_resource_tool_doc
from app.ai.tools import CHAT_TOOL_DOC
from app.services.platform.chat.service import ChatService
from app.services.platform.personas import (
    FULL_TOOL_DOC_VERSION,
    PERSONA_TOOL_SUBSET_DOC_VERSION,
    compose_system_base,
    persona_language,
    render_persona_overlay,
    resolve_turn_persona,
    tool_surface,
)


def _service() -> ChatService:
    return object.__new__(ChatService)


def _user_message() -> Any:
    return SimpleNamespace(blocks=[{"md": "Explain limits"}], mentions=None)


def test_flag_off_returns_none_and_composition_is_byte_identical(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    session = create_session(db_session, profile_id=profile.id)
    assert (
        resolve_turn_persona(
            db_session,
            chat_session=session,
            user_id=user.id,
            profile_id=profile.id,
            runtime=full_runtime(),
        )
        is None
    )

    service = _service()
    baseline = service._build_messages(
        [],
        _user_message(),
        "",
        "",
        None,
        "BASE",
        native_tools=False,
    )
    with_full_bound = service._build_messages(
        [],
        _user_message(),
        "",
        "",
        None,
        "BASE",
        native_tools=False,
        bound_tool_keys=full_tool_keys(),
    )
    assert baseline[0].content == with_full_bound[0].content

    native_baseline = service._build_messages(
        [], _user_message(), "", "", None, "BASE", native_tools=True
    )
    native_full = service._build_messages(
        [],
        _user_message(),
        "",
        "",
        None,
        "BASE",
        native_tools=True,
        bound_tool_keys=full_tool_keys(),
    )
    assert native_baseline[0].content == native_full[0].content


def test_default_chain_user_then_system_then_builtin(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    session = create_session(db_session, profile_id=profile.id)

    system = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert system is not None
    assert system.key == "study-tutor"
    assert system.scope == "system"

    user_persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        name="My tutor",
        prompt="Be brief.",
    )
    from app.domain.models import AiPersonaDefault

    db_session.add(
        AiPersonaDefault(
            scope="user",
            user_id=user.id,
            scope_ref=profile.id,
            persona_id=user_persona.id,
        )
    )
    db_session.commit()
    chosen = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert chosen is not None
    assert chosen.persona_id == user_persona.id

    user_persona.status = "archived"
    db_session.commit()
    fallback = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert fallback is not None
    assert fallback.key == "study-tutor"


def test_other_profile_never_sees_a_private_persona(db_session: Session) -> None:
    user_a, profile_a = create_user_profile(db_session, email="a@test.local")
    _, profile_b = create_user_profile(db_session, email="b@test.local")
    enable_personas(db_session)
    private, _ = create_persona(
        db_session,
        scope="user",
        user_id=user_a.id,
        profile_id=profile_a.id,
        name="Private A",
        prompt="Private overlay.",
    )
    from app.domain.models import AiPersonaDefault

    db_session.add(
        AiPersonaDefault(
            scope="user",
            user_id=user_a.id,
            scope_ref=profile_a.id,
            persona_id=private.id,
        )
    )
    db_session.commit()
    session = create_session(db_session, profile_id=profile_b.id)
    resolved = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user_a.id,
        profile_id=profile_b.id,
        runtime=full_runtime(),
    )
    assert resolved is not None
    assert resolved.persona_id != private.id
    assert resolved.key == "study-tutor"


def test_archived_pinned_persona_continues_but_new_chat_skips_it(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        name="Pinned",
        prompt="Old persona.",
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    persona.status = "archived"
    db_session.commit()
    pinned = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert pinned is not None
    assert pinned.persona_id == persona.id

    new_session = create_session(db_session, profile_id=profile.id)
    default = resolve_turn_persona(
        db_session,
        chat_session=new_session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert default is not None
    assert default.key == "study-tutor"


def test_tombstoned_pinned_persona_blocks_the_turn(db_session: Session) -> None:
    from app.services.platform.personas import PersonaUnavailable

    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        name="Deleted",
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


def test_missing_pointer_falls_to_same_persona_latest_version(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        prompt="v1",
        set_current=False,
    )
    add_persona_version(db_session, persona, version=2, prompt="v2")
    db_session.commit()
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    snapshot = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert snapshot is not None
    assert snapshot.version == 2
    assert snapshot.fallback_from == "version_missing"
    assert snapshot.fallback_to == "v2"


def test_render_failure_uses_same_persona_last_good_only(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        prompt="Old overlay",
        variables_schema={},
    )
    broken = add_persona_version(
        db_session,
        persona,
        version=2,
        prompt="{{ unknown_variable }}",
        variables_schema={},
    )
    persona.current_version_id = broken.id
    db_session.commit()
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    snapshot = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert snapshot is not None
    result = render_persona_overlay(snapshot)
    assert result.used_fallback is True
    assert result.text == "Old overlay"
    assert result.error == "unknown_variable"


def test_locale_metadata_falls_back_to_source_text(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        name="Canonical",
        prompt="Hello",
        locales=(
            {
                "locale": "fr",
                "name": "Tuteur",
                "description": "Tuteur patient",
                "language_notes": "Réponds en français.",
            },
        ),
    )
    session = create_session(
        db_session,
        profile_id=profile.id,
        persona_id=persona.id,
        persona_locale="fr",
    )
    localized = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert localized is not None
    assert localized.name == "Tuteur"
    assert localized.locale == "fr"
    assert localized.locale_id is not None

    session.persona_locale = "de"
    db_session.commit()
    source = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert source is not None
    assert source.name == "Canonical"
    assert source.locale == "de"
    assert source.locale_id is None


def test_composition_order_and_full_surface_identity() -> None:
    assert (
        compose_system_base(
            "BASE",
            overlay="OVERLAY",
            always_skill_texts=("SKILL",),
        )
        == "BASE\n\nOVERLAY\n\nSKILL"
    )
    full = tool_surface(full_tool_keys())
    assert full.subset is False
    assert full.doc_version == FULL_TOOL_DOC_VERSION
    assert full.tool_doc == CHAT_TOOL_DOC
    assert full.resource_doc == build_resource_tool_doc()


def test_subset_surface_generates_capability_text() -> None:
    subset = tool_surface(frozenset({"CALC"}))
    assert subset.subset is True
    assert subset.doc_version == PERSONA_TOOL_SUBSET_DOC_VERSION
    assert "CALC" in subset.tool_doc
    assert "READ" not in subset.tool_doc
    assert "NODE_OVERVIEW" not in subset.resource_doc


def test_persona_language_only_applies_when_auto(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        response_language="es",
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
    assert persona_language(None, snapshot).tag == "es"
    assert persona_language(None, None).mode.value == "content_first"


def test_policy_hash_is_stable_and_rule_sensitive(db_session: Session) -> None:
    user, profile = create_user_profile(db_session)
    enable_personas(db_session)
    persona, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
    )
    session = create_session(db_session, profile_id=profile.id, persona_id=persona.id)
    first = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    second = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert first is not None and second is not None
    assert first.tool_policy_hash == second.tool_policy_hash

    persona2, _ = create_persona(
        db_session,
        scope="user",
        user_id=user.id,
        profile_id=profile.id,
        rules=(("CALC", "deny"),),
    )
    session.persona_id = persona2.id
    db_session.commit()
    restricted = resolve_turn_persona(
        db_session,
        chat_session=session,
        user_id=user.id,
        profile_id=profile.id,
        runtime=full_runtime(),
    )
    assert restricted is not None
    assert restricted.tool_policy_hash != first.tool_policy_hash
    assert "CALC" not in restricted.bound_tool_keys
