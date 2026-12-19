import base64
import json
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import __version__
from ..ai.gateway import ProviderError, TaskUnassigned
from ..ai.providers.errors import sanitize_provider_error
from ..ai.tokenizers import embedding_accounting, token_count
from ..core.vocab import AttemptMode, QuestionType
from ..domain.models import (
    Activity,
    AiInteraction,
    Answer,
    Attempt,
    Concept,
    ItemStat,
    Mistake,
    Question,
    QuizHelpEvent,
    TreeNode,
    utcnow,
)
from ..math.code import code_public_input
from ..math.composite import composite_public_input
from ..math.tables import table_public_input
from ..ocr.notes_ocr import NotesOcrEngine
from ..pipelines.qpkg import build_qpkg, read_qpkg
from ..pipelines.quizgen import (
    QuizgenError,
    QuizgenService,
    validate_question,
)
from ..services.knowledge.context import (
    ContextBundle,
    ContextError,
    ContextParams,
    ContextResolver,
)
from ..services.knowledge.tree import TreeError, TreeService
from ..services.platform.chat.service import ChatService
from ..services.platform.generation_language import language_for_generation
from ..services.platform.profiles import ensure_default_profile
from ..services.study.elo import EloService, rating_to_difficulty
from ..services.study.exercise_rubric import (
    RubricError,
    RubricGrader,
    rubric_public_input,
)
from ..services.study.exercise_structs import public_input
from ..services.study.grading import GradeResult, grade
from ..services.study.inbox import InboxService
from ..services.study.patterns import ErrorPatternService
from ..services.study.tutor import TutorError, TutorService
from .deps import get_session, owned_course_or_404

router = APIRouter(prefix="/quiz", tags=["quiz"])


class GenerateIn(ContextParams):
    course_id: str
    node_id: str | None = None
    concept_id: str | None = None
    count: int = Field(default=8, ge=1, le=30)
    difficulty: int | None = Field(default=None, ge=1, le=5)
    topic: str | None = Field(default=None, max_length=300)
    skill: str | None = Field(default=None, max_length=20)
    question_types: list[QuestionType] | None = None
    shuffle: bool = False
    time_limit_sec: int | None = Field(default=None, ge=60, le=14400)
    output_language: str | None = Field(
        default=None, pattern=r"^(auto|[a-z]{2,3}(?:-[a-z0-9]{2,8})?)$"
    )


class QuestionOut(BaseModel):
    id: str
    type: QuestionType
    stem: list[dict[str, Any]]
    options: list[dict[str, Any]] | None
    difficulty: float | None
    bloom: str | None
    skill: str | None
    expected_time_sec: int | None
    flag: str
    input: dict[str, Any] | None = None


class ActivityOut(BaseModel):
    id: str
    title: str
    type: str
    course_id: str | None
    node_id: str | None
    question_count: int
    time_limit_sec: int | None = None


class AnswerIn(BaseModel):
    question_id: str
    response: Any
    time_ms: int | None = None
    input_mode: str | None = None
    strokes: list[dict[str, Any]] | None = None


class FeedbackOut(BaseModel):
    correct: bool
    partial_credit: float
    graded_by: str | None
    feedback: list[dict[str, Any]]
    error_tags: list[str]
    explanation: list[dict[str, Any]]
    deferred: bool = False


class AttemptOut(BaseModel):
    id: str
    activity_id: str
    mode: str
    started_at: str
    deadline_at: str | None
    finished_at: str | None
    score: float | None


class AttemptListItemOut(BaseModel):
    id: str
    activity_id: str
    title: str
    mode: AttemptMode
    started_at: str
    finished_at: str | None
    score: float | None


class MistakeListItemOut(BaseModel):
    id: str
    question_id: str
    activity_id: str
    activity_title: str
    course_id: str
    node_id: str | None = None
    node_title: str | None = None
    stem_excerpt: str
    error_tags: list[str]
    created_at: str


class QuestionCheckOut(BaseModel):
    index: int
    ok: bool
    problems: list[str]


class CaqImportOut(BaseModel):
    dry_run: bool
    results: list[QuestionCheckOut]
    valid: int
    total: int
    activity: ActivityOut | None = None


class QuizDeletedOut(BaseModel):
    deleted_item_id: str


class QuizHelpEntryOut(BaseModel):
    level: int
    markdown: str
    created_at: str


class ReportAnswerOut(BaseModel):
    question_id: str
    correct: bool | None
    partial_credit: float | None
    error_tags: list[str]
    stem_excerpt: str
    question_type: str | None = None
    response: Any | None = None


class AttemptReportOut(BaseModel):
    attempt: AttemptOut
    answers: list[ReportAnswerOut]


class InboxPathOut(BaseModel):
    path: str


def _activity_out(activity: Activity, question_count: int) -> ActivityOut:
    return ActivityOut(
        id=activity.id,
        title=activity.title,
        type=activity.type,
        course_id=activity.course_id,
        node_id=activity.node_id,
        question_count=question_count,
        time_limit_sec=activity.time_limit_sec,
    )


def _question_input(question: Question) -> dict[str, Any] | None:
    if question.type == "numberline":
        domain = (question.answer or {}).get("domain")
        if not isinstance(domain, dict):
            return None
        dmin = domain.get("min")
        dmax = domain.get("max")
        if not isinstance(dmin, (int, float)) or not isinstance(dmax, (int, float)):
            return None
        return {"widget": "numberline", "min": dmin, "max": dmax}
    if question.type == "table_fill":
        return table_public_input(question.answer or {})
    if question.type == "composite":
        return composite_public_input(question.answer or {})
    if question.type == "graph_read":
        mode = (question.answer or {}).get("mode")
        if mode in ("value", "point"):
            return {"widget": "graph_read", "mode": mode}
        return None
    if question.type == "code":
        return code_public_input(question.answer or {})
    if question.type == "matching":
        return public_input("matching", question.answer or {}, question.id)
    if question.type == "ordering":
        return public_input("ordering", question.answer or {}, question.id)
    if question.type == "cloze":
        return public_input("fill_blank", question.answer or {}, question.id)
    if question.type == "essay":
        return rubric_public_input("explain", question.answer or {})
    return None


def _question_out(question: Question) -> QuestionOut:
    return QuestionOut(
        id=question.id,
        type=QuestionType(question.type),
        stem=cast(list[dict[str, Any]], question.stem),
        options=cast(list[dict[str, Any]], question.options),
        difficulty=question.difficulty,
        bloom=question.bloom,
        skill=question.skill,
        expected_time_sec=question.expected_time_sec,
        flag=question.flag,
        input=_question_input(question),
    )


@router.post("/generate", response_model=ActivityOut, status_code=201)
def generate_quiz(
    body: GenerateIn,
    request: Request,
    session: Session = Depends(get_session),
) -> ActivityOut:
    profile = ensure_default_profile(session)
    owned_course_or_404(session, body.course_id)
    node = None
    try:
        placement_node_id = TreeService(session).placement_node(body.course_id, body.node_id)
    except TreeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if placement_node_id is not None:
        body.node_id = placement_node_id
        node = TreeService(session).get(placement_node_id)
        body.course_id = node.course_id
    if body.concept_id is not None:
        concept = session.get(Concept, body.concept_id)
        if concept is None:
            raise HTTPException(status_code=404, detail="concept not found")
        if concept.course_id != body.course_id:
            raise HTTPException(status_code=422, detail="concept belongs to a different course")
        body.topic = concept.name
    scope_context: ContextBundle | None = None
    try:
        scope_context = ContextResolver(session, request.app.state.embedder.embed).resolve(
            body.to_spec(course_id=body.course_id, node_id=body.node_id, query=body.topic)
        )
    except ContextError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    title_topic = body.topic
    if title_topic is None and node is not None and not node.is_root:
        title_topic = node.title
    if body.difficulty is None and (body.topic or (node is not None and not node.is_root)):
        focus_concept = body.topic or (node.title if node is not None else None)
        rating = EloService(session).student_rating(profile.id, focus_concept or "", body.skill)
        if rating is not None:
            body.difficulty = rating_to_difficulty(rating)
    try:
        language = language_for_generation(
            session,
            course_id=body.course_id,
            profile=profile,
            request_value=body.output_language,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"output_language: {error}") from error
    activity = Activity(
        profile_id=profile.id,
        course_id=body.course_id,
        node_id=body.node_id,
        type="quiz",
        title=(
            f"{title_topic} · {time.strftime('%Y-%m-%d %H:%M')}"
            if title_topic
            else f"Quiz · {time.strftime('%Y-%m-%d %H:%M')}"
        ),
        time_limit_sec=body.time_limit_sec,
        config={
            "count": body.count,
            "difficulty": body.difficulty,
            **({"topic": body.topic} if body.topic else {}),
            **({"skill": body.skill} if body.skill else {}),
            **({"question_types": body.question_types} if body.question_types else {}),
            **({"shuffle": True} if body.shuffle else {}),
        },
    )
    session.add(activity)
    session.commit()
    try:
        service = QuizgenService(session, request.app.state.gateway)
        questions, _problems = service.generate(
            activity,
            count=body.count,
            difficulty=body.difficulty,
            context=scope_context,
            topic=body.topic,
            skill=body.skill,
            question_types=body.question_types,
            shuffle=body.shuffle,
            language=language,
        )
    except QuizgenError as error:
        session.delete(activity)
        session.commit()
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (TaskUnassigned, ProviderError) as error:
        session.delete(activity)
        session.commit()
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    except Exception:
        session.delete(activity)
        session.commit()
        raise
    session.commit()
    return _activity_out(activity, len(questions))


@router.get("/attempts", response_model=list[AttemptListItemOut])
def list_attempts(
    course_id: str | None = None, session: Session = Depends(get_session)
) -> list[dict[str, Any]]:
    profile = ensure_default_profile(session)
    statement = (
        select(Attempt, Activity)
        .join(Activity, Attempt.activity_id == Activity.id)
        .where(Activity.profile_id == profile.id)
    )
    if course_id is not None:
        statement = statement.where(Activity.course_id == course_id)
    rows = session.execute(
        statement.order_by(Attempt.started_at.desc(), Attempt.id.desc()).limit(50)
    ).all()
    return [
        {
            "id": attempt.id,
            "activity_id": attempt.activity_id,
            "title": activity.title,
            "mode": attempt.mode,
            "started_at": attempt.started_at.isoformat(),
            "finished_at": (attempt.finished_at.isoformat() if attempt.finished_at else None),
            "score": attempt.score,
        }
        for attempt, activity in rows
    ]


@router.get("/mistakes", response_model=list[MistakeListItemOut])
def list_mistakes(
    course_id: str | None = None, session: Session = Depends(get_session)
) -> list[dict[str, Any]]:
    profile = ensure_default_profile(session)
    statement = (
        select(Mistake, Question, Activity)
        .join(Question, Mistake.question_id == Question.id)
        .join(Activity, Question.activity_id == Activity.id)
        .where(Mistake.profile_id == profile.id)
    )
    if course_id is not None:
        statement = statement.where(Activity.course_id == course_id)
    rows = session.execute(
        statement.order_by(Mistake.created_at.desc(), Mistake.id.desc()).limit(100)
    ).all()
    result: list[dict[str, Any]] = []
    for mistake, question, activity in rows:
        node = session.get(TreeNode, activity.node_id) if activity.node_id is not None else None
        result.append(
            {
                "id": mistake.id,
                "question_id": mistake.question_id,
                "activity_id": activity.id,
                "activity_title": activity.title,
                "course_id": activity.course_id,
                "node_id": activity.node_id,
                "node_title": node.title if node is not None else None,
                "stem_excerpt": (question.stem[0].get("md", "")[:100] if question.stem else ""),
                "error_tags": mistake.error_tags or [],
                "created_at": mistake.created_at.isoformat(),
            }
        )
    return result


def _blocks_to_md(blocks: Sequence[Mapping[str, Any]] | None) -> str:
    if not blocks:
        return ""
    parts: list[str] = []
    for block in blocks:
        if block.get("type") == "text" and block.get("md"):
            parts.append(str(block["md"]))
        elif block.get("latex"):
            parts.append(f"$${block['latex']}$$")
    return "\n\n".join(parts)


def _answer_to_caq(qtype: str, answer: Mapping[str, Any]) -> Any:
    if qtype == "single":
        return answer.get("index")
    if qtype == "multi":
        return answer.get("indices")
    if qtype in (
        "numberline",
        "table_fill",
        "composite",
        "graph_read",
        "matching",
        "ordering",
        "cloze",
        "essay",
    ):
        return answer
    if qtype == "code":
        return {
            key: answer[key] for key in ("starter_code", "tests", "timeout_ms") if key in answer
        }
    return answer.get("value")


def _caq_document(activity: Activity, questions: list[Question]) -> dict[str, Any]:
    return {
        "$schema": "saq/v1",
        "title": activity.title,
        "questions": [
            {
                "id": f"q{index}",
                "type": question.type,
                "stem_md": _blocks_to_md(question.stem),
                **(
                    {"options_md": [_blocks_to_md([option]) for option in question.options]}
                    if question.options
                    else {}
                ),
                "answer": _answer_to_caq(question.type, question.answer or {}),
                "explanation_md": _blocks_to_md(question.explanation),
                "concepts": question.tags or [],
                **({"skill": question.skill} if question.skill else {}),
                **({"bloom": question.bloom} if question.bloom else {}),
                **({"difficulty": question.difficulty} if question.difficulty else {}),
                **(
                    {"expected_time_sec": question.expected_time_sec}
                    if question.expected_time_sec
                    else {}
                ),
                **(
                    {"misconceptions": question.distractor_misconceptions}
                    if question.distractor_misconceptions
                    else {}
                ),
                **({"sympy_check": question.sympy_check} if question.sympy_check else {}),
            }
            for index, question in enumerate(questions, start=1)
        ],
    }


@router.get("/activities/{activity_id}/export")
def export_caq(activity_id: str, session: Session = Depends(get_session)) -> Response:
    profile = ensure_default_profile(session)
    activity = session.get(Activity, activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="quiz not found")
    questions = list(
        session.scalars(
            select(Question)
            .where(Question.activity_id == activity_id)
            .order_by(Question.created_at, Question.id)
        )
    )
    document = _caq_document(activity, questions)
    return Response(
        content=json.dumps(document, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="quiz-{activity_id}.caq.json"'},
    )


@router.get("/activities/{activity_id}/export-qpkg")
def export_qpkg(activity_id: str, session: Session = Depends(get_session)) -> Response:
    profile = ensure_default_profile(session)
    activity = session.get(Activity, activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="quiz not found")
    questions = list(
        session.scalars(
            select(Question)
            .where(Question.activity_id == activity_id)
            .order_by(Question.created_at, Question.id)
        )
    )
    package = build_qpkg(_caq_document(activity, questions), f"Study Assistant {__version__}")
    return Response(
        content=package,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="quiz-{activity_id}.qpkg"'},
    )


@router.post("/import-qpkg", status_code=200, response_model=CaqImportOut)
async def import_qpkg(
    file: UploadFile,
    course_id: str,
    dry_run: bool = False,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    data = await file.read()
    content = read_qpkg(data)
    document = content.document
    if not isinstance(document.get("questions"), list):
        raise HTTPException(status_code=422, detail="quiz.json has no questions list")
    body = CaqDocument(
        title=str(document.get("title", "Imported package")),
        questions=document["questions"],
    )
    return import_caq(body, dry_run=dry_run, course_id=course_id, session=session)


class CaqDocument(BaseModel):
    model_config = ConfigDict(extra="allow")

    title: str = "Imported quiz"
    questions: list[dict[str, Any]] = Field(min_length=1, max_length=50)


def _normalize_caq_question(raw: dict[str, Any]) -> dict[str, Any]:
    qtype = raw.get("type")
    answer = raw.get("answer")
    if not isinstance(answer, dict):
        if qtype == "single" and isinstance(answer, int) and not isinstance(answer, bool):
            answer = {"index": answer}
        elif qtype == "multi" and isinstance(answer, list):
            answer = {"indices": answer}
        elif (qtype == "truefalse" and isinstance(answer, bool)) or (
            qtype in ("text", "equation") and isinstance(answer, str)
        ):
            answer = {"value": answer}
        elif qtype == "numeric" and isinstance(answer, (int, float)):
            answer = {"value": answer, "tolerance": 1e-6}
        else:
            answer = {}
    draft = dict(raw)
    draft["answer"] = answer
    if "stem_md" not in draft and isinstance(raw.get("stem"), list):
        draft["stem_md"] = _blocks_to_md(raw["stem"])
    if "explanation_md" not in draft and isinstance(raw.get("explanation"), list):
        draft["explanation_md"] = _blocks_to_md(raw["explanation"])
    return draft


def _question_from_draft(
    activity_id: str, draft: dict[str, Any], provenance: dict[str, Any], ok: bool
) -> Question:
    return Question(
        activity_id=activity_id,
        type=draft["type"],
        stem=[{"type": "text", "md": draft.get("stem_md", "")}],
        options=(
            [{"type": "text", "md": option} for option in draft["options_md"]]
            if draft.get("options_md")
            else None
        ),
        answer=draft.get("answer", {}),
        explanation=[{"type": "text", "md": draft.get("explanation_md", "")}],
        difficulty=float(draft.get("difficulty", 3) or 3),
        bloom=draft.get("bloom"),
        skill=draft.get("skill"),
        concept_ids=[],
        expected_time_sec=int(draft.get("expected_time_sec", 60) or 60),
        source_refs=None,
        distractor_misconceptions=draft.get("misconceptions"),
        sympy_check=draft.get("sympy_check"),
        tags=draft.get("concepts"),
        provenance=provenance,
        flag="ok" if ok else "review",
    )


@router.post("/import", response_model=CaqImportOut)
def import_caq(
    body: CaqDocument,
    course_id: str,
    dry_run: bool = True,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    node_id = TreeService(session).ensure_root(course_id).id
    drafts: list[tuple[dict[str, Any], list[str]]] = []
    results: list[dict[str, Any]] = []
    for index, raw in enumerate(body.questions):
        draft = _normalize_caq_question(raw)
        problems = validate_question(draft, index)
        drafts.append((draft, problems))
        results.append({"index": index, "ok": not problems, "problems": problems})
    valid = sum(1 for result in results if result["ok"])
    if dry_run:
        return {"dry_run": True, "results": results, "valid": valid, "total": len(results)}
    activity = Activity(
        profile_id=profile.id,
        course_id=course_id,
        node_id=node_id,
        type="quiz",
        title=body.title.strip() or "Imported quiz",
        config={"imported": True},
        generated_from={"format": "saq/v1"},
    )
    session.add(activity)
    session.flush()
    for draft, problems in drafts:
        session.add(
            _question_from_draft(activity.id, draft, {"imported_from": "saq/v1"}, not problems)
        )
    session.commit()
    return {
        "dry_run": False,
        "results": results,
        "valid": valid,
        "total": len(results),
        "activity": _activity_out(activity, len(drafts)),
    }


@router.get("/activities", response_model=list[ActivityOut])
def list_quizzes(
    course_id: str | None = None,
    node_id: str | None = None,
    include_children: bool = True,
    session: Session = Depends(get_session),
) -> list[ActivityOut]:
    profile = ensure_default_profile(session)
    statement = select(Activity).where(Activity.profile_id == profile.id, Activity.type == "quiz")
    if node_id is not None:
        scope_ids = TreeService(session).scoped_node_ids(node_id, include_children)
        statement = statement.where(Activity.node_id.in_(scope_ids))
    elif course_id is not None:
        statement = statement.where(Activity.course_id == course_id)
    activities = session.scalars(
        statement.order_by(Activity.created_at.desc(), Activity.id.desc()).limit(50)
    )
    result = []
    for activity in activities:
        count = len(
            session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
        )
        result.append(_activity_out(activity, count))
    return result


@router.get("/activities/{activity_id}", response_model=ActivityOut)
def get_quiz(activity_id: str, session: Session = Depends(get_session)) -> ActivityOut:
    profile = ensure_default_profile(session)
    activity = session.scalar(
        select(Activity).where(Activity.id == activity_id, Activity.profile_id == profile.id)
    )
    if activity is None:
        raise HTTPException(status_code=404, detail="quiz not found")
    count = len(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
    )
    return _activity_out(activity, count)


class QuizRename(BaseModel):
    title: str = Field(min_length=1, max_length=300)


@router.patch("/activities/{activity_id}", response_model=ActivityOut)
def rename_quiz(
    activity_id: str, body: QuizRename, session: Session = Depends(get_session)
) -> ActivityOut:
    profile = ensure_default_profile(session)
    activity = session.scalar(
        select(Activity).where(Activity.id == activity_id, Activity.profile_id == profile.id)
    )
    if activity is None:
        raise HTTPException(status_code=404, detail="quiz not found")
    activity.title = body.title.strip()[:300] or activity.title
    session.commit()
    count = len(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
    )
    return _activity_out(activity, count)


class QuizMove(BaseModel):
    node_id: str | None = None


@router.patch("/activities/{activity_id}/move", response_model=ActivityOut)
def move_quiz(
    activity_id: str, body: QuizMove, session: Session = Depends(get_session)
) -> ActivityOut:
    profile = ensure_default_profile(session)
    activity = session.scalar(
        select(Activity).where(Activity.id == activity_id, Activity.profile_id == profile.id)
    )
    if activity is None:
        raise HTTPException(status_code=404, detail="quiz not found")
    try:
        activity.node_id = TreeService(session).placement_node(activity.course_id, body.node_id)
    except TreeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    count = len(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
    )
    return _activity_out(activity, count)


class QuizTimeLimit(BaseModel):
    time_limit_sec: int | None = Field(default=None, ge=60, le=14400)


@router.patch("/activities/{activity_id}/time-limit", response_model=ActivityOut)
def set_quiz_time_limit(
    activity_id: str, body: QuizTimeLimit, session: Session = Depends(get_session)
) -> ActivityOut:
    profile = ensure_default_profile(session)
    activity = session.scalar(
        select(Activity).where(Activity.id == activity_id, Activity.profile_id == profile.id)
    )
    if activity is None:
        raise HTTPException(status_code=404, detail="quiz not found")
    activity.time_limit_sec = body.time_limit_sec
    session.commit()
    count = len(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
    )
    return _activity_out(activity, count)


@router.delete("/activities/{activity_id}", response_model=QuizDeletedOut)
def delete_quiz(activity_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    activity = session.scalar(
        select(Activity).where(Activity.id == activity_id, Activity.profile_id == profile.id)
    )
    if activity is None:
        raise HTTPException(status_code=404, detail="quiz not found")
    from ..services.platform import trash

    deleted_item_id = trash.snapshot(session, "quiz", activity.id, activity.title, profile.id)
    attempt_ids = list(
        session.scalars(select(Attempt.id).where(Attempt.activity_id == activity.id))
    )
    question_ids = list(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id))
    )
    if attempt_ids:
        session.execute(delete(QuizHelpEvent).where(QuizHelpEvent.attempt_id.in_(attempt_ids)))
        session.execute(delete(Answer).where(Answer.attempt_id.in_(attempt_ids)))
        session.execute(delete(Attempt).where(Attempt.id.in_(attempt_ids)))
    if question_ids:
        session.execute(delete(Mistake).where(Mistake.question_id.in_(question_ids)))
        session.execute(delete(ItemStat).where(ItemStat.question_id.in_(question_ids)))
        session.execute(delete(Question).where(Question.id.in_(question_ids)))
    session.delete(activity)
    session.commit()
    return {"deleted_item_id": deleted_item_id}


@router.get("/activities/{activity_id}/questions", response_model=list[QuestionOut])
def quiz_questions(activity_id: str, session: Session = Depends(get_session)) -> list[QuestionOut]:
    questions = session.scalars(
        select(Question)
        .where(Question.activity_id == activity_id)
        .order_by(Question.created_at, Question.id)
    )
    return [_question_out(question) for question in questions]


class AnswerKeyEntryOut(BaseModel):
    question_id: str
    type: str
    key: str


@router.get(
    "/activities/{activity_id}/answer-key",
    response_model=list[AnswerKeyEntryOut],
)
def quiz_answer_key(
    activity_id: str, session: Session = Depends(get_session)
) -> list[AnswerKeyEntryOut]:
    from ..services.study.answer_key import answer_key_text

    questions = session.scalars(
        select(Question)
        .where(Question.activity_id == activity_id)
        .order_by(Question.created_at, Question.id)
    )
    return [
        AnswerKeyEntryOut(
            question_id=question.id,
            type=question.type,
            key=answer_key_text(question),
        )
        for question in questions
    ]


@router.post("/activities/{activity_id}/attempts", response_model=AttemptOut, status_code=201)
def start_attempt(
    activity_id: str,
    mode: str = AttemptMode.PRACTICE,
    session: Session = Depends(get_session),
) -> AttemptOut:
    profile = ensure_default_profile(session)
    activity = session.get(Activity, activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="quiz not found")
    if mode not in (AttemptMode.PRACTICE, AttemptMode.EXAM):
        raise HTTPException(status_code=422, detail="mode must be practice or exam")
    attempt = Attempt(activity_id=activity_id, mode=mode)
    if activity.time_limit_sec is not None:
        attempt.deadline_at = utcnow() + timedelta(seconds=activity.time_limit_sec)
    session.add(attempt)
    session.commit()
    return _attempt_out(attempt)


def _iso_or_none(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _finish_attempt(
    session: Session, attempt: Attempt, activity: Activity, finished_at: datetime | None = None
) -> Attempt:
    if attempt.finished_at is not None:
        return attempt
    answers = list(session.scalars(select(Answer).where(Answer.attempt_id == attempt.id)))
    total = len(
        session.scalars(select(Question.id).where(Question.activity_id == activity.id)).all()
    )
    score = 0.0
    for answer in answers:
        score += answer.partial_credit or 0.0
    attempt.score = round(score / total, 4) if total else 0.0
    attempt.finished_at = finished_at if finished_at is not None else utcnow()
    return attempt


def _auto_submit_if_expired(session: Session, attempt: Attempt, activity: Activity) -> bool:
    if attempt.finished_at is not None or attempt.deadline_at is None:
        return False
    deadline = attempt.deadline_at
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=UTC)
    if utcnow() <= deadline:
        return False
    _finish_attempt(session, attempt, activity, finished_at=deadline)
    return True


def _attempt_out(attempt: Attempt) -> AttemptOut:
    return AttemptOut(
        id=attempt.id,
        activity_id=attempt.activity_id,
        mode=attempt.mode,
        started_at=_iso_or_none(attempt.started_at) or "",
        deadline_at=_iso_or_none(attempt.deadline_at),
        finished_at=_iso_or_none(attempt.finished_at),
        score=attempt.score,
    )


@router.post("/attempts/{attempt_id}/answers", response_model=FeedbackOut)
def submit_answer(
    attempt_id: str,
    body: AnswerIn,
    request: Request,
    session: Session = Depends(get_session),
) -> FeedbackOut:
    profile = ensure_default_profile(session)
    attempt = session.get(Attempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="attempt not found")
    activity = session.get(Activity, attempt.activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="attempt not found")
    if attempt.finished_at is not None:
        raise HTTPException(status_code=422, detail="attempt already finished")
    if _auto_submit_if_expired(session, attempt, activity):
        session.commit()
        raise HTTPException(status_code=422, detail="attempt_closed")
    question = session.get(Question, body.question_id)
    if question is None or question.activity_id != activity.id:
        raise HTTPException(status_code=404, detail="question not in this quiz")

    if question.type == "essay":
        if not isinstance(body.response, str) or not body.response.strip():
            raise HTTPException(status_code=422, detail="string response required")
        grader = RubricGrader(session, request.app.state.gateway)
        try:
            assessment = grader.grade(
                None,
                question.answer or {},
                body.response.strip(),
                course_id=activity.course_id,
            )
        except (RubricError, TaskUnassigned, ProviderError) as error:
            session.rollback()
            raise HTTPException(
                status_code=502 if isinstance(error, (TaskUnassigned, ProviderError)) else 422,
                detail=sanitize_provider_error(error),
            ) from error
        verdict = str(assessment["verdict"])
        feedback = [
            {"type": "text", "md": f"essay: {verdict} (AI-graded)"},
            *[
                {
                    "type": "text",
                    "md": f"- **{row.get('rubric_id', '')}**: {row.get('reason', '')}",
                }
                for row in assessment.get("rationale", [])
            ],
        ]
        result = GradeResult(
            correct=verdict == "correct",
            partial_credit=float(assessment["score"]),
            graded_by="rubric",
            feedback=feedback,
        )
    else:
        result = grade(question, body.response)
    error_tags = list(result.error_tags)
    if not result.correct and question.distractor_misconceptions:
        misconceptions = {
            str(key): value for key, value in question.distractor_misconceptions.items()
        }
        selected: list[Any] = []
        if question.type == "single" and isinstance(body.response, int):
            selected = [body.response]
        elif question.type == "multi" and isinstance(body.response, list):
            selected = body.response
        for choice in selected:
            tag = misconceptions.get(str(choice))
            if tag and tag not in error_tags:
                error_tags.append(tag)
    if not result.correct and question.type in ("equation", "numeric"):
        expected = (question.answer or {}).get("value")
        if expected is not None and isinstance(body.response, str) and body.response.strip():
            for tag in ErrorPatternService(session).detect(
                activity.course_id, body.response, str(expected)
            ):
                if tag not in error_tags:
                    error_tags.append(tag)
    answer = Answer(
        attempt_id=attempt.id,
        question_id=question.id,
        response={
            "value": body.response,
            **({"input_mode": body.input_mode} if body.input_mode else {}),
            **({"strokes": body.strokes} if body.strokes else {}),
        },
        input_mode=body.input_mode,
        correct=result.correct,
        partial_credit=result.partial_credit,
        feedback=result.feedback,
        graded_by=result.graded_by,
        time_ms=body.time_ms,
        error_tags=error_tags or None,
    )
    help_rows = list(
        session.scalars(
            select(QuizHelpEvent)
            .where(
                QuizHelpEvent.attempt_id == attempt.id,
                QuizHelpEvent.question_id == question.id,
            )
            .order_by(QuizHelpEvent.created_at, QuizHelpEvent.id)
        )
    )
    if help_rows:
        answer.help_events = [
            {
                "type": "hint",
                "level": event.level,
                "at": event.created_at.isoformat(),
            }
            for event in help_rows
        ]
    session.add(answer)
    if not result.correct:
        session.add(
            Mistake(
                profile_id=profile.id,
                question_id=question.id,
                error_tags=error_tags or None,
            )
        )
    if attempt.mode != AttemptMode.EXAM:
        EloService(session).record(
            profile.id,
            question,
            score=(
                result.partial_credit if result.partial_credit else (1.0 if result.correct else 0.0)
            ),
        )
    session.commit()
    deferred = attempt.mode == AttemptMode.EXAM
    return FeedbackOut(
        correct=False if deferred else result.correct,
        partial_credit=0.0 if deferred else result.partial_credit,
        graded_by=None if deferred else result.graded_by,
        feedback=[] if deferred else result.feedback,
        error_tags=[] if deferred else error_tags,
        explanation=[] if deferred else cast(list[dict[str, Any]], question.explanation or []),
        deferred=deferred,
    )


def _load_attempt_question(
    db: Session, attempt_id: str, profile_id: str, question_id: str
) -> tuple[Attempt, Activity, Question]:
    attempt = db.get(Attempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="attempt not found")
    activity = db.get(Activity, attempt.activity_id)
    if activity is None or activity.profile_id != profile_id:
        raise HTTPException(status_code=404, detail="attempt not found")
    question = db.get(Question, question_id)
    if question is None or question.activity_id != activity.id:
        raise HTTPException(status_code=404, detail="question not in this quiz")
    return attempt, activity, question


class QuizHintIn(BaseModel):
    level: int = Field(ge=1, le=5)
    last_response: Any = None


class QuizHintOut(BaseModel):
    level: int
    markdown: str
    violations: str | None


@router.post("/attempts/{attempt_id}/questions/{question_id}/hint", response_model=QuizHintOut)
def request_quiz_hint(
    attempt_id: str,
    question_id: str,
    body: QuizHintIn,
    request: Request,
    session: Session = Depends(get_session),
) -> QuizHintOut:
    profile = ensure_default_profile(session)
    attempt, activity, question = _load_attempt_question(
        session, attempt_id, profile.id, question_id
    )
    if attempt.mode == AttemptMode.EXAM:
        raise HTTPException(status_code=422, detail="help is disabled in exam mode")
    if attempt.finished_at is not None:
        raise HTTPException(status_code=422, detail="attempt already finished")
    if _auto_submit_if_expired(session, attempt, activity):
        session.commit()
        raise HTTPException(status_code=422, detail="attempt_closed")
    prior_levels = list(
        session.scalars(
            select(QuizHelpEvent.level).where(
                QuizHelpEvent.attempt_id == attempt.id,
                QuizHelpEvent.question_id == question.id,
            )
        )
    )
    highest = max(prior_levels, default=0)
    answered = (
        session.scalars(
            select(Answer.id).where(
                Answer.attempt_id == attempt.id, Answer.question_id == question.id
            )
        ).first()
        is not None
    )
    gated = not answered and attempt.finished_at is None
    if gated:
        if body.level > highest + 1:
            raise HTTPException(
                status_code=422,
                detail="the ladder does not skip levels — request the next level first",
            )
        if body.level == 5:
            raise HTTPException(
                status_code=422,
                detail="level 5 is available after you submit your answer",
            )
    tutor = TutorService(session, request.app.state.gateway)
    try:
        hint = tutor.quiz_hint(attempt, question, body.level, body.last_response)
    except TutorError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.add(
        QuizHelpEvent(
            attempt_id=attempt.id,
            question_id=question.id,
            level=body.level,
            markdown=hint["markdown"],
            violations=hint["violations"],
        )
    )
    session.commit()
    return QuizHintOut(
        level=hint["level"], markdown=hint["markdown"], violations=hint["violations"]
    )


@router.get(
    "/attempts/{attempt_id}/questions/{question_id}/help",
    response_model=list[QuizHelpEntryOut],
)
def list_quiz_help(
    attempt_id: str,
    question_id: str,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    profile = ensure_default_profile(session)
    attempt, _activity, _question = _load_attempt_question(
        session, attempt_id, profile.id, question_id
    )
    events = list(
        session.scalars(
            select(QuizHelpEvent)
            .where(
                QuizHelpEvent.attempt_id == attempt.id,
                QuizHelpEvent.question_id == question_id,
            )
            .order_by(QuizHelpEvent.created_at, QuizHelpEvent.id)
        )
    )
    return [
        {
            "level": event.level,
            "markdown": event.markdown,
            "created_at": event.created_at.isoformat(),
        }
        for event in events
    ]


class AskOut(BaseModel):
    chat_session_id: str
    public_id: str


class RecognizeIn(BaseModel):
    png_base64: str = Field(min_length=1)


class RecognizeOut(BaseModel):
    markdown: str
    latex_candidates: list[str]


@router.post("/recognize", response_model=RecognizeOut)
def recognize_handwriting(
    body: RecognizeIn,
    request: Request,
    session: Session = Depends(get_session),
) -> RecognizeOut:
    profile = ensure_default_profile(session)
    try:
        png = base64.b64decode(body.png_base64, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail="invalid png_base64") from error
    engine = NotesOcrEngine(request.app.state.gateway)
    try:
        markdown = engine.transcribe(
            png,
            "image/png",
            session=session,
            owner_user_id=str(profile.user_id) if profile.user_id else None,
        )
    except (TaskUnassigned, ProviderError) as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    from ..math.leak_guard import extract_math

    candidates = [entry for entry in extract_math(markdown) if entry.strip()]
    accounting = embedding_accounting(session)
    session.add(
        AiInteraction(
            context_type="notes_ocr",
            direction="quiz answer recognition",
            model=None,
            input_tokens=token_count(markdown, accounting),
            output_tokens=token_count(markdown, accounting),
            latency_ms=None,
            metadata_json=accounting.metadata(),
        )
    )
    session.commit()
    return RecognizeOut(markdown=markdown, latex_candidates=candidates[-3:])


@router.post(
    "/attempts/{attempt_id}/questions/{question_id}/ask",
    response_model=AskOut,
    status_code=201,
)
def ask_about_question(
    attempt_id: str,
    question_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> AskOut:
    profile = ensure_default_profile(session)
    attempt, activity, question = _load_attempt_question(
        session, attempt_id, profile.id, question_id
    )
    if attempt.mode == AttemptMode.EXAM and attempt.finished_at is None:
        raise HTTPException(status_code=422, detail="help is disabled in exam mode")
    service = ChatService(session, request.app.state.gateway, request.app.state.embedder)
    chat_session = service.create_session(
        profile.id,
        course_id=activity.course_id,
        title=f"Quiz question {question.id}",
        context={"quiz_attempt_id": attempt.id, "question_id": question.id},
    )
    seed_lines = [
        "I am working on this quiz question:",
        "",
        _blocks_to_md(question.stem),
    ]
    if question.options:
        for index, option in enumerate(question.options):
            seed_lines.append(f"{chr(65 + index)}. {_blocks_to_md([option])}")
    service.add_message(chat_session.id, "user", "\n".join(seed_lines))
    session.commit()
    return AskOut(chat_session_id=chat_session.id, public_id=chat_session.public_id)


@router.post("/attempts/{attempt_id}/finish", response_model=AttemptOut)
def finish_attempt(attempt_id: str, session: Session = Depends(get_session)) -> AttemptOut:
    profile = ensure_default_profile(session)
    attempt = session.get(Attempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="attempt not found")
    activity = session.get(Activity, attempt.activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="attempt not found")
    if attempt.finished_at is not None:
        return _attempt_out(attempt)
    _auto_submit_if_expired(session, attempt, activity)
    _finish_attempt(session, attempt, activity)
    session.commit()
    return _attempt_out(attempt)


@router.get("/attempts/{attempt_id}/report", response_model=AttemptReportOut)
def attempt_report(attempt_id: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    attempt = session.get(Attempt, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=404, detail="attempt not found")
    activity = session.get(Activity, attempt.activity_id)
    if activity is None or activity.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="attempt not found")
    if _auto_submit_if_expired(session, attempt, activity):
        session.commit()
    answers = list(
        session.scalars(
            select(Answer)
            .where(Answer.attempt_id == attempt.id)
            .order_by(Answer.created_at, Answer.id)
        )
    )
    rows = []
    for answer in answers:
        question = session.get(Question, answer.question_id)
        response_value = None
        if isinstance(answer.response, dict):
            response_value = answer.response.get("value")
        rows.append(
            {
                "question_id": answer.question_id,
                "correct": answer.correct,
                "partial_credit": answer.partial_credit,
                "error_tags": answer.error_tags or [],
                "stem_excerpt": (
                    question.stem[0].get("md", "")[:80] if question and question.stem else ""
                ),
                "question_type": question.type if question else None,
                "response": response_value,
            }
        )
    return {
        "attempt": _attempt_out(attempt),
        "answers": rows,
    }


class InboxEntryOut(BaseModel):
    filename: str
    kind: str
    title: str
    ok: bool
    problems: list[str]
    question_count: int


def _inbox(request: Request) -> InboxService:
    return InboxService(request.app.state.settings.inbox_dir)


@router.get("/inbox", response_model=list[InboxEntryOut])
def inbox_scan(request: Request) -> list[InboxEntryOut]:
    _inbox(request).ensure_root()
    return [
        InboxEntryOut(
            filename=entry.filename,
            kind=entry.kind,
            title=entry.title,
            ok=entry.ok,
            problems=entry.problems,
            question_count=entry.question_count,
        )
        for entry in _inbox(request).scan()
    ]


@router.get("/inbox/path", response_model=InboxPathOut)
def inbox_path(request: Request) -> dict[str, str]:
    return {"path": str(_inbox(request).ensure_root())}


@router.post("/inbox/{filename}/import", response_model=CaqImportOut)
def inbox_import(
    filename: str,
    request: Request,
    session: Session = Depends(get_session),
    course_id: str = "",
) -> dict[str, Any]:
    if not course_id:
        raise HTTPException(status_code=422, detail="course_id is required")
    service = _inbox(request)
    try:
        document = service.load_document(filename)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="file not in inbox") from error
    except ValueError as error:
        service.mark(filename, "rejected", str(error))
        raise HTTPException(status_code=422, detail=str(error)) from error
    questions = document.get("questions")
    if not isinstance(questions, list):
        service.mark(filename, "rejected", "no questions list")
        raise HTTPException(status_code=422, detail="no questions list")
    body = CaqDocument(title=str(document.get("title", filename)), questions=questions)
    result = import_caq(body, course_id=course_id, dry_run=False, session=session)
    if result["valid"] > 0:
        service.mark(filename, "imported")
    else:
        service.mark(filename, "rejected", "; ".join(result["results"][0]["problems"]))
    return result
