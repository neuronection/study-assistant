from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..core.vocab import AnchorSource
from ..domain.anchors import AnchorPayloadError
from ..domain.models import DocumentAnchor
from ..services.content.annotations import (
    AnchorConflict,
    AnchorIntegrityError,
    AnchorNotFound,
    AnchorPayloadImmutable,
    create_anchor,
    create_source_anchor,
    delete_anchor,
    get_anchor,
    list_anchors,
    update_anchor,
)
from ..services.platform.evidence import EvidenceUnavailable
from ..services.platform.profiles import ensure_default_profile
from ..services.source.errors import SourceError
from .api_errors import raise_api_error
from .deps import get_session

router = APIRouter(tags=["annotations"])

_NO_STORE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class AnchorCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchor_kind: str
    payload: dict[str, Any] = Field(default_factory=dict)
    quote: str | None = None
    page: int | None = None
    color: str = "yellow"
    note_md: str | None = None
    source: str = AnchorSource.USER.value


class SourceAnchorCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchor_kind: str
    revision_id: str = Field(min_length=1)
    unit_key: str = Field(min_length=1, max_length=64)
    start_byte: int
    end_byte: int
    color: str = "yellow"
    note_md: str | None = None


class AnchorPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any] | None = None
    color: str | None = None
    note_md: str | None = None


class AnchorOut(BaseModel):
    id: str
    material_id: str | None
    anchor_kind: str
    page: int | None
    quote: str | None
    payload: dict[str, Any]
    color: str
    note_md: str | None
    source: str
    created_at: datetime
    updated_at: datetime
    orphaned: bool


def _out(anchor: DocumentAnchor) -> AnchorOut:
    return AnchorOut(
        id=anchor.id,
        material_id=anchor.material_id,
        anchor_kind=anchor.anchor_kind,
        page=anchor.page,
        quote=anchor.quote,
        payload=dict(anchor.payload or {}),
        color=anchor.color,
        note_md=anchor.note_md,
        source=anchor.source,
        created_at=anchor.created_at,
        updated_at=anchor.updated_at,
        orphaned=anchor.orphaned_at is not None,
    )


@router.get("/materials/{material_id}/anchors", response_model=list[AnchorOut])
def list_material_anchors(
    material_id: str,
    request: Request,
    response: Response,
    include_orphaned: bool = True,
    session: Session = Depends(get_session),
) -> list[AnchorOut]:
    profile = ensure_default_profile(session)
    try:
        anchors = list_anchors(
            session,
            profile_id=profile.id,
            material_id=material_id,
            include_orphaned=include_orphaned,
        )
    except AnchorIntegrityError:
        raise_api_error(
            request,
            409,
            "anchor_integrity_invalid",
            "source anchor integrity verification failed",
        )
    except AnchorNotFound as error:
        raise HTTPException(
            status_code=404, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return [_out(anchor) for anchor in anchors]


@router.post("/materials/{material_id}/anchors", response_model=AnchorOut, status_code=201)
def create_material_anchor(
    material_id: str,
    body: SourceAnchorCreateIn | AnchorCreateIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> AnchorOut:
    profile = ensure_default_profile(session)
    source_kinds = ("code_range", "cell_range")
    if isinstance(body, SourceAnchorCreateIn):
        if body.anchor_kind not in source_kinds:
            raise_api_error(request, 422, "validation_error", "source anchor kind is invalid")
        try:
            anchor = create_source_anchor(
                session,
                profile_id=profile.id,
                material_id=material_id,
                anchor_kind=body.anchor_kind,
                revision_id=body.revision_id,
                unit_key=body.unit_key,
                start_byte=body.start_byte,
                end_byte=body.end_byte,
                color=body.color,
                note_md=body.note_md,
                blobs=request.app.state.blobs,
                settings=request.app.state.settings,
            )
        except SourceError as error:
            raise_api_error(request, error.status_code, error.error_code, error.message)
        except EvidenceUnavailable as error:
            raise_api_error(request, 503, "evidence_unavailable", str(error))
        except AnchorPayloadError as error:
            raise_api_error(request, 422, "validation_error", str(error))
    else:
        if body.anchor_kind in source_kinds:
            raise_api_error(
                request,
                422,
                "validation_error",
                "source anchors require server-resolved revision, unit and range fields",
            )
        try:
            anchor = create_anchor(
                session,
                profile_id=profile.id,
                material_id=material_id,
                anchor_kind=body.anchor_kind,
                quote=body.quote,
                payload=body.payload,
                page=body.page,
                color=body.color,
                note_md=body.note_md,
                source=body.source,
            )
        except AnchorNotFound as error:
            raise HTTPException(
                status_code=404, detail=str(error), headers=_NO_STORE_HEADERS
            ) from error
        except AnchorConflict as error:
            raise HTTPException(
                status_code=409, detail=str(error), headers=_NO_STORE_HEADERS
            ) from error
        except AnchorPayloadError as error:
            raise HTTPException(
                status_code=422, detail=str(error), headers=_NO_STORE_HEADERS
            ) from error
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _out(anchor)


@router.get("/anchors/{anchor_id}", response_model=AnchorOut)
def get_anchor_endpoint(
    anchor_id: str,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> AnchorOut:
    profile = ensure_default_profile(session)
    try:
        anchor = get_anchor(session, profile_id=profile.id, anchor_id=anchor_id)
    except AnchorIntegrityError:
        raise_api_error(
            request,
            409,
            "anchor_integrity_invalid",
            "source anchor integrity verification failed",
        )
    except AnchorNotFound as error:
        raise HTTPException(
            status_code=404, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _out(anchor)


@router.patch("/anchors/{anchor_id}", response_model=AnchorOut)
def patch_anchor(
    anchor_id: str,
    body: AnchorPatchIn,
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
) -> AnchorOut:
    profile = ensure_default_profile(session)
    try:
        anchor = update_anchor(
            session,
            profile_id=profile.id,
            anchor_id=anchor_id,
            color=body.color,
            note_md=(body.note_md or "") if "note_md" in body.model_fields_set else None,
            payload=body.payload,
        )
    except AnchorIntegrityError:
        raise_api_error(
            request,
            409,
            "anchor_integrity_invalid",
            "source anchor integrity verification failed",
        )
    except AnchorNotFound as error:
        raise HTTPException(
            status_code=404, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    except AnchorPayloadImmutable:
        raise_api_error(
            request, 422, "anchor_payload_immutable", "source anchor payload is immutable"
        )
    except AnchorPayloadError as error:
        raise HTTPException(
            status_code=422, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return _out(anchor)


@router.delete("/anchors/{anchor_id}", status_code=204)
def remove_anchor(
    anchor_id: str,
    session: Session = Depends(get_session),
) -> None:
    profile = ensure_default_profile(session)
    try:
        delete_anchor(session, profile_id=profile.id, anchor_id=anchor_id)
    except AnchorNotFound as error:
        raise HTTPException(
            status_code=404, detail=str(error), headers=_NO_STORE_HEADERS
        ) from error
    session.commit()
