"""Single owner-aware AI resolution chain (plan 243 user overrides).

Resolution order for ordinary tasks (highest first):

``course task override > course capability default > user task override >
user capability default > system task assignment > system capability
default > unassigned``.

Course-scoped work always resolves the user layer against the course
owner's account (``courses.profile_id -> profiles.user_id``), never an
ambient actor. Tasks declared ``system_only`` by ``TaskDef.scope_policy``
(currently ``embeddings`` and the MCP client ledger task) short-circuit every
personal/course layer and ignore stray personal/course rows. ADR-0036/0037
slot rules are preserved: capability defaults are single-slot primary-only,
and only specialist task/decision kind rows carry a fallback.

Decision capabilities use the same owner/course scope chain over decision
kind rows and the ``decision`` default slot (both user_overridable):

``course decision:<kind>/decision > user decision:<kind>/decision >
system decision:<kind>/decision``.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..core.vocab import Capability, DecisionCapability, TaskScopePolicy
from ..domain.models import (
    AiModel,
    CourseDefaultTaskAssignment,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    TaskAssignment,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)
from .scope import owner_user_id_for_course
from .tasks import TASKS_BY_NAME, default_scope_policy

COURSE_TASK = "course_task"
COURSE_DEFAULT = "course_default"
USER_TASK = "user_task"
USER_DEFAULT = "user_default"
SYSTEM_TASK = "system_task"
SYSTEM_DEFAULT = "system_default"

COURSE_DECISION_KIND = "course_decision_kind"
COURSE_DECISION_DEFAULT = "course_decision_default"
USER_DECISION_KIND = "user_decision_kind"
USER_DECISION_DEFAULT = "user_decision_default"
SYSTEM_DECISION_KIND = "system_decision_kind"
SYSTEM_DECISION_DEFAULT = "system_decision_default"


@dataclass(frozen=True)
class SlotRef:
    model_id: str | None
    source: str | None = None


@dataclass(frozen=True)
class TaskResolution:
    task: str
    requires: str
    primary: SlotRef
    fallback: SlotRef
    owner_user_id: str | None
    course_id: str | None
    system_only: bool = False

    @property
    def model_ids(self) -> tuple[str | None, str | None]:
        return self.primary.model_id, self.fallback.model_id

    def sources(self) -> tuple[str | None, str | None]:
        return self.primary.source, self.fallback.source


@dataclass(frozen=True)
class DecisionSlotSelection:
    capability: DecisionCapability
    source: str | None
    slot: str | None
    primary: SlotRef
    fallback: SlotRef
    owner_user_id: str | None
    course_id: str | None

    @property
    def empty(self) -> bool:
        return self.primary.model_id is None and self.fallback.model_id is None

    def model_ids(self) -> list[str]:
        return [
            item for item in (self.primary.model_id, self.fallback.model_id) if item is not None
        ]


class ScopeMismatchError(ValueError):
    """An explicit account owner conflicts with the course's owner account."""


def effective_scope(
    session: Session,
    *,
    owner_user_id: str | None,
    course_id: str | None,
) -> tuple[str | None, str | None]:
    """Resolve the effective user/course scope.

    A real course pins the account to the course owner; the caller-supplied
    account is only used when no course exists. Defense in depth: when both
    an explicit account and a course are present, they must agree — a
    mismatched pair is rejected instead of silently substituting one for the
    other.
    """
    if course_id:
        owner = owner_user_id_for_course(session, course_id)
        if owner is not None:
            if owner_user_id is not None and str(owner_user_id) != str(owner):
                raise ScopeMismatchError("course owner does not match the account scope")
            return owner, course_id
    return owner_user_id, course_id


def _task_row_values(
    row: object, primary_attr: str, fallback_attr: str | None
) -> tuple[str | None, str | None]:
    primary = getattr(row, primary_attr, None)
    fallback = getattr(row, fallback_attr, None) if fallback_attr else None
    return (
        str(primary) if primary is not None else None,
        str(fallback) if fallback is not None else None,
    )


def resolve_task_models(
    session: Session,
    task: str,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
    include_course_default: bool = True,
    include_course_task: bool = True,
) -> TaskResolution:
    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise ValueError(f"unknown task '{task}'")
    requires = task_def.requires
    system_only = task_def.scope_policy is TaskScopePolicy.SYSTEM_ONLY

    system_task = session.get(TaskAssignment, task)
    system_default = session.get(DefaultTaskAssignment, requires)

    effective_course = None
    effective_owner = None
    if not system_only:
        effective_owner, effective_course = effective_scope(
            session, owner_user_id=owner_user_id, course_id=course_id
        )

    primary_id: str | None = None
    primary_source: str | None = None
    fallback_id: str | None = None
    fallback_source: str | None = None

    def apply_primary(value: str | None, source: str) -> None:
        nonlocal primary_id, primary_source
        if value is not None:
            primary_id = value
            primary_source = source

    def apply_fallback(value: str | None, source: str) -> None:
        nonlocal fallback_id, fallback_source
        if value is not None:
            fallback_id = value
            fallback_source = source

    # Lowest layer: system capability default (primary only, ADR-0037).
    if system_default is not None:
        apply_primary(system_default.model_id, SYSTEM_DEFAULT)
    if system_task is not None:
        apply_primary(system_task.model_id, SYSTEM_TASK)
        # Only specialist task assignments carry a fallback leg.
        apply_fallback(system_task.fallback_model_id, SYSTEM_TASK)

    if not system_only:
        if effective_owner is not None:
            user_default = session.get(UserDefaultTaskAssignment, (effective_owner, requires))
            if user_default is not None:
                # Capability defaults are single-slot unless this is a decision
                # kind row (handled by the decision resolver); task rows here
                # may only contribute a primary.
                apply_primary(user_default.model_id, USER_DEFAULT)
            user_task = session.get(UserTaskAssignment, (effective_owner, task))
            if user_task is not None:
                apply_primary(user_task.model_id, USER_TASK)
                apply_fallback(user_task.fallback_model_id, USER_TASK)

        if effective_course is not None and include_course_default:
            course_default = session.get(CourseDefaultTaskAssignment, (effective_course, requires))
            if course_default is not None:
                apply_primary(course_default.model_id, COURSE_DEFAULT)
        if effective_course is not None and include_course_task:
            course_task = session.get(CourseTaskAssignment, (effective_course, task))
            if course_task is not None:
                apply_primary(course_task.model_id, COURSE_TASK)
                apply_fallback(course_task.fallback_model_id, COURSE_TASK)

    return TaskResolution(
        task=task,
        requires=requires,
        primary=SlotRef(primary_id, primary_source),
        fallback=SlotRef(fallback_id, fallback_source),
        owner_user_id=effective_owner,
        course_id=effective_course,
        system_only=system_only,
    )


def _decision_selection_from_rows(
    session: Session,
    capability: DecisionCapability,
    *,
    owner_user_id: str | None,
    course_id: str | None,
    include_kind: bool,
    only_default: bool,
) -> DecisionSlotSelection:
    from .decide.types import DECISION_DEFAULT_SLOT, decision_slot

    kind_slot = decision_slot(capability)
    default_slot = DECISION_DEFAULT_SLOT
    kind_overridable = default_scope_policy(kind_slot) is TaskScopePolicy.USER_OVERRIDABLE
    default_overridable = default_scope_policy(default_slot) is TaskScopePolicy.USER_OVERRIDABLE
    effective_owner: str | None = None
    effective_course: str | None = None
    if kind_overridable or default_overridable:
        effective_owner, effective_course = effective_scope(
            session, owner_user_id=owner_user_id, course_id=course_id
        )

    layers: list[tuple[str, str, object | None, bool]] = []

    # Ordered highest to lowest. A present non-empty layer shadows every
    # lower layer (ADR-0036 §2 kind override shadows its scope default; the
    # account/course scope chain extends that same rule across accounts).
    scope_for_kind = effective_course if kind_overridable else None
    scope_for_default = effective_course if default_overridable else None
    if scope_for_kind is not None and include_kind and not only_default:
        layers.append(
            (
                COURSE_DECISION_KIND,
                kind_slot,
                session.get(CourseDefaultTaskAssignment, (scope_for_kind, kind_slot)),
                False,
            )
        )
    if scope_for_default is not None:
        layers.append(
            (
                COURSE_DECISION_DEFAULT,
                default_slot,
                session.get(CourseDefaultTaskAssignment, (scope_for_default, default_slot)),
                False,
            )
        )
    owner_for_kind = effective_owner if kind_overridable else None
    owner_for_default = effective_owner if default_overridable else None
    if owner_for_kind is not None and include_kind and not only_default:
        layers.append(
            (
                USER_DECISION_KIND,
                kind_slot,
                session.get(UserDefaultTaskAssignment, (owner_for_kind, kind_slot)),
                True,
            )
        )
    if owner_for_default is not None:
        layers.append(
            (
                USER_DECISION_DEFAULT,
                default_slot,
                session.get(UserDefaultTaskAssignment, (owner_for_default, default_slot)),
                False,
            )
        )
    if include_kind and not only_default:
        layers.append(
            (
                SYSTEM_DECISION_KIND,
                kind_slot,
                session.get(DefaultTaskAssignment, kind_slot),
                True,
            )
        )
    layers.append(
        (
            SYSTEM_DECISION_DEFAULT,
            default_slot,
            session.get(DefaultTaskAssignment, default_slot),
            False,
        )
    )

    for source, slot, row, allow_fallback in layers:
        if row is None:
            continue
        primary = getattr(row, "model_id", None)
        fallback = getattr(row, "fallback_model_id", None) if allow_fallback else None
        if primary is None and fallback is None:
            continue
        return DecisionSlotSelection(
            capability=capability,
            source=source,
            slot=slot,
            primary=SlotRef(str(primary) if primary is not None else None, source),
            fallback=SlotRef(str(fallback) if fallback is not None else None, source),
            owner_user_id=effective_owner,
            course_id=effective_course,
        )

    return DecisionSlotSelection(
        capability=capability,
        source=None,
        slot=None,
        primary=SlotRef(None, None),
        fallback=SlotRef(None, None),
        owner_user_id=effective_owner,
        course_id=effective_course,
    )


def resolve_decision_candidates(
    session: Session,
    capability: DecisionCapability,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> DecisionSlotSelection:
    return _decision_selection_from_rows(
        session,
        capability,
        owner_user_id=owner_user_id,
        course_id=course_id,
        include_kind=True,
        only_default=False,
    )


def resolve_decision_default_candidates(
    session: Session,
    capability: DecisionCapability,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> DecisionSlotSelection:
    return _decision_selection_from_rows(
        session,
        capability,
        owner_user_id=owner_user_id,
        course_id=course_id,
        include_kind=False,
        only_default=True,
    )


def model_has_decision_transport(session: Session, model: AiModel) -> bool:
    """Small shared predicate: decision cap or decision-provider model."""
    if Capability.DECISION.value in (model.caps or []):
        return True
    from ..domain.models import Provider

    provider = session.get(Provider, model.provider_id)
    return provider is not None and provider.type == "decision"


# Re-exported for callers that build UI labels from the same chain.
__all__ = [
    "COURSE_DECISION_DEFAULT",
    "COURSE_DECISION_KIND",
    "COURSE_DEFAULT",
    "COURSE_TASK",
    "SYSTEM_DECISION_DEFAULT",
    "SYSTEM_DECISION_KIND",
    "SYSTEM_DEFAULT",
    "SYSTEM_TASK",
    "USER_DECISION_DEFAULT",
    "USER_DECISION_KIND",
    "USER_DEFAULT",
    "USER_TASK",
    "DecisionSlotSelection",
    "ScopeMismatchError",
    "SlotRef",
    "TaskResolution",
    "effective_scope",
    "resolve_decision_candidates",
    "resolve_decision_default_candidates",
    "resolve_task_models",
]
