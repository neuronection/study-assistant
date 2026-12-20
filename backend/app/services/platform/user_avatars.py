"""Avatar processing and persistence for the account profile (plan 86 Phase 1).

The upload is server-mediated end to end: the raw body is capped, the type is
sniffed from magic bytes (the client ``Content-Type`` is never trusted or
persisted), Pillow validates the header, normalizes EXIF orientation, strips
EXIF/GPS and re-encodes the long edge to 1024 px in the *sniffed* format.

The bytes land in the shared content-addressed ``BlobStore``. Persistence
locks the profile row (PostgreSQL; SQLite ignores ``FOR UPDATE``), repoints
``avatar_sha`` and bumps ``updated_at`` in one commit, and only then reclaims
the previous blob through the reference-aware helper — a shared sha256 is
never deleted while another profile/material references it.
"""

from __future__ import annotations

import io

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...domain.models import Blob, User, UserProfile, utcnow
from ...storage.blob_refs import reclaim_blob
from ...storage.blobs import BlobStore
from .user_profiles import ProfileStorageUnavailable, ensure_user_profile

__all__ = [
    "AVATAR_LONG_EDGE",
    "AVATAR_MAX_BYTES",
    "AVATAR_MAX_DIMENSION",
    "AVATAR_MAX_PIXELS",
    "AvatarChange",
    "AvatarError",
    "InvalidAvatar",
    "UnsupportedAvatarType",
    "clear_user_avatar",
    "normalize_avatar",
    "sniff_mime",
    "store_user_avatar",
]

AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_MAX_DIMENSION = 4096
AVATAR_MAX_PIXELS = AVATAR_MAX_DIMENSION * AVATAR_MAX_DIMENSION
AVATAR_LONG_EDGE = 1024
_JPEG_QUALITY = 90
_WEBP_QUALITY = 90

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


class AvatarError(ValueError):
    """Base for a rejected avatar; the API maps these to 4xx, never 500."""


class UnsupportedAvatarType(AvatarError):
    """The bytes are not a PNG/JPEG/WebP image (415)."""


class InvalidAvatar(AvatarError):
    """The image is animated, bomb-sized, truncated or undecodable (422)."""


def sniff_mime(data: bytes) -> str | None:
    """The canonical MIME for the magic bytes, or ``None``."""
    for signature, mime in _SIGNATURES:
        if data.startswith(signature):
            return mime
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _check_dimensions(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise InvalidAvatar("image has no pixels")
    if (
        width > AVATAR_MAX_DIMENSION
        or height > AVATAR_MAX_DIMENSION
        or (width * height > AVATAR_MAX_PIXELS)
    ):
        raise InvalidAvatar(f"avatar exceeds {AVATAR_MAX_DIMENSION}x{AVATAR_MAX_DIMENSION} pixels")


def _flatten_rgb(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image
    if image.mode in {"RGBA", "LA", "P"}:
        canvas = Image.new("RGB", image.size, (255, 255, 255))
        rgba = image.convert("RGBA")
        canvas.paste(rgba, mask=rgba.split()[3])
        return canvas
    return image.convert("RGB")


def _downscale(image: Image.Image) -> Image.Image:
    width, height = image.size
    longest = max(width, height)
    if longest <= AVATAR_LONG_EDGE:
        return image
    factor = AVATAR_LONG_EDGE / longest
    return image.resize(
        (max(1, round(width * factor)), max(1, round(height * factor))),
        Image.Resampling.LANCZOS,
    )


def _encode(image: Image.Image, mime: str) -> bytes:
    buffer = io.BytesIO()
    if mime == "image/png":
        image.save(buffer, format="PNG", optimize=True)
    elif mime == "image/jpeg":
        image.save(buffer, format="JPEG", quality=_JPEG_QUALITY, optimize=True)
    else:
        image.save(buffer, format="WEBP", quality=_WEBP_QUALITY, method=4)
    return buffer.getvalue()


def normalize_avatar(data: bytes) -> tuple[bytes, str]:
    """Validate, orient, strip metadata and re-encode the image.

    Returns ``(bytes, mime)`` where ``mime`` is the sniffed type. Raises
    :class:`UnsupportedAvatarType` (415) or :class:`InvalidAvatar` (422).
    """
    mime = sniff_mime(data)
    if mime is None:
        raise UnsupportedAvatarType("avatar must be a PNG, JPEG or WebP image")

    try:
        # Header pass: verify() detects truncation before any decode work.
        with Image.open(io.BytesIO(data)) as probe:
            _check_dimensions(*probe.size)
            if getattr(probe, "n_frames", 1) != 1:
                raise InvalidAvatar("animated images are not allowed")
            probe.verify()

        with Image.open(io.BytesIO(data)) as source:
            source.load()
            if getattr(source, "n_frames", 1) != 1:
                raise InvalidAvatar("animated images are not allowed")
            oriented = ImageOps.exif_transpose(source)
            # A fresh copy without `info` drops EXIF/GPS (and any other
            # metadata the encoder might otherwise copy through).
            clean = oriented.copy()
            clean.info = {}
            if mime == "image/jpeg":
                clean = _flatten_rgb(clean)
            prepared = _downscale(clean)
            output = _encode(prepared, mime)
    except AvatarError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise InvalidAvatar("image could not be decoded") from error

    if not output:
        raise InvalidAvatar("image could not be encoded")
    return output, mime


class AvatarChange:
    """The profile after an avatar change and the sha it used to point at."""

    __slots__ = ("previous_sha", "profile")

    def __init__(self, profile: UserProfile, previous_sha: str | None) -> None:
        self.profile = profile
        self.previous_sha = previous_sha


def _locked_profile(session: Session, user: User) -> UserProfile:
    profile = ensure_user_profile(session, user)
    if profile is None:
        raise ProfileStorageUnavailable("user profile storage is not initialized")
    locked = session.scalar(
        select(UserProfile).where(UserProfile.user_id == user.id).with_for_update()
    )
    if locked is None:  # pragma: no cover - ensure_user_profile just ensured it
        raise ProfileStorageUnavailable("user profile disappeared")
    return locked


def store_user_avatar(
    session: Session, store: BlobStore, user: User, data: bytes, mime: str
) -> AvatarChange:
    """Persist ``data`` as the caller's avatar and return the previous sha."""
    profile = _locked_profile(session, user)
    previous_sha = profile.avatar_sha
    stored = store.put(data, mime=mime, session=session)
    now = utcnow()
    profile.avatar_sha = stored.sha256
    profile.avatar_updated_at = now
    profile.updated_at = now
    session.commit()

    # A concurrent replace may have reclaimed the row/bytes between our put
    # and commit (same content, reference briefly absent). Restore what is
    # missing; the profile reference is already committed.
    if not store.has(stored.sha256) or session.get(Blob, stored.sha256) is None:
        store.put(data, mime=mime, session=session)
        session.commit()
    return AvatarChange(profile=profile, previous_sha=previous_sha)


def clear_user_avatar(session: Session, user: User) -> AvatarChange:
    """Null the avatar reference and return the sha that was released."""
    profile = _locked_profile(session, user)
    previous_sha = profile.avatar_sha
    if previous_sha is None:
        return AvatarChange(profile=profile, previous_sha=None)
    profile.avatar_sha = None
    profile.avatar_updated_at = utcnow()
    profile.updated_at = utcnow()
    session.commit()
    return AvatarChange(profile=profile, previous_sha=previous_sha)


def reclaim_avatar(session: Session, store: BlobStore, change: AvatarChange) -> None:
    """Reclaim the replaced/removed blob after the reference commit."""
    if change.previous_sha and change.previous_sha != change.profile.avatar_sha:
        reclaim_blob(session, store, change.previous_sha)
