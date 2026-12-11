import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..domain.models import (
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
from ..services.knowledge.tree import TreeService
from ..services.platform.metrics import exam_status
from ..services.study.exercise_kinds import CARD_KINDS
from .parsing import blocks_to_md

MCP_SERVER_NAME = "studyassistant"
MCP_INSTRUCTIONS = (
    "Read-only access to this learner's Study Assistant study resources. "
    "Nodes form a per-course tree (root = the course itself, up to 4 levels); "
    "every tool accepts a node_id and can roll up descendants via "
    "include_children. No write tools exist by design."
)

LIST_COURSES_DESC = "List the learner's courses with their root node ids."
GET_NODE_OVERVIEW_DESC = (
    "One node of the course tree: breadcrumb, summary, objectives, "
    "children, and per-resource counts (direct vs with children)."
)
GET_NODE_MATERIALS_DESC = (
    "Materials assigned to a node (optionally incl. its descendants), "
    "with read status and allocation rationale."
)
GET_NODE_CONCEPTS_DESC = (
    "Knowledge-graph concepts covering a node's subtree "
    "(name, description, which nodes cover them)."
)
GET_NODE_EXERCISES_DESC = (
    "Multi-step exercises placed at a node (optionally incl. "
    "descendants) with difficulty and step counts."
)
GET_NODE_QUIZZES_DESC = (
    "Quizzes placed at a node (optionally incl. descendants) with question counts."
)
GET_NODE_NOTES_DESC = (
    "Study notes placed at a node (optionally incl. descendants) with tags and update times."
)
GET_NODE_FLASHCARDS_DESC = (
    "Flashcards placed at a node (optionally incl. descendants): total, "
    "due count, and up to 10 due card fronts. Never returns card backs."
)
GET_COURSE_MISTAKES_DESC = (
    "Recent wrong answers for the student's course: top error tags, the last "
    "few wrong answers (activity, question type, tags) and active discovered "
    "error patterns. Aggregates only."
)
GET_COURSE_PLAN_DESC = (
    "Study-plan summary for the student's course: exam date, days left, open "
    "plan items (oldest due first, overdue flagged), and the exam-readiness "
    "estimate with its honest not-enough-data state."
)
GET_COURSE_DUE_DESC = (
    "Due-flashcards overview for the student's course: total cards, due "
    "count, and up to 10 due card fronts. Never returns card backs."
)
GET_NODE_CONTEXT_DESC = (
    "Resolve the same study context the in-app AI sees for a node: materials with "
    "index-card summaries, attached notes, covered concepts, ancestor AI hints, "
    "and numbered source excerpts (hybrid retrieval when query is given). Use "
    "get_node_overview for a cheap summary first."
)


class ResourceError(ValueError):
    pass


def _resolve_profile(session: Session, profile_id: str | None) -> Profile:
    statement = select(Profile).order_by(Profile.created_at, Profile.id)
    if profile_id is not None:
        statement = statement.where(Profile.id == profile_id)
    profile = session.scalars(statement.limit(1)).first()
    if profile is None:
        raise ResourceError("profile not found")
    return profile


def _scoped_node(session: Session, node_id: str, profile_id: str | None) -> TreeNode:
    try:
        node = TreeService(session).get(node_id)
    except ValueError as error:
        raise ResourceError(str(error)) from error
    if profile_id is not None:
        course = session.get(Course, node.course_id)
        if course is None or course.profile_id != profile_id:
            raise ResourceError("node not found")
    return node


def _list_courses(session: Session, profile_id: str | None = None) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    courses = list(
        session.scalars(
            select(Course)
            .where(Course.profile_id == profile.id, Course.archived_at.is_(None))
            .order_by(Course.title)
        )
    )
    roots = {
        root.course_id: root.id
        for root in session.scalars(select(TreeNode).where(TreeNode.is_root.is_(True)))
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


def _get_node_flashcards(
    session: Session,
    node_id: str,
    include_children: bool = True,
    profile_id: str | None = None,
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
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


def _get_course_due(
    session: Session, course_id: str, profile_id: str | None = None
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    _course_for_profile(session, course_id, profile)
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


def _get_course_mistakes(
    session: Session, course_id: str, profile_id: str | None = None
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    _course_for_profile(session, course_id, profile)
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
    patterns = list(
        session.scalars(
            select(ErrorPattern)
            .where(
                ErrorPattern.is_active.is_(True),
                ErrorPattern.is_system.is_(False),
            )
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


def _get_course_plan(
    session: Session, course_id: str, profile_id: str | None = None
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    course = _course_for_profile(session, course_id, profile)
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


def _get_node_overview(
    session: Session, node_id: str, profile_id: str | None = None
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    _scoped_node(session, node_id, profile.id)
    workspace = TreeService(session).workspace(node_id, profile.id)
    return {
        "node": workspace["node"],
        "children": workspace["children"],
        "counts": workspace["counts"],
    }


def _get_node_materials(
    session: Session,
    node_id: str,
    include_children: bool = True,
    profile_id: str | None = None,
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    _scoped_node(session, node_id, profile.id)
    workspace = TreeService(session).workspace(node_id, profile.id)
    if include_children:
        direct = workspace["materials"]
        by_child = workspace["child_materials"]
        return {"direct": direct, "children": by_child}
    return {"direct": workspace["materials"], "children": {}}


def _get_node_concepts(
    session: Session, node_id: str, profile_id: str | None = None
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    _scoped_node(session, node_id, profile.id)
    workspace = TreeService(session).workspace(node_id, profile.id)
    return {"concepts": workspace["concepts"]}


def _get_node_exercises(
    session: Session,
    node_id: str,
    include_children: bool = True,
    profile_id: str | None = None,
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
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


def _get_node_quizzes(
    session: Session,
    node_id: str,
    include_children: bool = True,
    profile_id: str | None = None,
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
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


def _get_node_notes(
    session: Session,
    node_id: str,
    include_children: bool = True,
    profile_id: str | None = None,
) -> dict[str, Any]:
    profile = _resolve_profile(session, profile_id)
    node = _scoped_node(session, node_id, profile.id)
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


def _get_node_context(
    session: Session,
    node_id: str,
    scope: str = "subtree",
    query: str | None = None,
    max_chunks: int = 12,
    profile_id: str | None = None,
) -> dict[str, Any]:
    from ..services.knowledge.context import (
        ContextError,
        ContextResolver,
        ContextScope,
        ContextSpec,
    )

    node = _scoped_node(session, node_id, profile_id)
    if query is not None and len(query) > 500:
        raise ResourceError("query must be at most 500 chars")

    def no_embed(text: str) -> tuple[str, list[list[float]]] | None:
        return None

    resolver = ContextResolver(session, no_embed)
    try:
        bundle = resolver.resolve(
            ContextSpec(
                course_id=node.course_id,
                node_id=node.id,
                scope=ContextScope(scope),
                query=query,
                max_chunks=max_chunks,
            )
        )
    except (ContextError, ValueError) as error:
        raise ResourceError(str(error)) from error
    return {
        "node_id": node.id,
        "course_id": node.course_id,
        "scope": scope,
        "stats": bundle.stats(),
        "rendered": bundle.render_prompt(),
    }


# Chat-callable resource tools (curated subset). `keyword` is the chat tool line,
# `arg` names the argument kind the chat resolves (currently only "node").
RESOURCE_TOOLS: list[dict[str, Any]] = [
    {
        "keyword": "COURSES",
        "name": "list_courses",
        "description": LIST_COURSES_DESC,
        "arg": None,
        "call": _list_courses,
    },
    {
        "keyword": "NODE_OVERVIEW",
        "name": "get_node_overview",
        "description": GET_NODE_OVERVIEW_DESC,
        "arg": "node",
        "call": _get_node_overview,
    },
    {
        "keyword": "NODE_MATERIALS",
        "name": "get_node_materials",
        "description": GET_NODE_MATERIALS_DESC,
        "arg": "node",
        "call": _get_node_materials,
        "kwargs": {"include_children": False},
    },
    {
        "keyword": "NODE_QUIZZES",
        "name": "get_node_quizzes",
        "description": GET_NODE_QUIZZES_DESC,
        "arg": "node",
        "call": _get_node_quizzes,
    },
    {
        "keyword": "NODE_EXERCISES",
        "name": "get_node_exercises",
        "description": GET_NODE_EXERCISES_DESC,
        "arg": "node",
        "call": _get_node_exercises,
    },
    {
        "keyword": "NODE_NOTES",
        "name": "get_node_notes",
        "description": GET_NODE_NOTES_DESC,
        "arg": "node",
        "call": _get_node_notes,
    },
    {
        "keyword": "NODE_CONCEPTS",
        "name": "get_node_concepts",
        "description": GET_NODE_CONCEPTS_DESC,
        "arg": "node",
        "call": _get_node_concepts,
    },
    {
        "keyword": "NODE_FLASHCARDS",
        "name": "get_node_flashcards",
        "description": GET_NODE_FLASHCARDS_DESC,
        "arg": "node",
        "call": _get_node_flashcards,
    },
    {
        "keyword": "MISTAKES",
        "name": "get_course_mistakes",
        "description": GET_COURSE_MISTAKES_DESC,
        "arg": "course",
        "call": _get_course_mistakes,
    },
    {
        "keyword": "PLAN",
        "name": "get_course_plan",
        "description": GET_COURSE_PLAN_DESC,
        "arg": "course",
        "call": _get_course_plan,
    },
    {
        "keyword": "DUE",
        "name": "get_course_due",
        "description": GET_COURSE_DUE_DESC,
        "arg": "course",
        "call": _get_course_due,
    },
]

RESOURCE_TOOL_BY_KEYWORD = {tool["keyword"]: tool for tool in RESOURCE_TOOLS}


def _visible_resource_tools(
    bound_tool_keys: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    if bound_tool_keys is None:
        return list(RESOURCE_TOOLS)
    return [tool for tool in RESOURCE_TOOLS if tool["keyword"] in bound_tool_keys]


def resource_native_schemas(
    bound_tool_keys: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for tool in _visible_resource_tools(bound_tool_keys):
        if tool["arg"] == "node":
            parameters: dict[str, Any] = {
                "type": "object",
                "properties": {
                    "node": {
                        "type": "string",
                        "description": "A node handle (T#) from the "
                        "referenceable-items manifest, or 'here' for the "
                        "current node",
                    }
                },
                "required": ["node"],
                "additionalProperties": False,
            }
        else:
            parameters = {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            }
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": tool["keyword"],
                    "description": tool["description"],
                    "parameters": parameters,
                },
            }
        )
    return schemas


def build_resource_tool_doc(
    bound_tool_keys: frozenset[str] | None = None,
) -> str:
    sections = [
        "You may also browse the learner's data with these read-only tools. "
        "Emit EXACTLY one tool line, nothing else:"
    ]
    for tool in _visible_resource_tools(bound_tool_keys):
        keyword = tool["keyword"]
        body = f"{keyword} <node>" if tool["arg"] == "node" else keyword
        lines = [body, f"  {tool['description'].splitlines()[0]}"]
        if tool["arg"] == "node":
            lines.append(
                "    <node>: a node handle (T#) from the referenceable-items "
                "manifest, or 'here' for the current node"
            )
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def create_resource_server(session_factory: sessionmaker[Session]) -> MCPServer:
    server = MCPServer(name=MCP_SERVER_NAME, instructions=MCP_INSTRUCTIONS)

    def run(fn: Callable[[Session], Any]) -> Any:
        with session_factory() as session:
            try:
                return fn(session)
            except ResourceError as error:
                return {"error": str(error)}

    @server.tool(name="list_courses", description=LIST_COURSES_DESC)
    def list_courses(profile_id: str | None = None) -> Any:
        return run(lambda session: _list_courses(session, profile_id))

    @server.tool(name="get_node_overview", description=GET_NODE_OVERVIEW_DESC)
    def get_node_overview(node_id: str, profile_id: str | None = None) -> Any:
        return run(lambda session: _get_node_overview(session, node_id, profile_id))

    @server.tool(name="get_node_materials", description=GET_NODE_MATERIALS_DESC)
    def get_node_materials(
        node_id: str, include_children: bool = True, profile_id: str | None = None
    ) -> Any:
        return run(
            lambda session: _get_node_materials(session, node_id, include_children, profile_id)
        )

    @server.tool(name="get_node_concepts", description=GET_NODE_CONCEPTS_DESC)
    def get_node_concepts(node_id: str, profile_id: str | None = None) -> Any:
        return run(lambda session: _get_node_concepts(session, node_id, profile_id))

    @server.tool(name="get_node_exercises", description=GET_NODE_EXERCISES_DESC)
    def get_node_exercises(
        node_id: str, include_children: bool = True, profile_id: str | None = None
    ) -> Any:
        return run(
            lambda session: _get_node_exercises(session, node_id, include_children, profile_id)
        )

    @server.tool(name="get_node_quizzes", description=GET_NODE_QUIZZES_DESC)
    def get_node_quizzes(
        node_id: str, include_children: bool = True, profile_id: str | None = None
    ) -> Any:
        return run(
            lambda session: _get_node_quizzes(session, node_id, include_children, profile_id)
        )

    @server.tool(name="get_node_notes", description=GET_NODE_NOTES_DESC)
    def get_node_notes(
        node_id: str, include_children: bool = True, profile_id: str | None = None
    ) -> Any:
        return run(lambda session: _get_node_notes(session, node_id, include_children, profile_id))

    @server.tool(name="get_node_flashcards", description=GET_NODE_FLASHCARDS_DESC)
    def get_node_flashcards(
        node_id: str, include_children: bool = True, profile_id: str | None = None
    ) -> Any:
        return run(
            lambda session: _get_node_flashcards(session, node_id, include_children, profile_id)
        )

    @server.tool(name="get_course_mistakes", description=GET_COURSE_MISTAKES_DESC)
    def get_course_mistakes(course_id: str, profile_id: str | None = None) -> Any:
        return run(lambda session: _get_course_mistakes(session, course_id, profile_id))

    @server.tool(name="get_course_plan", description=GET_COURSE_PLAN_DESC)
    def get_course_plan(course_id: str, profile_id: str | None = None) -> Any:
        return run(lambda session: _get_course_plan(session, course_id, profile_id))

    @server.tool(name="get_course_due", description=GET_COURSE_DUE_DESC)
    def get_course_due(course_id: str, profile_id: str | None = None) -> Any:
        return run(lambda session: _get_course_due(session, course_id, profile_id))

    @server.tool(name="get_node_context", description=GET_NODE_CONTEXT_DESC)
    def get_node_context(
        node_id: str,
        scope: str = "subtree",
        query: str | None = None,
        max_chunks: int = 12,
        profile_id: str | None = None,
    ) -> Any:
        return run(
            lambda session: _get_node_context(
                session, node_id, scope, query, max_chunks, profile_id
            )
        )

    return server


def run_mcp_stdio() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    from ..core.config import get_settings
    from ..storage.db import make_engine, make_session_factory

    settings = get_settings()
    if not settings.db_path.exists():
        raise SystemExit(f"no database at {settings.db_path} — start the app once before using MCP")
    engine = make_engine(settings.db_path)
    server = create_resource_server(make_session_factory(engine))
    server.run(transport="stdio")
