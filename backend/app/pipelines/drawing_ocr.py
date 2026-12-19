from typing import Any, cast

from sqlalchemy.orm import Session

from ..ai.gateway import LLMGateway, ProviderError, TaskUnassigned
from ..ai.providers.errors import sanitize_provider_error
from ..domain.models import Material, MaterialDrawing, Note, NoteDrawing, utcnow
from ..jobs.cancellation import ensure_target_exists
from ..jobs.payloads import DrawingOcrPayload
from ..jobs.runner import JobError, JobHandler, ProgressReporter
from ..ocr.notes_ocr import NotesOcrEngine
from ..services.content.drawings import note_search_text
from ..services.content.materials import MaterialsService
from ..storage.blobs import BlobStore
from ..storage.fts import sync_material_fts


def make_drawing_ocr_handler(gateway: LLMGateway, blobs: BlobStore) -> JobHandler:
    def handler(session: Session, job: Any, report: ProgressReporter) -> None:
        payload = cast(DrawingOcrPayload, job.payload or {})
        kind = payload.get("kind")
        drawing_id = payload.get("drawing_id")
        owner_id = payload.get("note_id") if kind == "note" else payload.get("material_id")
        if kind not in ("note", "material") or drawing_id is None or owner_id is None:
            raise JobError(f"invalid drawing_ocr payload: {payload!r}")

        report(20, "loading drawing")
        loaded: NoteDrawing | MaterialDrawing | None
        if kind == "note":
            loaded = session.get(NoteDrawing, str(drawing_id))
        else:
            loaded = session.get(MaterialDrawing, str(drawing_id))
        if loaded is None:
            raise JobError(f"drawing {drawing_id} not found")
        drawing = loaded
        if drawing.png_sha is None:
            raise JobError("drawing has no stored image")
        png = blobs.get(drawing.png_sha)
        if png is None:
            raise JobError("drawing image missing from store")

        report(40, "transcribing")
        engine = NotesOcrEngine(gateway)
        from ..ai.scope import owner_user_id_for_course, owner_user_id_for_profile

        if kind == "note":
            source_note = session.get(Note, str(owner_id))
            note_course_id = source_note.course_id if source_note is not None else None
            source_owner = (
                owner_user_id_for_profile(session, str(source_note.profile_id))
                if source_note is not None
                else None
            )
        else:
            source_material = session.get(Material, str(owner_id))
            note_course_id = source_material.course_id if source_material is not None else None
            source_owner = (
                owner_user_id_for_profile(session, str(source_material.profile_id))
                if source_material is not None
                else None
            )
        if source_owner is None and note_course_id is not None:
            source_owner = owner_user_id_for_course(session, note_course_id)
        try:
            from ..ai.gateway import owner_kwargs

            markdown = engine.transcribe(
                png,
                "image/png",
                session=session,
                course_id=note_course_id,
                **owner_kwargs(engine.transcribe, source_owner),
            )
        except (TaskUnassigned, ProviderError) as error:
            raise JobError(sanitize_provider_error(error)) from error

        model = NoteDrawing if kind == "note" else MaterialDrawing
        ensure_target_exists(session, model, str(drawing_id), "drawing")
        drawing.ocr_version += 1
        drawing.ocr_blocks = [{"type": "text", "md": markdown}]
        drawing.ocr_markdown = markdown
        drawing.ocr_job_id = None

        if kind == "note":
            note = session.get(Note, str(owner_id))
            if note is None:
                raise JobError(f"note {owner_id} not found")
            note.search_text = note_search_text(note)
            note.updated_at = utcnow()
        else:
            material = session.get(Material, str(owner_id))
            if material is None:
                raise JobError(f"material {owner_id} not found")
            service = MaterialsService(session, blobs)
            latest = service.latest_extraction(material.id)
            sync_material_fts(
                session,
                material,
                latest.markdown if latest is not None else "",
                service.embedded_ocr_text(material),
            )
        session.commit()
        report(100, "done")

    return handler
