from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.vocab import AnchorKind, AnchorSource
from ...domain.anchors import AnchorPayloadError, normalize_quote, validate_anchor
from ...domain.models import (
    DocumentAnchor,
    Extraction,
    Material,
    SourceRevision,
    SourceUnit,
    utcnow,
)
from ...domain.payloads import AnchorPayload
from ..source.locate import source_locator
from ..source.selection import resolve_source_selection
from ..source.service import unit_integrity_valid


class AnchorNotFound(LookupError):
    pass


class AnchorConflict(RuntimeError):
    pass


class AnchorPayloadImmutable(AnchorPayloadError):
    pass


class AnchorIntegrityError(RuntimeError):
    """A source anchor's keyed MAC or revision binding failed closed."""


@dataclass(frozen=True)
class QuoteMatch:
    start: int
    end: int
    occurrence: int


def _normalized_with_map(text: str) -> tuple[str, list[int]]:
    characters: list[str] = []
    origin: list[int] = []
    pending_space = False
    for index, character in enumerate(text):
        if character.isspace():
            pending_space = bool(characters)
            continue
        if pending_space:
            characters.append(" ")
            origin.append(index)
            pending_space = False
        characters.append(character)
        origin.append(index)
    return "".join(characters), origin


def find_quote(markdown: str, quote: str, occurrence: int = 0) -> QuoteMatch | None:
    needle = normalize_quote(quote)
    if not needle:
        return None
    haystack, origin = _normalized_with_map(markdown)
    start = -1
    for _ in range(occurrence + 1):
        start = haystack.find(needle, start + 1)
        if start < 0:
            return None
    end = start + len(needle)
    if origin:
        original_start = origin[start]
        original_end = origin[end - 1] + 1
    else:
        original_start, original_end = 0, 0
    return QuoteMatch(start=original_start, end=original_end, occurrence=occurrence)


def latest_extraction(session: Session, material_id: str) -> Extraction | None:
    return session.scalar(
        select(Extraction)
        .where(Extraction.material_id == material_id)
        .order_by(Extraction.version.desc())
        .limit(1)
    )


def _material(session: Session, material_id: str, profile_id: str) -> Material:
    try:
        normalized = str(UUID(material_id))
    except (AttributeError, TypeError, ValueError):
        raise AnchorNotFound("material not found") from None
    material = session.get(Material, normalized)
    if material is None or material.profile_id != profile_id:
        raise AnchorNotFound("material not found")
    return material


def create_anchor(
    session: Session,
    *,
    profile_id: str,
    material_id: str,
    anchor_kind: str,
    quote: str | None,
    payload: dict[str, Any],
    page: int | None = None,
    color: str = "yellow",
    note_md: str | None = None,
    source: str = AnchorSource.USER.value,
) -> DocumentAnchor:
    _material(session, material_id, profile_id)
    try:
        kind = AnchorKind(anchor_kind)
    except ValueError:
        raise AnchorPayloadError(f"unknown anchor kind '{anchor_kind}'") from None
    if kind in (AnchorKind.CODE_RANGE, AnchorKind.CELL_RANGE):
        raise AnchorPayloadError("source anchors require server-resolved selection fields")
    if kind is AnchorKind.TEXT_RANGE:
        if not quote or not quote.strip():
            raise AnchorPayloadError("a text highlight needs a quote")
        extraction = latest_extraction(session, material_id)
        if extraction is None:
            raise AnchorConflict("material has no extraction to anchor")
        requested_version = payload.get("version_id")
        if requested_version not in (None, extraction.id):
            raise AnchorConflict("anchor targets a stale extraction version")
        occurrence = payload.get("occurrence", 0)
        if not isinstance(occurrence, int) or occurrence < 0:
            occurrence = 0
        match = find_quote(extraction.markdown, quote, occurrence)
        if match is None:
            raise AnchorPayloadError("quote was not found in the current extraction")
        payload = {
            "version_id": extraction.id,
            "start": match.start,
            "end": match.end,
            "occurrence": match.occurrence,
        }
        page = None
    try:
        validated = validate_anchor(kind, payload)
    except AnchorPayloadError:
        raise
    if page is not None and page < 1:
        raise AnchorPayloadError("page must be positive")
    try:
        anchor_source = AnchorSource(source)
    except ValueError:
        raise AnchorPayloadError(f"unknown anchor source '{source}'") from None
    anchor = DocumentAnchor(
        profile_id=profile_id,
        material_id=material_id,
        anchor_kind=kind.value,
        page=page if kind is not AnchorKind.TEXT_RANGE else None,
        quote=normalize_quote(quote) if quote else None,
        payload=validated,
        color=color,
        note_md=note_md,
        source=anchor_source.value,
    )
    session.add(anchor)
    session.flush()
    return anchor


def create_source_anchor(
    session: Session,
    *,
    profile_id: str,
    material_id: str,
    anchor_kind: str,
    revision_id: str,
    unit_key: str,
    start_byte: int,
    end_byte: int,
    color: str = "yellow",
    note_md: str | None = None,
    source: str = AnchorSource.USER.value,
    blobs: Any = None,
    settings: Any = None,
) -> DocumentAnchor:
    try:
        kind = AnchorKind(anchor_kind)
    except ValueError:
        raise AnchorPayloadError(f"unknown anchor kind '{anchor_kind}'") from None
    if kind not in (AnchorKind.CODE_RANGE, AnchorKind.CELL_RANGE):
        raise AnchorPayloadError("source anchor kind is invalid")
    resolved = resolve_source_selection(
        session,
        blobs=blobs,
        settings=settings,
        profile_id=profile_id,
        material_id=material_id,
        revision_id=revision_id,
        unit_key=unit_key,
        start_byte=start_byte,
        end_byte=end_byte,
    )
    expected_format = "code" if kind is AnchorKind.CODE_RANGE else "notebook"
    if resolved.format_id != expected_format:
        raise AnchorPayloadError("source anchor kind does not match the source format")
    validated = validate_anchor(kind, dict(resolved.locator))
    try:
        anchor_source = AnchorSource(source)
    except ValueError:
        raise AnchorPayloadError(f"unknown anchor source '{source}'") from None
    anchor = DocumentAnchor(
        profile_id=profile_id,
        material_id=resolved.material_id,
        anchor_kind=kind.value,
        page=None,
        quote=resolved.quote,
        quote_mac=resolved.quote_mac,
        mac_key_version=resolved.mac_key_version,
        payload=validated,
        color=color,
        note_md=note_md,
        source=anchor_source.value,
    )
    session.add(anchor)
    session.flush()
    return anchor


def verify_source_anchor(session: Session, *, anchor: DocumentAnchor) -> None:
    """Fail closed when a source anchor's MAC or revision binding is invalid.

    Non-source anchor kinds keep their nullable MAC columns and are returned
    unchanged. Source anchors require a keyed MAC under a readable version and a
    payload that still matches the owned revision/unit slice.
    """
    try:
        kind = AnchorKind(anchor.anchor_kind)
    except ValueError as error:
        raise AnchorIntegrityError("anchor kind is invalid") from error
    if kind not in (AnchorKind.CODE_RANGE, AnchorKind.CELL_RANGE):
        return
    from ...domain.anchors import validate_anchor
    from ..platform.evidence import EvidenceError, validate_evidence_text, verify_quote_text

    if anchor.page is not None:
        raise AnchorIntegrityError("source anchor page is invalid")
    if not anchor.quote or not anchor.quote_mac or not anchor.mac_key_version:
        raise AnchorIntegrityError("source anchor MAC is missing")
    if not isinstance(anchor.payload, dict):
        raise AnchorIntegrityError("source anchor payload is invalid")
    try:
        payload = validate_anchor(kind, dict(anchor.payload))
    except (AnchorPayloadError, TypeError, ValueError) as error:
        raise AnchorIntegrityError("source anchor payload is invalid") from error
    if payload.get("coordinate_space") != "source":
        raise AnchorIntegrityError("source anchor coordinate space is invalid")
    expected_format = "code" if kind is AnchorKind.CODE_RANGE else "notebook"
    if payload.get("format_id") != expected_format:
        raise AnchorIntegrityError("source anchor format is invalid")
    material = session.get(Material, anchor.material_id) if anchor.material_id else None
    if material is None or material.profile_id != anchor.profile_id:
        raise AnchorIntegrityError("source anchor material is invalid")
    try:
        revision_id = str(UUID(str(payload.get("revision_id"))))
    except (AttributeError, TypeError, ValueError) as error:
        raise AnchorIntegrityError("source anchor revision is invalid") from error
    revision = session.get(SourceRevision, revision_id)
    if (
        revision is None
        or revision.profile_id != anchor.profile_id
        or revision.material_id != material.id
        or revision.format_id != expected_format
        or revision.revision_key != payload.get("revision_key")
    ):
        raise AnchorIntegrityError("source anchor revision binding is invalid")
    unit = session.scalar(
        select(SourceUnit).where(
            SourceUnit.revision_id == revision.id,
            SourceUnit.unit_key == payload.get("unit_key"),
        )
    )
    if (
        unit is None
        or unit.profile_id != anchor.profile_id
        or not unit_integrity_valid(unit)
        or unit.kind != payload.get("unit_kind")
        or unit.source_digest != payload.get("source_digest")
    ):
        raise AnchorIntegrityError("source anchor unit binding is invalid")
    try:
        recomputed = source_locator(
            format_id=revision.format_id,
            revision_id=revision.id,
            revision_key=revision.revision_key,
            unit_key=unit.unit_key,
            unit_kind=unit.kind,
            source_digest=unit.source_digest,
            text=unit.text,
            start_byte=payload["start_byte"],
            end_byte=payload["end_byte"],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise AnchorIntegrityError("source anchor range binding is invalid") from error
    if recomputed != payload:
        raise AnchorIntegrityError("source anchor payload does not match its source unit")
    try:
        unit_bytes = unit.text.encode("utf-8", errors="strict")
        expected_quote = unit_bytes[payload["start_byte"] : payload["end_byte"]].decode(
            "utf-8", errors="strict"
        )
    except (KeyError, TypeError, UnicodeEncodeError, UnicodeDecodeError) as error:
        raise AnchorIntegrityError("source anchor quote binding is invalid") from error
    if anchor.quote != expected_quote:
        raise AnchorIntegrityError("source anchor quote does not match its source unit")
    try:
        validate_evidence_text(anchor.quote)
    except EvidenceError as error:
        raise AnchorIntegrityError("source anchor quote is invalid") from error
    if not verify_quote_text(anchor.quote, anchor.quote_mac, anchor.mac_key_version):
        raise AnchorIntegrityError("source anchor MAC verification failed")


def list_anchors(
    session: Session,
    *,
    profile_id: str,
    material_id: str,
    include_orphaned: bool = True,
) -> list[DocumentAnchor]:
    statement = select(DocumentAnchor).where(
        DocumentAnchor.profile_id == profile_id,
        DocumentAnchor.material_id == material_id,
    )
    if not include_orphaned:
        statement = statement.where(DocumentAnchor.orphaned_at.is_(None))
    anchors = list(
        session.scalars(
            statement.order_by(
                DocumentAnchor.page.asc().nulls_last(),
                DocumentAnchor.created_at,
                DocumentAnchor.id,
            )
        )
    )
    for anchor in anchors:
        verify_source_anchor(session, anchor=anchor)
    return anchors


def get_anchor(
    session: Session,
    *,
    profile_id: str,
    anchor_id: str,
    verify_source: bool = True,
) -> DocumentAnchor:
    anchor = session.get(DocumentAnchor, anchor_id)
    if anchor is None or anchor.profile_id != profile_id:
        raise AnchorNotFound("anchor not found")
    if verify_source:
        verify_source_anchor(session, anchor=anchor)
    return anchor


def update_anchor(
    session: Session,
    *,
    profile_id: str,
    anchor_id: str,
    color: str | None = None,
    note_md: str | None = None,
    payload: dict[str, Any] | None = None,
) -> DocumentAnchor:
    anchor = get_anchor(session, profile_id=profile_id, anchor_id=anchor_id)
    kind = AnchorKind(anchor.anchor_kind)
    if kind in (AnchorKind.CODE_RANGE, AnchorKind.CELL_RANGE):
        if payload is not None:
            raise AnchorPayloadImmutable("source anchor payload is immutable")
    elif payload is not None:
        anchor.payload = validate_anchor(kind, payload)
    if color is not None:
        anchor.color = color
    if note_md is not None:
        anchor.note_md = note_md
    anchor.updated_at = utcnow()
    session.flush()
    return anchor


def delete_anchor(session: Session, *, profile_id: str, anchor_id: str) -> None:
    anchor = get_anchor(session, profile_id=profile_id, anchor_id=anchor_id, verify_source=False)
    session.delete(anchor)
    session.flush()


def reanchor_material(session: Session, material_id: str) -> int:
    extraction = latest_extraction(session, material_id)
    if extraction is None:
        return 0
    changed = 0
    anchors = session.scalars(
        select(DocumentAnchor).where(
            DocumentAnchor.material_id == material_id,
            DocumentAnchor.anchor_kind.in_(
                [AnchorKind.TEXT_RANGE.value, AnchorKind.PDF_QUAD.value]
            ),
        )
    )
    for anchor in anchors:
        if not anchor.quote:
            continue
        payload = dict(anchor.payload or {})
        occurrence = payload.get("occurrence", 0)
        if not isinstance(occurrence, int) or occurrence < 0:
            occurrence = 0
        match = find_quote(extraction.markdown, anchor.quote, occurrence)
        if match is None:
            if anchor.orphaned_at is None:
                anchor.orphaned_at = utcnow()
                changed += 1
            continue
        payload.update(
            version_id=extraction.id,
            start=match.start,
            end=match.end,
            occurrence=match.occurrence,
        )
        anchor.payload = cast(AnchorPayload, payload)
        anchor.orphaned_at = None
        anchor.updated_at = utcnow()
        changed += 1
    session.flush()
    return changed
