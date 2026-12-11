"""Shared persona fixtures for the plan 87b T2 test suites."""

from __future__ import annotations

import unicodedata
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session

from app.domain.models import (
    AiPersona,
    AiPersonaLocale,
    AiPersonaToolRule,
    AiPersonaVersion,
    ChatSession,
    InstanceSetting,
    Profile,
    User,
)
from app.services.platform.personas import ToolRuntime


def create_user_profile(
    db: Session,
    *,
    email: str | None = None,
    display_name: str = "Test Learner",
) -> tuple[User, Profile]:
    suffix = uuid4().hex[:12]
    user = User(
        email=email or f"persona-{suffix}@test.local",
        password_hash=None,
        full_name=display_name,
    )
    db.add(user)
    db.flush()
    profile = Profile(user_id=user.id, name=f"Profile {suffix}", is_default=True)
    db.add(profile)
    db.commit()
    return user, profile


def enable_personas(db: Session, enabled: bool = True) -> None:
    row = db.get(InstanceSetting, "ai.personas_enabled")
    value = "true" if enabled else "false"
    if row is None:
        db.add(InstanceSetting(key="ai.personas_enabled", value=value))
    else:
        row.value = value
    db.commit()


def _normalize(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).strip().casefold().split())


def create_persona(
    db: Session,
    *,
    scope: str = "system",
    user_id: str | None = None,
    profile_id: str | None = None,
    key: str | None = None,
    name: str | None = None,
    description: str = "",
    status: str = "published",
    prompt: str = "",
    response_language: str = "auto",
    language_notes: str = "",
    variables_schema: dict[str, Any] | None = None,
    template_engine: str = "restricted",
    version: int = 1,
    rules: tuple[tuple[str, str], ...] = (),
    locales: tuple[dict[str, Any], ...] = (),
    set_current: bool = True,
) -> tuple[AiPersona, AiPersonaVersion]:
    suffix = uuid4().hex[:8]
    key = key or f"persona-{suffix}"
    name = name or f"Persona {suffix}"
    persona = AiPersona(
        key=key,
        seed_key=None,
        scope=scope,
        user_id=user_id,
        scope_ref=profile_id if scope == "user" else None,
        name=name,
        name_normalized=_normalize(name),
        description=description,
        status=status,
    )
    db.add(persona)
    db.flush()
    version_row = add_persona_version(
        db,
        persona,
        version=version,
        prompt=prompt,
        response_language=response_language,
        language_notes=language_notes,
        variables_schema=variables_schema,
        template_engine=template_engine,
        rules=rules,
        locales=locales,
    )
    if set_current:
        persona.current_version_id = version_row.id
    db.commit()
    return persona, version_row


def add_persona_version(
    db: Session,
    persona: AiPersona,
    *,
    version: int,
    prompt: str = "",
    response_language: str = "auto",
    language_notes: str = "",
    variables_schema: dict[str, Any] | None = None,
    template_engine: str = "restricted",
    rules: tuple[tuple[str, str], ...] = (),
    locales: tuple[dict[str, Any], ...] = (),
    current: bool = False,
) -> AiPersonaVersion:
    row = AiPersonaVersion(
        persona_id=persona.id,
        version=version,
        default_locale="en",
        prompt_template=prompt,
        template_engine=template_engine,
        variables_schema=variables_schema or {},
        response_language=response_language,
        language_notes=language_notes,
        generation_config={},
        content_hash=f"hash-{persona.id}-{version}",
        published_at=datetime.now(UTC),
    )
    db.add(row)
    db.flush()
    for tool_key, mode in rules:
        db.add(AiPersonaToolRule(version_id=row.id, tool_key=tool_key, mode=mode))
    for locale in locales:
        db.add(
            AiPersonaLocale(
                version_id=row.id,
                locale=str(locale["locale"]),
                name=str(locale.get("name", persona.name)),
                description=str(locale.get("description", "")),
                language_notes=str(locale.get("language_notes", "")),
                status=str(locale.get("status", "published")),
                source="authored",
                source_hash="locale-source-hash",
                content_hash=f"locale-hash-{uuid4().hex[:8]}",
            )
        )
    db.flush()
    if current:
        persona.current_version_id = row.id
        db.flush()
    return row


def create_session(
    db: Session,
    *,
    profile_id: str,
    persona_id: str | None = None,
    persona_locale: str | None = None,
    course_id: str | None = None,
    quizme: bool = False,
) -> ChatSession:
    row = ChatSession(
        profile_id=profile_id,
        persona_id=persona_id,
        persona_locale=persona_locale,
        course_id=course_id,
        quizme=quizme,
        title="Persona test chat",
    )
    db.add(row)
    db.commit()
    return row


def full_runtime() -> ToolRuntime:
    return ToolRuntime(
        has_course=True,
        has_registry=True,
        has_search=True,
        has_discovery=True,
        quizme=True,
    )


def full_tool_keys() -> frozenset[str]:
    from app.ai.mcp_resources import RESOURCE_TOOLS
    from app.ai.tools import CHAT_TOOL_CATALOG, QUIZ_TOOL

    return frozenset(
        {str(tool["name"]) for tool in CHAT_TOOL_CATALOG}
        | {str(tool["keyword"]) for tool in RESOURCE_TOOLS}
        | {str(QUIZ_TOOL["name"])}
    )
