from collections.abc import Callable
from typing import Any, cast

import fitz
from sqlalchemy.orm import Session

from ..ai.gateway import LLMGateway, TaskUnassigned
from ..core.config import Settings, get_settings
from ..core.vocab import (
    ExtractionMode,
    MaterialKind,
    MaterialStatus,
    PreprocessMode,
    ProvenanceKind,
)
from ..domain.models import Blob, Chunk, Extraction, Material, MaterialIndexCard
from ..domain.payloads import MaterialProvenance
from ..jobs.cancellation import (
    JobCancelled,
    ensure_target_exists,
    is_cancel_requested,
)
from ..jobs.payloads import IngestPayload
from ..jobs.runner import JobError, JobHandler, ProgressReporter
from ..ocr.base import OcrEngine
from ..services.content.annotations import reanchor_material
from ..services.content.materials import extraction_to_blocks
from ..services.retrieval.chunk_profile import chunk_texts_for_space
from ..services.source.detect import source_format_enabled, source_format_for_kind
from ..services.source.errors import SourceRefusal
from ..services.source.limits import (
    SOURCE_MAX_CODE_FILE_BYTES,
    SOURCE_MAX_NOTEBOOK_FILE_BYTES,
)
from ..services.source.projectors.code import canonical_code_text
from ..services.source.projectors.notebook import project_notebook
from ..services.source.service import acquire_projection, release_projection
from ..storage.blobs import BlobStore
from ..storage.fts import sync_material_fts
from .convert import (
    ImageStore,
    convert_html_document,
    docx_to_markdown,
    epub_to_markdown,
    pptx_to_markdown,
)
from .pdf_pages import assemble_hybrid_markdown, plan_pages

OCR_RASTER_DPI = 150
NOTEBOOK_INGEST_GATE_TIMEOUT_SECONDS = 5.0


def rasterize_pages(data: bytes, dpi: int = OCR_RASTER_DPI) -> list[tuple[bytes, str]]:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as error:
        raise JobError(f"cannot open PDF: {error}") from error
    pages: list[tuple[bytes, str]] = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi)
        pages.append((bytes(pix.tobytes("png")), "image/png"))
    return pages


def _open_pdf(data: bytes) -> fitz.Document:
    try:
        return fitz.open(stream=data, filetype="pdf")
    except Exception as error:
        raise JobError(f"cannot open PDF: {error}") from error


def extract_pdf_text(data: bytes) -> tuple[str, int]:
    doc = _open_pdf(data)
    pages: list[str] = []
    for page in doc:
        pages.append(page.get_text("text"))
    markdown = "\n\n".join(page.strip() for page in pages if page.strip())
    return markdown, len(pages)


def _embedded_ocr_text(material: Material) -> str:
    parts = [drawing.ocr_markdown for drawing in material.drawings if drawing.ocr_markdown]
    parts += [image.ocr_markdown for image in material.images if image.ocr_markdown]
    return "\n".join(parts)


def _sync_fts(
    session: Session,
    material: Material,
    markdown: str,
) -> None:
    sync_material_fts(session, material, markdown, _embedded_ocr_text(material))


def _store_extraction(
    session: Session,
    material: Material,
    *,
    extractor: str,
    markdown: str,
    pages: int | None,
) -> Extraction:
    material.pages = pages
    version = 1
    latest = (
        session.query(Extraction.version)
        .filter(Extraction.material_id == material.id)
        .order_by(Extraction.version.desc())
        .first()
    )
    if latest is not None:
        version = latest[0] + 1
    extraction = Extraction(
        material_id=material.id,
        version=version,
        extractor=extractor,
        blocks=extraction_to_blocks(markdown),
        markdown=markdown,
    )
    session.add(extraction)
    session.flush()
    reanchor_material(session, material.id)

    ocr = _embedded_ocr_text(material)
    chunk_source = f"{markdown}\n\n{ocr}" if ocr else markdown
    for ordinal, (chunk_text, chunk_tokens) in enumerate(
        chunk_texts_for_space(session, chunk_source)
    ):
        session.add(
            Chunk(
                extraction_id=extraction.id,
                ordinal=ordinal,
                text=chunk_text,
                token_count=chunk_tokens,
            )
        )
    words = len(markdown.split())
    session.merge(
        MaterialIndexCard(
            material_id=material.id,
            summary=None,
            topics=[],
            key_terms=[],
            reading_minutes=max(1, words // 220),
            difficulty=None,
        )
    )
    return extraction


def _format_duration(seconds: float) -> str:
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def make_ingest_handler(
    blobs: BlobStore,
    ocr: OcrEngine | None = None,
    gateway: LLMGateway | None = None,
    *,
    settings_provider: Callable[[], Settings] | None = None,
) -> JobHandler:
    def handler(session: Session, job: Any, report: ProgressReporter) -> None:
        payload = cast(IngestPayload, job.payload or {})
        raw_id = payload.get("material_id")
        if raw_id is None:
            raise JobError("ingest payload missing material_id")
        material_id = str(raw_id)
        material = session.get(Material, material_id)
        if material is None:
            raise JobError(f"material {material_id} not found")
        try:
            mode = ExtractionMode(payload.get("mode") or ExtractionMode.AUTO.value)
        except ValueError as error:
            raise JobError(f"ingest payload has invalid mode: {error}") from error
        try:
            preprocess = PreprocessMode(payload.get("preprocess") or PreprocessMode.AUTO.value)
        except ValueError as error:
            raise JobError(f"ingest payload has invalid preprocess mode: {error}") from error

        format_id = source_format_for_kind(material.kind)
        if format_id is not None:
            settings = settings_provider() if settings_provider is not None else get_settings()
            if not source_format_enabled(format_id, settings):
                material.status = MaterialStatus.PENDING
                session.commit()
                report(100, "disabled")
                return
            cap = (
                SOURCE_MAX_CODE_FILE_BYTES
                if material.kind == MaterialKind.CODE
                else SOURCE_MAX_NOTEBOOK_FILE_BYTES
            )
            known_sizes: list[int] = []
            if material.blob_sha is not None:
                blob_row = session.get(Blob, material.blob_sha)
                if blob_row is not None and blob_row.size is not None:
                    known_sizes.append(int(blob_row.size))
            if material.file_size is not None:
                known_sizes.append(int(material.file_size))
            if any(size > cap for size in known_sizes):
                material.status = MaterialStatus.READY
                session.commit()
                report(100, "done")
                return

        material.status = MaterialStatus.PROCESSING
        session.commit()
        report(10, "reading file")

        data = blobs.get(material.blob_sha) if material.blob_sha else None
        if data is None:
            raise JobError("blob content missing from store")

        from ..services.platform.skills import SkillService

        page_instruction: str | None = None
        if ocr is not None:
            skill = SkillService(session).resolve("ocr.page")
            page_instruction = skill.system_template if skill is not None else None
        document_context = f"Document: {material.title}"
        from ..ai.scope import owner_user_id_for_profile

        owner_user_id = owner_user_id_for_profile(session, str(material.profile_id))

        def ocr_images(images: list[tuple[bytes, str]], base_progress: int, span: int) -> str:
            if ocr is None:
                raise JobError(
                    "OCR task unassigned — connect a provider and assign a vision model in Settings"
                )
            parts: list[str] = []
            for index, (image_data, mime) in enumerate(images):
                if is_cancel_requested(job.id):
                    raise JobCancelled(f"job {job.id} cancelled during ocr")
                try:
                    result = ocr.ocr_image(
                        image_data,
                        mime,
                        context=document_context,
                        instruction=page_instruction,
                        session=session,
                        preprocess=preprocess.value,
                        course_id=material.course_id,
                        owner_user_id=owner_user_id,
                    )
                except TaskUnassigned as error:
                    raise JobError(str(error)) from error
                parts.append(result.markdown)
                report(
                    base_progress + span * (index + 1) // max(1, len(images)),
                    f"ocr page {index + 1}/{len(images)}",
                )
            return "\n\n".join(part for part in parts if part)

        def fail(error: Exception) -> None:
            session.rollback()
            if isinstance(error, JobCancelled) or is_cancel_requested(job.id):
                return
            fresh = session.get(Material, material_id)
            if fresh is not None:
                fresh.status = MaterialStatus.FAILED
                session.commit()

        try:
            markdown: str = ""
            converted_kind: str | None = None
            store: ImageStore | None = None
            source_refused = False
            source_deferred = False
            if material.kind == MaterialKind.PDF:
                if mode == ExtractionMode.TEXT:
                    report(30, "extracting pdf text")
                    text_markdown, pages = extract_pdf_text(data)
                    markdown = text_markdown
                    _store_extraction(
                        session,
                        material,
                        extractor="pymupdf:forced",
                        markdown=markdown,
                        pages=pages,
                    )
                elif mode == ExtractionMode.OCR:
                    report(30, "rasterizing pdf")
                    pages_data = rasterize_pages(data)
                    markdown = ocr_images(pages_data, 30, 50)
                    _store_extraction(
                        session,
                        material,
                        extractor="ocr:forced",
                        markdown=markdown,
                        pages=len(pages_data),
                    )
                else:
                    report(30, "scanning pdf pages")
                    doc = _open_pdf(data)
                    planned = plan_pages(doc)
                    pages = len(planned)
                    text_parts = [text.strip() for decision, text in planned if decision.use_text]
                    weak_ordinals = [
                        ordinal
                        for ordinal, (decision, _text) in enumerate(planned)
                        if not decision.use_text
                    ]
                    if not weak_ordinals:
                        markdown = "\n\n".join(text_parts)
                        _store_extraction(
                            session,
                            material,
                            extractor="pymupdf",
                            markdown=markdown,
                            pages=pages,
                        )
                        report(60, "building extraction")
                    else:
                        material.pages = pages
                        session.commit()
                        ocr_parts: dict[int, str] = {}
                        if ocr is None:
                            degraded = True
                        else:
                            degraded = False
                            for index, ordinal in enumerate(weak_ordinals):
                                if is_cancel_requested(job.id):
                                    raise JobCancelled(f"job {job.id} cancelled during ocr")
                                pix = doc[ordinal].get_pixmap(dpi=OCR_RASTER_DPI)
                                try:
                                    page_result = ocr.ocr_image(
                                        bytes(pix.tobytes("png")),
                                        "image/png",
                                        context=document_context,
                                        instruction=page_instruction,
                                        session=session,
                                        preprocess=preprocess.value,
                                        course_id=material.course_id,
                                        owner_user_id=owner_user_id,
                                    )
                                except TaskUnassigned:
                                    degraded = True
                                    break
                                if page_result.markdown:
                                    ocr_parts[ordinal] = page_result.markdown
                                report(
                                    30 + 40 * (index + 1) // len(weak_ordinals),
                                    f"ocr page {index + 1}/{len(weak_ordinals)}",
                                )
                        if degraded:
                            if not text_parts:
                                raise JobError(
                                    "OCR task unassigned — connect a provider and assign "
                                    "a vision model in Settings"
                                )
                            markdown = "\n\n".join(text_parts)
                            _store_extraction(
                                session,
                                material,
                                extractor="pymupdf:degraded",
                                markdown=markdown,
                                pages=pages,
                            )
                        else:
                            markdown = assemble_hybrid_markdown(planned, ocr_parts)
                            _store_extraction(
                                session,
                                material,
                                extractor="hybrid" if text_parts else "ocr",
                                markdown=markdown,
                                pages=pages,
                            )
                        report(60, "building extraction")
            elif material.kind in (MaterialKind.MD, MaterialKind.TXT):
                report(60, "building extraction")
                markdown = data.decode("utf-8", errors="replace")
                _store_extraction(
                    session, material, extractor="native", markdown=markdown, pages=None
                )
            elif material.kind == MaterialKind.CODE:
                report(60, "building extraction")
                try:
                    markdown = canonical_code_text(data, max_bytes=SOURCE_MAX_CODE_FILE_BYTES)
                except SourceRefusal:
                    source_refused = True
                    markdown = ""
                else:
                    _store_extraction(
                        session,
                        material,
                        extractor="source",
                        markdown=markdown,
                        pages=None,
                    )
            elif material.kind == MaterialKind.NOTEBOOK:
                report(60, "building extraction")
                profile_id = str(material.profile_id)
                if not acquire_projection(profile_id, timeout=NOTEBOOK_INGEST_GATE_TIMEOUT_SECONDS):
                    source_deferred = True
                    markdown = ""
                else:
                    try:
                        try:
                            units = project_notebook(data, filename=material.filename)
                        except SourceRefusal:
                            source_refused = True
                            markdown = ""
                    finally:
                        release_projection(profile_id)
                    if not source_refused:
                        markdown = "\n\n".join(unit.text for unit in units)
                        _store_extraction(
                            session,
                            material,
                            extractor="source",
                            markdown=markdown,
                            pages=None,
                        )
            elif material.kind == MaterialKind.IMAGE:
                mime = material.mime or "image/png"
                markdown = ocr_images([(data, mime)], 20, 60)
                _store_extraction(session, material, extractor="ocr", markdown=markdown, pages=1)
            elif material.kind == MaterialKind.DOCX:
                converted_kind = "docx"
                report(30, "converting docx")
                store = ImageStore(session, blobs, material.id)
                markdown = docx_to_markdown(data, store.store)
                _store_extraction(
                    session, material, extractor="converted:docx", markdown=markdown, pages=None
                )
            elif material.kind == MaterialKind.PPTX:
                converted_kind = "pptx"
                report(30, "converting pptx")
                store = ImageStore(session, blobs, material.id)
                markdown = pptx_to_markdown(data, store.store)
                _store_extraction(
                    session, material, extractor="converted:pptx", markdown=markdown, pages=None
                )
            elif material.kind == MaterialKind.EPUB:
                converted_kind = "epub"
                report(30, "converting epub")
                store = ImageStore(session, blobs, material.id)
                markdown = epub_to_markdown(data)
                _store_extraction(
                    session, material, extractor="converted:epub", markdown=markdown, pages=None
                )
            elif material.kind == MaterialKind.HTML:
                converted_kind = "html"
                report(30, "converting html")
                store = ImageStore(session, blobs, material.id)
                markdown = convert_html_document(data, store.store)
                _store_extraction(
                    session, material, extractor="converted:html", markdown=markdown, pages=None
                )
            elif material.kind in (MaterialKind.AUDIO, MaterialKind.VIDEO):
                if gateway is None:
                    raise JobError("transcription requires a gateway")
                report(30, "transcribing recording")
                from ..ai.gateway import ProviderError
                from ..services.platform.skills import SkillService

                skill = SkillService(session).resolve("transcribe.audio")
                instruction = skill.system_template if skill is not None else None
                mime = material.mime or "audio/mpeg"
                try:
                    from ..ai.gateway import owner_kwargs

                    result = gateway.transcribe(
                        data,
                        mime,
                        instruction=instruction,
                        course_id=material.course_id,
                        **owner_kwargs(gateway.transcribe, owner_user_id),
                    )
                except TaskUnassigned as error:
                    raise JobError(str(error)) from error
                except ProviderError as error:
                    raise JobError(str(error)) from error
                header_lines = [
                    f"*Transcript of `{material.filename}`",
                ]
                if material.duration_sec:
                    header_lines.append(f"({_format_duration(material.duration_sec)})")
                header_lines.append(f"— transcribed by {result.model}.*")
                markdown = " ".join(header_lines) + f"\n\n{result.text}"
                material.provenance = cast(
                    MaterialProvenance,
                    {"source": ProvenanceKind.TRANSCRIBED, "model": result.model},
                )
                _store_extraction(
                    session, material, extractor="transcribe", markdown=markdown, pages=None
                )
            else:
                raise JobError(f"unsupported material kind '{material.kind}'")
        except Exception as error:
            fail(error)
            raise

        if source_deferred:
            material.status = MaterialStatus.PENDING
            session.commit()
            report(100, "deferred")
            return

        if converted_kind is not None and store is not None:
            material.provenance = cast(
                MaterialProvenance,
                {"source": ProvenanceKind.CONVERTED, "converter": converted_kind},
            )
            store.enqueue_ocr_jobs(session)

        if not source_refused:
            report(80, "indexing")
            _sync_fts(session, material, markdown)
            ensure_target_exists(session, Material, str(material_id), "material")
            material.status = MaterialStatus.READY
            from ..jobs.runner import JobRunner

            JobRunner.enqueue(
                session,
                "postprocess",
                {"material_id": material.id},
            )
        else:
            material.status = MaterialStatus.READY
        session.commit()
        report(100, "done")

    return handler
