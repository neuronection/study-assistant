import base64
import io
import re
import zipfile
from datetime import datetime
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..ai.contracts.contracts import Constraint, validate
from ..ai.gateway import LLMGateway, Message, ProviderError, TaskUnassigned
from ..ai.language import repair_reminder
from ..ai.providers.errors import sanitize_provider_error
from ..ai.skills import NOTE_ACTION_SYSTEM, NOTE_COMPOSE_SYSTEM
from ..ai.tokenizers import embedding_accounting, token_count
from ..core.vocab import OperationResultKind, OperationStatus
from ..domain.models import (
    AiInteraction,
    Course,
    Note,
    NoteDrawing,
    NoteLink,
    NoteVersion,
    OperationLedger,
    utcnow,
)
from ..domain.payloads import StrokeList
from ..services.content.diffs import unified_text_diff
from ..services.content.drawings import (
    apply_drawing_view,
    blocks_md,
    drawing_view,
    enqueue_drawing_ocr,
    md_to_blocks,
    note_search_text,
    pending_ocr_job_id,
)
from ..services.content.notes import (
    NOTE_VERSION_CAP,
    NoteBodyError,
    normalize_tags,
    save_note_body,
    snapshot_note,
    utc_naive,
    validate_note_drawing_blocks,
)
from ..services.knowledge.tree import TreeError, TreeService
from ..services.platform import evidence as evidence_service
from ..services.platform.evidence import (
    EVIDENCE_MAX_ID_CHARS,
    EVIDENCE_MAX_LINK_IDS,
    NOTE_CREATE_ACTION,
    EvidenceConflict,
    EvidenceError,
    EvidenceNotFound,
    EvidenceOperationUnavailable,
    EvidenceUnavailable,
    NoteEvidenceAppendResult,
    NoteEvidenceLimit,
    NoteNotFound,
    append_note_evidence_links,
    link_note_evidence,
    load_owner_evidence_links,
)
from ..services.platform.generation_language import language_for_generation
from ..services.platform.profiles import ensure_default_profile
from ..services.platform.skills import SkillService
from ..services.search import fuzzy_text_match
from .api_errors import raise_api_error
from .deps import get_session, owned_course_or_404
from .evidence import EvidenceLinksOut, evidence_link_out
from .schemas import ViewBox

router = APIRouter(prefix="/notes", tags=["notes"])

OWNER_TYPES = ("standalone", "material", "exercise_session", "chat_message")

NOTE_CAUSES = ("autosave-coalesced", "manual", "restore")

NOTE_ACTIONS: dict[str, str] = {
    "summarize": (
        "Summarize the note into a compact revision sheet. Preserve formulas, "
        "definitions, and notation."
    ),
    "cleanup": "Rewrite the note cleanly: fix grammar and keep notation and formulas consistent.",
    "explain": "Explain the note's content step by step for someone learning it.",
    "expand": "Expand the note with one worked example and one common pitfall.",
}


class NoteCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body_md: str = ""
    course_id: str
    node_id: str | None = None
    owner_type: str = "standalone"
    owner_id: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] | None = Field(default=None, max_length=10)
    client_operation_id: str | None = Field(default=None, min_length=1, max_length=120)


class NoteUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body_md: str | None = None
    pinned: bool | None = None
    tags: list[str] | None = Field(default=None, max_length=20)
    base_updated_at: str | None = Field(default=None, max_length=64)
    force_version: bool = False


class NoteOut(BaseModel):
    id: str
    title: str
    course_id: str | None
    node_id: str | None
    owner_type: str
    owner_id: str | None
    tags: list[str]
    pinned: bool
    updated_at: str


class NotesPage(BaseModel):
    items: list[NoteOut]
    next_cursor: str | None


class NoteDetail(NoteOut):
    body: list[dict[str, Any]]
    drawings: list[dict[str, Any]]


class DrawingIn(BaseModel):
    strokes: list[dict[str, Any]]
    png_base64: str = Field(min_length=1)
    view: ViewBox | None = None
    ocr: bool = True


class DrawingUpdate(DrawingIn):
    pass


class ActionIn(BaseModel):
    action: str


class ActionOut(BaseModel):
    action: str
    markdown: str
    violations: str | None


class NoteComposeIn(BaseModel):
    course_id: str
    node_id: str | None = None
    scope: str = "subtree"
    title: str | None = Field(default=None, max_length=300)
    instructions: str | None = Field(default=None, max_length=2000)
    include_material_ids: list[str] = Field(default_factory=list)
    exclude_material_ids: list[str] = Field(default_factory=list)
    note_ids: list[str] = Field(default_factory=list)
    concept_ids: list[str] = Field(default_factory=list)
    context_hint: str | None = Field(default=None, max_length=2000)
    output_language: str | None = Field(
        default=None, pattern=r"^(auto|[a-z]{2,3}(?:-[a-z0-9]{2,8})?)$"
    )


def _validate_drawing_blocks(session: Session, note: Note) -> None:
    try:
        validate_note_drawing_blocks(session, note)
    except NoteBodyError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None


def _note_out(note: Note) -> NoteOut:
    return NoteOut(
        id=note.id,
        title=note.title,
        course_id=note.course_id,
        node_id=note.node_id,
        owner_type=note.owner_type,
        owner_id=note.owner_id,
        tags=note.tags or [],
        pinned=note.pinned,
        updated_at=note.updated_at.isoformat(),
    )


def _note_detail(session: Session, note: Note) -> NoteDetail:
    return NoteDetail(
        **_note_out(note).model_dump(),
        body=cast(list[dict[str, Any]], note.body),
        drawings=[
            {
                "id": drawing.id,
                "png_sha": drawing.png_sha,
                "strokes": drawing.strokes,
                "view": drawing_view(drawing),
                "ocr_version": drawing.ocr_version,
                "ocr_markdown": drawing.ocr_markdown,
                "ocr_job_id": pending_ocr_job_id(session, drawing),
                "created_at": drawing.created_at.isoformat(),
            }
            for drawing in note.drawings
        ],
    )


def _load_note(db: Session, note_id: str, profile_id: str) -> Note:
    note = db.get(Note, note_id)
    if note is None or note.profile_id != profile_id:
        raise HTTPException(status_code=404, detail="note not found")
    return note


def _replay_note_ledger(
    session: Session,
    *,
    existing: Any,
    canonical_bytes: bytes,
    profile_id: str,
) -> NoteDetail:
    result_id = evidence_service.verify_operation_ledger_replay(
        existing=existing,
        canonical_bytes=canonical_bytes,
        result_kind=OperationResultKind.NOTE,
    )
    note = session.get(Note, result_id)
    if note is None or note.profile_id != profile_id:
        raise EvidenceOperationUnavailable("operation result is unavailable")
    return _note_detail(session, note)


def _replay_note_response(
    request: Request,
    session: Session,
    *,
    existing: Any,
    canonical_bytes: bytes,
    profile_id: str,
) -> NoteDetail:
    try:
        return _replay_note_ledger(
            session,
            existing=existing,
            canonical_bytes=canonical_bytes,
            profile_id=profile_id,
        )
    except EvidenceUnavailable as error:
        raise_api_error(request, 503, "evidence_unavailable", str(error))
    except EvidenceOperationUnavailable as error:
        raise_api_error(request, 409, "operation_unavailable", str(error))
    except EvidenceConflict as error:
        raise_api_error(request, 409, "operation_conflict", str(error))


@router.post("", response_model=NoteDetail, status_code=201)
def create_note(
    body: NoteCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    if body.owner_type not in OWNER_TYPES:
        raise HTTPException(status_code=422, detail="unknown owner_type")
    digest: str | None = None
    version: str | None = None
    canonical: bytes | None = None
    if body.client_operation_id is not None:
        canonical = evidence_service.canonical_note_create_bytes(
            title=body.title,
            body_md=body.body_md,
            course_id=body.course_id,
            node_id=body.node_id,
            owner_type=body.owner_type,
            owner_id=body.owner_id,
            tags=body.tags,
            evidence_ids=body.evidence_ids or [],
        )
        existing = evidence_service.find_operation_ledger(
            session,
            profile_id=profile.id,
            action=NOTE_CREATE_ACTION,
            client_operation_id=body.client_operation_id,
        )
        if existing is not None:
            return _replay_note_response(
                request,
                session,
                existing=existing,
                canonical_bytes=canonical,
                profile_id=profile.id,
            )
        try:
            digest, version = evidence_service.request_mac_for_payload(canonical)
        except EvidenceUnavailable as error:
            raise_api_error(request, 503, "evidence_unavailable", str(error))
    owned_course_or_404(session, body.course_id)
    try:
        node_id = TreeService(session).placement_node(body.course_id, body.node_id)
    except TreeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    note = Note(
        profile_id=profile.id,
        course_id=body.course_id,
        node_id=node_id,
        owner_type=body.owner_type,
        owner_id=body.owner_id,
        title=body.title.strip(),
        body=md_to_blocks(body.body_md),
        tags=normalize_tags(body.tags),
    )
    note.search_text = note_search_text(note)
    if body.client_operation_id is None:
        session.add(note)
        session.flush()
        if body.evidence_ids:
            try:
                link_note_evidence(
                    session,
                    profile_id=profile.id,
                    note_id=note.id,
                    evidence_ids=body.evidence_ids,
                )
            except EvidenceNotFound as error:
                raise HTTPException(status_code=404, detail="evidence not found") from error
            except EvidenceError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
        session.commit()
        return _note_detail(session, note)
    assert digest is not None and version is not None and canonical is not None
    try:
        with session.begin_nested():
            session.add(note)
            session.flush()
            if body.evidence_ids:
                try:
                    link_note_evidence(
                        session,
                        profile_id=profile.id,
                        note_id=note.id,
                        evidence_ids=body.evidence_ids,
                    )
                except EvidenceNotFound as error:
                    raise HTTPException(status_code=404, detail="evidence not found") from error
                except EvidenceError as error:
                    raise HTTPException(status_code=422, detail=str(error)) from error
            session.add(
                OperationLedger(
                    profile_id=profile.id,
                    action=NOTE_CREATE_ACTION,
                    client_operation_id=body.client_operation_id,
                    request_digest=digest,
                    request_mac_version=version,
                    status=OperationStatus.COMPLETED.value,
                    result_kind=OperationResultKind.NOTE.value,
                    result_id=note.id,
                    expires_at=evidence_service.operation_ledger_expires_at(),
                )
            )
            session.flush()
    except HTTPException:
        raise
    except IntegrityError:
        session.rollback()
        existing = evidence_service.find_operation_ledger(
            session,
            profile_id=profile.id,
            action=NOTE_CREATE_ACTION,
            client_operation_id=body.client_operation_id,
        )
        if existing is None:
            raise_api_error(
                request,
                503,
                "evidence_unavailable",
                "idempotent operation could not be completed",
            )
        return _replay_note_response(
            request,
            session,
            existing=existing,
            canonical_bytes=canonical,
            profile_id=profile.id,
        )
    session.commit()
    return _note_detail(session, note)


@router.get("/{note_id}/evidence", response_model=EvidenceLinksOut)
def get_note_evidence(
    note_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> EvidenceLinksOut:
    profile = ensure_default_profile(session)
    try:
        canonical_id = str(UUID(note_id))
    except (AttributeError, TypeError, ValueError):
        raise_api_error(request, 404, "note_not_found", "note not found")
    note = session.scalar(
        select(Note).where(Note.id == canonical_id, Note.profile_id == profile.id)
    )
    if note is None:
        raise_api_error(request, 404, "note_not_found", "note not found")
    rows = load_owner_evidence_links(
        session,
        link_table="note_evidence",
        owner_id=note.id,
        profile_id=profile.id,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return EvidenceLinksOut(links=[evidence_link_out(link, evidence) for link, evidence in rows])


@router.post("/compose", response_model=NoteDetail, status_code=201)
def compose_note(
    body: NoteComposeIn,
    request: Request,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    owned_course_or_404(session, body.course_id)
    from ..services.knowledge.context import (
        ContextError,
        ContextResolver,
        ContextScope,
        ContextSpec,
    )

    try:
        bundle = ContextResolver(session, request.app.state.embedder.embed).resolve(
            ContextSpec(
                course_id=body.course_id,
                node_id=body.node_id,
                scope=ContextScope(body.scope),
                include_material_ids=body.include_material_ids,
                exclude_material_ids=body.exclude_material_ids,
                note_ids=body.note_ids,
                concept_ids=body.concept_ids,
                hint=body.context_hint,
                query=body.title or body.instructions or "study material",
            )
        )
    except ContextError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    try:
        node_id = TreeService(session).placement_node(body.course_id, body.node_id)
    except TreeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    focus = (body.instructions or "").strip()
    prompt_parts: list[str] = []
    if focus:
        prompt_parts.append(f"Focus: {focus}")
    context_text = bundle.render_prompt()
    if context_text:
        prompt_parts.append(context_text)
    prompt = "\n\n".join(prompt_parts) or "Write a study note for this material."

    gateway: LLMGateway = request.app.state.gateway
    skill_version_id: str | None = None
    skills = SkillService(session)
    version = skills.resolve("notes.compose", course_id=body.course_id)
    if version is not None:
        system_prompt, _user = skills.render(version, {})
        constraints = skills.constraints(version, {})
        skill_version_id = version.id
    else:
        system_prompt = NOTE_COMPOSE_SYSTEM
        constraints = [Constraint("max_words", {"n": 400})]
    output = ""
    feedback = ""
    try:
        language = language_for_generation(
            session,
            course_id=body.course_id,
            profile=profile,
            request_value=body.output_language,
            allow_profile_fixed=True,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"output_language: {error}") from error
    assert language is not None
    for _attempt in range(3):
        messages = [Message(role="system", content=system_prompt)]
        if feedback:
            messages.append(
                Message(
                    role="system",
                    content=(
                        f"Your previous answer broke a rule ({feedback}). Rewrite it. "
                        f"{repair_reminder(language, task='description')}"
                    ).strip(),
                )
            )
        messages.append(Message(role="user", content=prompt))
        from ..ai.gateway import owner_kwargs
        from ..ai.scope import owner_user_id_for_profile

        owner_id = owner_user_id_for_profile(session, str(profile.id))
        try:
            output = gateway.generate_with_language(
                "description",
                messages,
                course_id=body.course_id,
                language=language,
                **owner_kwargs(gateway.generate_with_language, owner_id),
            )
        except (TaskUnassigned, ProviderError) as error:
            raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
        validation = validate(output, constraints, {})
        if validation.ok:
            feedback = ""
            break
        feedback = validation.feedback()

    title = (body.title or "").strip() or "Study note"
    note = Note(
        profile_id=profile.id,
        course_id=body.course_id,
        node_id=node_id,
        owner_type="standalone",
        owner_id=None,
        title=title,
        body=md_to_blocks(output),
        tags=[],
    )
    note.search_text = note_search_text(note)
    session.add(note)
    session.flush()
    accounting = embedding_accounting(session)
    session.add(
        AiInteraction(
            context_type="note_compose",
            context_id=note.id,
            direction="compose",
            model=None,
            skill_version_id=skill_version_id,
            input_tokens=token_count(prompt, accounting),
            output_tokens=token_count(output, accounting),
            latency_ms=None,
            metadata_json={
                **accounting.metadata(),
                "language": language.audit_value,
                "language_source": language.source,
            },
        )
    )
    session.commit()
    return _note_detail(session, note)


def _apply_cursor(statement: Any, cursor: str | None) -> tuple[Any, datetime | None]:
    if not cursor:
        return statement, None
    try:
        moment = datetime.fromisoformat(cursor)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid cursor") from None
    return statement.where(Note.updated_at < moment), moment


def _search_filter(session: Session, statement: Any, q: str, cursor: str | None) -> Any:
    like = statement.where(Note.search_text.like(f"%{q}%"))
    like, _ = _apply_cursor(like, cursor)
    if session.scalar(select(func.count()).select_from(like.subquery())):
        return statement.where(Note.search_text.like(f"%{q}%"))
    ids = [note.id for note in session.scalars(statement) if fuzzy_text_match(q, note.search_text)]
    if not ids:
        return like
    return statement.where(Note.id.in_(ids))


@router.get("", response_model=NotesPage)
def list_notes(
    q: str | None = None,
    course_id: str | None = None,
    node_id: str | None = None,
    include_children: bool = True,
    tag: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    session: Session = Depends(get_session),
) -> NotesPage:
    profile = ensure_default_profile(session)
    limit = max(1, min(limit, 100))
    statement = select(Note).where(Note.profile_id == profile.id)
    if node_id is not None:
        scope_ids = TreeService(session).scoped_node_ids(node_id, include_children)
        statement = statement.where(Note.node_id.in_(scope_ids))
    elif course_id is not None:
        statement = statement.where(Note.course_id == course_id)
    if q:
        statement = _search_filter(session, statement, q, cursor)
    if tag:
        statement = statement.where(Note.tags.like(f'%"{tag.strip().lower()}"%'))
    statement, _moment = _apply_cursor(statement, cursor)
    statement = statement.order_by(Note.pinned.desc(), Note.updated_at.desc()).limit(limit + 1)
    rows = list(session.scalars(statement))
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = rows[-1].updated_at.isoformat() if has_more and rows else None
    return NotesPage(items=[_note_out(note) for note in rows], next_cursor=next_cursor)


class NoteTagCountOut(BaseModel):
    tag: str
    count: int


@router.get("/tags/list", response_model=list[NoteTagCountOut])
def list_note_tags(
    course_id: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    profile = ensure_default_profile(session)
    statement = select(Note).where(Note.profile_id == profile.id)
    if course_id is not None:
        statement = statement.where(Note.course_id == course_id)
    counts: dict[str, int] = {}
    for note in session.scalars(statement):
        for tag in note.tags or []:
            counts[tag] = counts.get(tag, 0) + 1
    return [
        {"tag": tag, "count": count}
        for tag, count in sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
    ]


class NoteLinkOut(BaseModel):
    id: str
    target: str
    note_id: str | None
    title: str | None
    broken: bool = False


class NoteLinksOut(BaseModel):
    outbound: list[NoteLinkOut]
    backlinks: list[NoteLinkOut]


class NoteEvidenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_ids: list[Annotated[str, Field(min_length=1, max_length=EVIDENCE_MAX_ID_CHARS)]] = (
        Field(min_length=1, max_length=EVIDENCE_MAX_LINK_IDS)
    )

    @model_validator(mode="after")
    def _reject_duplicate_ids(self) -> "NoteEvidenceIn":
        seen: set[str] = set()
        for raw in self.evidence_ids:
            try:
                key = str(UUID(raw))
            except (AttributeError, TypeError, ValueError):
                key = raw
            if key in seen:
                raise ValueError("duplicate evidence ids")
            seen.add(key)
        return self


class NoteEvidenceLinkOut(BaseModel):
    evidence_id: str
    handle: str
    ordinal: int


class NoteEvidenceLinksOut(BaseModel):
    note_id: str
    created: int
    links: list[NoteEvidenceLinkOut]


def _append_note_evidence_with_retry(
    session: Session,
    *,
    profile_id: str,
    note_id: str,
    evidence_ids: list[str],
) -> NoteEvidenceAppendResult:
    try:
        result = append_note_evidence_links(
            session,
            profile_id=profile_id,
            note_id=note_id,
            evidence_ids=evidence_ids,
        )
        session.commit()
        return result
    except IntegrityError:
        session.rollback()
    try:
        result = append_note_evidence_links(
            session,
            profile_id=profile_id,
            note_id=note_id,
            evidence_ids=evidence_ids,
        )
        session.commit()
        return result
    except IntegrityError as error:
        session.rollback()
        raise EvidenceConflict("note evidence link conflict") from error


@router.post(
    "/{note_id}/evidence",
    response_model=NoteEvidenceLinksOut,
    status_code=201,
    responses={
        200: {
            "model": NoteEvidenceLinksOut,
            "description": "All requested evidence links already existed",
        }
    },
)
def add_note_evidence(
    note_id: str,
    body: NoteEvidenceIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> NoteEvidenceLinksOut:
    profile = ensure_default_profile(session)
    try:
        result = _append_note_evidence_with_retry(
            session,
            profile_id=profile.id,
            note_id=note_id,
            evidence_ids=body.evidence_ids,
        )
    except NoteNotFound:
        raise_api_error(request, 404, "note_not_found", "note not found")
    except EvidenceNotFound:
        raise_api_error(request, 404, "evidence_not_found", "evidence not found")
    except NoteEvidenceLimit:
        raise_api_error(request, 409, "note_evidence_limit", "note evidence limit exceeded")
    except EvidenceConflict:
        raise_api_error(request, 409, "operation_conflict", "note evidence link conflict")
    except EvidenceError as error:
        raise_api_error(request, 422, "validation_error", str(error))
    response.status_code = 201 if result.created else 200
    response.headers["Cache-Control"] = "no-store"
    return NoteEvidenceLinksOut(
        note_id=result.note_id,
        created=result.created,
        links=[
            NoteEvidenceLinkOut(
                evidence_id=link.evidence_id,
                handle=link.handle,
                ordinal=link.ordinal,
            )
            for link in result.links
        ],
    )


@router.get("/{note_id}/links", response_model=NoteLinksOut)
def get_note_links(note_id: str, session: Session = Depends(get_session)) -> NoteLinksOut:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    outbound: list[NoteLinkOut] = []
    for link in session.scalars(select(NoteLink).where(NoteLink.from_note_id == note.id)):
        target = session.get(Note, link.to_note_id) if link.to_note_id else None
        outbound.append(
            NoteLinkOut(
                id=link.id,
                target=link.target,
                note_id=link.to_note_id,
                title=target.title if target is not None else None,
                broken=link.to_note_id is None,
            )
        )
    backlinks: list[NoteLinkOut] = []
    for link in session.scalars(select(NoteLink).where(NoteLink.to_note_id == note.id)):
        source = session.get(Note, link.from_note_id)
        backlinks.append(
            NoteLinkOut(
                id=link.id,
                target=link.target,
                note_id=link.from_note_id,
                title=source.title if source is not None else None,
            )
        )
    return NoteLinksOut(outbound=outbound, backlinks=backlinks)


def _vault_filename(title: str, index: int, used: set[str]) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "-", title).strip().strip(".")
    base = cleaned[:120] or f"note-{index}"
    name = f"{base}.md"
    suffix = 2
    while name in used:
        name = f"{base} ({suffix}).md"
        suffix += 1
    used.add(name)
    return name


@router.get("/vault.zip")
def export_course_vault(
    course_id: str,
    session: Session = Depends(get_session),
) -> Response:
    profile = ensure_default_profile(session)
    course = session.get(Course, course_id)
    if course is None or course.profile_id != profile.id:
        raise HTTPException(status_code=404, detail="course not found")
    notes = list(
        session.scalars(
            select(Note)
            .where(Note.profile_id == profile.id, Note.course_id == course_id)
            .order_by(Note.title, Note.id)
        )
    )
    buffer = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, note in enumerate(notes, start=1):
            tags = ", ".join(note.tags or [])
            frontmatter = f"---\ntitle: {note.title}\ntags: [{tags}]\n---\n\n"
            archive.writestr(
                _vault_filename(note.title, index, used),
                frontmatter + blocks_md(note.body),
            )
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="vault-{course_id}.zip"'},
    )


@router.get("/{note_id}", response_model=NoteDetail)
def get_note(note_id: str, session: Session = Depends(get_session)) -> NoteDetail:
    profile = ensure_default_profile(session)
    return _note_detail(session, _load_note(session, note_id, profile.id))


@router.patch("/{note_id}", response_model=NoteDetail)
def update_note(
    note_id: str, body: NoteUpdate, session: Session = Depends(get_session)
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    if body.base_updated_at is not None:
        try:
            base = datetime.fromisoformat(body.base_updated_at)
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid base_updated_at") from None
        if utc_naive(base) != utc_naive(note.updated_at):
            raise HTTPException(status_code=409, detail="note was modified elsewhere")
    if body.body_md is not None:
        try:
            save_note_body(
                session,
                note,
                body.body_md,
                cause="manual" if body.force_version else "autosave-coalesced",
                force=body.force_version,
            )
        except NoteBodyError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
    if body.title is not None:
        note.title = body.title.strip()
    if body.pinned is not None:
        note.pinned = body.pinned
    if body.tags is not None:
        note.tags = normalize_tags(body.tags)
    note.search_text = note_search_text(note)
    session.commit()
    return _note_detail(session, note)


class NoteMove(BaseModel):
    node_id: str | None = None


@router.patch("/{note_id}/move", response_model=NoteDetail)
def move_note(note_id: str, body: NoteMove, session: Session = Depends(get_session)) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    try:
        note.node_id = TreeService(session).placement_node(note.course_id, body.node_id)
    except TreeError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _note_detail(session, note)


class NoteVersionOut(BaseModel):
    version_id: str
    cause: str
    title: str
    chars: int
    created_at: str


class NoteVersionDetail(NoteVersionOut):
    body_md: str


def _version_out(version: NoteVersion) -> NoteVersionOut:
    return NoteVersionOut(
        version_id=version.id,
        cause=version.cause,
        title=version.title,
        chars=len(blocks_md(version.body)),
        created_at=version.created_at.isoformat(),
    )


@router.get("/{note_id}/versions", response_model=list[NoteVersionOut])
def list_note_versions(
    note_id: str, session: Session = Depends(get_session)
) -> list[NoteVersionOut]:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    versions = (
        session.execute(
            select(NoteVersion)
            .where(NoteVersion.note_id == note.id)
            .order_by(NoteVersion.created_at.desc(), NoteVersion.id.desc())
            .limit(NOTE_VERSION_CAP)
        )
        .scalars()
        .all()
    )
    return [_version_out(version) for version in versions]


class NoteVersionDiffOut(BaseModel):
    base: str
    target: str
    additions: int
    deletions: int
    diff: str


def _resolve_note_ref(
    note: Note, ref: str, versions_by_id: dict[str, NoteVersion]
) -> tuple[str, str]:
    if ref == "current":
        return blocks_md(note.body), "current"
    try:
        UUID(ref)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="version ref must be a version id or 'current'"
        ) from None
    version = versions_by_id.get(ref)
    if version is None:
        raise HTTPException(status_code=404, detail="version not found")
    return blocks_md(version.body), f"#{version.id}"


@router.get("/{note_id}/versions/diff", response_model=NoteVersionDiffOut)
def diff_note_versions(
    note_id: str,
    from_ref: str = Query(alias="from"),
    to_ref: str = Query(alias="to"),
    session: Session = Depends(get_session),
) -> NoteVersionDiffOut:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    rows = session.execute(
        select(NoteVersion)
        .where(NoteVersion.note_id == note.id)
        .order_by(NoteVersion.created_at.desc(), NoteVersion.id.desc())
        .limit(NOTE_VERSION_CAP)
    ).scalars()
    versions_by_id = {version.id: version for version in rows}
    base_text, base_label = _resolve_note_ref(note, from_ref, versions_by_id)
    target_text, target_label = _resolve_note_ref(note, to_ref, versions_by_id)
    result = unified_text_diff(base_text, target_text, base_label, target_label)
    return NoteVersionDiffOut(
        base=from_ref,
        target=to_ref,
        additions=result.additions,
        deletions=result.deletions,
        diff=result.diff,
    )


@router.get("/{note_id}/versions/{version_id}", response_model=NoteVersionDetail)
def get_note_version(
    note_id: str, version_id: str, session: Session = Depends(get_session)
) -> NoteVersionDetail:
    profile = ensure_default_profile(session)
    _load_note(session, note_id, profile.id)
    version = session.get(NoteVersion, version_id)
    if version is None or version.note_id != note_id:
        raise HTTPException(status_code=404, detail="version not found")
    return NoteVersionDetail(**_version_out(version).model_dump(), body_md=blocks_md(version.body))


class NoteRestoreIn(BaseModel):
    version_id: str


@router.post("/{note_id}/restore", response_model=NoteDetail)
def restore_note_version(
    note_id: str, body: NoteRestoreIn, session: Session = Depends(get_session)
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    version = session.get(NoteVersion, body.version_id)
    if version is None or version.note_id != note_id:
        raise HTTPException(status_code=404, detail="version not found")
    snapshot_note(session, note, "restore", force=True)
    note.body = version.body
    note.search_text = note_search_text(note)
    note.updated_at = utcnow()
    session.commit()
    return _note_detail(session, note)


class NoteDeletedOut(BaseModel):
    deleted_item_id: str


@router.delete("/{note_id}", response_model=NoteDeletedOut)
def delete_note(
    note_id: str, request: Request, session: Session = Depends(get_session)
) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    from ..jobs.cancellation import cancel_jobs_for
    from ..services.platform import trash

    cancel_jobs_for(session, note_ids=[note.id])
    deleted_item_id = trash.snapshot(
        session,
        "note",
        note.id,
        note.title,
        profile.id,
        blobs_store=request.app.state.blobs,
    )
    session.delete(note)
    session.commit()
    return {"deleted_item_id": deleted_item_id}


def _store_drawing(
    request: Request, session: Session, note: Note, body: DrawingIn, run_ocr: bool
) -> NoteDrawing:
    try:
        png = base64.b64decode(body.png_base64, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail="invalid png_base64") from error
    stored = request.app.state.blobs.put(png, mime="image/png", session=session)
    drawing = NoteDrawing(
        note_id=note.id,
        strokes=body.strokes,
        png_sha=stored.sha256,
    )
    apply_drawing_view(drawing, body.view.model_dump() if body.view is not None else None)
    session.add(drawing)
    session.flush()
    if run_ocr and body.strokes:
        drawing.ocr_job_id = enqueue_drawing_ocr(
            session, kind="note", owner_id=note.id, drawing_id=drawing.id
        )
        session.flush()
    note.search_text = note_search_text(note)
    session.flush()
    return drawing


@router.post("/{note_id}/drawings", response_model=NoteDetail, status_code=201)
def add_drawing(
    note_id: str,
    body: DrawingIn,
    request: Request,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    _store_drawing(request, session, note, body, run_ocr=body.ocr)
    session.commit()
    return _note_detail(session, note)


@router.put("/{note_id}/drawings/{drawing_id}", response_model=NoteDetail)
def update_drawing(
    note_id: str,
    drawing_id: str,
    body: DrawingUpdate,
    request: Request,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    drawing = session.get(NoteDrawing, drawing_id)
    if drawing is None or drawing.note_id != note.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    try:
        png = base64.b64decode(body.png_base64, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail="invalid png_base64") from error
    stored = request.app.state.blobs.put(png, mime="image/png", session=session)
    drawing.strokes = cast(StrokeList, body.strokes)
    drawing.png_sha = stored.sha256
    apply_drawing_view(drawing, body.view.model_dump() if body.view is not None else None)
    if body.ocr and body.strokes:
        drawing.ocr_job_id = enqueue_drawing_ocr(
            session, kind="note", owner_id=note.id, drawing_id=drawing.id
        )
    else:
        drawing.ocr_version = 0
        drawing.ocr_blocks = None
        drawing.ocr_markdown = None
        drawing.ocr_job_id = None
    note.search_text = note_search_text(note)
    note.updated_at = utcnow()
    session.commit()
    return _note_detail(session, note)


@router.post("/{note_id}/drawings/{drawing_id}/reocr", response_model=NoteDetail)
def reocr_drawing(
    note_id: str,
    drawing_id: str,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    drawing = session.get(NoteDrawing, drawing_id)
    if drawing is None or drawing.note_id != note.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    if drawing.png_sha is None:
        raise HTTPException(status_code=422, detail="drawing has no stored image")
    if pending_ocr_job_id(session, drawing) is not None:
        raise HTTPException(status_code=409, detail="drawing OCR already in progress")
    drawing.ocr_job_id = enqueue_drawing_ocr(
        session, kind="note", owner_id=note.id, drawing_id=drawing.id
    )
    note.updated_at = utcnow()
    session.commit()
    return _note_detail(session, note)


@router.delete("/{note_id}/drawings/{drawing_id}", response_model=NoteDetail)
def delete_drawing(
    note_id: str,
    drawing_id: str,
    session: Session = Depends(get_session),
) -> NoteDetail:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    drawing = session.get(NoteDrawing, drawing_id)
    if drawing is None or drawing.note_id != note.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    note.body = [
        block
        for block in (note.body or [])
        if not (block.get("type") == "drawing" and str(block.get("drawing_id", "")) == drawing.id)
    ]
    session.delete(drawing)
    session.flush()
    note.search_text = note_search_text(note)
    note.updated_at = utcnow()
    session.commit()
    return _note_detail(session, note)


@router.post("/{note_id}/actions", response_model=ActionOut)
def run_note_action(
    note_id: str,
    body: ActionIn,
    request: Request,
    session: Session = Depends(get_session),
) -> ActionOut:
    profile = ensure_default_profile(session)
    note = _load_note(session, note_id, profile.id)
    instruction = NOTE_ACTIONS.get(body.action)
    if instruction is None:
        raise HTTPException(status_code=422, detail="unknown action")
    content_parts = [blocks_md(note.body)]
    for drawing in note.drawings:
        if drawing.ocr_markdown:
            content_parts.append(drawing.ocr_markdown)
    content = "\n\n".join(part for part in content_parts if part)
    if not content.strip():
        raise HTTPException(status_code=422, detail="note is empty")
    prompt = f"{instruction}\n\nNote title: {note.title}\n\n{content}"
    gateway: LLMGateway = request.app.state.gateway
    skill_version_id: str | None = None
    skills = SkillService(session)
    version = skills.resolve("notes.action", course_id=note.course_id)
    if version is not None:
        system_prompt, _user = skills.render(
            version, {"note_title": note.title, "note_body": content}
        )
        constraints = skills.constraints(version, {})
        skill_version_id = version.id
    else:
        system_prompt = NOTE_ACTION_SYSTEM
        constraints = [Constraint("max_words", {"n": 400})]
    output = ""
    feedback = ""
    for _attempt in range(3):
        messages = [Message(role="system", content=system_prompt)]
        if feedback:
            messages.append(
                Message(
                    role="system",
                    content=f"Your previous answer broke a rule ({feedback}). Rewrite it.",
                )
            )
        messages.append(Message(role="user", content=prompt))
        from ..ai.gateway import owner_kwargs
        from ..ai.scope import owner_user_id_for_profile

        owner_id = owner_user_id_for_profile(session, str(profile.id))
        try:
            output = gateway.generate(
                "description",
                messages,
                course_id=note.course_id,
                **owner_kwargs(gateway.generate, owner_id),
            )
        except (TaskUnassigned, ProviderError) as error:
            raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
        validation = validate(output, constraints, {})
        if validation.ok:
            feedback = ""
            break
        feedback = validation.feedback()
    accounting = embedding_accounting(session)
    session.add(
        AiInteraction(
            context_type="note_action",
            context_id=note.id,
            direction=body.action,
            model=None,
            skill_version_id=skill_version_id,
            input_tokens=token_count(prompt, accounting),
            output_tokens=token_count(output, accounting),
            latency_ms=None,
            metadata_json=accounting.metadata(),
        )
    )
    session.commit()
    return ActionOut(action=body.action, markdown=output, violations=feedback or None)
