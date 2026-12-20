"""Profile-scoped persona API (plan 87b §9.1, §9.3).

User routes are bound to the active profile from the request dependency:
the server stamps ``user_id`` and ``scope_ref`` and never trusts a
client-supplied scope or owner. A foreign profile's row is a hidden 404.
Turn pinning lives on `/chat/sessions/{id}/persona` (chat.py).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from sqlalchemy.orm import Session

from ..ai.tokenizers import embedding_accounting, token_count
from ..domain.models import AiPersona, AiPersonaVersion, ChatSession
from ..services.platform.persona_localize import (
    PERSONA_LOCALIZE_RATE_LIMIT,
    PERSONA_LOCALIZE_RATE_WINDOW_SECONDS,
    PersonaLocalizeError,
    SlidingWindowLimiter,
    localize_audit_resource,
    localize_availability,
    localize_persona_metadata,
)
from ..services.platform.persona_media import (
    cleanup_uploaded_persona_blobs,
    persona_media_asset_payload,
    reclaim_persona_assets,
    resolve_persona_media_asset,
    upload_persona_media,
)
from ..services.platform.personas import (
    PERSONA_AVATAR_THUMBNAIL_EDGE,
    PERSONA_LIST_DEFAULT_LIMIT,
    PERSONA_LIST_MAX_LIMIT,
    PERSONA_MEDIA_UPLOAD_MAX_BYTES,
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
    persona_media_asset_ids,
    persona_media_asset_url,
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
from ..storage.object_storage import ObjectNotFound, StorageError
from .deps import get_session, storage_http_exception
from .me_profile import AvatarUploadLimiter
from .persona_schemas import (
    PersonaAvatarOut,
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
    PersonaLocalizationOut,
    PersonaLocalizeIn,
    PersonaLocalizeOut,
    PersonaMediaAssetRead,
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
    elif error.code == "unsupported_media_type":
        status = 415
    elif error.code == "payload_too_large":
        status = 413
    elif error.code == "media_upload_disabled":
        status = 503
    else:
        status = 422
    return HTTPException(
        status_code=status,
        detail={"code": error.code, "message": error.message},
    )


PERSONA_MEDIA_UPLOADS_PER_MINUTE = 10
_PERSONA_MEDIA_RATE_WINDOW_SECONDS = 60.0


def _media_limiter(request: Request) -> AvatarUploadLimiter:
    limiter = getattr(request.app.state, "persona_media_upload_limiter", None)
    if limiter is None:
        limiter = AvatarUploadLimiter(
            PERSONA_MEDIA_UPLOADS_PER_MINUTE,
            _PERSONA_MEDIA_RATE_WINDOW_SECONDS,
        )
        request.app.state.persona_media_upload_limiter = limiter
    return limiter


def limit_persona_media_uploads(
    request: Request,
    user: Principal = Depends(get_current_user),
) -> Principal:
    if not _media_limiter(request).allow(user.user_id):
        raise HTTPException(
            status_code=429,
            detail={
                "code": "media_upload_rate_limited",
                "message": "too many persona media uploads; try again in a minute",
            },
            headers={"Retry-After": "60"},
        )
    return user


_LOCALIZE_CONFLICT_CODES = {"localize_disabled", "localize_unassigned", "localize_in_progress"}
_LOCALIZE_RATE_CODES = {"localize_rate_limited", "localize_budget_exceeded"}


def persona_localize_http_error(error: PersonaLocalizeError) -> HTTPException:
    if error.code in _LOCALIZE_CONFLICT_CODES:
        status = 409
    elif error.code in _LOCALIZE_RATE_CODES:
        status = 429
    elif error.code == "localize_provider_error":
        status = 502
    else:
        status = 422
    headers = {"Retry-After": "60"} if error.code == "localize_rate_limited" else None
    return HTTPException(
        status_code=status,
        detail={"code": error.code, "message": error.message},
        headers=headers,
    )


def _localize_limiter(request: Request) -> SlidingWindowLimiter:
    limiter = getattr(request.app.state, "persona_localize_limiter", None)
    if limiter is None:
        limiter = SlidingWindowLimiter(
            PERSONA_LOCALIZE_RATE_LIMIT,
            PERSONA_LOCALIZE_RATE_WINDOW_SECONDS,
        )
        request.app.state.persona_localize_limiter = limiter
    return limiter


def run_persona_localize(
    *,
    request: Request,
    session: Session,
    actor: Principal,
    body: PersonaLocalizeIn,
    owner_user_id: str | None,
) -> PersonaLocalizeOut:
    """Shared user/admin localize flow: availability, rate, audit, typed errors.

    User persona localization passes the account id (personal override may
    apply); admin/system persona localization passes ``None`` so it resolves
    the system layer only and personal overrides can never affect system
    persona metadata.
    """
    request_id = uuid4().hex
    target_locales = list(body.target_locales)
    persona_id = body.persona_id
    try:
        available, reason = localize_availability(session, owner_user_id=owner_user_id)
        if not available:
            code = "localize_disabled" if reason == "disabled" else "localize_unassigned"
            raise PersonaLocalizeError(
                code,
                "AI persona localization is disabled by the administrator"
                if reason == "disabled"
                else "no model is assigned to the persona localization task",
            )
        if not _localize_limiter(request).allow(actor.user_id):
            raise PersonaLocalizeError(
                "localize_rate_limited",
                "too many persona localization requests; try again in a minute",
            )
        result = localize_persona_metadata(
            session,
            request.app.state.gateway,
            actor_id=actor.user_id,
            owner_user_id=owner_user_id,
            request_id=request_id,
            source_locale=body.source_locale,
            source=body.source.model_dump(),
            target_locales=target_locales,
        )
    except PersonaLocalizeError as error:
        record_persona_audit(
            session,
            action="persona.localize",
            resource=localize_audit_resource(
                request_id=request_id,
                source_locale=body.source_locale,
                target_locales=target_locales,
                persona_id=persona_id,
            ),
            outcome=error.code,
            actor=actor.user_id,
        )
        session.commit()
        raise persona_localize_http_error(error) from error
    record_persona_audit(
        session,
        action="persona.localize",
        resource=localize_audit_resource(
            request_id=request_id,
            source_locale=body.source_locale,
            target_locales=target_locales,
            persona_id=persona_id,
            model_label=result.model_label,
        ),
        outcome="ok",
        actor=actor.user_id,
    )
    session.commit()
    return PersonaLocalizeOut(
        localizations=[
            PersonaLocalizationOut(
                locale=item["locale"],
                name=item["name"],
                description=item["description"],
                language_notes=item["language_notes"],
                source="machine",
            )
            for item in result.localizations
        ]
    )


def _persona_media_candidates(session: Session, persona: AiPersona) -> set[str]:
    candidates = persona_media_asset_ids(persona)
    draft = persona_draft(session, persona)
    if draft is not None:
        candidates |= persona_media_asset_ids(draft)
    return candidates


def _reclaim_removed_media(
    request: Request,
    session: Session,
    persona: AiPersona,
    candidates: set[str],
) -> None:
    if not candidates:
        return
    owner_user_id = persona.user_id if persona.scope == "user" else None
    reclaim_persona_assets(
        session,
        request.app.state.blobs,
        candidates,
        owner_user_id=owner_user_id,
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
    thumb = media_variant == "thumb"
    projected_avatar: dict[str, Any] | None = None
    if avatar is not None:
        projected_avatar = dict(avatar)
        asset_id = projected_avatar.get("asset_id")
        if isinstance(asset_id, str) and asset_id:
            projected_avatar = {
                "asset_id": asset_id,
                "url": persona_media_asset_url(asset_id, thumb=thumb),
            }
        elif projected_avatar.get("data_url") and thumb:
            projected_avatar["data_url"] = thumbnail_data_url(
                str(projected_avatar["data_url"]), PERSONA_AVATAR_THUMBNAIL_EDGE
            )
    projected_tags: list[dict[str, Any]] = []
    for tag in tags:
        clean = dict(tag)
        asset_id = clean.get("asset_id")
        if isinstance(asset_id, str) and asset_id:
            projected: dict[str, Any] = {"label": str(clean.get("label", ""))}
            icon = clean.get("icon")
            if isinstance(icon, str) and icon:
                projected["icon"] = icon
            projected["asset_id"] = asset_id
            projected["url"] = persona_media_asset_url(asset_id, thumb=thumb)
            projected_tags.append(projected)
            continue
        if clean.get("image_url") and thumb:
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
            avatar=PersonaAvatarOut(**draft_avatar) if draft_avatar is not None else None,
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
        avatar=PersonaAvatarOut(**avatar) if avatar is not None else None,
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
        return PersonaBootstrapOut(
            enabled=False,
            localize_available=False,
            localize_disabled_reason="disabled",
        )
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
    localize_available, localize_disabled_reason = localize_availability(
        session, owner_user_id=user_id
    )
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
        localize_available=localize_available,
        localize_disabled_reason=localize_disabled_reason,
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


def _reclaim_failed_upload_blobs(
    request: Request,
    blob_shas: Sequence[str],
    asset_row_ids: Sequence[str] = (),
) -> None:
    if not blob_shas and not asset_row_ids:
        return
    try:
        with request.app.state.session_factory() as session:
            cleanup_uploaded_persona_blobs(
                session,
                request.app.state.blobs,
                blob_shas,
                asset_row_ids=asset_row_ids,
            )
    except Exception:
        # The upload already failed; cleanup is best-effort and must not mask
        # the original error.
        pass


@router.post("/media", response_model=PersonaMediaAssetRead, status_code=201)
async def upload_persona_media_route(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Query(..., description="Media kind: avatar or tag"),
    user: Principal = Depends(limit_persona_media_uploads),
    session: Session = Depends(get_session),
) -> PersonaMediaAssetRead:
    user_id, profile_id = _bind(session)
    data = await file.read(PERSONA_MEDIA_UPLOAD_MAX_BYTES + 1)
    created_blobs: list[str] = []
    created_asset_rows: list[str] = []
    try:
        row = upload_persona_media(
            session,
            request.app.state.blobs,
            owner_user_id=user_id,
            owner_profile_id=profile_id,
            kind=kind,
            data=data,
            created_blobs=created_blobs,
            created_asset_rows=created_asset_rows,
        )
        record_persona_audit(
            session,
            action="persona.media.upload",
            resource=f"{row.asset_id}:{row.kind}",
            actor=user.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        _reclaim_failed_upload_blobs(request, created_blobs, created_asset_rows)
        raise persona_http_error(error) from error
    except StorageError as error:
        session.rollback()
        _reclaim_failed_upload_blobs(request, created_blobs, created_asset_rows)
        raise storage_http_exception(error) from error
    except BaseException:
        session.rollback()
        _reclaim_failed_upload_blobs(request, created_blobs, created_asset_rows)
        raise
    return PersonaMediaAssetRead(**persona_media_asset_payload(row))


def _serve_persona_media(
    request: Request,
    session: Session,
    *,
    asset_id: str,
    user_id: str,
    thumb: bool,
    is_admin: bool = False,
) -> Response:
    try:
        row = resolve_persona_media_asset(
            session,
            user_id=user_id,
            asset_id=asset_id,
            thumb=thumb,
            is_admin=is_admin,
        )
    except PersonaError as error:
        raise HTTPException(
            status_code=404,
            detail={"code": error.code, "message": error.message},
        ) from error
    blob_sha = row.thumb_blob_sha if thumb else row.blob_sha
    etag = f'"{blob_sha}"'
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "ETag": etag,
        "Cache-Control": "private, max-age=31536000, immutable",
        "Vary": "Cookie",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    iterator = request.app.state.blobs.stream(blob_sha)
    try:
        first = next(iterator)
    except StopIteration:
        first = b""
    except ObjectNotFound as error:
        raise HTTPException(status_code=404, detail="media asset content missing") from error
    except StorageError as error:
        raise storage_http_exception(error) from error

    def body() -> Iterator[bytes]:
        if first:
            yield first
        yield from iterator

    return StreamingResponse(
        body(),
        media_type=row.content_type,
        headers=headers,
    )


@router.get("/media/{asset_id}/thumb")
def get_persona_media_thumb(
    asset_id: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    return _serve_persona_media(
        request,
        session,
        asset_id=asset_id,
        user_id=user.user_id,
        thumb=True,
        is_admin=bool(user.is_admin),
    )


@router.get("/media/{asset_id}")
def get_persona_media(
    asset_id: str,
    request: Request,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    return _serve_persona_media(
        request,
        session,
        asset_id=asset_id,
        user_id=user.user_id,
        thumb=False,
        is_admin=bool(user.is_admin),
    )


@router.get("/tools", response_model=list[PersonaToolCatalogEntryOut])
def list_persona_tools(session: Session = Depends(get_session)) -> list[PersonaToolCatalogEntryOut]:
    _user_id, profile_id = _bind(session)
    return _catalog(session, profile_id)


@router.post("/localize", response_model=PersonaLocalizeOut)
def localize_persona_route(
    body: PersonaLocalizeIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaLocalizeOut:
    user_id, profile_id = _bind(session)
    if body.persona_id is not None:
        try:
            persona_for_read(
                session,
                body.persona_id,
                user_id=user_id,
                profile_id=profile_id,
            )
        except PersonaError as error:
            raise persona_http_error(error) from error
    return run_persona_localize(
        request=request,
        session=session,
        actor=actor,
        body=body,
        owner_user_id=str(actor.user_id),
    )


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
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        removed_media = _persona_media_candidates(session, persona)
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
    _reclaim_removed_media(request, session, persona, removed_media)
    return persona_detail(session, persona, profile_id)


@router.delete("/{persona_id}", status_code=204)
def delete_persona_route(
    persona_id: str,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    user_id, profile_id = _bind(session)
    try:
        persona = persona_for_write(session, persona_id, user_id=user_id, profile_id=profile_id)
        removed_media = _persona_media_candidates(session, persona)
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
    _reclaim_removed_media(request, session, persona, removed_media)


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
