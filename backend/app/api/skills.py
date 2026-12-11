import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ai.skills import CONTEXT_VARS
from ..domain.models import AuditEvent, Course, CourseType, Profile, SkillVersion
from ..services.platform.skills import SkillsError, SkillService
from .deps import get_session, require_admin

router = APIRouter(prefix="/skills", tags=["skills"])


class CourseTypeOut(BaseModel):
    id: str
    key: str
    name: str
    description: str | None


class CourseTypeIn(BaseModel):
    key: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None


class SkillOut(BaseModel):
    key: str
    task: str
    name: str
    description: str | None
    is_system: bool


class VersionOut(BaseModel):
    id: str
    scope_type: str
    scope_ref: str | None
    version: int
    system_template: str
    user_template: str
    params: dict[str, Any] | None
    contract: dict[str, Any] | None
    is_active: bool
    created_at: str


class SaveIn(BaseModel):
    scope_type: str
    scope_ref: str | None = None
    system_template: str = Field(min_length=1)
    user_template: str = ""
    params: dict[str, Any] | None = None
    contract: dict[str, Any] | None = None


class SkillPackExportIn(BaseModel):
    keys: list[str] = Field(min_length=1)


class SkillPackVersionOut(BaseModel):
    version: int
    system_template: str
    user_template: str
    params: dict[str, Any] | None
    contract: dict[str, Any] | None
    is_active: bool


class SkillPackSkillOut(BaseModel):
    task: str
    key: str
    name: str
    description: str | None
    is_system: bool
    versions: list[SkillPackVersionOut]


class SkillPackOut(BaseModel):
    format: str
    exported_at: str
    skills: list[SkillPackSkillOut]


class SkillPackPreviewSkillOut(BaseModel):
    key: str
    task: str
    name: str
    description: str | None
    version_count: int
    active_version: int | None
    collision: bool
    errors: list[str]


class SkillPackPreviewOut(BaseModel):
    format: str
    skills: list[SkillPackPreviewSkillOut]


class SkillPackCommitOut(BaseModel):
    created: list[str]
    replaced: list[str]
    renamed: list[dict[str, str]]
    skipped: list[dict[str, str]]


class DiffOut(BaseModel):
    system: str
    user: str


class TestRunIn(BaseModel):
    skill_key: str
    context: dict[str, Any] = Field(default_factory=dict)


def _version_out(version: Any) -> VersionOut:
    return VersionOut(
        id=version.id,
        scope_type=version.scope_type,
        scope_ref=version.scope_ref,
        version=version.version,
        system_template=version.system_template,
        user_template=version.user_template,
        params=version.params,
        contract=version.contract,
        is_active=version.is_active,
        created_at=version.created_at.isoformat(),
    )


def _audit(session: Session, actor: Principal, action: str, resource: str) -> None:
    """Append one skill-change audit row in the mutation transaction."""
    session.add(
        AuditEvent(
            actor=actor.user_id[:200],
            action=action,
            resource=resource[:500],
            outcome="ok",
        )
    )


def _owned_course(session: Session, actor: Principal, course_id: str) -> Course:
    """Resolve a course by ownership; foreign ids are hidden-404."""
    course = session.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    profile = session.get(Profile, course.profile_id)
    if profile is None or (profile.user_id != actor.user_id and not actor.is_admin):
        raise HTTPException(status_code=404, detail="course not found")
    return course


def _authorize_scope(
    session: Session, actor: Principal, scope_type: str, scope_ref: str | None
) -> str | None:
    """Enforce the skill scope matrix; return the normalized scope_ref.

    `system` and `course_type` are instance-admin surfaces; `course` is
    owner-or-admin and a foreign course is hidden-404. The client never
    widens its reach by supplying a scope.
    """
    if scope_type == "system":
        if not actor.is_admin:
            raise HTTPException(status_code=403, detail="admin access required")
        return None
    if scope_type == "course_type":
        if not actor.is_admin:
            raise HTTPException(status_code=403, detail="admin access required")
        if not scope_ref:
            raise HTTPException(status_code=422, detail="course_type scope_ref required")
        if session.get(CourseType, scope_ref) is None:
            raise HTTPException(status_code=404, detail="course type not found")
        return scope_ref
    if scope_type == "course":
        if not scope_ref:
            raise HTTPException(status_code=422, detail="course scope_ref required")
        course = _owned_course(session, actor, scope_ref)
        return course.id
    raise HTTPException(
        status_code=422,
        detail="scope must be one of ('system', 'course_type', 'course')",
    )


def _authorize_version(session: Session, actor: Principal, version: SkillVersion) -> None:
    _authorize_scope(session, actor, version.scope_type, version.scope_ref)


def _readable_version(session: Session, actor: Principal, version: SkillVersion) -> bool:
    """Read paths share the write scope matrix (no template leaks)."""
    if actor.is_admin:
        return True
    if version.scope_type != "course" or not version.scope_ref:
        return False
    course = session.get(Course, version.scope_ref)
    if course is None:
        return False
    profile = session.get(Profile, course.profile_id)
    return profile is not None and profile.user_id == actor.user_id


def _version_for_skill(
    session: Session, skill_key: str, version_id: str
) -> tuple[Any, SkillVersion]:
    service = SkillService(session)
    try:
        skill = service.skill(skill_key)
    except SkillsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    version = session.get(SkillVersion, version_id)
    if version is None or version.skill_id != skill.id:
        raise HTTPException(status_code=404, detail="version not found")
    return skill, version


@router.get("/course-types", response_model=list[CourseTypeOut])
def course_types(session: Session = Depends(get_session)) -> list[CourseTypeOut]:
    return [
        CourseTypeOut(id=entry.id, key=entry.key, name=entry.name, description=entry.description)
        for entry in session.scalars(select(CourseType).order_by(CourseType.key))
    ]


@router.post(
    "/course-types",
    response_model=CourseTypeOut,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def add_course_type(
    body: CourseTypeIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CourseTypeOut:
    existing = session.scalars(select(CourseType).where(CourseType.key == body.key)).first()
    if existing is not None:
        raise HTTPException(status_code=422, detail="course type key already exists")
    entry = CourseType(key=body.key, name=body.name, description=body.description)
    session.add(entry)
    session.flush()
    _audit(session, actor, "skill.course_type_create", entry.id)
    session.commit()
    return CourseTypeOut(id=entry.id, key=entry.key, name=entry.name, description=entry.description)


@router.patch(
    "/course-types/{course_type_id}",
    response_model=CourseTypeOut,
    dependencies=[Depends(require_admin)],
)
def update_course_type(
    course_type_id: str,
    body: CourseTypeIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CourseTypeOut:
    entry = session.get(CourseType, course_type_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="course type not found")
    entry.key = body.key
    entry.name = body.name
    entry.description = body.description
    _audit(session, actor, "skill.course_type_update", entry.id)
    session.commit()
    return CourseTypeOut(id=entry.id, key=entry.key, name=entry.name, description=entry.description)


@router.get("", response_model=list[SkillOut])
def list_skills(session: Session = Depends(get_session)) -> list[SkillOut]:
    from ..domain.models import Skill

    return [
        SkillOut(
            key=skill.key,
            task=skill.task,
            name=skill.name,
            description=skill.description,
            is_system=skill.is_system,
        )
        for skill in session.scalars(select(Skill).order_by(Skill.key))
    ]


@router.get("/{skill_key}/versions", response_model=list[VersionOut])
def skill_versions(
    skill_key: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[VersionOut]:
    service = SkillService(session)
    try:
        versions = service.versions(skill_key)
    except SkillsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return [
        _version_out(version)
        for version in versions
        if _readable_version(session, actor, version)
    ]


@router.post("/{skill_key}/versions", response_model=VersionOut, status_code=201)
def save_version(
    skill_key: str,
    body: SaveIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> VersionOut:
    scope_ref = _authorize_scope(session, actor, body.scope_type, body.scope_ref)
    service = SkillService(session)
    try:
        version = service.save_version(
            skill_key,
            scope_type=body.scope_type,
            scope_ref=scope_ref,
            system_template=body.system_template,
            user_template=body.user_template,
            params=body.params,
            contract=body.contract,
        )
    except SkillsError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _audit(session, actor, "skill.version_save", f"{skill_key}:{version.id}")
    session.commit()
    return _version_out(version)


@router.post("/{skill_key}/versions/{version_id}/activate", response_model=VersionOut)
def activate_version(
    skill_key: str,
    version_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> VersionOut:
    # Resolve the target row first, then derive scope from it — a version
    # id from another skill or scope is hidden-404.
    _skill, version = _version_for_skill(session, skill_key, version_id)
    _authorize_version(session, actor, version)
    service = SkillService(session)
    try:
        version = service.activate(version_id)
    except SkillsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    _audit(session, actor, "skill.version_activate", f"{skill_key}:{version.id}")
    session.commit()
    return _version_out(version)


@router.post(
    "/{skill_key}/restore",
    response_model=VersionOut,
    dependencies=[Depends(require_admin)],
)
def restore_default(
    skill_key: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> VersionOut:
    # The default is the system-scope row; restore is admin-only.
    service = SkillService(session)
    try:
        version = service.restore_system(skill_key)
    except SkillsError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    _audit(session, actor, "skill.restore", f"{skill_key}:{version.id}")
    session.commit()
    return _version_out(version)


class ResolutionOut(BaseModel):
    chain: dict[str, str]
    active: VersionOut | None


@router.get("/{skill_key}/resolution", response_model=ResolutionOut)
def resolution(
    skill_key: str,
    course_id: str | None = None,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    if course_id is not None:
        _owned_course(session, actor, course_id)
    elif not actor.is_admin:
        # A non-admin has no readable instance-scope version to resolve
        # without naming one of their own courses.
        return {"chain": {}, "active": None}
    service = SkillService(session)
    chain = service.resolution_chain(skill_key, course_id)
    version = service.resolve(skill_key, course_id)
    if not actor.is_admin:
        # A non-admin may see only their own course leg; instance-scope
        # version metadata (system/course_type) is admin-only.
        chain = {key: value for key, value in chain.items() if key == "course"}
    if version is not None and not _readable_version(session, actor, version):
        version = None
    return {
        "chain": chain,
        "active": _version_out(version) if version else None,
    }


@router.post("/{skill_key}/diff/{left_id}/{right_id}", response_model=DiffOut)
def diff_versions(
    skill_key: str,
    left_id: str,
    right_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DiffOut:
    _skill, left = _version_for_skill(session, skill_key, left_id)
    _skill, right = _version_for_skill(session, skill_key, right_id)
    if not (_readable_version(session, actor, left) and _readable_version(session, actor, right)):
        raise HTTPException(status_code=404, detail="version not found")
    diff = SkillService.diff(left, right)
    return DiffOut(system=diff["system"], user=diff["user"])


@router.get("/context-vars", response_model=dict[str, dict[str, str]])
def context_vars() -> dict[str, dict[str, str]]:
    return {key: {"type": value[0], "docs": value[1]} for key, value in CONTEXT_VARS.items()}


class ConstraintOut(BaseModel):
    kind: str
    params: dict[str, Any]


class TestRunOut(BaseModel):
    system: str
    user: str
    constraints: list[ConstraintOut]
    skill_version_id: str


@router.post(
    "/test-run",
    response_model=TestRunOut,
    dependencies=[Depends(require_admin)],
)
def test_run(body: TestRunIn, session: Session = Depends(get_session)) -> dict[str, Any]:
    service = SkillService(session)
    version = service.resolve(body.skill_key)
    if version is None:
        raise HTTPException(status_code=404, detail="skill not found")
    system, user = service.render(version, body.context)
    return {
        "system": system,
        "user": user,
        "constraints": [
            {"kind": constraint.kind, "params": constraint.params}
            for constraint in service.constraints(version, body.context)
        ],
        "skill_version_id": version.id,
    }


@router.post(
    "/export",
    response_model=SkillPackOut,
    dependencies=[Depends(require_admin)],
)
def export_pack(
    body: SkillPackExportIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillPackOut:
    from ..services.platform.skill_packs import PackError, export_skill_pack

    try:
        pack = export_skill_pack(session, body.keys)
    except PackError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _audit(session, actor, "skill.pack_export", ",".join(body.keys))
    session.commit()
    return SkillPackOut.model_validate(pack)


@router.post(
    "/packs/import",
    response_model=SkillPackPreviewOut | SkillPackCommitOut,
    dependencies=[Depends(require_admin)],
)
async def import_pack(
    request: Request,
    dry_run: bool = True,
    resolutions: str = "{}",
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SkillPackPreviewOut | SkillPackCommitOut:
    from ..services.platform.skill_packs import (
        PackError,
        import_skill_pack,
        preview_skill_pack,
    )

    try:
        payload = await request.json()
    except ValueError as error:
        raise HTTPException(status_code=422, detail="pack must be JSON") from error
    try:
        if dry_run:
            result = preview_skill_pack(session, payload)
            session.rollback()
            return SkillPackPreviewOut.model_validate(result)
        try:
            chosen = json.loads(resolutions) if resolutions else {}
        except ValueError as error:
            raise HTTPException(status_code=422, detail="resolutions must be JSON") from error
        if not isinstance(chosen, dict):
            raise HTTPException(status_code=422, detail="resolutions must be an object")
        result = import_skill_pack(session, payload, chosen)
    except PackError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    _audit(session, actor, "skill.pack_import", ",".join(result.get("created", [])) or "noop")
    session.commit()
    return SkillPackCommitOut.model_validate(result)
