from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from ..core.vocab import EvidenceRetention, TurnIntent, TurnMode
from ..domain.models import ChatSession, Course, StudyEvidence, TreeNode
from ..domain.payloads import EvidenceLocator
from ..services.platform.evidence import (
    EVIDENCE_MAX_LABEL_CHARS,
    EVIDENCE_MAX_TEXT_BYTES,
    EVIDENCE_PROMPT_AGGREGATE_MAX_BYTES,
    EVIDENCE_PROMPT_ITEM_MAX_BYTES,
    EvidenceConflict,
    EvidenceError,
    EvidenceNotFound,
    EvidenceOperationUnavailable,
    EvidenceRetentionUpgradeForbidden,
    EvidenceTooLarge,
    EvidenceUnavailable,
    create_paste_evidence,
    create_source_selection_evidence,
    delete_owned_evidence,
    ensure_quote_mac_key,
    get_owned_evidence,
    serialize_evidence,
    update_evidence_retention,
)
from ..services.platform.evidence_approvals import (
    ApprovalCapacity,
    ApprovalStoreError,
    PreviewRateLimited,
)
from ..services.platform.evidence_turns import (
    EvidenceFlowError,
    build_theory_query,
    compute_history_disclosure,
    plan_theory_for_preview,
    profile_use_embeddings,
    provider_preview,
    resolve_evidence_input,
    retrieve_theory_passages,
    theory_set_digest,
    validated_uuid_str,
)
from ..services.platform.profiles import ensure_default_profile
from ..services.source.errors import SourceError
from .api_errors import raise_api_error
from .deps import get_session

# DELETE removes the stored row and its typed links; independent copies of
# quoted text (chat markdown, note/card text, exports), backups and existing
# trash snapshots (restore may reinsert embedded rows) are not erased.

router = APIRouter(prefix="/evidence", tags=["evidence"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}

CHAT_TASK = "chat"


class SourceSelectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["source_selection"]
    material_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)
    unit_key: str = Field(min_length=1, max_length=64)
    start_byte: int
    end_byte: int


class EvidenceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, max_length=EVIDENCE_MAX_TEXT_BYTES)
    source_selection: SourceSelectionInput | None = None
    label: str | None = Field(default=None, max_length=EVIDENCE_MAX_LABEL_CHARS)
    retention: EvidenceRetention = EvidenceRetention.EXCERPT
    client_operation_id: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def _exactly_one_input(self) -> EvidenceCreate:
        if (self.text is None) == (self.source_selection is None):
            raise ValueError("exactly one of text or source_selection is required")
        if self.source_selection is not None and self.label is not None:
            raise ValueError("label is not accepted with source_selection")
        return self


class EvidenceTextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["text"]
    text: str = Field(max_length=EVIDENCE_MAX_TEXT_BYTES)
    label: str | None = Field(default=None, max_length=EVIDENCE_MAX_LABEL_CHARS)


class EvidenceIdInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["evidence_id"]
    evidence_id: str = Field(min_length=1)


EvidenceInput = Annotated[
    EvidenceTextInput | EvidenceIdInput | SourceSelectionInput,
    Field(discriminator="kind"),
]


class EvidenceOut(BaseModel):
    id: str
    evidence_kind: str
    format_id: str | None = None
    safe_label: str
    retention: str
    quote: str | None = None
    quote_truncated: bool = False
    quote_bytes: int = 0
    locator_schema_version: int
    locator: EvidenceLocator | None = None
    verification_state: str | None = None
    created_via: str
    client_binding_id: str | None = None
    material_id: str | None = None
    note_id: str | None = None
    anchor_id: str | None = None
    revision_id: str | None = None
    created_at: datetime


EVIDENCE_LINK_PREVIEW_MAX_BYTES = 4096


class EvidenceLinkOut(BaseModel):
    handle: str
    ordinal: int
    evidence: EvidenceOut


class EvidenceLinksOut(BaseModel):
    links: list[EvidenceLinkOut]


def evidence_out(row: StudyEvidence, *, max_quote_bytes: int | None = None) -> EvidenceOut:
    return EvidenceOut(**serialize_evidence(row, max_quote_bytes=max_quote_bytes))


def evidence_link_out(link: Any, evidence: StudyEvidence) -> EvidenceLinkOut:
    return EvidenceLinkOut(
        handle=link.handle,
        ordinal=link.ordinal,
        evidence=evidence_out(evidence, max_quote_bytes=EVIDENCE_LINK_PREVIEW_MAX_BYTES),
    )


def _out(row: StudyEvidence) -> EvidenceOut:
    return evidence_out(row)


class EvidenceRetentionUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retention: EvidenceRetention
    client_operation_id: str | None = Field(default=None, min_length=1, max_length=120)


class EvidencePreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chat_session_id: str = Field(min_length=1)
    mode: TurnMode
    intent: TurnIntent
    input: EvidenceInput
    retention: Literal["excerpt"]
    question: str = Field(default="", max_length=8000)
    exclude_chunk_ids: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=32
    )


class EvidencePreviewEvidenceOut(BaseModel):
    source: Literal["text", "evidence_id", "source_selection"]
    existing_evidence_id: str | None = None
    safe_label: str
    retention: str
    quote: str | None = None
    quote_bytes: int
    locator: EvidenceLocator | None = None
    source_digest: str | None = None
    revision_key: str | None = None


class EvidencePreviewBudgetOut(BaseModel):
    max_text_bytes: int
    prompt_item_max_bytes: int
    prompt_aggregate_max_bytes: int
    prompt_allocated_bytes: int
    prompt_omitted: bool
    prompt_omitted_count: int
    truncated_selection: bool
    selection_prompt_bytes: int


class EvidencePreviewProviderOut(BaseModel):
    available: bool
    label: str | None = None
    provider_key: str | None = None
    reason_code: str | None = None


class EvidencePreviewHistoryOut(BaseModel):
    mode: str
    inherited_turns: int
    inherited_evidence_count: int
    disclosure_code: str


class TheoryNodeOut(BaseModel):
    id: str
    title: str


class TheoryConceptOut(BaseModel):
    id: str
    name: str


class TheoryPassageOut(BaseModel):
    handle: str
    chunk_id: str
    material_id: str
    title: str
    safe_label: str
    locator: dict[str, Any] | None = None
    excerpt: str
    truncated: bool
    verification_state: str
    linked_nodes: list[TheoryNodeOut] = Field(default_factory=list)
    linked_concepts: list[TheoryConceptOut] = Field(default_factory=list)


class TheoryPreviewOut(BaseModel):
    retrieval_status: Literal["ok", "empty", "unavailable"]
    degraded_reason: str | None = None
    excluded_count: int
    omitted_due_to_budget: int
    passages: list[TheoryPassageOut] = Field(default_factory=list)


class EvidencePreviewOut(BaseModel):
    approval_token: str | None
    expires_at: datetime | None
    intent: str
    mode: str
    chat_session_id: str
    course_id: str | None
    node_id: str | None
    question: str
    retention: str
    evidence: EvidencePreviewEvidenceOut
    budget: EvidencePreviewBudgetOut
    provider: EvidencePreviewProviderOut
    history: EvidencePreviewHistoryOut
    theory: TheoryPreviewOut | None = None


@router.post("", response_model=EvidenceOut, status_code=201)
def create_evidence(
    body: EvidenceCreate,
    request: Request,
    session: Session = Depends(get_session),
) -> EvidenceOut:
    profile = ensure_default_profile(session)
    try:
        if body.source_selection is not None:
            selection = body.source_selection
            row = create_source_selection_evidence(
                session,
                profile_id=profile.id,
                material_id=selection.material_id,
                revision_id=selection.revision_id,
                unit_key=selection.unit_key,
                start_byte=selection.start_byte,
                end_byte=selection.end_byte,
                retention=body.retention,
                blobs=request.app.state.blobs,
                settings=request.app.state.settings,
                client_operation_id=body.client_operation_id,
            )
        else:
            assert body.text is not None
            row = create_paste_evidence(
                session,
                profile_id=profile.id,
                text=body.text,
                label=body.label,
                retention=body.retention,
                client_operation_id=body.client_operation_id,
            )
    except SourceError as error:
        raise_api_error(request, error.status_code, error.error_code, error.message)
    except EvidenceTooLarge as error:
        raise HTTPException(
            status_code=413, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    except EvidenceConflict as error:
        raise HTTPException(
            status_code=409, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    except EvidenceUnavailable as error:
        raise HTTPException(
            status_code=503, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    except EvidenceError as error:
        raise HTTPException(
            status_code=422, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    session.commit()
    return _out(row)


@router.post("/preview", response_model=EvidencePreviewOut)
def preview_evidence(
    body: EvidencePreviewIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> EvidencePreviewOut:
    settings = request.app.state.settings
    if not settings.evidence_selection_enabled or settings.evidence_approval_store != "volatile":
        raise_api_error(request, 503, "feature_disabled", "evidence selection is disabled")
    if body.intent is TurnIntent.THEORY and not settings.evidence_theory_enabled:
        raise_api_error(request, 503, "feature_disabled", "Find-theory is disabled")
    profile = ensure_default_profile(session)
    approvals = request.app.state.evidence_approvals
    try:
        with approvals.preview_slot(profile.id):
            if body.retention != EvidenceRetention.EXCERPT.value:
                raise_api_error(
                    request,
                    422,
                    "retention_requires_excerpt",
                    "only excerpt retention can be used for inference",
                )
            if body.intent is not TurnIntent.THEORY and body.exclude_chunk_ids:
                raise_api_error(
                    request,
                    422,
                    "validation_error",
                    "exclude_chunk_ids is only valid for intent=theory",
                )
            session_id = validated_uuid_str(body.chat_session_id)
            chat_session = session.get(ChatSession, session_id) if session_id else None
            if chat_session is None or chat_session.profile_id != profile.id:
                raise_api_error(request, 404, "session_not_found", "chat session not found")
            course_id = chat_session.course_id
            node_id = chat_session.node_id
            if body.intent is TurnIntent.THEORY:
                if course_id is None:
                    raise_api_error(
                        request, 422, "theory_course_required", "theory requires a course"
                    )
                course = session.get(Course, course_id)
                if course is None or course.profile_id != profile.id:
                    raise_api_error(request, 404, "course_not_found", "course not found")
                if node_id is not None:
                    node = session.get(TreeNode, node_id)
                    if node is None or node.course_id != course_id:
                        raise_api_error(request, 404, "course_not_found", "course not found")
            payload = body.input.model_dump()
            resolved = resolve_evidence_input(
                session,
                profile_id=profile.id,
                kind=str(payload["kind"]),
                text=payload.get("text"),
                label=payload.get("label"),
                evidence_id=payload.get("evidence_id"),
                material_id=payload.get("material_id"),
                revision_id=payload.get("revision_id"),
                unit_key=payload.get("unit_key"),
                start_byte=payload.get("start_byte"),
                end_byte=payload.get("end_byte"),
                blobs=request.app.state.blobs,
                settings=request.app.state.settings,
            )
            question_canonical = body.question.strip()
            theory_result = None
            included_passages: list[Any] = []
            omitted_due_to_budget = 0
            if body.intent is TurnIntent.THEORY:
                query = build_theory_query(resolved.selection_quote, question_canonical)
                use_embeddings = profile_use_embeddings(session, profile.id)
                theory_result = retrieve_theory_passages(
                    session,
                    profile_id=profile.id,
                    course_id=cast(str, course_id),
                    node_id=node_id,
                    query=query,
                    exclude_chunk_ids=list(body.exclude_chunk_ids),
                    embedder=request.app.state.embedder,
                    use_embeddings=use_embeddings,
                )
                plan, included_passages = plan_theory_for_preview(
                    selection_label=resolved.selection_label,
                    selection_quote=resolved.selection_quote,
                    passages=theory_result.passages,
                )
                if theory_result.retrieval_status == "ok":
                    omitted_due_to_budget = max(
                        0, len(theory_result.passages) - len(included_passages)
                    )
            else:
                from ..services.platform.evidence import plan_isolated_evidence_prompt

                plan = plan_isolated_evidence_prompt(
                    selection_label=resolved.selection_label,
                    selection_quote=resolved.selection_quote,
                    passages=[],
                )
            history = compute_history_disclosure(session, chat_session, mode=body.mode.value)
            provider, provider_digest = provider_preview(
                request.app.state.gateway,
                CHAT_TASK,
                chat_session.course_id,
                owner_user_id=str(profile.user_id),
            )
            theory_passages = (
                [passage.binding() for passage in included_passages]
                if body.intent is TurnIntent.THEORY
                else []
            )
            approval_token: str | None = None
            expires_at: datetime | None = None
            can_issue = provider.get("available") is True and provider_digest is not None
            if body.intent is TurnIntent.THEORY:
                can_issue = (
                    can_issue
                    and theory_result is not None
                    and theory_result.retrieval_status == "ok"
                    and len(included_passages) >= 1
                )
            if can_issue and provider_digest is not None:
                ensure_quote_mac_key()
                approval_token, expires_at = approvals.issue(
                    profile_id=profile.id,
                    user_id=profile.user_id,
                    chat_session_id=chat_session.id,
                    intent=body.intent.value,
                    mode=body.mode.value,
                    question_canonical=question_canonical,
                    retention=body.retention,
                    input_snapshot=resolved.input_snapshot,
                    provider_config_digest=provider_digest,
                    history_digest=history.history_digest,
                    theory_passages=theory_passages,
                    theory_set_digest=(
                        theory_set_digest(theory_passages)
                        if body.intent is TurnIntent.THEORY and theory_passages
                        else None
                    ),
                )
            response.headers["Cache-Control"] = "no-store"
            response.headers["Pragma"] = "no-cache"
            theory_out = None
            if body.intent is TurnIntent.THEORY and theory_result is not None:
                theory_out = TheoryPreviewOut(
                    retrieval_status=cast(
                        Literal["ok", "empty", "unavailable"], theory_result.retrieval_status
                    ),
                    degraded_reason=theory_result.degraded_reason,
                    excluded_count=theory_result.excluded_count,
                    omitted_due_to_budget=omitted_due_to_budget,
                    passages=[
                        TheoryPassageOut(**passage.public()) for passage in included_passages
                    ],
                )
            return EvidencePreviewOut(
                approval_token=approval_token,
                expires_at=expires_at,
                intent=body.intent.value,
                mode=body.mode.value,
                chat_session_id=chat_session.id,
                course_id=course_id,
                node_id=node_id,
                question=question_canonical,
                retention=body.retention,
                evidence=EvidencePreviewEvidenceOut(**resolved.preview),
                budget=EvidencePreviewBudgetOut(
                    max_text_bytes=EVIDENCE_MAX_TEXT_BYTES,
                    prompt_item_max_bytes=EVIDENCE_PROMPT_ITEM_MAX_BYTES,
                    prompt_aggregate_max_bytes=EVIDENCE_PROMPT_AGGREGATE_MAX_BYTES,
                    prompt_allocated_bytes=plan.allocated_bytes,
                    prompt_omitted=plan.prompt_omitted,
                    prompt_omitted_count=plan.omitted_count,
                    truncated_selection=plan.truncated_selection,
                    selection_prompt_bytes=plan.selection_prompt_bytes,
                ),
                provider=EvidencePreviewProviderOut(**provider),
                history=EvidencePreviewHistoryOut(
                    mode=history.mode,
                    inherited_turns=history.inherited_turns,
                    inherited_evidence_count=history.inherited_evidence_count,
                    disclosure_code=history.disclosure_code,
                ),
                theory=theory_out,
            )
    except EvidenceFlowError as error:
        raise_api_error(request, error.status_code, error.code, error.message)
        raise
    except (PreviewRateLimited, ApprovalCapacity) as error:
        raise_api_error(request, error.status_code, error.code, error.message)
        raise
    except ApprovalStoreError as error:
        raise_api_error(request, error.status_code, error.code, error.message)
        raise
    except EvidenceUnavailable as error:
        raise_api_error(request, 503, "evidence_unavailable", str(error))
        raise


@router.patch("/{evidence_id}/retention", response_model=EvidenceOut)
def update_evidence_retention_route(
    evidence_id: str,
    body: EvidenceRetentionUpdateIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> EvidenceOut:
    profile = ensure_default_profile(session)
    try:
        row = update_evidence_retention(
            session,
            profile_id=profile.id,
            evidence_id=evidence_id,
            retention=body.retention,
            client_operation_id=body.client_operation_id,
        )
    except EvidenceNotFound:
        raise_api_error(request, 404, "evidence_not_found", "evidence not found")
    except EvidenceRetentionUpgradeForbidden:
        raise_api_error(
            request,
            409,
            "retention_upgrade_forbidden",
            "retention cannot be upgraded; create new evidence",
        )
    except EvidenceOperationUnavailable as error:
        raise_api_error(request, 409, "operation_unavailable", str(error))
    except EvidenceConflict as error:
        raise_api_error(request, 409, "operation_conflict", str(error))
    except EvidenceUnavailable:
        raise_api_error(request, 503, "evidence_unavailable", "evidence is unavailable")
    except EvidenceError:
        raise_api_error(request, 422, "validation_error", "invalid retention update")
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _out(row)


@router.get("/{evidence_id}", response_model=EvidenceOut)
def get_evidence(
    evidence_id: str,
    response: Response,
    session: Session = Depends(get_session),
) -> EvidenceOut:
    profile = ensure_default_profile(session)
    try:
        row = get_owned_evidence(session, evidence_id=evidence_id, profile_id=profile.id)
    except EvidenceNotFound as error:
        raise HTTPException(
            status_code=404, detail="evidence not found", headers=_NO_STORE_HEADERS
        ) from error
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _out(row)


@router.delete("/{evidence_id}", status_code=204)
def delete_evidence(
    evidence_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> None:
    profile = ensure_default_profile(session)
    try:
        delete_owned_evidence(session, evidence_id=evidence_id, profile_id=profile.id)
    except EvidenceNotFound:
        raise_api_error(request, 404, "evidence_not_found", "evidence not found")
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
