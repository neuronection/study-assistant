from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from nx_auth.deps import get_optional_principal
from nx_auth.principal import Principal
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..core.vocab import (
    ChatProposalStatus,
    ContextReceiptStatus,
    CourseOrigin,
    PlanItemKind,
    StudyProposalStatus,
)
from ..domain.models import (
    ChatMessage,
    ChatProposal,
    ChatSession,
    ContextReceipt,
    Course,
    Exercise,
    FsrsState,
    PlanItem,
    StudyProposal,
    utcnow,
)
from ..services.platform import metrics
from ..services.platform.profiles import ensure_default_profile
from ..services.study import proposals as proposal_service
from ..services.study import stage_selection
from ..services.study.exercise_kinds import CARD_KINDS
from .deps import get_session

router = APIRouter(prefix="/notifications", tags=["notifications"])

MAX_DUE_REVIEWS = 10
MAX_PLAN_ITEMS = 10
MAX_EXAMS = 3


class DueReviewEntryOut(BaseModel):
    card_id: str
    kind: str
    course_id: str
    course_title: str


class PlanEntryOut(BaseModel):
    item_id: str
    title: str
    kind: PlanItemKind
    course_id: str
    course_title: str
    due_date: str
    overdue: bool


class ExamEntryOut(BaseModel):
    course_id: str
    course_title: str
    exam_date: str
    days_left: int


class StagedImportOut(BaseModel):
    filename: str
    kind: str
    title: str
    ok: bool
    question_count: int


class AlertEntryOut(BaseModel):
    id: str
    kind: str
    severity: str
    title: str
    body: str = ""
    link: str
    created_at: str | None = None


class NotificationsOut(BaseModel):
    due_cards: int
    due_reviews: list[DueReviewEntryOut]
    plan_today: list[PlanEntryOut]
    plan_overdue_count: int
    exams: list[ExamEntryOut]
    pending_proposals: int
    pending_staged_selections: int = 0
    staged_imports: list[StagedImportOut] = []
    alerts: list[AlertEntryOut] = []
    generated_at: str


def _staged_imports(inbox_dir: Path) -> list[StagedImportOut]:
    from ..services.study.inbox import InboxService

    try:
        entries = InboxService(inbox_dir).scan()
    except (OSError, ValueError):
        return []
    return [
        StagedImportOut(
            filename=entry.filename,
            kind=entry.kind,
            title=entry.title,
            ok=entry.ok,
            question_count=entry.question_count,
        )
        for entry in entries
    ]


@router.get("", response_model=NotificationsOut)
def notifications(
    request: Request,
    user: Principal | None = Depends(get_optional_principal),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    from ..services.platform.notifications import active_alerts

    profile = ensure_default_profile(session)
    now = utcnow()
    today = now.date()
    if proposal_service.expire_proposals_for_profile(session, profile_id=profile.id, now=now):
        session.commit()

    due_statement = (
        select(Exercise, FsrsState, Course)
        .outerjoin(FsrsState, FsrsState.card_id == Exercise.id)
        .join(Course, Exercise.course_id == Course.id)
        .where(
            Exercise.profile_id == profile.id,
            Exercise.kind.in_(CARD_KINDS),
            (FsrsState.id.is_(None)) | (FsrsState.due_at <= now),
            Course.origin != CourseOrigin.SCRATCH.value,
        )
        .options(selectinload(Exercise.steps))
        .order_by(FsrsState.due_at.nulls_first(), Exercise.id)
        .limit(MAX_DUE_REVIEWS)
    )
    due_rows = session.execute(due_statement).all()
    due_reviews = [
        DueReviewEntryOut(
            card_id=card.id,
            kind=card.kind,
            course_id=course.id,
            course_title=course.title,
        )
        for card, _state, course in due_rows
    ]
    due_cards = metrics.due_cards_count(session, profile.id)

    plan_rows = session.execute(
        select(PlanItem, Course)
        .join(Course, PlanItem.course_id == Course.id)
        .where(
            PlanItem.profile_id == profile.id,
            PlanItem.done_at.is_(None),
            PlanItem.due_date <= today,
        )
        .order_by(PlanItem.due_date, PlanItem.sort_key, PlanItem.id)
        .limit(MAX_PLAN_ITEMS)
    ).all()
    plan_today = [
        PlanEntryOut(
            item_id=item.id,
            title=item.title,
            kind=PlanItemKind(item.kind),
            course_id=item.course_id,
            course_title=course.title,
            due_date=item.due_date.isoformat(),
            overdue=item.due_date < today,
        )
        for item, course in plan_rows
    ]
    plan_overdue_count = len(
        session.execute(
            select(PlanItem.id).where(
                PlanItem.profile_id == profile.id,
                PlanItem.done_at.is_(None),
                PlanItem.due_date < today,
            )
        ).all()
    )

    exams = [
        ExamEntryOut(
            course_id=entry["course_id"],
            course_title=entry["course_title"],
            exam_date=entry["exam_date"],
            days_left=entry["days_left"],
        )
        for entry in metrics.exam_status(session, profile.id)[:MAX_EXAMS]
    ]

    pending_chat_proposals = len(
        session.execute(
            select(ChatProposal.id)
            .join(ChatMessage, ChatProposal.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatSession.profile_id == profile.id,
                ChatProposal.status == ChatProposalStatus.PROPOSED.value,
            )
        ).all()
    )
    pending_client_proposals = len(
        session.execute(
            select(StudyProposal.id).where(
                StudyProposal.profile_id == profile.id,
                StudyProposal.status == StudyProposalStatus.PENDING.value,
                StudyProposal.expires_at > now,
            )
        ).all()
    )
    stage_selection.expire_due_receipts_for_profile(
        session,
        profile_id=profile.id,
        now=now,
        stage_store=getattr(request.app.state, "stage_selections", None),
    )
    pending_staged_selections = len(
        session.execute(
            select(ContextReceipt.id).where(
                ContextReceipt.profile_id == profile.id,
                ContextReceipt.status.in_(
                    [
                        ContextReceiptStatus.STAGED.value,
                        ContextReceiptStatus.CLAIMED.value,
                    ]
                ),
                ContextReceipt.expires_at > now,
            )
        ).all()
    )

    generated_at = datetime.now(UTC).isoformat()
    return {
        "due_cards": due_cards,
        "due_reviews": due_reviews,
        "plan_today": plan_today,
        "plan_overdue_count": plan_overdue_count,
        "exams": exams,
        "pending_proposals": pending_chat_proposals + pending_client_proposals,
        "pending_staged_selections": pending_staged_selections,
        "staged_imports": _staged_imports(request.app.state.settings.inbox_dir),
        "alerts": active_alerts(session, user.user_id if user is not None else None),
        "generated_at": generated_at,
    }
