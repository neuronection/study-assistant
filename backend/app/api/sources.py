from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.vocab import MaterialKind, MaterialStatus, SourcePreset
from ..domain.models import Material, MaterialSource, Note
from ..jobs.runner import JobRunner
from ..services.content.materials import UnsupportedMaterialError, accepted_suffixes
from ..services.content.sources import SourcesError, SourcesService
from ..services.platform.profiles import ensure_default_profile
from ..services.source.errors import SourceFeatureDisabled
from ..storage.object_storage import StorageError
from .api_errors import raise_api_error
from .deps import get_session, storage_http_exception

router = APIRouter(prefix="/sources", tags=["sources"])


class SourceBrowseOut(BaseModel):
    source_id: str
    label: str
    path: str
    subdir: str
    missing_target: bool
    enabled: bool
    mirror_subdirs: bool = False
    scan_interval_sec: int | None
    last_scan_error: str | None
    last_scanned_at: str | None
    subdirs: list["SourceSubdirOut"]
    materials: list["SourceMaterialOut"]
    uningested: list["UningestedFileOut"]


class SourceSubdirOut(BaseModel):
    name: str


class SourceMaterialOut(BaseModel):
    id: str
    title: str
    kind: MaterialKind
    status: MaterialStatus
    filename: str
    relpath: str


class UningestedFileOut(BaseModel):
    name: str
    relpath: str
    size_bytes: int
    mtime: float


SourceBrowseOut.model_rebuild()


class SourceIn(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=1000)
    recursive: bool = True
    include_globs: list[str] | None = None
    course_id: str
    scan_interval_sec: int | None = Field(default=None, ge=15)
    mirror_subdirs: bool = False
    preset: SourcePreset = SourcePreset.FOLDER


class SetMirrorIn(BaseModel):
    mirror_subdirs: bool


class SourceOut(BaseModel):
    id: str
    label: str
    path: str
    recursive: bool
    include_globs: list[str] | None
    course_id: str
    enabled: bool
    mirror_subdirs: bool = False
    preset: SourcePreset = SourcePreset.FOLDER
    scan_interval_sec: int | None = None
    last_scan_error: str | None = None
    material_count: int
    note_count: int = 0
    last_scanned_at: str | None


def _source_out(
    session: Session, source: MaterialSource, material_count: int = 0, note_count: int = 0
) -> SourceOut:
    return SourceOut(
        id=source.id,
        label=source.label,
        path=source.path,
        recursive=source.recursive,
        include_globs=source.include_globs,
        course_id=source.course_id,
        enabled=source.enabled,
        mirror_subdirs=getattr(source, "mirror_subdirs", False) or False,
        preset=SourcePreset(source.preset),
        scan_interval_sec=source.scan_interval_sec,
        last_scan_error=source.last_scan_error,
        material_count=material_count,
        note_count=note_count,
        last_scanned_at=(source.last_scanned_at.isoformat() if source.last_scanned_at else None),
    )


class ScanResult(BaseModel):
    stats: dict[str, int]
    queued_jobs: int
    skipped: list[str] = Field(default_factory=list)
    new_relpaths: list[str] = Field(default_factory=list)


@router.get("", response_model=list[SourceOut])
def list_sources(request: Request, session: Session = Depends(get_session)) -> list[SourceOut]:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    result: list[SourceOut] = []
    for source in service.list_sources(profile.id):
        count = len(
            session.scalars(select(Material.id).where(Material.source_id == source.id)).all()
        )
        note_count = len(session.scalars(select(Note.id).where(Note.source_id == source.id)).all())
        result.append(_source_out(session, source, count, note_count))
    return result


@router.post("", response_model=SourceOut, status_code=201)
def add_source(
    body: SourceIn,
    request: Request,
    session: Session = Depends(get_session),
) -> SourceOut:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        source = service.create_source(
            profile.id,
            label=body.label,
            path=body.path,
            recursive=body.recursive,
            include_globs=body.include_globs,
            course_id=body.course_id,
            scan_interval_sec=body.scan_interval_sec,
            mirror_subdirs=body.mirror_subdirs,
            preset=body.preset.value,
        )
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _source_out(session, source)


@router.delete("/{source_id}", status_code=204)
def delete_source(
    source_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> None:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    if not service.delete_source(profile.id, source_id):
        raise HTTPException(status_code=404, detail="source not found")
    session.commit()


@router.get("/{source_id}/browse", response_model=SourceBrowseOut)
def browse_source(
    source_id: str,
    request: Request,
    subdir: str = "",
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        return service.browse(profile.id, source_id, subdir)
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


class IngestFileIn(BaseModel):
    relpath: str = Field(min_length=1, max_length=2000)


class IngestFileOut(BaseModel):
    material_id: str
    job_id: str | None
    deduped: bool


@router.post("/{source_id}/ingest", status_code=201, response_model=IngestFileOut)
def ingest_source_file(
    source_id: str,
    body: IngestFileIn,
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        material, deduped = service.ingest_file(profile.id, source_id, body.relpath)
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
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    job_id: str | None = None
    if not deduped:
        job = JobRunner.enqueue(session, "ingest", {"material_id": material.id})
        job_id = job.id
    session.commit()
    request.app.state.jobs.wake()
    return {"material_id": material.id, "job_id": job_id, "deduped": deduped}


class RelinkIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


@router.patch("/{source_id}", response_model=SourceOut)
def relink_source(
    source_id: str,
    body: RelinkIn,
    request: Request,
    session: Session = Depends(get_session),
) -> SourceOut:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        source = service.relink(profile.id, source_id, body.path)
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    session.commit()
    return _source_out(session, source)


@router.patch("/{source_id}/mirror", response_model=SourceOut)
def set_source_mirror(
    source_id: str,
    body: SetMirrorIn,
    request: Request,
    session: Session = Depends(get_session),
) -> SourceOut:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    source = service._get(profile.id, source_id)
    source.mirror_subdirs = body.mirror_subdirs
    session.commit()
    return _source_out(session, source)


@router.post("/{source_id}/mirror-backfill", response_model=ScanResult)
def mirror_backfill_source(
    source_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> ScanResult:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        source = service._get(profile.id, source_id)
        source.mirror_subdirs = True
        result = service.backfill_mirrored_folders(profile.id, source_id)
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    queued = _enqueue_ingests(session, source_id)
    session.commit()
    request.app.state.jobs.wake()
    return ScanResult(
        stats={"backfilled": result["backfilled"], "mirrored_dirs": result["mirrored_dirs"]},
        queued_jobs=queued,
    )


@router.post("/{source_id}/reveal", status_code=204)
def reveal_source(
    source_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> None:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        service.reveal(profile.id, source_id)
    except SourcesError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _enqueue_ingests(session: Session, source_id: str) -> int:
    pending = session.scalars(
        select(Material).where(Material.source_id == source_id, Material.status == "pending")
    ).all()
    for material in pending:
        JobRunner.enqueue(session, "ingest", {"material_id": material.id})
    return len(pending)


class ScanAllOut(BaseModel):
    scanned: int
    results: dict[str, dict[str, int]]


@router.post("/scan-all", response_model=ScanAllOut)
def scan_all_sources(
    request: Request,
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    del session
    scheduler = getattr(request.app.state, "scans", None)
    if scheduler is None:
        raise HTTPException(status_code=503, detail="scan scheduler not running")
    results = scheduler.scan_all(force=True)
    return {"scanned": len(results), "results": results}


@router.post("/{source_id}/scan", response_model=ScanResult)
def scan_source(
    source_id: str,
    request: Request,
    session: Session = Depends(get_session),
) -> ScanResult:
    profile = ensure_default_profile(session)
    service = SourcesService(session, request.app.state.blobs, settings=request.app.state.settings)
    try:
        report = service.scan(profile.id, source_id)
    except StorageError as error:
        session.rollback()
        raise storage_http_exception(error) from error
    except SourcesError as error:
        session.rollback()
        failure = SourcesService(
            session, request.app.state.blobs, settings=request.app.state.settings
        )
        try:
            failing = failure._get(profile.id, source_id)
            failing.last_scan_error = str(error)
            session.commit()
        except SourcesError:
            session.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    queued = _enqueue_ingests(session, source_id)
    session.commit()
    request.app.state.jobs.wake()
    return ScanResult(
        stats=report.stats,
        queued_jobs=queued,
        skipped=report.skipped,
        new_relpaths=report.new_relpaths,
    )
