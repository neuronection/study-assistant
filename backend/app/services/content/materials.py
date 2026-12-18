from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...core.config import Settings
from ...core.limits import MAX_UPLOAD_BYTES
from ...core.urls import normalize_url
from ...core.vocab import DeriveOutcome, MaterialKind
from ...domain.models import (
    Blob,
    Chunk,
    Course,
    Extraction,
    Material,
    MaterialDrawing,
    MaterialFolder,
    MaterialImage,
    MaterialIndexCard,
    MaterialLink,
    MaterialStudyState,
    TreeNode,
)
from ...domain.payloads import BlockDict
from ...jobs.cancellation import cancel_jobs_for_material
from ...jobs.payloads import IngestPayload
from ...jobs.runner import JobRunner
from ...services.retrieval.chunk_profile import chunk_texts_for_space
from ...storage.blobs import BlobStore
from ...storage.fts import delete_material_fts, sync_material_fts
from ...storage.object_storage import ObjectTooLarge
from ...storage.vector_store import StudyVectorStore
from ..source.detect import (
    CURATED_CODE_SUFFIXES,
    NOTEBOOK_SUFFIXES,
    source_format_enabled,
    source_format_for_kind,
)
from ..source.errors import SourceFeatureDisabled
from ..source.revisions import record_material_revision
from .discovery import revert_suggestions_for_material
from .drawings import (
    apply_drawing_view,
    drawing_ref_ids,
    drawing_view,
    md_to_blocks,
    remap_drawing_refs,
    remap_image_refs,
)
from .notes import normalize_tags

KIND_BY_SUFFIX: dict[str, str] = {
    ".pdf": MaterialKind.PDF,
    ".png": MaterialKind.IMAGE,
    ".jpg": MaterialKind.IMAGE,
    ".jpeg": MaterialKind.IMAGE,
    ".webp": MaterialKind.IMAGE,
    ".md": MaterialKind.MD,
    ".markdown": MaterialKind.MD,
    ".txt": MaterialKind.TXT,
    **dict.fromkeys(CURATED_CODE_SUFFIXES, MaterialKind.CODE),
    **dict.fromkeys(NOTEBOOK_SUFFIXES, MaterialKind.NOTEBOOK),
}

CONVERTIBLE_SUFFIXES: dict[str, str] = {
    ".docx": MaterialKind.DOCX,
    ".pptx": MaterialKind.PPTX,
    ".epub": MaterialKind.EPUB,
    ".html": MaterialKind.HTML,
    ".htm": MaterialKind.HTML,
}

AV_SUFFIXES: dict[str, str] = {
    ".mp3": MaterialKind.AUDIO,
    ".m4a": MaterialKind.AUDIO,
    ".wav": MaterialKind.AUDIO,
    ".ogg": MaterialKind.AUDIO,
    ".opus": MaterialKind.AUDIO,
    ".mpga": MaterialKind.AUDIO,
    ".webm": MaterialKind.VIDEO,
    ".mp4": MaterialKind.VIDEO,
    ".mpeg": MaterialKind.VIDEO,
}

TRANSCRIBE_SIZE_LIMIT_BYTES = 25 * 1024 * 1024


class UnsupportedMaterialError(ValueError):
    def __init__(self, suffix: str) -> None:
        super().__init__(f"unsupported file type '{suffix}'")
        self.suffix = suffix


def accepted_suffixes(settings: Settings | None = None) -> list[str]:
    merged = {**KIND_BY_SUFFIX, **CONVERTIBLE_SUFFIXES, **AV_SUFFIXES}
    allowed: list[str] = []
    for suffix, kind in merged.items():
        format_id = source_format_for_kind(kind)
        if format_id is not None and not source_format_enabled(format_id, settings):
            continue
        allowed.append(suffix)
    return sorted(allowed)


def read_av_metadata(data: bytes) -> tuple[float | None, int | None]:
    import io

    from mutagen import File as MutagenFile

    try:
        meta = MutagenFile(io.BytesIO(data))
    except Exception:
        return None, None
    if meta is None or getattr(meta, "info", None) is None:
        return None, None
    length = getattr(meta.info, "length", None)
    bitrate = getattr(meta.info, "bitrate", None)
    duration = float(length) if length else None
    kbps = int(bitrate // 1000) if bitrate else None
    return duration, kbps


def transcribe_size_warning(kind: str, size_bytes: int) -> dict[str, Any] | None:
    if kind not in (MaterialKind.AUDIO, MaterialKind.VIDEO):
        return None
    if size_bytes <= TRANSCRIBE_SIZE_LIMIT_BYTES:
        return None
    return {
        "code": "transcribe_size_exceeded",
        "limit_mb": 25,
        "file_mb": round(size_bytes / 1048576, 1),
    }


def notebook_upload_warning(kind: str) -> dict[str, Any] | None:
    if kind != MaterialKind.NOTEBOOK:
        return None
    return {"code": "notebook_whole_file_upload"}


def detect_kind(filename: str) -> str:
    suffix = PurePosixPath(filename.lower()).suffix
    for table in (KIND_BY_SUFFIX, CONVERTIBLE_SUFFIXES, AV_SUFFIXES):
        kind = table.get(suffix)
        if kind is not None:
            return kind
    raise UnsupportedMaterialError(suffix)


def purge_material(session: Session, material: Material) -> None:
    cancel_jobs_for_material(session, material.id)
    extraction_ids = list(
        session.scalars(select(Extraction.id).where(Extraction.material_id == material.id))
    )
    chunk_ids = (
        list(session.scalars(select(Chunk.id).where(Chunk.extraction_id.in_(extraction_ids))))
        if extraction_ids
        else []
    )
    if chunk_ids:
        StudyVectorStore(session).delete_for_extraction(chunk_ids)
    if extraction_ids:
        session.execute(delete(Chunk).where(Chunk.extraction_id.in_(extraction_ids)))
        session.execute(delete(Extraction).where(Extraction.id.in_(extraction_ids)))
    session.execute(delete(MaterialIndexCard).where(MaterialIndexCard.material_id == material.id))
    session.execute(delete(MaterialStudyState).where(MaterialStudyState.material_id == material.id))
    session.execute(delete(MaterialLink).where(MaterialLink.material_id == material.id))
    session.execute(delete(MaterialDrawing).where(MaterialDrawing.material_id == material.id))
    delete_material_fts(session, material.id)
    revert_suggestions_for_material(session, material.id)
    session.delete(material)


class MaterialsService:
    def __init__(self, session: Session, blobs: BlobStore) -> None:
        self._session = session
        self._blobs = blobs

    def upload(
        self,
        *,
        profile_id: str,
        filename: str,
        data: bytes,
        mime: str | None,
        course_id: str,
        folder_id: str | None = None,
        dedup_exclude_id: str | None = None,
        settings: Settings | None = None,
    ) -> tuple[Material, bool]:
        if len(data) > MAX_UPLOAD_BYTES:
            raise ObjectTooLarge("file exceeds upload size limit")
        if not data:
            raise ValueError("empty file")
        course = self._session.get(Course, course_id)
        if course is None or course.profile_id != profile_id:
            raise ValueError("course not found")
        if folder_id is not None:
            folder = self._session.get(MaterialFolder, folder_id)
            if folder is None or folder.profile_id != profile_id:
                raise ValueError("folder not found")
            if folder.course_id != course_id:
                raise ValueError("folder belongs to a different course")
            if folder.source_id is not None:
                raise ValueError("cannot upload into a linked folder")
        kind = detect_kind(filename)
        format_id = source_format_for_kind(kind)
        if format_id is not None and not source_format_enabled(format_id, settings):
            raise SourceFeatureDisabled()
        duration_sec: float | None = None
        bitrate_kbps: int | None = None
        if kind in (MaterialKind.AUDIO, MaterialKind.VIDEO):
            duration_sec, bitrate_kbps = read_av_metadata(data)
        sha256 = self._blobs.put(data, mime=mime, session=self._session)
        existing = self._find_duplicate(
            profile_id, course_id, sha256.sha256, exclude_id=dedup_exclude_id
        )
        if existing is not None:
            return existing, True
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            folder_id=folder_id,
            kind=kind,
            duration_sec=duration_sec,
            bitrate_kbps=bitrate_kbps,
            title=PurePosixPath(filename).stem or filename,
            blob_sha=sha256.sha256,
            filename=filename,
            mime=mime,
            status="pending",
            content_hash=sha256.sha256,
        )
        self._session.add(material)
        self._session.flush()
        record_material_revision(self._session, material=material, blob_sha=sha256.sha256)
        return material, False

    def create_text(
        self,
        *,
        profile_id: str,
        course_id: str,
        filename: str,
        content: str,
        folder_id: str | None = None,
        description: str | None = None,
        dedup_exclude_id: str | None = None,
    ) -> tuple[Material, bool]:
        name = filename.strip()
        if not name:
            raise ValueError("filename is required")
        if "/" in name or "\\" in name:
            raise ValueError("filename cannot contain path separators")
        if not name.lower().endswith((".txt", ".md", ".markdown")):
            name = f"{name}.txt"
        material, deduped = self.upload(
            profile_id=profile_id,
            filename=name,
            data=content.encode("utf-8"),
            mime="text/plain" if name.lower().endswith(".txt") else "text/markdown",
            course_id=course_id,
            folder_id=folder_id,
            dedup_exclude_id=dedup_exclude_id,
        )
        if not deduped and description is not None:
            self.set_description(material, description)
        return material, deduped

    def create_link(
        self,
        *,
        profile_id: str,
        course_id: str,
        url: str,
        title: str | None = None,
        node_id: str | None = None,
        folder_id: str | None = None,
    ) -> tuple[Material, bool]:
        text = (url or "").strip()
        parsed = urlparse(text)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("expecting an http(s) URL")
        course = self._session.get(Course, course_id)
        if course is None or course.profile_id != profile_id:
            raise ValueError("course not found")
        if folder_id is not None:
            folder = self._session.get(MaterialFolder, folder_id)
            if folder is None or folder.profile_id != profile_id:
                raise ValueError("folder not found")
            if folder.course_id != course_id:
                raise ValueError("folder belongs to a different course")
            if folder.source_id is not None:
                raise ValueError("cannot upload into a linked folder")
        url_norm = normalize_url(text)
        existing = self._session.scalars(
            select(Material).where(
                Material.course_id == course_id,
                Material.kind == MaterialKind.LINK.value,
                Material.source_url_norm == url_norm,
            )
        ).first()
        if existing is not None:
            return existing, True
        host = parsed.netloc.split(":")[0]
        slug = parsed.path.rstrip("/").rsplit("/", 1)[-1] or host
        display_title = (title or "").strip() or f"{host} - {slug}"
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            folder_id=folder_id,
            kind=MaterialKind.LINK.value,
            title=display_title[:300],
            blob_sha=None,
            filename=slug[:200] or host,
            mime=None,
            status="ready",
            source_url=text,
            source_url_norm=url_norm,
            provenance={"source": "link", "url": text},
        )
        self._session.add(material)
        self._session.flush()
        from .citations import attach_suggestion_citation

        attach_suggestion_citation(self._session, profile_id, material, url_norm)
        if node_id is not None:
            from ..knowledge.tree import TreeService

            placement = TreeService(self._session).placement_node(course_id, node_id)
            self._session.add(
                MaterialLink(
                    course_id=course_id,
                    node_id=placement,
                    material_id=material.id,
                    rationale="web reference",
                )
            )
        self._session.flush()
        return material, False

    def rename(self, material: Material, title: str) -> Material:
        title = title.strip()
        if not title:
            raise ValueError("title cannot be empty")
        material.title = title[:300]
        self._session.flush()
        return material

    def set_description(self, material: Material, description: str | None) -> Material:
        cleaned = description.strip() if description is not None else ""
        material.description = cleaned[:2000] or None
        self._session.flush()
        return material

    def _validated_target_folder(self, material: Material, folder_id: str | None) -> None:
        if folder_id is None:
            return
        folder = self._session.get(MaterialFolder, folder_id)
        if folder is None or folder.profile_id != material.profile_id:
            raise ValueError("folder not found")
        if folder.course_id != material.course_id:
            raise ValueError("folder belongs to a different course")
        if folder.source_id is not None:
            raise ValueError("cannot move into a linked folder")

    def move(self, material: Material, folder_id: str | None) -> Material:
        self._validated_target_folder(material, folder_id)
        material.folder_id = folder_id
        self._session.flush()
        return material

    def _unique_title(
        self, base_title: str, label: str, folder_id: str | None, course_id: str
    ) -> str:
        taken = set(
            self._session.scalars(
                select(Material.title).where(
                    Material.course_id == course_id,
                    Material.folder_id == folder_id,
                )
            )
        )
        counter = 1
        while True:
            tail = f" {counter}" if counter > 1 else ""
            candidate = f"{base_title[: 300 - len(label) - len(tail) - 3]} ({label}{tail})"
            if candidate not in taken:
                return candidate
            counter += 1

    def _copy_title(self, base_title: str, folder_id: str | None, course_id: str) -> str:
        return self._unique_title(base_title, "copy", folder_id, course_id)

    def _unique_derive_title(
        self, base_title: str, folder_id: str | None, course_id: str, exclude_id: str
    ) -> str:
        taken = set(
            self._session.scalars(
                select(Material.title).where(
                    Material.course_id == course_id,
                    Material.folder_id == folder_id,
                    Material.id != exclude_id,
                )
            )
        )
        base = base_title[:296]
        if base not in taken:
            return base
        counter = 1
        while True:
            suffix = f"_{counter:02d}"
            candidate = f"{base[: 300 - len(suffix)]}{suffix}"
            if candidate not in taken:
                return candidate
            counter += 1

    def copy(self, material: Material, folder_id: str | None, runner: JobRunner) -> Material:
        self._validated_target_folder(material, folder_id)
        copy = Material(
            profile_id=material.profile_id,
            course_id=material.course_id,
            folder_id=folder_id,
            kind=material.kind,
            title=self._copy_title(material.title, folder_id, material.course_id),
            blob_sha=material.blob_sha,
            filename=material.filename,
            mime=material.mime,
            pages=material.pages,
            language=material.language,
            status=material.status,
            provenance=material.provenance,
            content_hash=material.content_hash,
        )
        self._session.add(copy)
        self._session.flush()
        extraction = self.latest_extraction(material.id)
        if extraction is not None:
            row = Extraction(
                material_id=copy.id,
                version=1,
                extractor=extraction.extractor,
                model=extraction.model,
                blocks=extraction.blocks,
                markdown=extraction.markdown,
                language=extraction.language,
                reviewed=extraction.reviewed,
            )
            self._session.add(row)
            self._session.flush()
            for chunk in self._session.scalars(
                select(Chunk).where(Chunk.extraction_id == extraction.id).order_by(Chunk.ordinal)
            ):
                self._session.add(
                    Chunk(
                        extraction_id=row.id,
                        ordinal=chunk.ordinal,
                        text=chunk.text,
                        token_count=chunk.token_count,
                    )
                )
            sync_material_fts(self._session, copy, extraction.markdown)
        card = self._session.get(MaterialIndexCard, material.id)
        if card is not None:
            self._session.add(
                MaterialIndexCard(
                    material_id=copy.id,
                    summary=card.summary,
                    topics=card.topics,
                    key_terms=card.key_terms,
                    reading_minutes=card.reading_minutes,
                    difficulty=card.difficulty,
                )
            )
        if extraction is not None:
            JobRunner.enqueue(self._session, "postprocess", {"material_id": copy.id})
            runner.wake()
        self._session.flush()
        return copy

    def derive(
        self, material: Material, folder_id: str | None, node_id: str | None = None
    ) -> tuple[Material, bool]:
        extraction = self.latest_extraction(material.id)
        if extraction is None or not extraction.markdown.strip():
            raise ValueError("material has no extraction to derive")
        if folder_id is not None:
            self._validated_target_folder(material, folder_id)
        elif material.folder_id is not None:
            folder = self._session.get(MaterialFolder, material.folder_id)
            if folder is not None and folder.source_id is None:
                folder_id = material.folder_id
        target_node_ids: set[str] = set()
        if node_id is not None:
            node = self._session.get(TreeNode, node_id)
            if node is None:
                raise ValueError("node not found")
            if node.course_id != material.course_id:
                raise ValueError("node belongs to a different course")
            target_node_ids.add(node_id)
        base_title = material.title.replace("/", "-").replace("\\", "-").strip() or "material"
        title = self._unique_derive_title(
            base_title, folder_id, material.course_id, exclude_id=material.id
        )
        derived, deduped = self.create_text(
            profile_id=material.profile_id,
            course_id=material.course_id,
            filename=f"{title}.md",
            content=extraction.markdown,
            folder_id=folder_id,
            dedup_exclude_id=material.id,
        )
        if deduped:
            return derived, True
        source_images = list(material.images)
        if source_images:
            image_mapping: dict[str, str] = {}
            for source_image in source_images:
                new_image = MaterialImage(
                    material_id=derived.id,
                    position=source_image.position,
                    blob_sha=source_image.blob_sha,
                    mime=source_image.mime,
                    ocr_version=source_image.ocr_version,
                    ocr_markdown=source_image.ocr_markdown,
                )
                self._session.add(new_image)
                self._session.flush()
                image_mapping[source_image.id] = new_image.id
            remapped_markdown = remap_image_refs(extraction.markdown, image_mapping)
            stored = self._blobs.put(
                remapped_markdown.encode("utf-8"), mime="text/markdown", session=self._session
            )
            derived.blob_sha = stored.sha256
            derived.content_hash = stored.sha256
            self._session.flush()
        source_drawings = list(material.drawings)
        if source_drawings:
            mapping: dict[str, str] = {}
            for source_drawing in source_drawings:
                new_drawing = MaterialDrawing(
                    material_id=derived.id,
                    strokes=source_drawing.strokes,
                    png_sha=source_drawing.png_sha,
                    ocr_version=source_drawing.ocr_version,
                    ocr_blocks=source_drawing.ocr_blocks,
                    ocr_markdown=source_drawing.ocr_markdown,
                )
                apply_drawing_view(new_drawing, drawing_view(source_drawing))
                self._session.add(new_drawing)
                self._session.flush()
                mapping[source_drawing.id] = new_drawing.id
            remapped = remap_drawing_refs(extraction.markdown, mapping)
            stored = self._blobs.put(
                remapped.encode("utf-8"), mime="text/markdown", session=self._session
            )
            derived.blob_sha = stored.sha256
            derived.content_hash = stored.sha256
            self._session.flush()
        derived.provenance = {
            "source": "derived",
            "from_material_id": material.id,
            "from_version": extraction.version,
        }
        for link in self._session.scalars(
            select(MaterialLink).where(MaterialLink.material_id == material.id)
        ):
            target_node_ids.add(link.node_id)
        rationale = f"Derived from {material.title}"
        for target_node_id in sorted(target_node_ids):
            self._session.add(
                MaterialLink(
                    course_id=material.course_id,
                    node_id=target_node_id,
                    material_id=derived.id,
                    rationale=rationale,
                )
            )
        self._session.flush()
        return derived, False

    def derive_batch(self, material_ids: list[str], runner: JobRunner) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for material_id in material_ids:
            material = self._session.get(Material, material_id)
            skipped: dict[str, Any] = {
                "material_id": material_id,
                "outcome": DeriveOutcome.SKIPPED,
                "material": None,
                "job_id": None,
            }
            if material is None:
                results.append(skipped)
                continue
            extraction = self.latest_extraction(material.id)
            if extraction is None or not extraction.markdown.strip():
                results.append(skipped)
                continue
            derived, deduped = self.derive(material, None, None)
            job_id: str | None = None
            if not deduped:
                job_id = self.queue_ingest(derived, runner)
            results.append(
                {
                    "material_id": material_id,
                    "outcome": DeriveOutcome.DEDUPED if deduped else DeriveOutcome.CREATED,
                    "material": derived,
                    "job_id": job_id,
                }
            )
        return results

    def _find_duplicate(
        self,
        profile_id: str,
        course_id: str,
        content_hash: str,
        exclude_id: str | None = None,
    ) -> Material | None:
        query = select(Material).where(
            Material.profile_id == profile_id,
            Material.course_id == course_id,
            Material.content_hash == content_hash,
            Material.status != "failed",
        )
        if exclude_id is not None:
            query = query.where(Material.id != exclude_id)
        return self._session.scalars(query.order_by(Material.created_at, Material.id)).first()

    def queue_ingest(
        self,
        material: Material,
        runner: JobRunner,
        mode: str | None = None,
        preprocess: str | None = None,
    ) -> str:
        payload: IngestPayload = {"material_id": material.id, "blob_sha": material.blob_sha}
        if mode is not None:
            payload["mode"] = mode
        if preprocess is not None:
            payload["preprocess"] = preprocess
        job = JobRunner.enqueue(self._session, "ingest", payload)
        runner.wake()
        return job.id

    def list_materials(
        self,
        *,
        profile_id: str,
        course_id: str | None = None,
        folder_id: str | None = None,
        unfiled: bool = False,
        tag: str | None = None,
        starred: bool | None = None,
    ) -> list[Material]:
        query = select(Material).where(Material.profile_id == profile_id)
        if course_id is not None:
            query = query.where(Material.course_id == course_id)
        if folder_id is not None:
            query = query.where(Material.folder_id == folder_id)
        elif unfiled:
            query = query.where(Material.folder_id.is_(None), Material.source_id.is_(None))
        if starred:
            query = query.where(Material.starred.is_(True))
        materials = list(self._session.scalars(query.order_by(Material.created_at.desc())))
        if tag is not None:
            materials = [m for m in materials if tag in (m.tags or [])]
        return materials

    def set_tags(self, material: Material, tags: list[str]) -> Material:
        material.tags = normalize_tags(tags)
        self._session.flush()
        return material

    def set_starred(self, material: Material, starred: bool) -> Material:
        material.starred = starred
        self._session.flush()
        return material

    def get(self, material_id: str, *, profile_id: str) -> Material | None:
        material = self._session.get(Material, material_id)
        if material is None or material.profile_id != profile_id:
            return None
        return material

    def latest_extraction(self, material_id: str) -> Extraction | None:
        return self._session.scalars(
            select(Extraction)
            .where(Extraction.material_id == material_id)
            .order_by(Extraction.version.desc())
            .limit(1)
        ).first()

    def edit_extraction(
        self,
        material: Material,
        markdown: str,
        *,
        language: str | None = None,
        reviewed: bool = True,
        edited_by_user: bool = True,
    ) -> tuple[Extraction, list[str]]:
        markdown = markdown.strip()
        if not markdown:
            raise ValueError("extraction markdown cannot be empty")
        unknown = drawing_ref_ids(markdown) - {drawing.id for drawing in material.drawings}
        if unknown:
            raise ValueError(f"unknown drawing reference(s): {sorted(unknown)}")
        latest = self.latest_extraction(material.id)
        version = (latest.version + 1) if latest is not None else 1
        previous_chunk_ids: list[str] = []
        if latest is not None:
            previous_chunk_ids = list(
                self._session.scalars(select(Chunk.id).where(Chunk.extraction_id == latest.id))
            )
        extraction = Extraction(
            material_id=material.id,
            version=version,
            extractor=latest.extractor if latest is not None else "manual",
            blocks=extraction_to_blocks(markdown),
            markdown=markdown,
            language=language,
            reviewed=reviewed,
            edited_by_user=edited_by_user,
        )
        self._session.add(extraction)
        self._session.flush()
        ocr = self.embedded_ocr_text(material)
        chunk_source = f"{markdown}\n\n{ocr}" if ocr else markdown
        for ordinal, (chunk_text, chunk_tokens) in enumerate(
            chunk_texts_for_space(self._session, chunk_source)
        ):
            self._session.add(
                Chunk(
                    extraction_id=extraction.id,
                    ordinal=ordinal,
                    text=chunk_text,
                    token_count=chunk_tokens,
                )
            )
        words = len(markdown.split())
        self._session.merge(
            MaterialIndexCard(
                material_id=material.id,
                summary=None,
                topics=[],
                key_terms=[],
                reading_minutes=max(1, words // 220),
                difficulty=None,
            )
        )
        sync_material_fts(self._session, material, markdown, self.embedded_ocr_text(material))
        self._session.flush()
        return extraction, previous_chunk_ids

    def drawing_ocr_text(self, material: Material) -> str:
        parts = [drawing.ocr_markdown for drawing in material.drawings if drawing.ocr_markdown]
        return "\n".join(parts)

    def image_ocr_text(self, material: Material) -> str:
        parts = [image.ocr_markdown for image in material.images if image.ocr_markdown]
        return "\n".join(parts)

    def embedded_ocr_text(self, material: Material) -> str:
        parts = [
            text
            for text in (
                self.drawing_ocr_text(material),
                self.image_ocr_text(material),
            )
            if text
        ]
        return "\n".join(parts)

    def blob_bytes(self, material: Material) -> bytes | None:
        if material.blob_sha is None:
            return None
        return self._blobs.get(material.blob_sha)

    def index_card(self, material_id: str) -> MaterialIndexCard | None:
        return self._session.get(MaterialIndexCard, material_id)

    def blob_row(self, sha: str) -> Blob | None:
        return self._session.get(Blob, sha)


def _split_top_level(markdown: str) -> list[str]:
    segments: list[list[str]] = []
    current: list[str] = []
    fence_marker = ""
    for line in markdown.split("\n"):
        stripped = line.lstrip(" \t")
        if not fence_marker:
            for marker in ("```", "~~~"):
                if stripped.startswith(marker):
                    fence_marker = marker
                    break
        elif stripped.startswith(fence_marker):
            fence_marker = ""
        if line.strip() == "" and not fence_marker:
            if current:
                segments.append(current)
                current = []
            continue
        current.append(line)
    if current:
        segments.append(current)
    return ["\n".join(segment).strip() for segment in segments]


def extraction_to_blocks(markdown: str) -> list[BlockDict]:
    blocks: list[BlockDict] = []
    for part in _split_top_level(markdown):
        if not part:
            continue
        blocks.extend(md_to_blocks(part))
    return blocks
