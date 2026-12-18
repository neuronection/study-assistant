from __future__ import annotations

import re
from typing import NoReturn, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..domain.payloads import EvidenceLocator
from ..services.platform.profiles import ensure_default_profile
from ..services.source.detect import source_format_enabled, source_format_for_material
from ..services.source.errors import (
    MaterialNotFound,
    SourceError,
    SourceNotFound,
)
from ..services.source.limits import (
    SOURCE_MAX_NOTEBOOK_CELLS,
    SOURCE_UNIT_PAGE_DEFAULT,
    SOURCE_UNIT_SLICE_DEFAULT_BYTES,
)
from ..services.source.service import (
    SourceService,
    resolve_owned_source_material,
)
from .api_errors import raise_api_error
from .deps import get_session

router = APIRouter(prefix="/materials", tags=["source"])

_NOTEBOOK_UNIT_KEY = re.compile(r"^cell-(\d{4})$")


class SourceCapabilitiesOut(BaseModel):
    read_only: bool = True
    selection: bool = True
    outputs_hidden: bool = False
    symbols: bool = False


class SourceUnitSummaryOut(BaseModel):
    unit_key: str
    ordinal: int
    kind: str
    bytes: int
    line_count: int
    unit_kind: str | None = None


class SourceSummaryOut(BaseModel):
    material_id: str
    revision_id: str
    revision_key: str
    format_id: str
    projector_version: str
    projection_status: str
    refusal_code: str | None = None
    truncated: bool
    capabilities: SourceCapabilitiesOut
    units: list[SourceUnitSummaryOut]
    next_cursor: str | None = None


class SourceSliceOut(BaseModel):
    revision_id: str
    revision_key: str
    unit_key: str
    start_byte: int
    end_byte: int
    unit_byte_length: int
    eof: bool
    text: str
    locator: EvidenceLocator | None = None


def _source_service(request: Request, session: Session) -> SourceService:
    return SourceService(
        session,
        request.app.state.blobs,
        settings=request.app.state.settings,
    )


def _raise_source_api_error(
    request: Request,
    status_code: int,
    code: str,
    message: str,
) -> NoReturn:
    raise_api_error(
        request,
        status_code,
        code,
        message,
        extra_headers={"Pragma": "no-cache"},
    )


def _raise_not_found(request: Request, error: SourceError) -> NoReturn:
    if isinstance(error, MaterialNotFound):
        _raise_source_api_error(request, 404, "material_not_found", "material not found")
    _raise_source_api_error(request, 404, "source_not_found", "source not found")


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def _notebook_unit_key_valid(unit_key: str) -> bool:
    match = _NOTEBOOK_UNIT_KEY.match(unit_key)
    if match is None:
        return False
    return int(match.group(1)) < SOURCE_MAX_NOTEBOOK_CELLS


@router.get("/{material_id}/source", response_model=SourceSummaryOut)
async def get_material_source(
    material_id: str,
    request: Request,
    response: Response,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=SOURCE_UNIT_PAGE_DEFAULT),
    session: Session = Depends(get_session),
) -> SourceSummaryOut:
    profile = ensure_default_profile(session)
    try:
        material = resolve_owned_source_material(
            session,
            profile_id=profile.id,
            material_id=material_id,
        )
    except (MaterialNotFound, SourceNotFound) as error:
        _raise_not_found(request, error)
    format_id = source_format_for_material(material)
    if format_id is None:
        _raise_not_found(request, SourceNotFound())
    if not source_format_enabled(format_id, request.app.state.settings):
        _raise_source_api_error(request, 503, "feature_disabled", "source format is disabled")
    try:
        summary = await _source_service(request, session).get_source_summary(
            profile_id=profile.id,
            material=material,
            cursor=cursor,
            limit=limit,
        )
    except (MaterialNotFound, SourceNotFound) as error:
        session.commit()
        _raise_not_found(request, error)
    except SourceError as error:
        session.commit()
        _raise_source_api_error(request, error.status_code, error.error_code, error.message)
    session.commit()
    _no_store(response)
    return SourceSummaryOut(
        material_id=summary.material_id,
        revision_id=summary.revision_id,
        revision_key=summary.revision_key,
        format_id=summary.format_id,
        projector_version=summary.projector_version,
        projection_status=summary.projection_status,
        refusal_code=summary.refusal_code,
        truncated=summary.truncated,
        capabilities=SourceCapabilitiesOut(
            read_only=summary.capabilities.read_only,
            selection=summary.capabilities.selection,
            outputs_hidden=summary.capabilities.outputs_hidden,
            symbols=summary.capabilities.symbols,
        ),
        units=[
            SourceUnitSummaryOut(
                unit_key=unit.unit_key,
                ordinal=unit.ordinal,
                kind=unit.kind,
                bytes=unit.bytes,
                line_count=unit.line_count,
                unit_kind=unit.unit_kind,
            )
            for unit in summary.units
        ],
        next_cursor=summary.next_cursor,
    )


@router.get("/{material_id}/source/units/{unit_key}", response_model=SourceSliceOut)
async def get_material_source_unit(
    material_id: str,
    unit_key: str,
    request: Request,
    response: Response,
    start: int = Query(default=0),
    count: int = Query(default=SOURCE_UNIT_SLICE_DEFAULT_BYTES),
    session: Session = Depends(get_session),
) -> SourceSliceOut:
    profile = ensure_default_profile(session)
    try:
        material = resolve_owned_source_material(
            session,
            profile_id=profile.id,
            material_id=material_id,
        )
    except (MaterialNotFound, SourceNotFound) as error:
        _raise_not_found(request, error)
    format_id = source_format_for_material(material)
    if format_id is None:
        _raise_not_found(request, SourceNotFound())
    if format_id == "code" and unit_key != "code":
        _raise_not_found(request, SourceNotFound())
    if format_id == "notebook" and not _notebook_unit_key_valid(unit_key):
        _raise_not_found(request, SourceNotFound())
    if not unit_key or len(unit_key) > 64:
        _raise_not_found(request, SourceNotFound())
    if not source_format_enabled(format_id, request.app.state.settings):
        _raise_source_api_error(request, 503, "feature_disabled", "source format is disabled")
    try:
        piece = await _source_service(request, session).get_unit_slice(
            profile_id=profile.id,
            material=material,
            unit_key=unit_key,
            start=start,
            count=count,
        )
    except (MaterialNotFound, SourceNotFound) as error:
        session.commit()
        _raise_not_found(request, error)
    except SourceError as error:
        session.commit()
        _raise_source_api_error(request, error.status_code, error.error_code, error.message)
    session.commit()
    _no_store(response)
    return SourceSliceOut(
        revision_id=piece.revision_id,
        revision_key=piece.revision_key,
        unit_key=piece.unit_key,
        start_byte=piece.start_byte,
        end_byte=piece.end_byte,
        unit_byte_length=piece.unit_byte_length,
        eof=piece.eof,
        text=piece.text,
        locator=cast(EvidenceLocator | None, piece.locator),
    )
