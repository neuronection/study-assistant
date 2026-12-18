"""Immutable material source revision bookkeeping."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.vocab import SourceProjectionStatus
from ...domain.models import Material, SourceRevision
from .detect import source_format_for_material
from .limits import SOURCE_PROJECTOR_VERSION


def _find_revision(
    session: Session,
    *,
    material_id: str,
    revision_key: str,
    projector_version: str,
) -> SourceRevision | None:
    return session.scalar(
        select(SourceRevision).where(
            SourceRevision.material_id == material_id,
            SourceRevision.revision_key == revision_key,
            SourceRevision.projector_version == projector_version,
        )
    )


def record_material_revision(
    session: Session,
    *,
    material: Material,
    blob_sha: str | None,
) -> SourceRevision | None:
    format_id = source_format_for_material(material)
    if format_id is None or not blob_sha:
        return None
    existing = _find_revision(
        session,
        material_id=material.id,
        revision_key=blob_sha,
        projector_version=SOURCE_PROJECTOR_VERSION,
    )
    if existing is not None:
        return existing
    revision = SourceRevision(
        profile_id=material.profile_id,
        material_id=material.id,
        revision_key=blob_sha,
        original_blob_sha=blob_sha,
        format_id=format_id,
        projector_version=SOURCE_PROJECTOR_VERSION,
        projection_status=SourceProjectionStatus.PENDING.value,
        refusal_code=None,
        truncated=False,
    )
    try:
        with session.begin_nested():
            session.add(revision)
            session.flush()
    except IntegrityError:
        existing = _find_revision(
            session,
            material_id=material.id,
            revision_key=blob_sha,
            projector_version=SOURCE_PROJECTOR_VERSION,
        )
        if existing is None:
            raise
        return existing
    return revision


def ensure_current_revision(session: Session, material: Material) -> SourceRevision | None:
    return record_material_revision(session, material=material, blob_sha=material.blob_sha)


def revision_is_current(material: Material, revision: SourceRevision) -> bool:
    return (
        material.blob_sha is not None
        and revision.revision_key == material.blob_sha
        and revision.material_id == material.id
        and revision.profile_id == material.profile_id
    )
