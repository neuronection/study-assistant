"""Profile-scoped persona API (plan 87b §9.1, §9.3).

User routes are bound to the active profile from the request dependency:
the server stamps ``user_id`` and ``scope_ref`` and never trusts a
client-supplied scope or owner. A foreign profile's row is a hidden 404.
Turn pinning lives on `/chat/sessions/{id}/persona` (chat.py).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from sqlalchemy.orm import Session

from ..ai.tokenizers import embedding_accounting, token_count
from ..domain.models import AiPersona, AiPersonaVersion, ChatSession
from ..services.platform.personas import (
    PERSONA_AVATAR_THUMBNAIL_EDGE,
    PERSONA_LIST_DEFAULT_LIMIT,
    PERSONA_LIST_MAX_LIMIT,
    PERSONA_TAG_THUMBNAIL_EDGE,
    PersonaError,
    PersonaSnapshot,
    create_persona,
    default_for_user,
    delete_persona,
    duplicate_persona,
    latest_version,
    list_visible_personas,
    persona_draft,
    persona_for_read,
    persona_for_write,
    persona_locales,
    persona_media_enabled,
    persona_skill_defaults,
    persona_tool_catalog,
    persona_tool_rules,
    persona_version_diff,
    persona_versions,
    personas_enabled,
    pointer_version,
    record_persona_audit,
    render_persona_overlay,
    replace_locales,
    review_persona_locale,
    set_user_default,
    system_default_locked,
    thumbnail_data_url,
    tool_registry,
    update_persona,
    validate_persona_save,
    visible_persona,
)
from ..services.platform.profiles import ensure_default_profile
from .deps import get_session
from .persona_schemas import (
    PersonaAvatar,
    PersonaBootstrapOut,
    PersonaCreate,
    PersonaDefaultOut,
    PersonaDefaultPut,
    PersonaDetailOut,
    PersonaDiffOut,
    PersonaDraftOut,
    PersonaDuplicateIn,
    PersonaDuplicateOut,
    PersonaLocaleIn,
    PersonaLocaleOut,
    PersonaOut,
    PersonaPatch,
    PersonaPreviewIn,
    PersonaPreviewOut,
    PersonaSkillDefaultOut,
    PersonaSkillsPut,
    PersonaTag,
    PersonaToolCatalogEntryOut,
    PersonaToolRuleOut,
    PersonaToolsPut,
    PersonaVersionOut,
)

# Defence in depth: the middleware already enforces a session, but every
# read route also declares the dependency so a future mount cannot expose it.
router = APIRouter(
    prefix="/personas",
    tags=["personas"],
    dependencies=[Depends(get_current_user)],
)
defaults_router = APIRouter(
    tags=["personas"],
    dependencies=[Depends(get_current_user)],
)

_CONFLICT_CODES = {
    "duplicate_name",
    "default_locked",
    "persona_unavailable",
    "pending_hitl",
    "diff_changed",
    "no_draft",
    "no_published_version",
    "locale_stale",
}
_FORBIDDEN_CODES = {"not_copyable"}
_NOT_FOUND_CODES = {
    "persona_not_found",
    "version_not_found",
    "default_not_found",
    "locale_not_found",
}


def persona_http_error(error: PersonaError) -> HTTPException:
    if error.code in _FORBIDDEN_CODES:
        status = 403
    elif error.code in _NOT_FOUND_CODES:
        status = 404
    elif error.code in _CONFLICT_CODES:
        status = 409
    else:
        status = 422
    return HTTPException(
        status_code=status,
        detail={"code": error.code, "message": error.message},
    )


def _bind(session: Session) -> tuple[str, str]:
    profile = ensure_default_profile(session)
    return profile.user_id, profile.id


def persona_patch_args(body: PersonaPatch) -> dict[str, Any]:
    """Map a PATCH body to `update_persona` kwargs, preserving avatar/tags semantics."""
    args: dict[str, Any] = {
        "name": body.name,
        "description": body.description,
        "icon": body.icon,
        "accent": body.accent,
        "copyable": body.copyable,
        "prompt_template": body.prompt_template,
        "variables_schema": body.variables_schema,
        "template_engine": body.template_engine,
        "response_language": body.response_language,
        "default_locale": body.default_locale,
        "language_notes": body.language_notes,
        "generation_config": body.generation_config,
        "tool_rules": (
            [rule.model_dump() for rule in body.tools] if body.tools is not None else None
        ),
        "skill_defaults": (
            [entry.model_dump() for entry in body.skills] if body.skills is not None else None
        ),
        "locales": (
            [locale.model_dump() for locale in body.locales] if body.locales is not None else None
        ),
    }
    if "avatar" in body.model_fields_set:
        args["avatar"] = body.avatar.model_dump() if body.avatar is not None else None
    if "tags" in body.model_fields_set:
        arrays = body.tags or []
        args["tags"] = [tag.model_dump() for tag in arrays]
    return args


def _version_out(
    version: AiPersonaVersion | None, *, current_id: str | None
) -> PersonaVersionOut | None:
    if version is None:
        return None
    return PersonaVersionOut(
        id=version.id,
        version=version.version,
        default_locale=version.default_locale,
        prompt_template=version.prompt_template,
        template_engine=version.template_engine,
        variables_schema=dict(version.variables_schema or {}),
        response_language=version.response_language,
        language_notes=version.language_notes,
        generation_config=dict(version.generation_config or {}),
        content_hash=version.content_hash,
        published_at=version.published_at,
        created_at=version.created_at,
        is_current=version.id == current_id,
    )


def _viewer_version(session: Session, persona: AiPersona) -> AiPersonaVersion | None:
    """The version a non-admin caller may see: published pointer only."""
    if persona.scope == "system":
        return pointer_version(session, persona)
    return latest_version(session, persona)


def _working_version(
    session: Session, persona: AiPersona, *, include_drafts: bool
) -> AiPersonaVersion | None:
    pointer = pointer_version(session, persona)
    if not include_drafts:
        return pointer if persona.scope == "system" else latest_version(session, persona)
    draft = persona_draft(session, persona)
    if draft is not None and draft.version_id:
        version = session.get(AiPersonaVersion, draft.version_id)
        if version is not None and version.persona_id == persona.id:
            return version
    if pointer is not None:
        return pointer
    if persona.scope == "system" and persona.status == "draft":
        return latest_version(session, persona)
    return latest_version(session, persona)


def _locale_out(row: Any, *, stale: bool = False) -> PersonaLocaleOut:
    return PersonaLocaleOut(
        id=row.id,
        locale=row.locale,
        revision=row.revision,
        name=row.name,
        description=row.description,
        language_notes=row.language_notes,
        status=row.status,
        source=row.source,
        source_hash=row.source_hash,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        stale=stale,
        content_hash=row.content_hash,
    )


def _media_projection(
    session: Session,
    avatar: Mapping[str, Any] | None,
    tags: Sequence[Mapping[str, Any]],
    *,
    media_variant: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Serialize media, applying the operator kill switch and list thumbnails."""
    if not persona_media_enabled(session):
        return None, []
    projected_avatar: dict[str, Any] | None = None
    if avatar is not None:
        projected_avatar = dict(avatar)
        if projected_avatar.get("data_url") and media_variant == "thumb":
            projected_avatar["data_url"] = thumbnail_data_url(
                str(projected_avatar["data_url"]), PERSONA_AVATAR_THUMBNAIL_EDGE
            )
    projected_tags: list[dict[str, Any]] = []
    for tag in tags:
        clean = dict(tag)
        if clean.get("image_url") and media_variant == "thumb":
            clean["image_url"] = thumbnail_data_url(
                str(clean["image_url"]), PERSONA_TAG_THUMBNAIL_EDGE
            )
        projected_tags.append(clean)
    return projected_avatar, projected_tags


def persona_out(
    session: Session,
    persona: AiPersona,
    *,
    include_drafts: bool = False,
    default_persona_id: str | None = None,
    default_source: str | None = None,
    default_locked: bool = False,
    inherited_default: bool | None = None,
    media_variant: str = "full",
) -> PersonaOut:
    pointer = pointer_version(session, persona)
    latest = _working_version(session, persona, include_drafts=include_drafts)
    draft = persona_draft(session, persona) if include_drafts else None
    identity_source: Any = draft if draft is not None else persona
    current_view = latest if (include_drafts and draft is not None) else pointer
    working_id = persona.current_version_id
    is_default = default_persona_id is not None and persona.id == default_persona_id
    avatar, tags = _media_projection(
        session,
        identity_source.avatar,
        list(identity_source.tags or []),
        media_variant=media_variant,
    )
    draft_out = None
    if draft is not None:
        draft_avatar, draft_tags = _media_projection(
            session,
            draft.avatar,
            list(draft.tags or []),
            media_variant=media_variant,
        )
        draft_out = PersonaDraftOut(
            revision=draft.revision,
            name=draft.name,
            description=draft.description,
            icon=draft.icon,
            accent=draft.accent,
            avatar=PersonaAvatar(**draft_avatar) if draft_avatar else None,
            tags=[PersonaTag(**tag) for tag in draft_tags],
            copyable=draft.copyable,
            version_id=draft.version_id,
            updated_at=draft.updated_at,
        )
    return PersonaOut(
        id=persona.id,
        key=persona.key,
        scope=persona.scope,
        name=identity_source.name,
        description=identity_source.description,
        icon=identity_source.icon,
        accent=identity_source.accent,
        avatar=PersonaAvatar(**avatar) if avatar else None,
        tags=[PersonaTag(**tag) for tag in tags],
        status=persona.status,
        copyable=identity_source.copyable,
        forked_from_id=persona.forked_from_id,
        created_at=persona.created_at,
        updated_at=persona.updated_at,
        current_version=_version_out(current_view, current_id=working_id),
        latest_version=_version_out(latest, current_id=working_id),
        draft=draft_out,
        is_default=is_default,
        inherited_default=(
            inherited_default
            if inherited_default is not None
            else is_default and default_source not in {None, "user"}
        ),
        default_source=default_source if is_default else None,
        default_locked=default_locked,
    )


def _tool_rule_out(session: Session, profile_id: str, rule: Any) -> PersonaToolRuleOut:
    from ..services.platform.personas import persona_tool_runtime_from_profile

    runtime = persona_tool_runtime_from_profile(session, profile_id)
    registry = {entry.tool_key: entry for entry in tool_registry(runtime)}
    entry = registry.get(rule.tool_key)
    return PersonaToolRuleOut(
        tool_key=rule.tool_key,
        mode=rule.mode,
        category=entry.category if entry is not None else "retrieval",
        requires=list(entry.requires) if entry is not None else [],
        available=bool(entry.available) if entry is not None else False,
        selectable=bool(entry.persona_selectable) if entry is not None else False,
        reason=None if entry is not None else "tool_unavailable",
    )


def _skill_default_out(session: Session, entry: Any) -> PersonaSkillDefaultOut:
    from ..services.platform.skills import SkillsError, SkillService

    try:
        skill = SkillService(session).skill(entry.skill_key)
        available = skill.task == "chat"
        reason = None if available else "not_chat_skill"
    except SkillsError:
        available = False
        reason = "skill_unavailable"
    return PersonaSkillDefaultOut(
        skill_key=entry.skill_key,
        skill_version_id=entry.skill_version_id,
        activation=entry.activation,
        variables=dict(entry.variables or {}),
        priority=entry.priority,
        available=available,
        reason=reason,
    )


def persona_detail(
    session: Session,
    persona: AiPersona,
    profile_id: str,
    *,
    include_drafts: bool = False,
    default_persona_id: str | None = None,
    default_source: str | None = None,
    default_locked: bool = False,
    inherited_default: bool | None = None,
    media_variant: str = "full",
) -> PersonaDetailOut:
    versions = persona_versions(session, persona)
    current = _working_version(session, persona, include_drafts=include_drafts)
    if persona.scope == "system" and not include_drafts:
        pointer = pointer_version(session, persona)
        current = pointer
        versions = [pointer] if pointer is not None else []
    current_locales = persona_locales(session, current) if current is not None else []
    current_rules = persona_tool_rules(session, current) if current is not None else []
    current_skills = persona_skill_defaults(session, current) if current is not None else []
    base = persona_out(
        session,
        persona,
        include_drafts=include_drafts,
        default_persona_id=default_persona_id,
        default_source=default_source,
        default_locked=default_locked,
        inherited_default=inherited_default,
        media_variant=media_variant,
    )
    draft = persona_draft(session, persona) if include_drafts else None
    current_id = persona.current_version_id
    version_rows: list[PersonaVersionOut] = []
    for version in versions:
        serialized = _version_out(version, current_id=current_id)
        if serialized is not None:
            version_rows.append(serialized)
    expected_source_hash = None
    if current is not None:
        import hashlib
        import json

        identity = draft if draft is not None else persona
        expected_source_hash = hashlib.sha256(
            json.dumps(
                {
                    "default_locale": current.default_locale,
                    "name": identity.name,
                    "description": identity.description,
                    "language_notes": current.language_notes,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
    return PersonaDetailOut(
        **base.model_dump(),
        versions=version_rows,
        locales=[
            _locale_out(
                row,
                stale=(
                    row.reviewed_at is not None
                    and expected_source_hash is not None
                    and row.source_hash != expected_source_hash
                ),
            )
            for row in current_locales
        ],
        tools=[_tool_rule_out(session, profile_id, rule) for rule in current_rules],
        skills=[_skill_default_out(session, entry) for entry in current_skills],
    )


def _catalog(session: Session, profile_id: str) -> list[PersonaToolCatalogEntryOut]:
    from ..services.platform.personas import persona_tool_runtime_from_profile

    runtime = persona_tool_runtime_from_profile(session, profile_id)
    return [
        PersonaToolCatalogEntryOut(
            tool_key=entry.tool_key,
            category=entry.category,
            requires=list(entry.requires),
            available=entry.available,
            selectable=entry.persona_selectable,
            always_on=entry.always_on,
            default_enabled=entry.default_enabled,
            risk_class=entry.risk_class,
            reason=None if entry.available else "not_configured",
        )
        for entry in persona_tool_catalog(runtime)
    ]


@router.get("/bootstrap", response_model=PersonaBootstrapOut)
def bootstrap(
    session_id: str | None = Query(default=None),
    limit: int = Query(default=PERSONA_LIST_DEFAULT_LIMIT, ge=1, le=PERSONA_LIST_MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> PersonaBootstrapOut:
    user_id, profile_id = _bind(session)
    if not personas_enabled(session):
        return PersonaBootstrapOut(enabled=False)
    personas = list_visible_personas(session, user_id=user_id, profile_id=profile_id)[
        offset : offset + limit
    ]
    default_persona, _row, default_source = default_for_user(
        session, user_id=user_id, profile_id=profile_id
    )
    pinned: AiPersona | None = None
    if session_id is not None:
        chat_session = session.get(ChatSession, session_id)
        if chat_session is not None and chat_session.profile_id == profile_id:
            pinned = (
                visible_persona(
                    session,
                    chat_session.persona_id,
                    user_id=user_id,
                    profile_id=profile_id,
                )
                if chat_session.persona_id
                else None
            )
    catalog = _catalog(session, profile_id)
    default_id = default_persona.id if default_persona is not None else None
    locked = system_default_locked(session)
    # A per-session entitlement preview; without a session the catalog is
    # still selectable and only "configure one" rows are marked unavailable.
    unavailable = [entry for entry in catalog if not entry.available]
    return PersonaBootstrapOut(
        enabled=True,
        personas=[
            persona_out(
                session,
                persona,
                default_persona_id=default_id,
                default_source=default_source,
                default_locked=locked,
                media_variant="thumb",
            )
            for persona in personas
        ],
        default=(
            persona_out(
                session,
                default_persona,
                default_persona_id=default_id,
                default_source=default_source,
                default_locked=locked,
                media_variant="thumb",
            )
            if default_persona is not None
            else None
        ),
        pinned=(
            persona_out(
                session,
                pinned,
                default_persona_id=default_id,
                default_source=default_source,
                default_locked=locked,
                media_variant="thumb",
            )
            if pinned is not None
            else None
        ),
        tool_catalog=catalog,
        unavailable_tools=unavailable,
    )


@router.get("", response_model=list[PersonaOut])
def list_personas(
    limit: int = Query(default=PERSONA_LIST_DEFAULT_LIMIT, ge=1, le=PERSONA_LIST_MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> list[PersonaOut]:
    user_id, profile_id = _bind(session)
    default_persona, _row, _source = default_for_user(
        session, user_id=user_id, profile_id=profile_id
    )
    default_id = default_persona.id if default_persona is not None else None
    locked = system_default_locked(session)
    personas = list_visible_personas(session, user_id=user_id, profile_id=profile_id)
    personas.sort(
        key=lambda row: (
            0 if row.id == default_id else 1,
            row.name.casefold(),
            row.created_at,
        )
    )
    return [
        persona_out(
            session,
            persona,
            default_persona_id=default_id,
            default_source=_source,
            default_locked=locked,
            media_variant="thumb",
        )
        for persona in personas[offset : offset + limit]
    ]


@router.post("", response_model=PersonaDetailOut, status_code=201)
def create_persona_route(
    body: PersonaCreate,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = create_persona(
            session,
            scope="user",
            user_id=user_id,
            profile_id=profile_id,
            actor_id=actor.user_id,
            name=body.name,
            description=body.description,
            icon=body.icon,
            accent=body.accent,
            avatar=body.avatar.model_dump() if body.avatar is not None else None,
            tags=[tag.model_dump() for tag in body.tags],
            copyable=body.copyable,
            prompt_template=body.prompt_template,
            variables_schema=body.variables_schema,
            template_engine=body.template_engine,
            response_language=body.response_language,
            default_locale=body.default_locale,
            language_notes=body.language_notes,
            generation_config=body.generation_config,
            tool_rules=[rule.model_dump() for rule in body.tools],
            skill_defaults=[entry.model_dump() for entry in body.skills],
            locales=[locale.model_dump() for locale in body.locales],
            status=None,
        )
        record_persona_audit(
            session,
            action="persona.create",
            resource=f"{persona.id}:{persona.scope}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, profile_id)


@router.get("/tools", response_model=list[PersonaToolCatalogEntryOut])
def list_persona_tools(session: Session = Depends(get_session)) -> list[PersonaToolCatalogEntryOut]:
    _user_id, profile_id = _bind(session)
    return _catalog(session, profile_id)


@router.get("/{persona_id}", response_model=PersonaDetailOut)
def get_persona(
    persona_id: str,
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
    except PersonaError as error:
        raise persona_http_error(error) from error
    default_persona, _row, source = default_for_user(
        session, user_id=user_id, profile_id=profile_id
    )
    return persona_detail(
        session,
        persona,
        profile_id,
        default_persona_id=default_persona.id if default_persona is not None else None,
        default_source=source,
        default_locked=system_default_locked(session),
    )


@router.patch("/{persona_id}", response_model=PersonaDetailOut)
def patch_persona(
    persona_id: str,
    body: PersonaPatch,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        update_persona(
            session,
            persona,
            actor_id=actor.user_id,
            expected_revision=body.expected_revision,
            **persona_patch_args(body),
        )
        record_persona_audit(
            session,
            action="persona.update",
            resource=f"{persona.id}:{persona.scope}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, profile_id)


@router.delete("/{persona_id}", status_code=204)
def delete_persona_route(
    persona_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        delete_persona(session, persona, actor_id=actor.user_id)
        record_persona_audit(
            session,
            action="persona.delete",
            resource=f"{persona.id}:{persona.scope}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error


@router.post(
    "/{persona_id}/duplicate",
    response_model=PersonaDuplicateOut,
    status_code=201,
)
def duplicate_persona_route(
    persona_id: str,
    body: PersonaDuplicateIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDuplicateOut:
    user_id, profile_id = _bind(session)
    try:
        source = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
        persona, dropped = duplicate_persona(
            session,
            source,
            user_id=user_id,
            profile_id=profile_id,
            actor_id=actor.user_id,
            name=body.name,
        )
        record_persona_audit(
            session,
            action="persona.duplicate",
            resource=f"{persona.id}:{source.id}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    detail = persona_detail(session, persona, profile_id)
    return PersonaDuplicateOut(**detail.model_dump(), dropped_tools=dropped)


@router.get("/{persona_id}/locales", response_model=list[PersonaLocaleOut])
def get_locales(
    persona_id: str,
    session: Session = Depends(get_session),
) -> list[PersonaLocaleOut]:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
    except PersonaError as error:
        raise persona_http_error(error) from error
    version = _viewer_version(session, persona)
    if version is None:
        return []
    return [_locale_out(row) for row in persona_locales(session, version)]


@router.put("/{persona_id}/locales", response_model=list[PersonaLocaleOut])
def put_locales(
    persona_id: str,
    body: list[PersonaLocaleIn],
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[PersonaLocaleOut]:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        replace_locales(
            session,
            persona,
            actor_id=actor.user_id,
            locales=[locale.model_dump() for locale in body],
        )
        record_persona_audit(
            session,
            action="persona.update",
            resource=f"{persona.id}:locales",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    version = _viewer_version(session, persona)
    if version is None:
        return []
    return [_locale_out(row) for row in persona_locales(session, version)]


@router.post("/{persona_id}/locales/{locale}/review", response_model=PersonaLocaleOut)
def review_locale(
    persona_id: str,
    locale: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaLocaleOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        row = review_persona_locale(
            session, persona, locale=locale, actor_id=actor.user_id, admin=False
        )
        record_persona_audit(
            session,
            action="persona.locale.review",
            resource=f"{persona.id}:{locale}:{row.id}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return _locale_out(row)


@router.get("/{persona_id}/versions/{version}/diff", response_model=PersonaDiffOut)
def user_version_diff(
    persona_id: str,
    version: int,
    session: Session = Depends(get_session),
) -> PersonaDiffOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
        rows = persona_versions(session, persona)
        if persona.scope == "system":
            pointer = pointer_version(session, persona)
            rows = [pointer] if pointer is not None else []
        row = next((candidate for candidate in rows if candidate.version == version), None)
        if row is None:
            raise PersonaError("version_not_found", "version not found")
    except PersonaError as error:
        raise persona_http_error(error) from error
    return PersonaDiffOut(**persona_version_diff(session, persona, row))


@router.get("/{persona_id}/tools", response_model=list[PersonaToolRuleOut])
def get_tools(
    persona_id: str,
    session: Session = Depends(get_session),
) -> list[PersonaToolRuleOut]:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
    except PersonaError as error:
        raise persona_http_error(error) from error
    version = _viewer_version(session, persona)
    if version is None:
        return []
    return [
        _tool_rule_out(session, profile_id, rule) for rule in persona_tool_rules(session, version)
    ]


@router.put("/{persona_id}/tools", response_model=PersonaDetailOut)
def put_tools(
    persona_id: str,
    body: PersonaToolsPut,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        update_persona(
            session,
            persona,
            actor_id=actor.user_id,
            tool_rules=[rule.model_dump() for rule in body.rules],
        )
        record_persona_audit(
            session,
            action="persona.update",
            resource=f"{persona.id}:tools",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, profile_id)


@router.get("/{persona_id}/skills", response_model=list[PersonaSkillDefaultOut])
def get_skills(
    persona_id: str,
    session: Session = Depends(get_session),
) -> list[PersonaSkillDefaultOut]:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
    except PersonaError as error:
        raise persona_http_error(error) from error
    version = _viewer_version(session, persona)
    if version is None:
        return []
    return [
        _skill_default_out(session, entry) for entry in persona_skill_defaults(session, version)
    ]


@router.put("/{persona_id}/skills", response_model=PersonaDetailOut)
def put_skills(
    persona_id: str,
    body: PersonaSkillsPut,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        update_persona(
            session,
            persona,
            actor_id=actor.user_id,
            skill_defaults=[entry.model_dump() for entry in body.skills],
        )
        record_persona_audit(
            session,
            action="persona.update",
            resource=f"{persona.id}:skills",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, profile_id)


def preview_persona_version(
    session: Session,
    persona: AiPersona,
    version: AiPersonaVersion,
    body: PersonaPreviewIn,
) -> PersonaPreviewOut:
    prompt = body.prompt_template if body.prompt_template is not None else version.prompt_template
    schema = (
        body.variables_schema
        if body.variables_schema is not None
        else dict(version.variables_schema or {})
    )
    notes = body.language_notes if body.language_notes is not None else version.language_notes
    response_language = (
        body.response_language if body.response_language is not None else version.response_language
    )
    try:
        _engine, schema = validate_persona_save(template=prompt, variables_schema=schema)
    except PersonaError as error:
        return PersonaPreviewOut(
            rendered_persona_layer="",
            token_estimate=0,
            unknown_variables=[],
            error=error.code,
            fallback=False,
        )
    snapshot = PersonaSnapshot(
        enabled=True,
        persona_id=persona.id,
        version_id=version.id,
        version=version.version,
        scope=persona.scope,
        key=persona.key,
        name=persona.name,
        description=persona.description,
        icon=persona.icon,
        accent=persona.accent,
        status=persona.status,
        locale=version.default_locale,
        locale_id=None,
        prompt_template=prompt,
        template_engine=version.template_engine,
        variables_schema=schema,
        language_notes=notes,
        response_language=response_language,
        content_hash=version.content_hash,
        bound_tool_keys=frozenset(),
        dropped_tools=(),
        warnings=(),
        tool_policy_hash="",
        fallback_from=None,
        fallback_to=None,
        variable_snapshot=dict(body.sample),
        fallback_template=None,
    )
    rendered = render_persona_overlay(snapshot, context=dict(body.sample))
    return PersonaPreviewOut(
        rendered_persona_layer=rendered.text,
        token_estimate=token_count(rendered.text, embedding_accounting(session)),
        unknown_variables=[],
        error=rendered.error,
        fallback=rendered.used_fallback,
    )


@router.post("/{persona_id}/preview", response_model=PersonaPreviewOut)
def preview_persona(
    persona_id: str,
    body: PersonaPreviewIn,
    session: Session = Depends(get_session),
) -> PersonaPreviewOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_read(session, persona_id, user_id=user_id, profile_id=profile_id)
    except PersonaError as error:
        raise persona_http_error(error) from error
    version = _viewer_version(session, persona)
    if version is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "version_not_found", "message": "persona has no version"},
        )
    return preview_persona_version(session, persona, version, body)


@defaults_router.get("", response_model=PersonaDefaultOut)
def get_persona_default(session: Session = Depends(get_session)) -> PersonaDefaultOut:
    user_id, profile_id = _bind(session)
    persona, _row, source = default_for_user(session, user_id=user_id, profile_id=profile_id)
    return PersonaDefaultOut(
        scope=source if persona is not None else "none",
        persona_id=persona.id if persona is not None else None,
        locked=system_default_locked(session),
        inherited=persona is not None and source != "user",
    )


@defaults_router.put("", response_model=PersonaDefaultOut)
def put_persona_default(
    body: PersonaDefaultPut,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDefaultOut:
    user_id, profile_id = _bind(session)
    try:
        row = set_user_default(
            session,
            user_id=user_id,
            profile_id=profile_id,
            persona_id=body.persona_id,
            actor_id=actor.user_id,
        )
        record_persona_audit(
            session,
            action="persona.default.set",
            resource=f"{row.persona_id}:user",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return PersonaDefaultOut(
        scope="user",
        persona_id=row.persona_id,
        locked=system_default_locked(session),
        inherited=False,
    )


__all__ = [
    "defaults_router",
    "persona_detail",
    "persona_http_error",
    "persona_out",
    "preview_persona_version",
    "router",
]
