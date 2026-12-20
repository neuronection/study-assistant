"""Study read-resource service for chat and bound MCP calls (plan 258 T3.1).

Every query takes an explicit server-derived ``profile_id`` (no oldest-profile
fallback) and filters by profile/course ownership. A verified
``ResolvedBinding`` narrows course/node allowlists and records strictly
redacted audit rows; no raw tool arguments or content enter audit/logs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ...ai.parsing import blocks_to_md
from ...core.profile_context import reset_active_profile, set_active_profile
from ...core.vocab import McpAuditOutcome, McpAuditVia, McpScope
from ...domain.models import (
    Activity,
    Answer,
    Attempt,
    Course,
    ErrorPattern,
    Exercise,
    ExerciseStep,
    FsrsState,
    Note,
    PlanItem,
    Profile,
    Question,
    TreeNode,
)
from ..knowledge.tree import TreeService
from ..platform.metrics import exam_status
from ..study import proposals as proposal_service
from ..study.exercise_kinds import CARD_KINDS
from .bindings import (
    McpError,
    ResolvedBinding,
    recheck_binding_for_use,
    record_audit,
    redact_tool_args,
    verify_binding_token,
)
from .tool_registry import STAGE_TOOL_NAME_SET, TOOL_SPEC_BY_NAME, is_allowed_tool

logger = logging.getLogger(__name__)


class ResourceError(ValueError):
    pass


def _require_profile(session: Session, profile_id: str) -> Profile:
    if not isinstance(profile_id, str) or not profile_id:
        raise ResourceError("profile not found")
    profile = session.get(Profile, profile_id)
    if profile is None:
        raise ResourceError("profile not found")
    return profile


def _scoped_node(session: Session, node_id: str, profile_id: str) -> TreeNode:
    try:
        node = TreeService(session).get(node_id)
    except ValueError as error:
        raise ResourceError("node not found") from error
    course = session.get(Course, node.course_id)
    if course is None or course.profile_id != profile_id:
        raise ResourceError("node not found")
    return node


def _ensure_course_allowed(binding: ResolvedBinding | None, course: Course) -> None:
    if binding is None:
        return
    if binding.allowed_course_ids is not None:
        if course.id not in binding.allowed_course_ids:
            raise ResourceError("course not found")
        return
    if binding.allowed_node_ids is not None:
        # A node-only grant must not use course-scoped aggregate tools; make
        # the course allowance explicit instead of leaking course-wide data.
        raise ResourceError("course not found")


def _ensure_node_allowed(session: Session, binding: ResolvedBinding | None, node: TreeNode) -> None:
    if binding is None:
        return
    course = session.get(Course, node.course_id)
    if course is None:
        raise ResourceError("node not found")
    if binding.allowed_course_ids is not None and course.id not in binding.allowed_course_ids:
        raise ResourceError("node not found")
    if binding.allowed_node_ids is None:
        return
    allowed = set(binding.allowed_node_ids)
    current: TreeNode | None = node
    seen: set[str] = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.id in allowed:
            return
        if not current.parent_id:
            break
        current = session.get(TreeNode, current.parent_id)
    raise ResourceError("node not found")


def list_courses(
    session: Session, profile_id: str, *, binding: ResolvedBinding | None = None
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    courses = list(
        session.scalars(
            select(Course)
            .where(Course.profile_id == profile.id, Course.archived_at.is_(None))
            .order_by(Course.title)
        )
    )
    if binding is not None and binding.allowed_course_ids is not None:
        allowed = set(binding.allowed_course_ids)
        courses = [course for course in courses if course.id in allowed]
    if binding is not None and binding.allowed_node_ids is not None:
        course_ids = [course.id for course in courses]
        allowed_courses_from_nodes = (
            set(
                session.scalars(
                    select(TreeNode.course_id).where(
                        TreeNode.id.in_(binding.allowed_node_ids),
                        TreeNode.course_id.in_(course_ids),
                    )
                )
            )
            if course_ids
            else set()
        )
        courses = [course for course in courses if course.id in allowed_courses_from_nodes]
    roots = {
        root.course_id: root.id
        for root in session.scalars(
            select(TreeNode).where(
                TreeNode.is_root.is_(True),
                TreeNode.course_id.in_([course.id for course in courses]),
            )
        )
    }
    return {
        "courses": [
            {
                "id": course.id,
                "title": course.title,
                "subject": course.subject,
                "level": course.level,
                "root_node_id": roots.get(course.id),
            }
            for course in courses
        ]
    }


def _course_for_profile(session: Session, course_id: str, profile: Profile) -> Course:
    course = session.get(Course, course_id)
    if course is None or course.profile_id != profile.id:
        raise ResourceError("course not found")
    return course


def _due_card_fronts(
    session: Session, cards: list[Exercise], due_ids: set[str], limit: int = 10
) -> list[dict[str, Any]]:
    fronts: list[dict[str, Any]] = []
    for card in (candidate for candidate in cards if candidate.id in due_ids):
        if len(fronts) >= limit:
            break
        step = session.scalars(
            select(ExerciseStep)
            .where(ExerciseStep.exercise_id == card.id)
            .order_by(ExerciseStep.order_idx)
            .limit(1)
        ).first()
        fronts.append(
            {
                "id": card.id,
                "kind": card.kind,
                "front_md": blocks_to_md(step.prompt) if step else "",
            }
        )
    return fronts


def get_node_flashcards(
    session: Session,
    node_id: str,
    profile_id: str,
    include_children: bool = True,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    scope_ids = TreeService(session).subtree_ids(node, include_children)
    cards = list(
        session.scalars(
            select(Exercise)
            .where(
                Exercise.profile_id == profile.id,
                Exercise.kind.in_(CARD_KINDS),
                Exercise.node_id.in_(scope_ids),
            )
            .limit(500)
        )
    )
    card_ids = [card.id for card in cards]
    due_ids: set[str] = set()
    if card_ids:
        now = datetime.now(UTC).replace(tzinfo=None)
        due_ids = set(
            session.scalars(
                select(FsrsState.card_id).where(
                    FsrsState.card_id.in_(card_ids),
                    FsrsState.due_at <= now,
                )
            )
        )
    return {
        "total": len(cards),
        "due": len(due_ids),
        "due_sample": _due_card_fronts(session, cards, due_ids),
    }


def _course_cards(session: Session, course_id: str, profile: Profile) -> list[Exercise]:
    return list(
        session.scalars(
            select(Exercise)
            .where(
                Exercise.profile_id == profile.id,
                Exercise.course_id == course_id,
                Exercise.kind.in_(CARD_KINDS),
            )
            .limit(1000)
        )
    )


def get_course_due(
    session: Session,
    course_id: str,
    profile_id: str,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    course = _course_for_profile(session, course_id, profile)
    _ensure_course_allowed(binding, course)
    cards = _course_cards(session, course_id, profile)
    card_ids = [card.id for card in cards]
    due_ids: set[str] = set()
    if card_ids:
        now = datetime.now(UTC).replace(tzinfo=None)
        due_ids = set(
            session.scalars(
                select(FsrsState.card_id).where(
                    FsrsState.card_id.in_(card_ids),
                    FsrsState.due_at <= now,
                )
            )
        )
    return {
        "total": len(cards),
        "due": len(due_ids),
        "due_sample": _due_card_fronts(session, cards, due_ids),
    }


def get_course_mistakes(
    session: Session,
    course_id: str,
    profile_id: str,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    course = _course_for_profile(session, course_id, profile)
    _ensure_course_allowed(binding, course)
    rows = session.execute(
        select(Answer, Activity.title, Question.type)
        .join(Attempt, Answer.attempt_id == Attempt.id)
        .join(Question, Answer.question_id == Question.id)
        .join(Activity, Question.activity_id == Activity.id)
        .where(
            Activity.profile_id == profile.id,
            Activity.course_id == course_id,
            Answer.correct.is_(False),
        )
        .order_by(Answer.created_at.desc())
        .limit(30)
    ).all()
    tag_counts: dict[str, int] = {}
    recent: list[dict[str, Any]] = []
    for answer, activity_title, question_type in rows:
        for tag in answer.error_tags or []:
            tag_counts[tag] = tag_counts.get(tag, 0) + 1
        if len(recent) < 10:
            recent.append(
                {
                    "activity": activity_title,
                    "question_type": question_type,
                    "error_tags": list(answer.error_tags or []),
                    "at": answer.created_at.isoformat(),
                }
            )
    # Cross-profile leak fix (plan 258 T3.1): ErrorPattern is a global
    # catalogue row with only course_type_id; H0 exposes system patterns
    # matching this course's course type only — never user-discovered/global
    # patterns from another profile.
    patterns: list[ErrorPattern] = []
    if course.course_type_id is not None:
        patterns = list(
            session.scalars(
                select(ErrorPattern)
                .where(
                    ErrorPattern.is_active.is_(True),
                    ErrorPattern.is_system.is_(True),
                    ErrorPattern.course_type_id == course.course_type_id,
                )
                .order_by(ErrorPattern.order_idx, ErrorPattern.key)
                .limit(10)
            )
        )
    return {
        "recent_wrong_answer_count": len(rows),
        "top_error_tags": sorted(tag_counts.items(), key=lambda item: -item[1])[:8],
        "recent_wrong": recent,
        "discovered_patterns": [
            {
                "key": pattern.key,
                "name": pattern.name,
                "description": pattern.description[:200],
            }
            for pattern in patterns
        ],
    }


def get_course_plan(
    session: Session,
    course_id: str,
    profile_id: str,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    course = _course_for_profile(session, course_id, profile)
    _ensure_course_allowed(binding, course)
    today = datetime.now(UTC).date()
    items = list(
        session.scalars(
            select(PlanItem)
            .where(
                PlanItem.profile_id == profile.id,
                PlanItem.course_id == course_id,
                PlanItem.done_at.is_(None),
            )
            .order_by(PlanItem.due_date)
            .limit(15)
        )
    )
    forecast = next(
        (
            entry
            for entry in exam_status(session, profile.id)
            if entry.get("course_id") == course_id
        ),
        None,
    )
    readiness = (
        {
            key: forecast.get(key)
            for key in (
                "readiness",
                "readiness_state",
                "trend",
                "weakest",
                "answers_in_scope",
            )
        }
        if forecast is not None
        else None
    )
    return {
        "exam_date": course.exam_date.isoformat() if course.exam_date else None,
        "days_left": forecast.get("days_left") if forecast else None,
        "open_items": [
            {
                "id": item.id,
                "title": item.title,
                "kind": item.kind,
                "due_date": item.due_date.isoformat(),
                "overdue": item.due_date < today,
            }
            for item in items
        ],
        "overdue_count": sum(1 for item in items if item.due_date < today),
        "readiness": readiness,
    }


def get_node_overview(
    session: Session,
    node_id: str,
    profile_id: str,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    workspace = TreeService(session).workspace(node_id, profile.id)
    return {
        "node": workspace["node"],
        "children": workspace["children"],
        "counts": workspace["counts"],
    }


def get_node_materials(
    session: Session,
    node_id: str,
    profile_id: str,
    include_children: bool = True,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    workspace = TreeService(session).workspace(node_id, profile.id)
    if include_children:
        direct = workspace["materials"]
        by_child = workspace["child_materials"]
        return {"direct": direct, "children": by_child}
    return {"direct": workspace["materials"], "children": {}}


def get_node_concepts(
    session: Session,
    node_id: str,
    profile_id: str,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    workspace = TreeService(session).workspace(node_id, profile.id)
    return {"concepts": workspace["concepts"]}


def get_node_exercises(
    session: Session,
    node_id: str,
    profile_id: str,
    include_children: bool = True,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    scope_ids = TreeService(session).subtree_ids(node, include_children)
    exercises = list(
        session.scalars(
            select(Exercise)
            .where(
                Exercise.profile_id == profile.id,
                Exercise.node_id.in_(scope_ids),
            )
            .order_by(Exercise.created_at.desc(), Exercise.id.desc())
            .limit(100)
        )
    )
    counted: dict[str, int] = {exercise.id: 0 for exercise in exercises}
    if exercises:
        for (exercise_id,) in session.execute(
            select(ExerciseStep.exercise_id).where(ExerciseStep.exercise_id.in_(counted))
        ):
            counted[str(exercise_id)] += 1
    return {
        "exercises": [
            {
                "id": exercise.id,
                "title": exercise.title,
                "difficulty": exercise.difficulty,
                "step_count": counted[exercise.id],
                "node_id": exercise.node_id,
            }
            for exercise in exercises
        ]
    }


def get_node_quizzes(
    session: Session,
    node_id: str,
    profile_id: str,
    include_children: bool = True,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    scope_ids = TreeService(session).subtree_ids(node, include_children)
    activities = list(
        session.scalars(
            select(Activity)
            .where(
                Activity.profile_id == profile.id,
                Activity.type == "quiz",
                Activity.node_id.in_(scope_ids),
            )
            .order_by(Activity.created_at.desc(), Activity.id.desc())
            .limit(100)
        )
    )
    counted: dict[str, int] = {activity.id: 0 for activity in activities}
    if activities:
        for (activity_id,) in session.execute(
            select(Question.activity_id).where(Question.activity_id.in_(counted))
        ):
            counted[str(activity_id)] += 1
    return {
        "quizzes": [
            {
                "id": activity.id,
                "title": activity.title,
                "node_id": activity.node_id,
                "question_count": counted[activity.id],
            }
            for activity in activities
        ]
    }


def get_node_notes(
    session: Session,
    node_id: str,
    profile_id: str,
    include_children: bool = True,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    scope_ids = TreeService(session).subtree_ids(node, include_children)
    notes = list(
        session.scalars(
            select(Note)
            .where(
                Note.profile_id == profile.id,
                Note.node_id.in_(scope_ids),
            )
            .order_by(Note.pinned.desc(), Note.updated_at.desc())
            .limit(100)
        )
    )
    return {
        "notes": [
            {
                "id": note.id,
                "title": note.title,
                "tags": note.tags or [],
                "pinned": note.pinned,
                "node_id": note.node_id,
                "updated_at": (note.updated_at.isoformat() if note.updated_at else None),
            }
            for note in notes
        ]
    }


def get_node_context(
    session: Session,
    node_id: str,
    profile_id: str,
    scope: str = "subtree",
    query: str | None = None,
    max_chunks: int = 12,
    *,
    binding: ResolvedBinding | None = None,
) -> dict[str, Any]:
    from ..knowledge.context import (
        ContextError,
        ContextResolver,
        ContextScope,
        ContextSpec,
    )

    profile = _require_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
    _ensure_node_allowed(session, binding, node)
    if binding is not None and binding.allowed_node_ids is not None and scope == "course":
        raise ResourceError("course scope is not allowed for node-limited bindings")
    if query is not None and (not isinstance(query, str) or len(query) > 500):
        raise ResourceError("query must be at most 500 chars")
    if not isinstance(max_chunks, int) or isinstance(max_chunks, bool):
        raise ResourceError("max_chunks invalid")
    bounded = max(0, min(32, max_chunks))

    def no_embed(text: str) -> tuple[str, list[list[float]]] | None:
        del text
        return None

    resolver = ContextResolver(session, no_embed)
    allowed_node_ids = (
        list(binding.allowed_node_ids)
        if binding is not None and binding.allowed_node_ids is not None
        else None
    )
    token = set_active_profile(profile.id)
    try:
        bundle = resolver.resolve(
            ContextSpec(
                course_id=node.course_id,
                node_id=node.id,
                scope=ContextScope(scope),
                query=query,
                max_chunks=bounded,
                allowed_node_ids=allowed_node_ids,
            )
        )
    except (ContextError, ValueError) as error:
        raise ResourceError(str(error)) from error
    finally:
        reset_active_profile(token)
    return {
        "node_id": node.id,
        "course_id": node.course_id,
        "scope": scope,
        "stats": bundle.stats(),
        "rendered": bundle.render_prompt(),
    }


_CALLABLES: dict[str, Callable[..., dict[str, Any]]] = {
    "list_courses": list_courses,
    "get_node_overview": get_node_overview,
    "get_node_materials": get_node_materials,
    "get_node_concepts": get_node_concepts,
    "get_node_exercises": get_node_exercises,
    "get_node_quizzes": get_node_quizzes,
    "get_node_notes": get_node_notes,
    "get_node_flashcards": get_node_flashcards,
    "get_course_mistakes": get_course_mistakes,
    "get_course_plan": get_course_plan,
    "get_course_due": get_course_due,
    "get_node_context": get_node_context,
}

_FORBIDDEN_ARG_NAMES = frozenset(
    {"profile_id", "user_id", "tenant_id", "subject_id", "profile", "user"}
)


def _validated_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    spec = TOOL_SPEC_BY_NAME.get(tool_name)
    if spec is None or not is_allowed_tool(tool_name):
        raise ResourceError("unknown tool")
    if not isinstance(args, dict):
        raise ResourceError("invalid arguments")
    forbidden = _FORBIDDEN_ARG_NAMES.intersection(args)
    if forbidden:
        raise ResourceError("request-selected identity is not allowed")
    cleaned: dict[str, Any] = {}
    if spec.argument == "node":
        node_id = args.get("node_id")
        if not isinstance(node_id, str) or not node_id or len(node_id) > 64:
            raise ResourceError("node_id required")
        cleaned["node_id"] = node_id
        if tool_name in {
            "get_node_materials",
            "get_node_exercises",
            "get_node_quizzes",
            "get_node_notes",
            "get_node_flashcards",
        }:
            include_children = args.get("include_children", True)
            if not isinstance(include_children, bool):
                raise ResourceError("include_children invalid")
            cleaned["include_children"] = include_children
        if tool_name == "get_node_context":
            scope = args.get("scope", "subtree")
            if not isinstance(scope, str) or scope not in {"subtree", "node", "course"}:
                raise ResourceError("scope invalid")
            cleaned["scope"] = scope
            query = args.get("query")
            if query is not None:
                if not isinstance(query, str) or len(query) > 500:
                    raise ResourceError("query must be at most 500 chars")
                cleaned["query"] = query
            elif "query" in args:
                cleaned["query"] = None
            max_chunks = args.get("max_chunks", 12)
            if not isinstance(max_chunks, int) or isinstance(max_chunks, bool):
                raise ResourceError("max_chunks invalid")
            cleaned["max_chunks"] = max(0, min(32, max_chunks))
    elif spec.argument == "course":
        course_id = args.get("course_id")
        if not isinstance(course_id, str) or not course_id or len(course_id) > 64:
            raise ResourceError("course_id required")
        cleaned["course_id"] = course_id
    unknown = set(args) - set(cleaned)
    if unknown:
        # Unknown arguments are rejected rather than silently ignored.
        raise ResourceError("invalid arguments")
    return cleaned


def execute_tool(
    session: Session,
    binding: ResolvedBinding,
    tool_name: str,
    args: dict[str, Any],
    *,
    created_via: McpAuditVia = McpAuditVia.STDIO,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute one allowlisted read tool with binding bounds and audit."""
    current = now if now is not None else datetime.now(UTC)
    if tool_name in STAGE_TOOL_NAME_SET:
        return {"error": "stage_unavailable"}
    redacted = redact_tool_args(tool_name, args if isinstance(args, dict) else {})
    audit_tool = tool_name if is_allowed_tool(tool_name) else "mcp.unknown"
    try:
        if not is_allowed_tool(tool_name):
            raise ResourceError("unknown tool")
        spec = TOOL_SPEC_BY_NAME[tool_name]
        if spec.scope not in binding.scopes:
            raise ResourceError("forbidden_scope")
        binding = recheck_binding_for_use(session, binding, required_scope=spec.scope, now=current)
        if spec.scope == McpScope.PROPOSE.value:
            result = proposal_service.execute_mcp_tool(
                session, binding, tool_name, args, now=current
            )
        else:
            cleaned = _validated_args(tool_name, args)
            fn = _CALLABLES[tool_name]
            result = fn(session, profile_id=binding.profile_id, binding=binding, **cleaned)
    except ResourceError as error:
        record_audit(
            session,
            binding_id=binding.binding_id,
            user_id=binding.user_id,
            profile_id=binding.profile_id,
            created_via=created_via,
            tool=audit_tool,
            outcome=McpAuditOutcome.DENIED,
            details=redacted,
            now=current,
        )
        return {"error": str(error)}
    except McpError as error:
        record_audit(
            session,
            binding_id=binding.binding_id,
            user_id=binding.user_id,
            profile_id=binding.profile_id,
            created_via=created_via,
            tool=audit_tool,
            outcome=McpAuditOutcome.DENIED,
            details=redacted,
            now=current,
        )
        return {"error": error.code}
    except Exception as error:
        # Never leak raw args/content, exception text or tracebacks into logs.
        logger.error(
            "mcp_tool_failed tool=%s binding=%s error_class=%s",
            audit_tool,
            binding.binding_id,
            type(error).__name__,
        )
        record_audit(
            session,
            binding_id=binding.binding_id,
            user_id=binding.user_id,
            profile_id=binding.profile_id,
            created_via=created_via,
            tool=audit_tool,
            outcome=McpAuditOutcome.ERROR,
            details=redacted,
            now=current,
        )
        return {"error": "internal_error"}
    record_audit(
        session,
        binding_id=binding.binding_id,
        user_id=binding.user_id,
        profile_id=binding.profile_id,
        created_via=created_via,
        tool=audit_tool,
        outcome=McpAuditOutcome.OK,
        details=redacted,
        now=current,
    )
    return result


def execute_bound_tool(
    session_factory: sessionmaker[Session],
    token: str,
    tool_name: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Verify the binding token, execute one allowlisted tool, audit + commit."""
    if tool_name in STAGE_TOOL_NAME_SET:
        return {"error": "stage_unavailable"}
    with session_factory() as session:
        try:
            spec = TOOL_SPEC_BY_NAME.get(tool_name)
            required_scope = spec.scope if spec is not None else None
            binding = verify_binding_token(
                session,
                token,
                required_scope=required_scope,
                touch=True,
            )
        except McpError as error:
            # Fail closed; only a safe enum/code reaches the caller.
            return {"error": error.code}
        except SQLAlchemyError:
            return {"error": "epoch_unavailable"}
        result = execute_tool(session, binding, tool_name, args)
        session.commit()
        return result


__all__ = [
    "ResourceError",
    "execute_bound_tool",
    "execute_tool",
    "get_course_due",
    "get_course_mistakes",
    "get_course_plan",
    "get_node_concepts",
    "get_node_context",
    "get_node_exercises",
    "get_node_flashcards",
    "get_node_materials",
    "get_node_notes",
    "get_node_overview",
    "get_node_quizzes",
    "list_courses",
]
