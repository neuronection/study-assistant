import asyncio
import base64
import mimetypes
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..ai.gateway import ProviderError, TaskUnassigned
from ..ai.providers.errors import sanitize_provider_error
from ..core.profile_context import active_user_id
from ..core.vocab import (
    CitationKind,
    DeriveOutcome,
    ExtractionMode,
    MaterialKind,
    MaterialStatus,
    PreprocessMode,
    applicable_extraction_modes,
)
from ..domain.models import (
    Extraction,
    Material,
    MaterialDrawing,
    MaterialImage,
    MaterialLink,
    Note,
    NoteDrawing,
    Profile,
    utcnow,
)
from ..domain.payloads import MaterialProvenance, StrokeList
from ..jobs.payloads import UrlImportPayload
from ..jobs.runner import JobRunner
from ..services.content.bibliography import BibliographyError
from ..services.content.citations import (
    CitationError,
    citation_text,
    export_bibtex,
    import_bibliography,
)
from ..services.content.diffs import unified_text_diff
from ..services.content.drawings import (
    apply_drawing_view,
    drawing_view,
    enqueue_drawing_ocr,
    pending_ocr_job_id,
    strip_drawing_refs,
)
from ..services.content.materials import (
    MaterialsService,
    UnsupportedMaterialError,
    accepted_suffixes,
    purge_material,
)
from ..services.knowledge.courses import CourseError, StructureService
from ..services.knowledge.tree import TreeError, TreeService
from ..services.platform.generation_language import language_for_generation
from ..services.platform.profiles import ensure_default_profile
from ..services.source.detect import source_format_enabled, source_format_for_kind
from ..services.source.errors import SourceFeatureDisabled
from ..services.source.revisions import ensure_current_revision
from ..storage.object_storage import ObjectNotFound, StorageError
from .api_errors import raise_api_error
from .courses_schemas import ViaFolderOut
from .deps import content_disposition, get_session, owned_course_or_404, storage_http_exception
from .schemas import (
    CitationAuthorOut,
    DrawingIn,
    DrawingOut,
    ExtractionEdit,
    ExtractionOut,
    IndexCardOut,
    MaterialDetailOut,
    MaterialImageOut,
    MaterialJobOut,
    MaterialOut,
    MaterialUploadOut,
    UploadWarningOut,
    ViewBox,
)

router = APIRouter(prefix="/materials", tags=["materials"])
blobs_router = APIRouter(prefix="/blobs", tags=["blobs"])

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class MaterialDeletedOut(BaseModel):
    deleted_item_id: str


class TextFileIn(BaseModel):
    course_id: str
    folder_id: str | None = None
    filename: str = Field(min_length=1, max_length=300)
    content: str = Field(default="", max_length=2_000_000)
    description: str | None = Field(default=None, max_length=2_000)


class MaterialPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=2_000)
    tags: list[str] | None = Field(default=None, max_length=20)
    starred: bool | None = None


class MaterialMove(BaseModel):
    folder_id: str | None = None


class MaterialCopyIn(BaseModel):
    folder_id: str | None = None


class MaterialDeriveIn(BaseModel):
    folder_id: str | None = None
    node_id: str | None = None


class MaterialBatchDeriveIn(BaseModel):
    material_ids: list[str] = Field(min_length=1, max_length=200)


class DeriveResultOut(BaseModel):
    material_id: str
    outcome: DeriveOutcome
    material: MaterialOut | None = None
    job_id: str | None = None


class MaterialBatchDeriveOut(BaseModel):
    results: list[DeriveResultOut]
    created: int
    deduped: int
    skipped: int


REINGESTABLE_KINDS = frozenset(
    {
        "pdf",
        "md",
        "txt",
        "image",
        "docx",
        "pptx",
        "epub",
        "html",
        "audio",
        "video",
        "code",
        "notebook",
    }
)


class ReingestOptionsIn(BaseModel):
    mode: ExtractionMode | None = None
    preprocess: PreprocessMode | None = None


def _service(request: Request, session: Session) -> MaterialsService:
    return MaterialsService(session, request.app.state.blobs)


def _to_out(material: Material, has_extraction: bool = False, link_count: int = 0) -> MaterialOut:
    return MaterialOut(
        id=material.id,
        title=material.title,
        description=material.description,
        kind=MaterialKind(material.kind),
        status=MaterialStatus(material.status),
        filename=material.filename,
        mime=material.mime,
        pages=material.pages,
        course_id=material.course_id,
        folder_id=material.folder_id,
        blob_sha=material.blob_sha,
        provenance=cast(dict[str, Any] | None, material.provenance),
        language=material.language,
        created_at=material.created_at,
        source_url=material.source_url,
        has_extraction=has_extraction,
        tags=list(material.tags or []),
        starred=material.starred,
        link_count=link_count,
        citation_title=material.citation_title,
        citation_authors=[
            CitationAuthorOut(
                name=str(entry.get("name", "")),
                affiliation=entry.get("affiliation"),
            )
            for entry in material.citation_authors or []
        ]
        or None,
        citation_year=material.citation_year,
        citation_doi=material.citation_doi,
        citation_container=material.citation_container,
        citation_kind=CitationKind(material.citation_kind) if material.citation_kind else None,
        citation_text=citation_text(material),
    )


def _drawings_out(session: Session, material: Material) -> list[DrawingOut]:
    return [
        DrawingOut(
            id=drawing.id,
            png_sha=drawing.png_sha,
            strokes=cast(list[dict[str, Any]], drawing.strokes),
            view=ViewBox(**resolved) if (resolved := drawing_view(drawing)) else None,
            ocr_version=drawing.ocr_version,
            ocr_markdown=drawing.ocr_markdown,
            ocr_job_id=pending_ocr_job_id(session, drawing),
            created_at=drawing.created_at,
        )
        for drawing in material.drawings
    ]


def _material_detail(
    session: Session, service: MaterialsService, material: Material
) -> MaterialDetailOut:
    extraction = service.latest_extraction(material.id)
    card = service.index_card(material.id)
    return MaterialDetailOut(
        material=_to_out(material, has_extraction=extraction is not None),
        extraction=(
            ExtractionOut(
                id=extraction.id,
                material_id=extraction.material_id,
                version=extraction.version,
                extractor=extraction.extractor,
                markdown=extraction.markdown,
                blocks=cast(list[dict[str, Any]], extraction.blocks),
            )
            if extraction is not None
            else None
        ),
        index_card=(
            IndexCardOut(
                reading_minutes=card.reading_minutes,
                summary=card.summary,
                topics=card.topics or [],
                key_terms=card.key_terms or [],
                difficulty=card.difficulty,
            )
            if card is not None
            else None
        ),
        drawings=_drawings_out(session, material),
        images=[
            MaterialImageOut(
                id=image.id,
                position=image.position,
                blob_sha=image.blob_sha,
                mime=image.mime,
                ocr_version=image.ocr_version,
                ocr_markdown=image.ocr_markdown,
                ocr_job_id=pending_ocr_job_id(session, image),
                created_at=image.created_at,
            )
            for image in sorted(material.images, key=lambda entry: entry.position)
        ],
    )


@router.post("", response_model=MaterialUploadOut)
async def upload_material(
    request: Request,
    file: UploadFile,
    course_id: str,
    folder_id: str | None = None,
    node_id: str | None = None,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    data = await file.read()
    service = _service(request, session)
    profile = ensure_default_profile(session)
    try:
        # The store is synchronous (local stdlib, boto3 or Azure); keep a
        # real S3 upload off the event loop.
        material, deduped = await asyncio.to_thread(
            service.upload,
            profile_id=profile.id,
            filename=file.filename or "upload",
            data=data,
            mime=file.content_type,
            course_id=course_id,
            folder_id=folder_id,
            settings=request.app.state.settings,
        )
    except SourceFeatureDisabled:
        raise_api_error(request, 503, "feature_disabled", "source format is disabled")
    except UnsupportedMaterialError as error:
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "unsupported_type",
                "suffix": error.suffix,
                "accepted": accepted_suffixes(request.app.state.settings),
            },
        ) from error
    except StorageError as error:
        raise storage_http_exception(error) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if node_id is not None:
        try:
            StructureService(session).assign(
                node_id,
                material.id,
                rationale="uploaded here",
            )
        except CourseError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    job_id: str | None = None
    if not deduped:
        job_id = service.queue_ingest(material, request.app.state.jobs)
    session.commit()
    from ..services.content.materials import notebook_upload_warning, transcribe_size_warning

    warnings = [
        UploadWarningOut(**warning)
        for warning in (
            transcribe_size_warning(material.kind, len(data)),
            notebook_upload_warning(material.kind),
        )
        if warning
    ]
    return MaterialUploadOut(
        material=_to_out(material),
        job_id=job_id,
        deduped=deduped,
        node_id=node_id,
        warnings=warnings,
    )


class AcceptedTypesOut(BaseModel):
    suffixes: list[str]
    accept: str


@router.get("/accepted", response_model=AcceptedTypesOut)
def accepted_types(request: Request) -> AcceptedTypesOut:
    suffixes = accepted_suffixes(request.app.state.settings)
    return AcceptedTypesOut(suffixes=suffixes, accept=",".join(suffixes))


class ComposeIn(BaseModel):
    course_id: str
    node_id: str | None = None
    kind: str = "study_guide"
    title: str | None = Field(default=None, max_length=300)
    instructions: str | None = Field(default=None, max_length=4000)
    extra_md: str | None = Field(default=None, max_length=20000)
    scope: str = "subtree"
    include_material_ids: list[str] = Field(default_factory=list)
    exclude_material_ids: list[str] = Field(default_factory=list)
    note_ids: list[str] = Field(default_factory=list)
    concept_ids: list[str] = Field(default_factory=list)
    context_hint: str | None = Field(default=None, max_length=2000)
    regenerate: bool = False
    include_unassigned: bool = False
    output_language: str | None = Field(
        default=None, pattern=r"^(auto|[a-z]{2,3}(?:-[a-z0-9]{2,8})?)$"
    )


@router.post("/compose", response_model=MaterialUploadOut)
def compose_material(
    request: Request,
    body: ComposeIn,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    profile = ensure_default_profile(session)
    owned_course_or_404(session, body.course_id)
    from ..pipelines.compose import ComposeError, ComposeService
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
                exclude_ai_composed=True,
                include_unassigned=body.include_unassigned,
            )
        )
    except ContextError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    from ..pipelines.compose import find_live_artifact
    from ..services.content.materials import MaterialsService
    from ..services.knowledge.tree import TreeService

    placement_node_id = bundle.node.id if bundle.node is not None else body.node_id
    if placement_node_id is None:
        placement_node_id = TreeService(session).ensure_root(body.course_id).id
    live = find_live_artifact(session, body.course_id, placement_node_id, body.kind)
    existing_md: str | None = None
    if live is not None and not body.regenerate:
        raise HTTPException(
            status_code=409,
            detail=(
                f"a {body.kind.replace('_', ' ')} already exists at this node "
                f"(material {live.id}) — open it, or pass regenerate=true to "
                "replace it with a new version"
            ),
        )
    if live is not None:
        extraction = session.scalars(
            select(Extraction)
            .where(Extraction.material_id == live.id)
            .order_by(Extraction.version.desc())
            .limit(1)
        ).first()
        existing_md = extraction.markdown if extraction is not None else None
    try:
        language = language_for_generation(
            session,
            course_id=body.course_id,
            profile=profile,
            request_value=body.output_language,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"output_language: {error}") from error
    try:
        material = ComposeService(session, request.app.state.gateway).compose(
            profile_id=profile.id,
            course_id=body.course_id,
            node_id=body.node_id,
            kind=body.kind,
            title=body.title,
            instructions=body.instructions,
            extra_md=body.extra_md,
            context_bundle=bundle,
            blobs=request.app.state.blobs,
            existing=live,
            existing_md=existing_md,
            language=language,
        )
    except ComposeError as error:
        message = sanitize_provider_error(error)
        status = 502 if "provider" in message.lower() else 422
        raise HTTPException(status_code=status, detail=message) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    services = MaterialsService(session, request.app.state.blobs)
    job_id = services.queue_ingest(material, request.app.state.jobs) if live is None else None
    session.commit()
    return MaterialUploadOut(material=_to_out(material), job_id=job_id, deduped=False)


class ComposeQueuedOut(BaseModel):
    job_id: str


class TranslateIn(BaseModel):
    language: str = Field(pattern=r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")


@router.post("/compose/async", response_model=ComposeQueuedOut)
def compose_material_async(
    request: Request,
    body: ComposeIn,
    session: Session = Depends(get_session),
) -> ComposeQueuedOut:
    profile = ensure_default_profile(session)
    owned_course_or_404(session, body.course_id)
    from ..jobs.payloads import ComposePayload
    from ..pipelines.compose import find_live_artifact
    from ..services.knowledge.context import (
        ContextError,
        ContextResolver,
        ContextScope,
        ContextSpec,
    )
    from ..services.knowledge.tree import TreeService

    try:
        ContextResolver(session, request.app.state.embedder.embed).resolve(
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
                exclude_ai_composed=True,
                include_unassigned=body.include_unassigned,
                max_chunks=0,
            )
        )
    except ContextError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    placement_node_id = body.node_id
    if placement_node_id is None:
        placement_node_id = TreeService(session).ensure_root(body.course_id).id
    live = find_live_artifact(session, body.course_id, placement_node_id, body.kind)
    if live is not None and not body.regenerate:
        raise HTTPException(
            status_code=409,
            detail=(
                f"a {body.kind.replace('_', ' ')} already exists at this node "
                f"(material {live.id}) — open it, or pass regenerate=true to "
                "replace it with a new version"
            ),
        )
    try:
        job_language = language_for_generation(
            session,
            course_id=body.course_id,
            profile=profile,
            request_value=body.output_language,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"output_language: {error}") from error
    job = JobRunner.enqueue(
        session,
        "compose",
        ComposePayload(
            course_id=body.course_id,
            profile_id=profile.id,
            node_id=body.node_id,
            kind=body.kind,
            title=body.title,
            instructions=body.instructions,
            extra_md=body.extra_md,
            scope=body.scope,
            include_material_ids=body.include_material_ids,
            exclude_material_ids=body.exclude_material_ids,
            note_ids=body.note_ids,
            concept_ids=body.concept_ids,
            context_hint=body.context_hint,
            regenerate=body.regenerate,
            include_unassigned=body.include_unassigned,
            output_language=job_language.audit_value,
            output_language_source=job_language.source,
        ),
    )
    session.commit()
    request.app.state.jobs.wake()
    return ComposeQueuedOut(job_id=job.id)


MINDMAP_EDIT_MODES = {
    "expand": "Expand the mindmap: add more detail under each major branch.",
    "simplify": "Simplify: remove redundant or overly fine-grained nodes.",
    "reorganize": "Reorganize the mindmap: regroup nodes into a clearer hierarchy.",
    "examples": "Add concrete worked examples and pitfalls under relevant branches.",
    "custom": "",
}


class MindmapEditIn(BaseModel):
    mode: str = "custom"
    instruction: str | None = Field(default=None, max_length=4000)
    focus_node: str | None = Field(default=None, max_length=300)


class MindmapEditOut(BaseModel):
    markdown: str


class ExtractionVersionOut(BaseModel):
    version: int
    extractor: str
    created_at: datetime


@router.get("/{material_id}/extractions", response_model=list[ExtractionVersionOut])
def list_extraction_versions(
    material_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> list[ExtractionVersionOut]:
    profile = ensure_default_profile(session)
    material = _service(request, session).get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    from sqlalchemy import select as sa_select

    from ..domain.models import Extraction

    rows = session.scalars(
        sa_select(Extraction)
        .where(Extraction.material_id == material_id)
        .order_by(Extraction.version.desc())
        .limit(50)
    )
    return [
        ExtractionVersionOut(
            version=row.version, extractor=row.extractor, created_at=row.created_at
        )
        for row in rows
    ]


class ExtractionDiffOut(BaseModel):
    base: str
    target: str
    additions: int
    deletions: int
    diff: str


def _resolve_extraction_ref(rows_by_version: dict[int, Extraction], ref: str) -> tuple[str, str]:
    if ref == "current":
        latest = max(rows_by_version)
        return rows_by_version[latest].markdown, f"v{latest}"
    try:
        version = int(ref)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="version ref must be a version or 'current'"
        ) from None
    row = rows_by_version.get(version)
    if row is None:
        raise HTTPException(status_code=404, detail="extraction version not found")
    return row.markdown, f"v{version}"


@router.get("/{material_id}/extractions/diff", response_model=ExtractionDiffOut)
def diff_extraction_versions(
    material_id: str,
    request: Request,
    from_ref: str = Query(alias="from"),
    to_ref: str = Query(alias="to"),
    session: Session = Depends(get_session),
) -> ExtractionDiffOut:
    profile = ensure_default_profile(session)
    material = _service(request, session).get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    rows = session.scalars(
        select(Extraction)
        .where(Extraction.material_id == material_id)
        .order_by(Extraction.version.desc())
        .limit(50)
    )
    rows_by_version = {row.version: row for row in rows}
    if not rows_by_version:
        raise HTTPException(status_code=404, detail="material has no extractions")
    base_text, base_label = _resolve_extraction_ref(rows_by_version, from_ref)
    target_text, target_label = _resolve_extraction_ref(rows_by_version, to_ref)
    result = unified_text_diff(base_text, target_text, base_label, target_label)
    return ExtractionDiffOut(
        base=from_ref,
        target=to_ref,
        additions=result.additions,
        deletions=result.deletions,
        diff=result.diff,
    )


@router.get("/{material_id}/extractions/{version}", response_model=ExtractionOut)
def get_extraction_version(
    material_id: str,
    version: int,
    request: Request,
    session: Session = Depends(get_session),
) -> ExtractionOut:
    profile = ensure_default_profile(session)
    material = _service(request, session).get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    from sqlalchemy import select as sa_select

    from ..domain.models import Extraction

    row = session.scalars(
        sa_select(Extraction).where(
            Extraction.material_id == material_id, Extraction.version == version
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="extraction version not found")
    return _extraction_to_out(row)


@router.post("/{material_id}/mindmap-edit", response_model=MindmapEditOut)
def mindmap_edit(
    material_id: str,
    body: MindmapEditIn,
    request: Request,
    session: Session = Depends(get_session),
) -> MindmapEditOut:
    profile = ensure_default_profile(session)
    service = _service(request, session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    extraction = service.latest_extraction(material.id)
    if extraction is None or not extraction.markdown.strip():
        raise HTTPException(status_code=422, detail="material has no extraction to edit")

    from ..ai.gateway import Message
    from ..ai.skills import MINDMAP_EDIT_SYSTEM

    parts = [MINDMAP_EDIT_MODES.get(body.mode, "")]
    if body.instruction and body.instruction.strip():
        parts.append(f"Instruction: {body.instruction.strip()}")
    if body.focus_node and body.focus_node.strip():
        parts.append(f'Focus the edit on the node "{body.focus_node.strip()}" and its subtree.')
    guidance = "\n".join(part for part in parts if part)
    user_prompt = f"Current mindmap:\n\n{extraction.markdown}\n\n{guidance}".strip()

    gateway = request.app.state.gateway
    from ..ai.gateway import owner_kwargs
    from ..ai.scope import owner_user_id_for_profile

    owner_id = owner_user_id_for_profile(session, str(profile.id))
    try:
        output = gateway.generate(
            "material_compose",
            [
                Message(role="system", content=MINDMAP_EDIT_SYSTEM),
                Message(role="user", content=user_prompt),
            ],
            course_id=material.course_id,
            **owner_kwargs(gateway.generate, owner_id),
        )
    except (TaskUnassigned, ProviderError) as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    if not output.strip():
        raise HTTPException(status_code=422, detail="the model returned an empty mindmap")
    return MindmapEditOut(markdown=output.strip())


@router.get("", response_model=list[MaterialOut])
def list_materials(
    request: Request,
    course_id: str | None = None,
    folder_id: str | None = None,
    unfiled: bool = False,
    tag: str | None = None,
    starred: bool = False,
    session: Session = Depends(get_session),
) -> list[MaterialOut]:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    materials = service.list_materials(
        profile_id=profile.id,
        course_id=course_id,
        folder_id=folder_id,
        unfiled=unfiled,
        tag=tag,
        starred=starred,
    )
    extraction_ids: set[str] = set()
    if materials:
        extraction_ids = set(
            session.scalars(
                select(Extraction.material_id).where(
                    Extraction.material_id.in_([m.id for m in materials])
                )
            )
        )
    link_counts: dict[str, int] = {}
    if materials:
        for material_id, count in session.execute(
            select(MaterialLink.material_id, func.count())
            .where(MaterialLink.material_id.in_([m.id for m in materials]))
            .group_by(MaterialLink.material_id)
        ).all():
            link_counts[material_id] = count
    return [
        _to_out(
            material,
            has_extraction=material.id in extraction_ids,
            link_count=link_counts.get(material.id, 0),
        )
        for material in materials
    ]


class LinkBreadcrumbOut(BaseModel):
    id: str
    title: str


class MaterialLinkInfoOut(BaseModel):
    node_id: str
    owner_title: str
    breadcrumb: list[LinkBreadcrumbOut]
    is_course_level: bool
    course_id: str
    course_title: str
    auto_assigned: bool
    rationale: str | None
    via_folder: ViaFolderOut | None


@router.get("/{material_id}/links", response_model=list[MaterialLinkInfoOut])
def material_links(
    request: Request,
    material_id: str,
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    profile = ensure_default_profile(session)
    material = _service(request, session).get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    return StructureService(session).material_links(material_id)


_URL_IMPORTS_IN_FLIGHT: set[str] = set()


class UrlImportIn(BaseModel):
    course_id: str
    url: str = Field(min_length=8, max_length=2_000)
    node_id: str | None = None


class LinkIn(BaseModel):
    course_id: str
    url: str = Field(min_length=8, max_length=2_048)
    title: str | None = Field(default=None, max_length=300)
    node_id: str | None = None
    folder_id: str | None = None


@router.post("/link", response_model=MaterialUploadOut)
def create_link_material(
    request: Request,
    body: LinkIn,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    profile = ensure_default_profile(session)
    try:
        material, deduped = _service(request, session).create_link(
            profile_id=profile.id,
            course_id=body.course_id,
            url=body.url,
            title=body.title,
            node_id=body.node_id,
            folder_id=body.folder_id,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return MaterialUploadOut(material=_to_out(material), job_id=None, deduped=deduped)


@router.post("/{material_id}/parse", response_model=MaterialJobOut)
def parse_link_material(
    material_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialJobOut:
    from ..parsers import build_registry, resolve_parser

    material = session.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    if material.source_url is None:
        raise HTTPException(status_code=422, detail="only URL references can be parsed")
    registry = build_registry(
        getattr(request.app.state, "search_transport", None),
        language=material.language,
        session=session,
        profile_id=material.profile_id,
    )
    if resolve_parser(registry, material.source_url) is None:
        raise HTTPException(
            status_code=422,
            detail="no parser for this URL — the link stays as a reference",
        )
    job = JobRunner.enqueue(
        session,
        "url_import",
        UrlImportPayload(material_id=material.id),
    )
    session.commit()
    request.app.state.jobs.wake()
    return MaterialJobOut(job_id=job.id)


@router.post("/{material_id}/transcribe-audio", response_model=MaterialJobOut)
def transcribe_link_audio(
    material_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialJobOut:
    from ..parsers.youtube import is_youtube_url

    material = session.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    if material.source_url is None or not is_youtube_url(material.source_url):
        raise HTTPException(status_code=422, detail="only YouTube references can be transcribed")
    job = JobRunner.enqueue(
        session,
        "url_import",
        UrlImportPayload(material_id=material.id, action="transcribe_audio"),
    )
    session.commit()
    request.app.state.jobs.wake()
    return MaterialJobOut(job_id=job.id)


@router.post("/import-url", response_model=MaterialUploadOut)
def import_url_material(
    request: Request,
    body: UrlImportIn,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    from urllib.parse import urlparse

    from ..extensions.search.provider import SearchError, perform_fetch

    service = _service(request, session)
    profile = ensure_default_profile(session)
    if profile.id in _URL_IMPORTS_IN_FLIGHT:
        raise HTTPException(status_code=409, detail="a URL import is already running")
    parsed = urlparse(body.url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=422, detail="expecting an http(s) URL")
    _URL_IMPORTS_IN_FLIGHT.add(profile.id)
    try:
        try:
            content = perform_fetch(
                body.url.strip(),
                transport=getattr(request.app.state, "search_transport", None),
            )
        except SearchError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        today = utcnow().date().isoformat()
        markdown = (
            f"---\nsource: web\nurl: {body.url.strip()}\nimported: {today}\n---\n\n{content}\n"
        )
        host = parsed.netloc.split(":")[0]
        path_name = parsed.path.rstrip("/").rsplit("/", 1)[-1] or host
        filename = f"{host} - {path_name}"[:200]
        try:
            material, deduped = service.create_text(
                profile_id=profile.id,
                course_id=body.course_id,
                filename=f"{filename}.md",
                content=markdown,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        material.provenance = {"source": "web", "url": body.url.strip()}
        if body.node_id is not None:
            try:
                node_id = TreeService(session).placement_node(body.course_id, body.node_id)
            except TreeError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            session.add(
                MaterialLink(
                    course_id=body.course_id,
                    node_id=node_id,
                    material_id=material.id,
                    rationale="web import",
                )
            )
            session.flush()
        job_id: str | None = None
        if not deduped:
            job_id = service.queue_ingest(material, request.app.state.jobs)
        session.commit()
        return MaterialUploadOut(material=_to_out(material), job_id=job_id, deduped=deduped)
    finally:
        _URL_IMPORTS_IN_FLIGHT.discard(profile.id)


@router.post("/text", response_model=MaterialUploadOut)
def create_text_file(
    request: Request,
    body: TextFileIn,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    try:
        material, deduped = service.create_text(
            profile_id=profile.id,
            course_id=body.course_id,
            filename=body.filename,
            content=body.content,
            folder_id=body.folder_id,
            description=body.description,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    job_id: str | None = None
    if not deduped:
        job_id = service.queue_ingest(material, request.app.state.jobs)
    session.commit()
    return MaterialUploadOut(material=_to_out(material), job_id=job_id, deduped=deduped)


class BibliographyImportOut(BaseModel):
    created: int
    deduped: int
    skipped: list[str] = Field(default_factory=list)
    materials: list[MaterialOut] = Field(default_factory=list)


@router.post("/import-bibliography", response_model=BibliographyImportOut)
async def import_bibliography_file(
    request: Request,
    file: UploadFile,
    course_id: str,
    node_id: str | None = None,
    session: Session = Depends(get_session),
) -> BibliographyImportOut:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="bibliography file is empty")
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(status_code=422, detail="bibliography exceeds the 5 MB limit")
    service = _service(request, session)
    profile = ensure_default_profile(session)
    try:
        report = import_bibliography(
            session,
            service,
            profile_id=profile.id,
            course_id=course_id,
            filename=file.filename or "bibliography.bib",
            data=data,
            node_id=node_id,
        )
    except (BibliographyError, CitationError) as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    rows = [
        session.get(Material, material_id) for material_id in dict.fromkeys(report.material_ids)
    ]
    return BibliographyImportOut(
        created=report.created,
        deduped=report.deduped,
        skipped=report.skipped,
        materials=[_to_out(row) for row in rows if row is not None],
    )


@router.get("/bibliography.bib")
def export_bibliography(
    ids: list[str] | None = Query(default=None),
    session: Session = Depends(get_session),
) -> Response:
    ids = ids or []
    if not ids:
        raise HTTPException(status_code=422, detail="select at least one material")
    if len(ids) > 500:
        raise HTTPException(status_code=422, detail="at most 500 materials per export")
    profile = ensure_default_profile(session)
    rows = list(
        session.scalars(
            select(Material).where(
                Material.profile_id == profile.id,
                Material.id.in_(ids),
            )
        )
    )
    if not rows:
        raise HTTPException(status_code=404, detail="no matching materials")
    text = export_bibtex(rows)
    return Response(
        content=text,
        media_type="application/x-bibtex",
        headers={"Content-Disposition": 'attachment; filename="citations.bib"'},
    )


@router.patch("/{material_id}", response_model=MaterialOut)
def update_material(
    request: Request,
    material_id: str,
    body: MaterialPatch,
    session: Session = Depends(get_session),
) -> MaterialOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    if not body.model_fields_set:
        raise HTTPException(status_code=422, detail="nothing to update")
    try:
        if "title" in body.model_fields_set and body.title is not None:
            material = service.rename(material, body.title)
        if "description" in body.model_fields_set:
            material = service.set_description(material, body.description)
        if "tags" in body.model_fields_set and body.tags is not None:
            material = service.set_tags(material, body.tags)
        if "starred" in body.model_fields_set and body.starred is not None:
            material = service.set_starred(material, body.starred)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _to_out(material, has_extraction=service.latest_extraction(material.id) is not None)


@router.post("/{material_id}/reingest", response_model=MaterialUploadOut)
def reingest_material(
    request: Request,
    material_id: str,
    options: ReingestOptionsIn | None = None,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    format_id = source_format_for_kind(material.kind)
    if format_id is not None and not source_format_enabled(format_id, request.app.state.settings):
        raise_api_error(request, 503, "feature_disabled", "source format is disabled")
    if material.kind not in REINGESTABLE_KINDS:
        raise HTTPException(
            status_code=422, detail=f"material kind '{material.kind}' cannot be re-ingested"
        )
    if material.blob_sha is None:
        raise HTTPException(status_code=422, detail="material has no stored file to re-ingest")
    mode = ExtractionMode.AUTO if options is None or options.mode is None else options.mode
    applicable = applicable_extraction_modes(MaterialKind(material.kind))
    if mode not in applicable:
        allowed = ", ".join(item.value for item in applicable)
        message = (
            f"extraction mode '{mode.value}' is not applicable to kind '{material.kind}' "
            f"(allowed: {allowed})"
        )
        if format_id is not None:
            raise_api_error(request, 422, "extraction_mode_not_applicable", message)
        raise HTTPException(status_code=422, detail=message)
    preprocess = (
        PreprocessMode.AUTO if options is None or options.preprocess is None else options.preprocess
    )
    ensure_current_revision(session, material)
    job_id = service.queue_ingest(
        material,
        request.app.state.jobs,
        mode=mode.value,
        preprocess=preprocess.value,
    )
    session.commit()
    return MaterialUploadOut(
        material=_to_out(
            material, has_extraction=service.latest_extraction(material.id) is not None
        ),
        job_id=job_id,
        deduped=False,
    )


@router.patch("/{material_id}/move", response_model=MaterialOut)
def move_material(
    request: Request,
    material_id: str,
    body: MaterialMove,
    session: Session = Depends(get_session),
) -> MaterialOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    try:
        material = service.move(material, body.folder_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _to_out(material, has_extraction=service.latest_extraction(material.id) is not None)


@router.post("/{material_id}/translate", response_model=MaterialOut)
def translate_material(
    material_id: str,
    body: TranslateIn,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialOut:
    from ..ai.gateway import BudgetExceeded
    from ..ai.language import LanguageSelection
    from ..services.content.translation import (
        MaterialTranslationService,
        TranslationConflict,
        TranslationError,
    )

    profile = ensure_default_profile(session)
    service = MaterialsService(session, request.app.state.blobs)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    try:
        language = LanguageSelection.fixed(body.language, "request")
    except ValueError as error:
        raise HTTPException(status_code=422, detail=f"language: {error}") from error
    try:
        result = MaterialTranslationService(
            session, request.app.state.gateway, request.app.state.blobs
        ).translate(profile=profile, material=material, language=language)
    except TranslationConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except TranslationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except BudgetExceeded as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    except (TaskUnassigned, ProviderError) as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    from ..services.content.annotations import reanchor_material

    reanchor_material(session, material.id)
    JobRunner.enqueue(
        session,
        "postprocess",
        {
            "material_id": material.id,
            "extraction_id": result.extraction_id,
            "replaced_chunk_ids": result.replaced_chunk_ids,
        },
    )
    session.commit()
    request.app.state.jobs.wake()
    return _to_out(result.material, has_extraction=True)


@router.post("/{material_id}/copy", response_model=MaterialOut, status_code=201)
def copy_material(
    request: Request,
    material_id: str,
    body: MaterialCopyIn,
    session: Session = Depends(get_session),
) -> MaterialOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    try:
        copy = service.copy(material, body.folder_id, request.app.state.jobs)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _to_out(copy, has_extraction=service.latest_extraction(copy.id) is not None)


@router.post("/derive", response_model=MaterialBatchDeriveOut, status_code=201)
def derive_materials_batch(
    request: Request,
    body: MaterialBatchDeriveIn,
    session: Session = Depends(get_session),
) -> MaterialBatchDeriveOut:
    service = _service(request, session)
    results = service.derive_batch(body.material_ids, request.app.state.jobs)
    session.commit()
    out = [
        DeriveResultOut(
            material_id=result["material_id"],
            outcome=result["outcome"],
            material=_to_out(result["material"]) if result["material"] else None,
            job_id=result["job_id"],
        )
        for result in results
    ]
    return MaterialBatchDeriveOut(
        results=out,
        created=sum(1 for result in out if result.outcome == DeriveOutcome.CREATED),
        deduped=sum(1 for result in out if result.outcome == DeriveOutcome.DEDUPED),
        skipped=sum(1 for result in out if result.outcome == DeriveOutcome.SKIPPED),
    )


@router.post("/{material_id}/derive", response_model=MaterialUploadOut, status_code=201)
def derive_material(
    request: Request,
    material_id: str,
    body: MaterialDeriveIn,
    session: Session = Depends(get_session),
) -> MaterialUploadOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    try:
        derived, deduped = service.derive(material, body.folder_id, body.node_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    job_id: str | None = None
    if not deduped:
        job_id = service.queue_ingest(derived, request.app.state.jobs)
    session.commit()
    return MaterialUploadOut(material=_to_out(derived), job_id=job_id, deduped=deduped)


@router.delete("/{material_id}", response_model=MaterialDeletedOut)
def delete_material(
    request: Request,
    material_id: str,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    from ..services.platform import trash

    deleted_item_id = trash.snapshot(session, "material", material.id, material.title, profile.id)
    purge_material(session, material)
    session.commit()
    return {"deleted_item_id": deleted_item_id}


@router.get("/{material_id}", response_model=MaterialDetailOut)
def get_material(
    request: Request,
    material_id: str,
    session: Session = Depends(get_session),
) -> MaterialDetailOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    return _material_detail(session, service, material)


def _extraction_to_out(extraction: Any) -> ExtractionOut:
    return ExtractionOut(
        id=extraction.id,
        material_id=extraction.material_id,
        version=extraction.version,
        extractor=extraction.extractor,
        markdown=extraction.markdown,
        blocks=extraction.blocks,
    )


@router.post("/{material_id}/extraction/review", response_model=MaterialOut)
def review_extraction(
    material_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    extraction = service.latest_extraction(material.id)
    if extraction is None:
        raise HTTPException(status_code=422, detail="material has no extraction")
    extraction.reviewed = True
    provenance = dict(material.provenance or {})
    if provenance.pop("needs_review", None) is not None:
        material.provenance = cast(MaterialProvenance, provenance) if provenance else None
    session.commit()
    return _to_out(material, has_extraction=True)


@router.patch("/{material_id}/extraction", response_model=ExtractionOut)
def edit_extraction(
    request: Request,
    material_id: str,
    body: ExtractionEdit,
    session: Session = Depends(get_session),
) -> ExtractionOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    try:
        extraction, replaced_chunk_ids = service.edit_extraction(material, body.markdown)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    from ..services.content.annotations import reanchor_material

    reanchor_material(session, material.id)
    JobRunner.enqueue(
        session,
        "postprocess",
        {
            "material_id": material.id,
            "extraction_id": extraction.id,
            "replaced_chunk_ids": replaced_chunk_ids,
        },
    )
    session.commit()
    request.app.state.jobs.wake()
    return _extraction_to_out(extraction)


def _refresh_material_fts(session: Session, service: MaterialsService, material: Material) -> None:
    latest = service.latest_extraction(material.id)
    markdown = latest.markdown if latest is not None else ""
    from ..storage.fts import sync_material_fts

    sync_material_fts(session, material, markdown, service.embedded_ocr_text(material))


def _store_material_drawing(
    request: Request,
    session: Session,
    service: MaterialsService,
    material: Material,
    body: DrawingIn,
    run_ocr: bool,
) -> MaterialDrawing:
    try:
        png = base64.b64decode(body.png_base64, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail="invalid png_base64") from error
    stored = request.app.state.blobs.put(png, mime="image/png", session=session)
    drawing = MaterialDrawing(
        material_id=material.id,
        strokes=body.strokes,
        png_sha=stored.sha256,
    )
    apply_drawing_view(drawing, body.view.model_dump() if body.view is not None else None)
    session.add(drawing)
    session.flush()
    if run_ocr:
        drawing.ocr_job_id = enqueue_drawing_ocr(
            session, kind="material", owner_id=material.id, drawing_id=drawing.id
        )
        session.flush()
    _refresh_material_fts(session, service, material)
    session.flush()
    return drawing


@router.post("/{material_id}/drawings", response_model=MaterialDetailOut, status_code=201)
def add_material_drawing(
    material_id: str,
    body: DrawingIn,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialDetailOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    _store_material_drawing(request, session, service, material, body, run_ocr=body.ocr)
    session.commit()
    return _material_detail(session, service, material)


@router.put("/{material_id}/drawings/{drawing_id}", response_model=MaterialDetailOut)
def update_material_drawing(
    material_id: str,
    drawing_id: str,
    body: DrawingIn,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialDetailOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    drawing = session.get(MaterialDrawing, drawing_id)
    if drawing is None or drawing.material_id != material.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    try:
        png = base64.b64decode(body.png_base64, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail="invalid png_base64") from error
    stored = request.app.state.blobs.put(png, mime="image/png", session=session)
    drawing.strokes = cast(StrokeList, body.strokes)
    drawing.png_sha = stored.sha256
    apply_drawing_view(drawing, body.view.model_dump() if body.view is not None else None)
    if body.ocr:
        drawing.ocr_job_id = enqueue_drawing_ocr(
            session, kind="material", owner_id=material.id, drawing_id=drawing.id
        )
    else:
        drawing.ocr_version = 0
        drawing.ocr_blocks = None
        drawing.ocr_markdown = None
        drawing.ocr_job_id = None
    _refresh_material_fts(session, service, material)
    session.commit()
    return _material_detail(session, service, material)


@router.post("/{material_id}/drawings/{drawing_id}/reocr", response_model=MaterialDetailOut)
def reocr_material_drawing(
    material_id: str,
    drawing_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialDetailOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    drawing = session.get(MaterialDrawing, drawing_id)
    if drawing is None or drawing.material_id != material.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    if drawing.png_sha is None:
        raise HTTPException(status_code=422, detail="drawing has no stored image")
    if pending_ocr_job_id(session, drawing) is not None:
        raise HTTPException(status_code=409, detail="drawing OCR already in progress")
    drawing.ocr_job_id = enqueue_drawing_ocr(
        session, kind="material", owner_id=material.id, drawing_id=drawing.id
    )
    session.commit()
    return _material_detail(session, service, material)


@router.delete("/{material_id}/drawings/{drawing_id}", response_model=MaterialDetailOut)
def delete_material_drawing(
    material_id: str,
    drawing_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> MaterialDetailOut:
    service = _service(request, session)
    profile = ensure_default_profile(session)
    material = service.get(material_id, profile_id=profile.id)
    if material is None:
        raise HTTPException(status_code=404, detail="material not found")
    drawing = session.get(MaterialDrawing, drawing_id)
    if drawing is None or drawing.material_id != material.id:
        raise HTTPException(status_code=404, detail="drawing not found")
    latest = service.latest_extraction(material.id)
    stripped = strip_drawing_refs(latest.markdown, drawing.id) if latest is not None else ""
    session.delete(drawing)
    session.flush()
    if latest is not None and stripped != latest.markdown and stripped.strip():
        service.edit_extraction(material, stripped)
    else:
        _refresh_material_fts(session, service, material)
    session.commit()
    return _material_detail(session, service, material)


def _blob_owned_by_user(session: Session, sha256: str, user_id: str) -> bool:
    """Owner-scoped blob visibility (identity-auth §15/§10).

    Browser *navigations* (PDF iframe documents, `<img>` subresources)
    cannot carry the `X-Profile-Id` header, so the blobs route is
    profile-bind exempt and enforces ownership here instead: the sha
    must be referenced by content the caller owns, resolved through the
    profile chain (material/image/drawing → material → profile; note
    drawing → note → profile). Fail closed — an unreferenced or foreign
    sha is indistinguishable from a missing one.
    """
    owned_profiles = select(Profile.id).where(Profile.user_id == user_id)
    owned_materials = select(Material.id).where(Material.profile_id.in_(owned_profiles))
    owned_notes = select(Note.id).where(Note.profile_id.in_(owned_profiles))
    referenced = (
        select(Material.id).where(
            Material.blob_sha == sha256,
            Material.profile_id.in_(owned_profiles),
        ),
        select(MaterialImage.id).where(
            MaterialImage.blob_sha == sha256,
            MaterialImage.material_id.in_(owned_materials),
        ),
        select(MaterialDrawing.id).where(
            MaterialDrawing.png_sha == sha256,
            MaterialDrawing.material_id.in_(owned_materials),
        ),
        select(NoteDrawing.id).where(
            NoteDrawing.png_sha == sha256,
            NoteDrawing.note_id.in_(owned_notes),
        ),
    )
    return any(session.scalars(stmt.limit(1)).first() is not None for stmt in referenced)


@blobs_router.get("/{sha256}")
def get_blob(
    request: Request,
    sha256: str,
    session: Session = Depends(get_session),
) -> Response:
    if not _SHA256_RE.match(sha256):
        raise HTTPException(status_code=422, detail="invalid blob id")
    user_id = active_user_id()
    if user_id is None or not _blob_owned_by_user(session, sha256, user_id):
        # 404 (not 403): a foreign sha is indistinguishable from missing.
        raise HTTPException(status_code=404, detail="blob not found")
    service = _service(request, session)
    blob_row = service.blob_row(sha256)
    if blob_row is None:
        raise HTTPException(status_code=404, detail="blob not found")
    blobs = request.app.state.blobs
    mime = blob_row.mime
    filename: str | None = None
    if not mime or mime == "application/octet-stream":
        material = session.scalars(select(Material).where(Material.blob_sha == sha256)).first()
        if material is not None:
            filename = material.filename
            guessed = mimetypes.guess_type(material.filename)[0]
            if guessed:
                mime = guessed
    inline = bool(mime and mime.lower().startswith("image/"))
    disposition = "inline" if inline else "attachment"
    headers = {
        "Content-Disposition": disposition,
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if filename is not None:
        headers["Content-Disposition"] = content_disposition(filename, kind=disposition)
    iterator = blobs.stream(sha256)
    try:
        first = next(iterator)
    except StopIteration:
        first = b""
    except ObjectNotFound as error:
        # TOCTOU: the DB row exists but the object vanished between the
        # ownership check and the stream open.
        raise HTTPException(status_code=404, detail="blob content missing") from error

    def body() -> Iterator[bytes]:
        if first:
            yield first
        yield from iterator

    return StreamingResponse(
        body(),
        media_type=mime or "application/octet-stream",
        headers=headers,
    )
