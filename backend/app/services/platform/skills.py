from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...ai.contracts.contracts import Constraint
from ...ai.skills import CONTEXT_VARS, SEED_COURSE_TYPES, SEED_ERROR_PATTERNS, SEEDS
from ...core.vocab import SkillActivation
from ...domain.models import (
    AiPersonaSkillDefault,
    AuditEvent,
    Course,
    CourseType,
    ErrorPattern,
    Skill,
    SkillVersion,
    utcnow,
)
from .template_render import TemplateError, render_template, validate_template

SCOPE_TYPES = ("system", "course_type", "course")


class SkillsError(ValueError):
    pass


def seed_course_types(session: Session) -> None:
    for key, name, description in SEED_COURSE_TYPES:
        if session.scalars(select(CourseType).where(CourseType.key == key)).first() is None:
            session.add(CourseType(key=key, name=name, description=description))
    session.flush()


def seed_error_patterns(session: Session) -> None:
    for seed in SEED_ERROR_PATTERNS:
        if session.scalars(select(ErrorPattern).where(ErrorPattern.key == seed.key)).first():
            continue
        course_type = session.scalars(
            select(CourseType).where(CourseType.key == seed.course_type)
        ).first()
        session.add(
            ErrorPattern(
                key=seed.key,
                course_type_id=course_type.id if course_type is not None else None,
                name=seed.name,
                description=seed.description,
                example=seed.example,
                detection=seed.detection,
                is_system=True,
                is_active=True,
                order_idx=seed.order_idx,
                created_at=utcnow(),
            )
        )
    session.flush()


def seed_skills(session: Session) -> None:
    for seed in SEEDS:
        existing = session.scalars(select(Skill).where(Skill.key == seed.key)).first()
        if existing is None:
            existing = Skill(
                task=seed.task,
                key=seed.key,
                name=seed.name,
                description=seed.description,
                is_system=True,
            )
            session.add(existing)
            session.flush()
            session.add(
                SkillVersion(
                    skill_id=existing.id,
                    scope_type="system",
                    scope_ref=None,
                    version=1,
                    system_template=seed.system_prompt,
                    user_template=seed.user_template,
                    params=seed.params,
                    contract=seed.contract,
                    is_active=True,
                    created_at=utcnow(),
                )
            )
            continue
        system = session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill_id == existing.id,
                SkillVersion.scope_type == "system",
            )
            .order_by(SkillVersion.version.asc())
        ).first()
        if system is not None:
            SkillService(session)._refresh_system_template(seed.key, system)
        if existing.name != seed.name:
            existing.name = seed.name
        if existing.description != seed.description:
            existing.description = seed.description
    session.flush()


class SkillService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def skill(self, key: str) -> Skill:
        skill = self._session.scalars(select(Skill).where(Skill.key == key)).first()
        if skill is None:
            raise SkillsError(f"unknown skill '{key}'")
        return skill

    def resolve(self, key: str, course_id: str | None = None) -> SkillVersion | None:
        skill = self._session.scalars(select(Skill).where(Skill.key == key)).first()
        if skill is None:
            return None
        course_type_id: str | None = None
        if course_id is not None:
            course = self._session.get(Course, course_id)
            if course is not None:
                course_type_id = course.course_type_id
        for scope_type, scope_ref in (
            ("course", course_id),
            ("course_type", course_type_id),
            ("system", None),
        ):
            if scope_type == "system":
                version = self._session.scalars(
                    select(SkillVersion)
                    .where(
                        SkillVersion.skill_id == skill.id,
                        SkillVersion.scope_type == "system",
                        SkillVersion.is_active.is_(True),
                    )
                    .order_by(SkillVersion.version.desc())
                ).first()
            else:
                version = self._session.scalars(
                    select(SkillVersion)
                    .where(
                        SkillVersion.skill_id == skill.id,
                        SkillVersion.scope_type == scope_type,
                        SkillVersion.scope_ref == scope_ref,
                        SkillVersion.is_active.is_(True),
                    )
                    .order_by(SkillVersion.version.desc())
                ).first()
            if version is not None:
                return version
        return None

    def resolve_chat_skill_for_persona(
        self,
        version_id: str | None,
        *,
        key: str,
        course_id: str | None = None,
    ) -> SkillVersion | None:
        """Chat task skill resolution with a persona default applied last.

        The existing `course → course_type → system` chain is unchanged; a
        persona can only select the task skill's activation (S4: `always|off`).
        The task skill can never be disabled.
        """
        version = self.resolve(key, course_id=course_id)
        if version_id is None:
            return version
        default = self._session.scalars(
            select(AiPersonaSkillDefault).where(
                AiPersonaSkillDefault.version_id == version_id,
                AiPersonaSkillDefault.skill_key == key,
            )
        ).first()
        if default is None:
            return version
        if default.activation not in {
            SkillActivation.ALWAYS.value,
            SkillActivation.OFF.value,
        }:
            raise SkillsError("activation_unsupported")
        if default.activation == SkillActivation.OFF.value:
            raise SkillsError("task_skill_protected")
        return version

    def resolution_chain(self, key: str, course_id: str | None = None) -> dict[str, str]:
        skill = self._session.scalars(select(Skill).where(Skill.key == key)).first()
        chain: dict[str, str] = {}
        if skill is None:
            return chain
        course_type_id: str | None = None
        if course_id is not None:
            course = self._session.get(Course, course_id)
            if course is not None:
                course_type_id = course.course_type_id
        if course_id is not None:
            active = self._active(skill.id, "course", course_id)
            chain["course"] = f"v{active.version}" if active else "—"
        if course_type_id is not None:
            active = self._active(skill.id, "course_type", course_type_id)
            chain["course_type"] = f"v{active.version}" if active else "—"
        active = self._active(skill.id, "system", None)
        chain["system"] = f"v{active.version}" if active else "—"
        return chain

    def _active(self, skill_id: str, scope_type: str, scope_ref: str | None) -> SkillVersion | None:
        return self._session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill_id == skill_id,
                SkillVersion.scope_type == scope_type,
                SkillVersion.scope_ref == scope_ref,
                SkillVersion.is_active.is_(True),
            )
            .order_by(SkillVersion.version.desc())
        ).first()

    def render(
        self,
        version: SkillVersion,
        context: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """Render with the restricted dialect; never execute template code.

        A database row authored before the restricted renderer may contain
        unsupported syntax. It is never returned raw: the latest valid
        version for the same scope (then the system version, then the
        code-owned seed) is rendered instead. If none exists, the caller
        gets a ``SkillsError`` rather than arbitrary template text.
        """
        allowed = set(CONTEXT_VARS)
        clean = {k: v for k, v in (context or {}).items() if k in allowed}
        try:
            return self._render_version(version, clean)
        except TemplateError:
            pass
        fallback = self._fallback_version(version)
        if fallback is not None:
            try:
                return self._render_version(fallback, clean)
            except TemplateError:
                pass
        seed = self._seed_for(version.skill_id)
        if seed is not None:
            return (
                render_template(seed.system_prompt, clean, CONTEXT_VARS),
                render_template(seed.user_template, clean, CONTEXT_VARS),
            )
        raise SkillsError(
            f"template for skill version {version.id} is unsupported and no valid fallback exists"
        )

    def _render_version(self, version: SkillVersion, context: dict[str, Any]) -> tuple[str, str]:
        return (
            render_template(version.system_template, context, CONTEXT_VARS),
            render_template(version.user_template, context, CONTEXT_VARS),
        )

    def _fallback_version(self, version: SkillVersion) -> SkillVersion | None:
        candidates = list(
            self._session.scalars(
                select(SkillVersion)
                .where(
                    SkillVersion.skill_id == version.skill_id,
                    SkillVersion.scope_type == version.scope_type,
                    SkillVersion.scope_ref == version.scope_ref,
                    SkillVersion.id != version.id,
                    SkillVersion.version < version.version,
                )
                .order_by(SkillVersion.version.desc())
            )
        )
        if version.scope_type != "system":
            candidates.extend(
                self._session.scalars(
                    select(SkillVersion)
                    .where(
                        SkillVersion.skill_id == version.skill_id,
                        SkillVersion.scope_type == "system",
                        SkillVersion.scope_ref.is_(None),
                    )
                    .order_by(SkillVersion.version.desc())
                )
            )
        for candidate in candidates:
            try:
                self._render_version(candidate, dict.fromkeys(CONTEXT_VARS, ""))
            except TemplateError:
                continue
            return candidate
        return None

    def _seed_for(self, skill_id: str) -> Any | None:
        skill = self._session.get(Skill, skill_id)
        if skill is None:
            return None
        return next((seed for seed in SEEDS if seed.key == skill.key), None)

    def validate_templates(self, system_template: str, user_template: str) -> None:
        try:
            validate_template(system_template, CONTEXT_VARS)
            validate_template(user_template, CONTEXT_VARS)
        except TemplateError as error:
            raise SkillsError(f"template error: {error}") from error

    def scan_active_templates(self) -> dict[str, Any]:
        """Re-validate active versions; quarantine unsupported rows safely.

        Invalid rows are deactivated only when a valid replacement exists in
        the same scope (never leaving a scope with zero active versions).
        The returned report is the maintenance/restore map; callers persist
        it for an operator to review.
        """
        report: dict[str, Any] = {
            "scanned": 0,
            "deactivated": [],
            "kept_active": [],
            "restore": {},
        }
        versions = list(
            self._session.scalars(
                select(SkillVersion)
                .where(SkillVersion.is_active.is_(True))
                .order_by(SkillVersion.skill_id, SkillVersion.version)
            )
        )
        for version in versions:
            report["scanned"] += 1
            try:
                validate_template(version.system_template, CONTEXT_VARS)
                validate_template(version.user_template, CONTEXT_VARS)
                continue
            except TemplateError as error:
                reason = str(error)
            replacement = self._valid_replacement(version)
            entry = {
                "id": version.id,
                "skill_id": version.skill_id,
                "scope_type": version.scope_type,
                "scope_ref": version.scope_ref,
                "version": version.version,
                "reason": reason,
            }
            if replacement is None:
                # Render refuses this row and falls back to the seed, so it
                # is never executed — keeping it active preserves the
                # "never leave a scope with zero active versions" rule.
                entry["kept_active"] = True
                report["kept_active"].append(entry)
                self._audit_scan(version, "quarantined-no-replacement")
                continue
            version.is_active = False
            replacement.is_active = True
            entry["restored_version_id"] = replacement.id
            report["deactivated"].append(entry)
            report["restore"][version.id] = replacement.id
            self._audit_scan(version, "deactivated")
        self._session.flush()
        return report

    def _audit_scan(self, version: SkillVersion, outcome: str) -> None:
        self._session.add(
            AuditEvent(
                actor="system",
                action="skill.template_scan",
                resource=version.id[:500],
                outcome=outcome,
            )
        )

    def _valid_replacement(self, version: SkillVersion) -> SkillVersion | None:
        """Latest valid version in the *same* (skill, scope_type, scope_ref).

        A scan must never promote a system version into a course/course_type
        slot: the scope boundary is part of the authorization model. When no
        valid same-scope row exists the caller keeps the invalid row active
        but render refuses it (quarantined), so a scope never ends with zero
        active versions and no foreign row is activated.
        """
        candidates = self._session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill_id == version.skill_id,
                SkillVersion.scope_type == version.scope_type,
                SkillVersion.scope_ref == version.scope_ref,
                SkillVersion.id != version.id,
            )
            .order_by(SkillVersion.version.desc())
        )
        for candidate in candidates:
            try:
                validate_template(candidate.system_template, CONTEXT_VARS)
                validate_template(candidate.user_template, CONTEXT_VARS)
            except TemplateError:
                continue
            return candidate
        return None

    def constraints(
        self, version: SkillVersion, runtime: dict[str, Any] | None = None
    ) -> list[Constraint]:
        from .contract_builders import build_constraints

        return build_constraints(version, runtime or {})

    def save_version(
        self,
        key: str,
        *,
        scope_type: str,
        scope_ref: str | None,
        system_template: str,
        user_template: str = "",
        params: dict[str, Any] | None = None,
        contract: dict[str, Any] | None = None,
    ) -> SkillVersion:
        if scope_type not in SCOPE_TYPES:
            raise SkillsError(f"scope must be one of {SCOPE_TYPES}")
        self.validate_templates(system_template, user_template)
        skill = self.skill(key)
        latest = self._session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == scope_type,
                SkillVersion.scope_ref == scope_ref,
            )
            .order_by(SkillVersion.version.desc())
        ).first()
        next_version = (latest.version if latest else 0) + 1
        for stale in self._session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == scope_type,
                SkillVersion.scope_ref == scope_ref,
                SkillVersion.is_active.is_(True),
            )
        ):
            stale.is_active = False
        version = SkillVersion(
            skill_id=skill.id,
            scope_type=scope_type,
            scope_ref=scope_ref,
            version=next_version,
            system_template=system_template,
            user_template=user_template,
            params=params,
            contract=contract,
            is_active=True,
            created_at=utcnow(),
        )
        self._session.add(version)
        self._session.flush()
        return version

    def activate(self, version_id: str) -> SkillVersion:
        version = self._session.get(SkillVersion, version_id)
        if version is None:
            raise SkillsError("version not found")
        for stale in self._session.scalars(
            select(SkillVersion).where(
                SkillVersion.skill_id == version.skill_id,
                SkillVersion.scope_type == version.scope_type,
                SkillVersion.scope_ref == version.scope_ref,
                SkillVersion.is_active.is_(True),
            )
        ):
            stale.is_active = False
        version.is_active = True
        self._session.flush()
        return version

    def restore_system(self, key: str) -> SkillVersion:
        skill = self.skill(key)
        system = self._session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill_id == skill.id,
                SkillVersion.scope_type == "system",
            )
            .order_by(SkillVersion.version.asc())
        ).first()
        if system is None:
            raise SkillsError("no system default for this skill")
        system = self._refresh_system_template(skill.key, system)
        return self.activate(system.id)

    def _refresh_system_template(self, key: str, system: SkillVersion) -> SkillVersion:
        seed = next((seed for seed in SEEDS if seed.key == key), None)
        if (
            seed is not None
            and system.version == 1
            and system.system_template != seed.system_prompt
        ):
            system.system_template = seed.system_prompt
            system.user_template = seed.user_template
            self._session.flush()
        return system

    def versions(self, key: str) -> list[SkillVersion]:
        skill = self.skill(key)
        return list(
            self._session.scalars(
                select(SkillVersion)
                .where(SkillVersion.skill_id == skill.id)
                .order_by(SkillVersion.scope_type, SkillVersion.version)
            )
        )

    @staticmethod
    def diff(left: SkillVersion, right: SkillVersion) -> dict[str, Any]:
        from difflib import unified_diff

        system_diff = "".join(
            unified_diff(
                left.system_template.splitlines(keepends=True),
                right.system_template.splitlines(keepends=True),
                fromfile=f"v{left.version} system",
                tofile=f"v{right.version} system",
            )
        )
        user_diff = "".join(
            unified_diff(
                left.user_template.splitlines(keepends=True),
                right.user_template.splitlines(keepends=True),
                fromfile=f"v{left.version} user",
                tofile=f"v{right.version} user",
            )
        )
        return {"system": system_diff, "user": user_diff}
