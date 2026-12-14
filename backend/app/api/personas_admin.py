"""Instance persona admin API (plan 87b §9.2).

Every route is gated by ``Depends(require_admin)``. Reads and writes are
limited to ``scope='system'``: a user-scope id is a hidden 404, so an admin
can never inspect a profile's private rows. Every mutation writes its audit
row in the same transaction; an injected audit failure rolls the mutation
back with the session.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from nx_auth.principal import Principal
from nx_auth.stepup import StepUpAction, require_step_up
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..domain.models import AiPersonaDefault
from ..services.platform.personas import (
    PersonaError,
    archive_persona,
    create_persona,
    list_system_personas,
    move_persona_to_draft,
    persona_for_read,
    persona_for_write,
    persona_version_diff,
    persona_versions,
    publish_persona,
    record_persona_audit,
    restore_persona_version,
    set_system_default,
    set_system_default_locked,
    system_default_locked,
    update_persona,
)
from ..services.platform.profiles import ensure_default_profile
from .deps import get_session, require_admin
from .persona_schemas import (
    AdminPersonaPublishIn,
    PersonaCreate,
    PersonaDefaultLockPut,
    PersonaDefaultOut,
    PersonaDefaultPut,
    PersonaDetailOut,
    PersonaDiffOut,
    PersonaPatch,
    PersonaVersionOut,
)
from .personas import persona_detail, persona_http_error

router = APIRouter(prefix="/admin/personas", tags=["personas-admin"])
defaults_router = APIRouter(tags=["personas-admin"])


_persona_admin_step_up = require_step_up(StepUpAction.PERSONA_ADMIN)


def _require_persona_admin_proof(request: Request, actor: Principal) -> None:
    """Demand a fresh PERSONA_ADMIN proof after authz/scope resolution.

    `require_admin` runs first (all routes below), and the caller resolves
    the system-scoped row first, so a non-admin or a user-scope/foreign id
    answers with the ordinary refusal/404 before any challenge.
    """
    _persona_admin_step_up(request=request, principal=actor)


def _version_out(version: object, current_id: str | None) -> PersonaVersionOut:
    from .personas import _version_out as _serialize_version

    serialized = _serialize_version(version, current_id=current_id)  # type: ignore[arg-type]
    if serialized is None:  # pragma: no cover - callers pass a real row
        raise HTTPException(status_code=404, detail="version not found")
    return serialized


def _profile_id(session: Session) -> str:
    return ensure_default_profile(session).id


@router.get("", response_model=list[PersonaDetailOut])
def admin_list_personas(
    status: str | None = Query(default=None),
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[PersonaDetailOut]:
    del actor
    try:
        personas = list_system_personas(session, status=status)
    except PersonaError as error:
        raise persona_http_error(error) from error
    profile_id = _profile_id(session)
    return [
        persona_detail(session, persona, profile_id, include_drafts=True) for persona in personas
    ]


@router.post("", response_model=PersonaDetailOut, status_code=201)
def admin_create_persona(
    body: PersonaCreate,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    _require_persona_admin_proof(request, actor)
    try:
        persona = create_persona(
            session,
            scope="system",
            user_id=None,
            profile_id=None,
            actor_id=actor.user_id,
            name=body.name,
            description=body.description,
            icon=body.icon,
            accent=body.accent,
            copyable=body.copyable,
            prompt_template=body.prompt_template,
            variables_schema=body.variables_schema,
            template_engine=body.template_engine,
            response_language=body.response_language,
            language_notes=body.language_notes,
            generation_config=body.generation_config,
            tool_rules=[rule.model_dump() for rule in body.tools],
            skill_defaults=[entry.model_dump() for entry in body.skills],
            locales=[locale.model_dump() for locale in body.locales],
            # Creation never publishes: `status` is ignored so going live
            # always goes through the diff-confirming publish route below.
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
    return persona_detail(session, persona, _profile_id(session), include_drafts=True)


@router.get("/{persona_id}", response_model=PersonaDetailOut)
def admin_get_persona(
    persona_id: str,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    del actor
    try:
        persona = persona_for_read(session, persona_id, user_id="", profile_id="", admin=True)
    except PersonaError as error:
        raise persona_http_error(error) from error
    return persona_detail(session, persona, _profile_id(session), include_drafts=True)


@router.patch("/{persona_id}", response_model=PersonaDetailOut)
def admin_patch_persona(
    persona_id: str,
    body: PersonaPatch,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    try:
        persona = persona_for_write(session, persona_id, user_id="", profile_id="", admin=True)
        _require_persona_admin_proof(request, actor)
        update_persona(
            session,
            persona,
            actor_id=actor.user_id,
            name=body.name,
            description=body.description,
            icon=body.icon,
            accent=body.accent,
            copyable=body.copyable,
            prompt_template=body.prompt_template,
            variables_schema=body.variables_schema,
            template_engine=body.template_engine,
            response_language=body.response_language,
            language_notes=body.language_notes,
            generation_config=body.generation_config,
            tool_rules=(
                [rule.model_dump() for rule in body.tools] if body.tools is not None else None
            ),
            skill_defaults=(
                [entry.model_dump() for entry in body.skills] if body.skills is not None else None
            ),
            locales=(
                [locale.model_dump() for locale in body.locales]
                if body.locales is not None
                else None
            ),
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
    return persona_detail(session, persona, _profile_id(session), include_drafts=True)


@router.post("/{persona_id}/publish", response_model=PersonaVersionOut)
def admin_publish_persona(
    persona_id: str,
    body: AdminPersonaPublishIn,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaVersionOut:
    try:
        persona = persona_for_write(session, persona_id, user_id="", profile_id="", admin=True)
        _require_persona_admin_proof(request, actor)
        version = publish_persona(
            session,
            persona,
            actor_id=actor.user_id,
            confirm_diff_hash=body.confirm_diff_hash,
        )
        record_persona_audit(
            session,
            action="persona.publish",
            resource=f"{persona.id}:v{version.version}:{version.content_hash}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return _version_out(version, persona.current_version_id)


@router.post("/{persona_id}/archive", response_model=PersonaDetailOut)
def admin_archive_persona(
    persona_id: str,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    try:
        persona = persona_for_write(session, persona_id, user_id="", profile_id="", admin=True)
        _require_persona_admin_proof(request, actor)
        archive_persona(session, persona, actor_id=actor.user_id)
        record_persona_audit(
            session,
            action="persona.archive",
            resource=f"{persona.id}:{persona.scope}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, _profile_id(session), include_drafts=True)


@router.post("/{persona_id}/draft", response_model=PersonaDetailOut)
def admin_move_persona_to_draft(
    persona_id: str,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDetailOut:
    """Move a published or archived instance persona back to draft.

    Semantics: a new immutable draft version is copied from the current
    published pointer; the pointer is cleared and the status becomes
    ``draft``. New conversations can no longer select it, while existing
    conversations keep using their last published version. No historical
    version, locale, tool rule or skill row is mutated. The action is audited
    as ``persona.draft`` in the same transaction.
    """
    try:
        persona = persona_for_write(session, persona_id, user_id="", profile_id="", admin=True)
        _require_persona_admin_proof(request, actor)
        version = move_persona_to_draft(session, persona, actor_id=actor.user_id)
        record_persona_audit(
            session,
            action="persona.draft",
            resource=f"{persona.id}:v{version.version}:{version.content_hash}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return persona_detail(session, persona, _profile_id(session), include_drafts=True)


@router.get("/{persona_id}/versions", response_model=list[PersonaVersionOut])
def admin_versions(
    persona_id: str,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> list[PersonaVersionOut]:
    del actor
    try:
        persona = persona_for_read(session, persona_id, user_id="", profile_id="", admin=True)
    except PersonaError as error:
        raise persona_http_error(error) from error
    return [
        _version_out(version, persona.current_version_id)
        for version in persona_versions(session, persona)
    ]


@router.get("/{persona_id}/versions/{version}/diff", response_model=PersonaDiffOut)
def admin_version_diff(
    persona_id: str,
    version: int,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDiffOut:
    del actor
    try:
        persona = persona_for_read(session, persona_id, user_id="", profile_id="", admin=True)
        row = next(
            (
                candidate
                for candidate in persona_versions(session, persona)
                if candidate.version == version
            ),
            None,
        )
        if row is None:
            raise PersonaError("version_not_found", "version not found")
    except PersonaError as error:
        raise persona_http_error(error) from error
    return PersonaDiffOut(**persona_version_diff(session, persona, row))


@router.post(
    "/{persona_id}/versions/{version}/restore",
    response_model=PersonaVersionOut,
    status_code=201,
)
def admin_restore_version(
    persona_id: str,
    version: int,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaVersionOut:
    try:
        persona = persona_for_write(session, persona_id, user_id="", profile_id="", admin=True)
        source = next(
            (
                candidate
                for candidate in persona_versions(session, persona)
                if candidate.version == version
            ),
            None,
        )
        if source is None:
            raise PersonaError("version_not_found", "version not found")
        _require_persona_admin_proof(request, actor)
        restored = restore_persona_version(
            session, persona, source_version=source, actor_id=actor.user_id
        )
        record_persona_audit(
            session,
            action="persona.version.restore",
            resource=f"{persona.id}:v{restored.version}<-v{source.version}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return _version_out(restored, persona.current_version_id)


@defaults_router.get("", response_model=PersonaDefaultOut)
def admin_get_default(
    scope: str = Query(default="system"),
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDefaultOut:
    del actor
    if scope != "system":
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_scope", "message": "admin defaults are system-only"},
        )
    row = session.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == "system")
    ).first()
    return PersonaDefaultOut(
        scope="system",
        persona_id=row.persona_id if row is not None else None,
        locked=system_default_locked(session),
    )


@defaults_router.put("", response_model=PersonaDefaultOut)
def admin_set_default(
    body: PersonaDefaultPut,
    request: Request,
    scope: str = Query(default="system"),
    locked: bool | None = Query(default=None),
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDefaultOut:
    if scope != "system":
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_scope", "message": "admin defaults are system-only"},
        )
    _require_persona_admin_proof(request, actor)
    try:
        row = set_system_default(
            session,
            persona_id=body.persona_id,
            actor_id=actor.user_id,
            locked=locked,
        )
        record_persona_audit(
            session,
            action="persona.default.set",
            resource=f"{row.persona_id}:system",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return PersonaDefaultOut(scope="system", persona_id=row.persona_id, locked=row.locked)


@defaults_router.put("/lock", response_model=PersonaDefaultOut)
def admin_lock_default(
    body: PersonaDefaultLockPut,
    request: Request,
    actor: Principal = Depends(require_admin),
    session: Session = Depends(get_session),
) -> PersonaDefaultOut:
    _require_persona_admin_proof(request, actor)
    try:
        row = set_system_default_locked(session, locked=body.locked)
        record_persona_audit(
            session,
            action="persona.default.lock",
            resource=f"{row.persona_id}:{'locked' if row.locked else 'unlocked'}",
            actor=actor.user_id,
        )
        session.commit()
    except PersonaError as error:
        session.rollback()
        raise persona_http_error(error) from error
    return PersonaDefaultOut(scope="system", persona_id=row.persona_id, locked=row.locked)


__all__ = ["defaults_router", "router"]
