"""Uploaded persona media: canonical re-encode, storage, serving and reclamation.

Uploads are server-mediated end to end. The raw bytes are sniffed (the client
MIME is never trusted), validated and re-encoded through the same persona
media pipeline as inline data URLs, with EXIF/GPS stripped and the long edge
bounded per kind. Canonical bytes and a bounded thumbnail land in the shared
content-addressed blob store; the owner-scoped row carries the contract
``asset_id`` (SHA-256 of the canonical bytes) and thumbnail metadata.

Reclamation is reference-aware: an asset row is deleted only when no active
persona or staged draft still names its ``asset_id``, and blob bytes are
deleted only when no other row references the SHA-256.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core.vocab import PersonaMediaKind, PersonaScope, PersonaStatus
from ...domain.models import AiPersona, AiPersonaDraft, AiPersonaMediaAsset, utcnow
from ...storage.blob_refs import reclaim_blob
from ...storage.blobs import BlobStore
from .personas import (
    ASSET_ID_RE,
    IMAGE_MIME_BY_KIND,
    PERSONA_AVATAR_LONG_EDGE,
    PERSONA_AVATAR_MAX_BYTES,
    PERSONA_MEDIA_AVATAR_THUMB_LONG_EDGE,
    PERSONA_MEDIA_TAG_THUMB_LONG_EDGE,
    PERSONA_MEDIA_UPLOAD_MAX_BYTES,
    PERSONA_TAG_IMAGE_MAX_BYTES,
    PERSONA_TAG_LONG_EDGE,
    PersonaError,
    _sniff_image_mime,
    normalize_persona_image,
    persona_media_asset_ids,
    persona_media_asset_url,
    persona_media_enabled,
    persona_media_upload_enabled,
)

#: Abandoned uploads (no persona/draft reference) are swept at boot after
#: this many days; referenced assets are never considered.
PERSONA_MEDIA_ASSET_TTL_DAYS: int = 7

_KIND_BY_MIME: dict[str, str] = {mime: kind for kind, mime in IMAGE_MIME_BY_KIND.items()}
_KIND_LIMITS: dict[str, tuple[int, int, int]] = {
    PersonaMediaKind.AVATAR.value: (
        PERSONA_AVATAR_MAX_BYTES,
        PERSONA_AVATAR_LONG_EDGE,
        PERSONA_MEDIA_AVATAR_THUMB_LONG_EDGE,
    ),
    PersonaMediaKind.TAG.value: (
        PERSONA_TAG_IMAGE_MAX_BYTES,
        PERSONA_TAG_LONG_EDGE,
        PERSONA_MEDIA_TAG_THUMB_LONG_EDGE,
    ),
}


def _row_exists(
    session: Session, *, owner_user_id: str, asset_id: str, kind: str
) -> AiPersonaMediaAsset | None:
    return session.scalars(
        select(AiPersonaMediaAsset).where(
            AiPersonaMediaAsset.owner_user_id == owner_user_id,
            AiPersonaMediaAsset.asset_id == asset_id,
            AiPersonaMediaAsset.kind == kind,
        )
    ).first()


def upload_persona_media(
    session: Session,
    store: BlobStore,
    *,
    owner_user_id: str,
    owner_profile_id: str | None,
    kind: str,
    data: bytes,
    created_blobs: list[str] | None = None,
    created_asset_rows: list[str] | None = None,
) -> AiPersonaMediaAsset:
    """Validate, re-encode, thumbnail and store one persona media upload."""
    if not persona_media_enabled(session):
        raise PersonaError("media_disabled", "persona media is disabled by the operator")
    if not persona_media_upload_enabled(session):
        raise PersonaError("media_upload_disabled", "persona media uploads are disabled")
    if kind not in _KIND_LIMITS:
        raise PersonaError("invalid_media_kind", "kind must be avatar or tag")
    if len(data) > PERSONA_MEDIA_UPLOAD_MAX_BYTES:
        raise PersonaError(
            "payload_too_large",
            "persona media exceeds the 5 MiB limit",
        )
    if not data:
        raise PersonaError("invalid_media", "uploaded image is empty")
    mime = _sniff_image_mime(data)
    if mime is None or mime not in _KIND_BY_MIME:
        raise PersonaError(
            "unsupported_media_type",
            "persona media must be a PNG, JPEG or WebP image",
        )
    image_kind = _KIND_BY_MIME[mime]
    max_bytes, long_edge, thumb_edge = _KIND_LIMITS[kind]
    canonical = normalize_persona_image(
        data,
        kind=image_kind,
        max_bytes=max_bytes,
        field_label=f"{kind} image",
        code="invalid_media",
        long_edge=long_edge,
    )
    thumbnail = normalize_persona_image(
        canonical.data,
        kind=image_kind,
        max_bytes=max_bytes,
        field_label=f"{kind} thumbnail",
        code="invalid_media",
        long_edge=thumb_edge,
    )
    asset_id = hashlib.sha256(canonical.data).hexdigest()
    existing = _row_exists(
        session,
        owner_user_id=owner_user_id,
        asset_id=asset_id,
        kind=kind,
    )
    if existing is not None:
        return existing
    stored = store.put(canonical.data, mime=canonical.mime, session=session)
    if stored.created and created_blobs is not None:
        created_blobs.append(stored.sha256)
    stored_thumb = store.put(thumbnail.data, mime=thumbnail.mime, session=session)
    if stored_thumb.created and created_blobs is not None:
        created_blobs.append(stored_thumb.sha256)
    row = AiPersonaMediaAsset(
        asset_id=asset_id,
        kind=kind,
        owner_user_id=owner_user_id,
        owner_profile_id=owner_profile_id,
        blob_sha=stored.sha256,
        thumb_blob_sha=stored_thumb.sha256,
        content_type=canonical.mime,
        width=canonical.width,
        height=canonical.height,
        thumb_width=thumbnail.width,
        thumb_height=thumbnail.height,
        bytes=len(canonical.data),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        session.expire_all()
        existing = _row_exists(
            session,
            owner_user_id=owner_user_id,
            asset_id=asset_id,
            kind=kind,
        )
        if existing is None:
            raise
        return existing
    if created_asset_rows is not None:
        created_asset_rows.append(str(row.id))
    return row


def persona_media_asset_payload(row: AiPersonaMediaAsset) -> dict[str, Any]:
    return {
        "asset_id": row.asset_id,
        "kind": row.kind,
        "url": persona_media_asset_url(row.asset_id),
        "thumb_url": persona_media_asset_url(row.asset_id, thumb=True),
        "width": row.width,
        "height": row.height,
        "bytes": row.bytes,
        "content_type": row.content_type,
        "sha256": row.asset_id,
    }


def _asset_visible_by_reference(
    session: Session,
    *,
    asset_id: str,
    user_id: str,
    is_admin: bool = False,
) -> bool:
    personas = session.scalars(select(AiPersona).where(AiPersona.deleted_at.is_(None)))
    for persona in personas:
        if asset_id not in persona_media_asset_ids(persona):
            continue
        if persona.scope == PersonaScope.SYSTEM.value and (
            persona.status
            in {
                PersonaStatus.PUBLISHED.value,
                PersonaStatus.ARCHIVED.value,
            }
            or is_admin
        ):
            return True
        if persona.scope == PersonaScope.USER.value and persona.user_id == user_id:
            return True
    if is_admin:
        drafts = session.scalars(
            select(AiPersonaDraft)
            .join(AiPersona, AiPersona.id == AiPersonaDraft.persona_id)
            .where(
                AiPersona.scope == PersonaScope.SYSTEM.value,
                AiPersona.deleted_at.is_(None),
            )
        )
        for draft in drafts:
            if asset_id in persona_media_asset_ids(draft):
                return True
    return False


def resolve_persona_media_asset(
    session: Session,
    *,
    user_id: str,
    asset_id: str,
    thumb: bool = False,
    is_admin: bool = False,
) -> AiPersonaMediaAsset:
    if not persona_media_enabled(session):
        raise PersonaError("media_asset_not_found", "media asset not found")
    if ASSET_ID_RE.fullmatch(asset_id) is None:
        raise PersonaError("media_asset_not_found", "media asset not found")
    rows = list(
        session.scalars(
            select(AiPersonaMediaAsset)
            .where(AiPersonaMediaAsset.asset_id == asset_id)
            .order_by(AiPersonaMediaAsset.created_at, AiPersonaMediaAsset.id)
        )
    )
    if not rows:
        raise PersonaError("media_asset_not_found", "media asset not found")
    owned = [row for row in rows if row.owner_user_id == user_id]
    visible = owned or (
        rows
        if _asset_visible_by_reference(
            session, asset_id=asset_id, user_id=user_id, is_admin=is_admin
        )
        else []
    )
    if not visible:
        raise PersonaError("media_asset_not_found", "media asset not found")
    if thumb:
        return min(visible, key=lambda row: (row.thumb_width * row.thumb_height, row.created_at))
    return visible[0]


def _all_referenced_asset_ids(session: Session) -> set[str]:
    referenced: set[str] = set()
    for persona in session.scalars(select(AiPersona).where(AiPersona.deleted_at.is_(None))):
        referenced |= persona_media_asset_ids(persona)
    for draft in session.scalars(select(AiPersonaDraft)):
        referenced |= persona_media_asset_ids(draft)
    return referenced


def profile_persona_asset_ids(session: Session, profile_id: str) -> set[str]:
    found: set[str] = set()
    for persona in session.scalars(
        select(AiPersona).where(
            AiPersona.scope == PersonaScope.USER.value,
            AiPersona.scope_ref == profile_id,
            AiPersona.deleted_at.is_(None),
        )
    ):
        found |= persona_media_asset_ids(persona)
    for draft in session.scalars(
        select(AiPersonaDraft)
        .join(AiPersona, AiPersona.id == AiPersonaDraft.persona_id)
        .where(
            AiPersona.scope == PersonaScope.USER.value,
            AiPersona.scope_ref == profile_id,
            AiPersona.deleted_at.is_(None),
        )
    ):
        found |= persona_media_asset_ids(draft)
    return found


def owned_persona_asset_blobs(session: Session, user_id: str) -> tuple[set[str], set[str]]:
    asset_ids: set[str] = set()
    blob_shas: set[str] = set()
    for row in session.scalars(
        select(AiPersonaMediaAsset).where(AiPersonaMediaAsset.owner_user_id == user_id)
    ):
        asset_ids.add(row.asset_id)
        blob_shas.add(row.blob_sha)
        blob_shas.add(row.thumb_blob_sha)
    return asset_ids, blob_shas


def reclaim_persona_assets(
    session: Session,
    store: BlobStore,
    asset_ids: set[str] | list[str] | tuple[str, ...],
    *,
    owner_user_id: str | None = None,
) -> int:
    candidates = {asset_id for asset_id in asset_ids if asset_id}
    if not candidates:
        return 0
    referenced = _all_referenced_asset_ids(session)
    unreferenced = candidates - referenced
    if not unreferenced:
        return 0
    all_rows = list(
        session.scalars(
            select(AiPersonaMediaAsset).where(AiPersonaMediaAsset.asset_id.in_(unreferenced))
        )
    )
    owned_rows = [
        row for row in all_rows if owner_user_id is None or row.owner_user_id == owner_user_id
    ]
    rows = owned_rows if owner_user_id is not None else all_rows
    if not rows:
        return 0
    blob_shas: set[str] = set()
    for row in rows:
        blob_shas.add(row.blob_sha)
        blob_shas.add(row.thumb_blob_sha)
        session.delete(row)
    session.flush()
    session.commit()
    for sha256 in sorted(blob_shas):
        reclaim_blob(session, store, sha256)
    return len(rows)


def reclaim_blob_shas(session: Session, store: BlobStore, blob_shas: set[str]) -> int:
    reclaimed = 0
    for sha256 in sorted(sha for sha in blob_shas if sha):
        if reclaim_blob(session, store, sha256):
            reclaimed += 1
    return reclaimed


def cleanup_uploaded_persona_blobs(
    session: Session,
    store: BlobStore,
    blob_shas: Sequence[str],
    *,
    asset_row_ids: Sequence[str] = (),
) -> int:
    """Best-effort cleanup for rows/blobs created by an upload that failed."""
    removed_rows = 0
    for row_id in asset_row_ids:
        row = session.get(AiPersonaMediaAsset, row_id)
        if row is not None:
            session.delete(row)
            removed_rows += 1
    if removed_rows:
        session.flush()
        session.commit()
    reclaimed = 0
    for sha256 in sorted({sha for sha in blob_shas if sha}):
        if reclaim_blob(session, store, sha256):
            reclaimed += 1
    return max(removed_rows, reclaimed)


def sweep_unreferenced_persona_assets(
    session: Session,
    store: BlobStore,
    *,
    ttl_days: int = PERSONA_MEDIA_ASSET_TTL_DAYS,
    now: datetime | None = None,
) -> int:
    """Delete asset rows (and their blobs) older than the TTL and unreferenced.

    Uploads land before a persona/draft references them; abandoned uploads are
    swept at boot rather than accumulating forever. A still-referenced asset
    (or one shared with another row) is never removed.
    """
    referenced = _all_referenced_asset_ids(session)
    cutoff = (now or utcnow()) - timedelta(days=ttl_days)
    victims: list[AiPersonaMediaAsset] = []
    for row in session.scalars(select(AiPersonaMediaAsset)):
        if row.asset_id in referenced:
            continue
        created_at = row.created_at
        if created_at.tzinfo is None and cutoff.tzinfo is not None:
            created_at = created_at.replace(tzinfo=UTC)
        if created_at >= cutoff:
            continue
        victims.append(row)
    if not victims:
        return 0
    blob_shas: set[str] = set()
    for row in victims:
        blob_shas.add(row.blob_sha)
        blob_shas.add(row.thumb_blob_sha)
        session.delete(row)
    session.flush()
    session.commit()
    for sha256 in sorted(blob_shas):
        reclaim_blob(session, store, sha256)
    return len(victims)


def strip_persona_asset_references(
    session: Session, asset_ids: set[str], owner_user_id: str
) -> bool:
    """Remove erased asset ids from personas/drafts owned by the erased user.

    Asset ids are content hashes shared across owners, so an erasure sweep
    must never strip another user's (or a system persona's) reference to
    the same bytes.
    """
    if not asset_ids:
        return False
    changed = False

    def clean(
        avatar: Mapping[str, Any] | None,
        tags: Sequence[Mapping[str, Any]],
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        new_avatar: dict[str, Any] | None = dict(avatar) if isinstance(avatar, Mapping) else None
        if isinstance(avatar, Mapping) and avatar.get("asset_id") in asset_ids:
            new_avatar = None
        new_tags: list[dict[str, Any]] = []
        for tag in tags:
            if not isinstance(tag, Mapping):
                continue
            if tag.get("asset_id") in asset_ids:
                cleaned: dict[str, Any] = {"label": tag.get("label", "")}
                if tag.get("icon"):
                    cleaned["icon"] = tag["icon"]
                new_tags.append(cleaned)
            else:
                new_tags.append(dict(tag))
        return new_avatar, new_tags

    for persona in session.scalars(
        select(AiPersona).where(
            AiPersona.deleted_at.is_(None),
            AiPersona.user_id == owner_user_id,
        )
    ):
        avatar, tags = clean(persona.avatar, list(persona.tags or []))
        if avatar != persona.avatar or tags != (persona.tags or []):
            persona.avatar = avatar  # type: ignore[assignment]
            persona.tags = tags  # type: ignore[assignment]
            changed = True
    for draft in session.scalars(
        select(AiPersonaDraft)
        .join(AiPersona, AiPersonaDraft.persona_id == AiPersona.id)
        .where(AiPersona.user_id == owner_user_id)
    ):
        avatar, tags = clean(draft.avatar, list(draft.tags or []))
        if avatar != draft.avatar or tags != (draft.tags or []):
            draft.avatar = avatar  # type: ignore[assignment]
            draft.tags = tags  # type: ignore[assignment]
            changed = True
    if changed:
        session.commit()
    return changed


__all__ = [
    "PERSONA_MEDIA_ASSET_TTL_DAYS",
    "cleanup_uploaded_persona_blobs",
    "owned_persona_asset_blobs",
    "persona_media_asset_payload",
    "profile_persona_asset_ids",
    "reclaim_blob_shas",
    "reclaim_persona_assets",
    "resolve_persona_media_asset",
    "strip_persona_asset_references",
    "sweep_unreferenced_persona_assets",
    "upload_persona_media",
]
