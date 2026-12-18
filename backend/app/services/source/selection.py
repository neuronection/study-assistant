"""Server-side resolution of a source selection (evidence and anchors).

The client names an immutable material revision, one projected unit and a
half-open byte range only; quote text, locator, unit-level digest, safe label
and keyed quote MAC are always computed from stored ``source_units.text``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.config import Settings, get_settings
from ...core.vocab import SourceProjectionStatus, VerificationState
from ...domain.models import Material, SourceRevision, SourceUnit
from .detect import source_format_enabled, source_format_for_material
from .errors import (
    InvalidSourceRange,
    MaterialNotFound,
    SourceFeatureDisabled,
    SourceNotFound,
    SourceRefused,
    SourceRevisionStale,
    SourceSelectionInvalidText,
    SourceSelectionTooLarge,
)
from .limits import SOURCE_UNIT_SLICE_MAX_BYTES
from .locate import source_locator
from .revisions import revision_is_current
from .service import (
    SourceService,
    notebook_known_cell_count,
    notebook_unit_ordinal,
    unit_integrity_valid,
)


@dataclass(frozen=True)
class ResolvedSourceSelection:
    material_id: str
    revision_id: str
    revision_key: str
    format_id: str
    unit_key: str
    unit_kind: str
    start_byte: int
    end_byte: int
    quote: str
    source_digest: str
    locator: dict[str, Any]
    safe_label: str
    quote_mac: str
    mac_key_version: str
    verification_state: str


def _validated_uuid(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return str(UUID(raw))
    except (AttributeError, TypeError, ValueError):
        return None


def _basename(filename: str | None) -> str:
    if not filename:
        return ""
    # Accept both POSIX and Windows-style stored names without exposing paths.
    candidate = unquote(filename.replace("\\", "/"))
    return PurePosixPath(candidate).name.strip()


def _build_safe_label(
    *,
    filename: str | None,
    format_id: str,
    unit_key: str,
    line_start: int,
) -> str:
    from ..platform.evidence import sanitize_safe_label, validate_evidence_label

    basename = _basename(filename)
    if not basename:
        return "material"
    candidate = f"{basename}:{line_start}" if format_id == "code" else f"{basename}#{unit_key}"
    safe = sanitize_safe_label(candidate, fallback="material")
    try:
        return validate_evidence_label(safe)
    except Exception:
        return "material"


def resolve_source_selection(
    session: Session,
    *,
    blobs: Any,
    settings: Settings | None,
    profile_id: str,
    material_id: Any,
    revision_id: Any,
    unit_key: Any,
    start_byte: Any,
    end_byte: Any,
) -> ResolvedSourceSelection:
    """Resolve one owned, current, enabled source selection."""
    material_uuid = _validated_uuid(material_id)
    revision_uuid = _validated_uuid(revision_id)
    if material_uuid is None:
        raise MaterialNotFound()
    material = session.get(Material, material_uuid)
    if material is None or material.profile_id != profile_id:
        raise MaterialNotFound()
    if source_format_for_material(material) is None or material.blob_sha is None:
        raise SourceNotFound()
    if revision_uuid is None:
        raise SourceNotFound()
    revision = session.get(SourceRevision, revision_uuid)
    if revision is None or revision.profile_id != profile_id or revision.material_id != material.id:
        raise SourceNotFound()
    if not isinstance(unit_key, str) or not unit_key or len(unit_key) > 64:
        raise SourceNotFound()
    if revision.format_id == "code" and unit_key != "code":
        raise InvalidSourceRange()
    if revision.format_id == "notebook" and notebook_unit_ordinal(unit_key) is None:
        raise SourceNotFound()

    active_settings = settings or get_settings()
    if not source_format_enabled(revision.format_id, active_settings):
        raise SourceFeatureDisabled()
    if not revision_is_current(material, revision):
        raise SourceRevisionStale()

    service = SourceService(session, blobs, settings=active_settings)
    if revision.projection_status != SourceProjectionStatus.REFUSED.value:
        service.ensure_projected_blocking(material, revision)

    fresh_material = session.get(Material, material_uuid, populate_existing=True)
    fresh_revision = session.get(SourceRevision, revision_uuid, populate_existing=True)
    if (
        fresh_material is None
        or fresh_revision is None
        or fresh_material.profile_id != profile_id
        or fresh_revision.profile_id != profile_id
        or fresh_revision.material_id != fresh_material.id
    ):
        raise SourceNotFound()
    if not revision_is_current(fresh_material, fresh_revision):
        raise SourceRevisionStale()
    if fresh_revision.projection_status == SourceProjectionStatus.REFUSED.value:
        raise SourceRefused(fresh_revision.refusal_code)
    if fresh_revision.projection_status != SourceProjectionStatus.READY.value:
        raise SourceRefused(fresh_revision.refusal_code or "projection_failed")

    unit = session.scalar(
        select(SourceUnit).where(
            SourceUnit.revision_id == fresh_revision.id,
            SourceUnit.unit_key == unit_key,
        )
    )
    need_force = False
    if unit is not None and not unit_integrity_valid(unit):
        need_force = True
    elif unit is None and fresh_revision.format_id == "notebook":
        ordinal = notebook_unit_ordinal(unit_key)
        if ordinal is None:
            raise SourceNotFound()
        all_units = list(
            session.scalars(select(SourceUnit).where(SourceUnit.revision_id == fresh_revision.id))
        )
        known_count = notebook_known_cell_count(fresh_revision, all_units)
        if known_count is not None and ordinal >= known_count:
            raise SourceNotFound()
        need_force = True
    if need_force:
        if unit is not None:
            session.expunge(unit)
        service.ensure_projected_blocking(fresh_material, fresh_revision, force=True)
        fresh_material = session.get(Material, material_uuid, populate_existing=True)
        fresh_revision = session.get(SourceRevision, revision_uuid, populate_existing=True)
        if (
            fresh_material is None
            or fresh_revision is None
            or fresh_material.profile_id != profile_id
            or fresh_revision.profile_id != profile_id
            or fresh_revision.material_id != fresh_material.id
        ):
            raise SourceNotFound()
        if fresh_revision.projection_status == SourceProjectionStatus.REFUSED.value:
            raise SourceRefused(fresh_revision.refusal_code)
        if fresh_revision.projection_status != SourceProjectionStatus.READY.value:
            raise SourceRefused(fresh_revision.refusal_code or "projection_failed")
        unit = session.scalar(
            select(SourceUnit).where(
                SourceUnit.revision_id == fresh_revision.id,
                SourceUnit.unit_key == unit_key,
            )
        )
    if unit is None:
        raise SourceNotFound()
    if not unit_integrity_valid(unit):
        raise SourceRefused("projection_failed")

    if (
        isinstance(start_byte, bool)
        or isinstance(end_byte, bool)
        or not isinstance(start_byte, int)
        or not isinstance(end_byte, int)
    ):
        raise InvalidSourceRange()
    if start_byte < 0 or end_byte <= start_byte or end_byte > unit.byte_length:
        raise InvalidSourceRange()
    try:
        locator = source_locator(
            format_id=fresh_revision.format_id,
            revision_id=fresh_revision.id,
            revision_key=fresh_revision.revision_key,
            unit_key=unit.unit_key,
            unit_kind=unit.kind,
            source_digest=unit.source_digest,
            text=unit.text,
            start_byte=start_byte,
            end_byte=end_byte,
        )
    except ValueError as error:
        raise InvalidSourceRange() from error
    if end_byte - start_byte > SOURCE_UNIT_SLICE_MAX_BYTES:
        raise SourceSelectionTooLarge()

    try:
        data = unit.text.encode("utf-8", errors="strict")
        quote = data[start_byte:end_byte].decode("utf-8", errors="strict")
    except (UnicodeEncodeError, UnicodeDecodeError) as error:
        raise InvalidSourceRange() from error

    from ..platform.evidence import (
        EvidenceError,
        EvidenceTooLarge,
        quote_mac_for_text,
        validate_evidence_text,
    )

    try:
        validate_evidence_text(quote)
    except EvidenceTooLarge as error:
        raise SourceSelectionTooLarge() from error
    except EvidenceError as error:
        raise SourceSelectionInvalidText() from error

    safe_label = _build_safe_label(
        filename=fresh_material.filename,
        format_id=fresh_revision.format_id,
        unit_key=unit.unit_key,
        line_start=int(locator["line_start"]),
    )
    quote_mac, mac_key_version = quote_mac_for_text(quote)
    return ResolvedSourceSelection(
        material_id=fresh_material.id,
        revision_id=fresh_revision.id,
        revision_key=fresh_revision.revision_key,
        format_id=fresh_revision.format_id,
        unit_key=unit.unit_key,
        unit_kind=unit.kind,
        start_byte=start_byte,
        end_byte=end_byte,
        quote=quote,
        source_digest=unit.source_digest,
        locator=locator,
        safe_label=safe_label,
        quote_mac=quote_mac,
        mac_key_version=mac_key_version,
        verification_state=VerificationState.EXACT.value,
    )
