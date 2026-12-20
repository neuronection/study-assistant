"""The account-profile API (plan 85 / ADR-0081; avatar + name in plan 86).

`GET/PATCH /api/v1/me/profile` and the avatar sub-resource are user-scoped:
they use the principal's `user_id`, never `X-Profile-Id`, `get_profile_id` or
`get_settings_profile_id`. The envelope is private/no-store because it carries
personal data. The avatar image uses the image-only inline cache exception
(`private, max-age=300` + `Vary: Cookie`, ETag) documented for plan 86.
"""

from __future__ import annotations

import unicodedata
from collections import deque
from collections.abc import Iterator
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from ..auth.stores import record_profile_audit
from ..core.vocab import ProfileLinkKind
from ..domain.models import Blob, User, UserProfile, UserProfileLink, utcnow
from ..domain.models.user_profile import DEFAULT_PROFILE_DETAILS
from ..services.platform.user_avatars import (
    AVATAR_MAX_BYTES,
    AvatarError,
    InvalidAvatar,
    UnsupportedAvatarType,
    clear_user_avatar,
    normalize_avatar,
    reclaim_avatar,
    sniff_mime,
    store_user_avatar,
)
from ..services.platform.user_profiles import (
    ProfileLinkValue,
    ProfileStorageUnavailable,
    contract_timezone_value,
    ensure_user_profile,
    is_contract_timezone,
    list_user_profile_links,
    patch_user_profile,
)
from ..storage.blob_refs import reclaim_blob
from ..storage.object_storage import ObjectNotFound, StorageError
from .deps import get_session, storage_http_exception

router = APIRouter(prefix="/me", tags=["me"])

PROFILE_CACHE_CONTROL = "private, no-store"
AVATAR_CACHE_CONTROL = "private, max-age=300"
AVATAR_UPLOADS_PER_MINUTE = 10
_AVATAR_RATE_WINDOW_SECONDS = 60.0


class ProfileLinkIn(BaseModel):
    kind: ProfileLinkKind = ProfileLinkKind.OTHER
    url: str = Field(min_length=1, max_length=500)
    label: str = Field(default="", max_length=120)

    @field_validator("url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError("url must be an absolute http(s) URL")
        return value


class UserProfilePatch(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )

    display_name: str | None = Field(default=None, max_length=160)
    full_name: str | None = Field(default=None)
    bio: str | None = Field(default=None, max_length=2000)
    timezone: str | None = Field(default=None, max_length=64)
    links: list[ProfileLinkIn] | None = Field(default=None, max_length=8)

    @field_validator("full_name")
    @classmethod
    def _bounded_full_name(cls, value: str | None) -> str | None:
        """0-200 characters after trim; control characters are rejected."""
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) > 200:
            raise ValueError("fullName must be at most 200 characters")
        if any(unicodedata.category(character) == "Cc" for character in cleaned):
            raise ValueError("fullName must not contain control characters")
        return cleaned

    @field_validator("timezone")
    @classmethod
    def _iana_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip()
        if not candidate:
            return None
        if not is_contract_timezone(candidate):
            raise ValueError("timezone must be UTC or a valid IANA Area/City zone")
        return candidate

    @model_validator(mode="after")
    def _links_not_null(self) -> UserProfilePatch:
        if "links" in self.model_fields_set and self.links is None:
            raise ValueError("links must be an array; use [] to clear it")
        return self


class ProfileLinkOut(BaseModel):
    kind: str
    url: str
    label: str


class UserProfileOut(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    schema_version: Literal[1] = 1
    user_id: str
    display_name: str
    full_name: str
    email: str
    avatar_url: str | None = None
    bio: str
    timezone: str | None = None
    links: list[ProfileLinkOut]
    details: dict[str, Any]
    updated_at: str


def _iso_utc(value: datetime | None) -> str:
    if value is None:
        value = utcnow()
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _display_name(profile: UserProfile | None, user: User) -> str:
    candidates = (
        profile.display_name if profile is not None else None,
        user.full_name,
        user.email.split("@", 1)[0],
    )
    for candidate in candidates:
        if candidate and candidate.strip():
            return candidate.strip()[:160]
    return user.email[:160] or "user"


def _details(profile: UserProfile | None) -> dict[str, Any]:
    value = profile.details if profile is not None else None
    if isinstance(value, dict) and value.get("schemaVersion") and value.get("product"):
        return dict(value)
    return dict(DEFAULT_PROFILE_DETAILS)


def _avatar_url(profile: UserProfile | None) -> str | None:
    sha = profile.avatar_sha if profile is not None else None
    if not sha:
        return None
    return f"/api/v1/me/profile/avatar?v={sha[:8]}"


def _serialize(
    user: User,
    profile: UserProfile | None,
    links: list[UserProfileLink],
) -> UserProfileOut:
    updated_at = profile.updated_at if profile is not None else user.updated_at
    return UserProfileOut(
        schema_version=1,
        user_id=str(user.id),
        display_name=_display_name(profile, user),
        full_name=user.full_name or "",
        email=user.email,
        avatar_url=_avatar_url(profile),
        bio=(profile.bio if profile is not None else "") or "",
        timezone=contract_timezone_value(profile.timezone if profile is not None else None),
        links=[ProfileLinkOut(kind=link.kind, url=link.url, label=link.label) for link in links],
        details=_details(profile),
        updated_at=_iso_utc(updated_at),
    )


def _current_user(session: Session, principal: Principal) -> User:
    user = session.get(User, principal.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


@router.get("/profile", response_model=UserProfileOut)
def get_my_profile(
    response: Response,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UserProfileOut:
    row = _current_user(session, user)
    profile = ensure_user_profile(session, row)
    links = list_user_profile_links(session, row.id) if profile is not None else []
    response.headers["Cache-Control"] = PROFILE_CACHE_CONTROL
    return _serialize(row, profile, links)


@router.patch("/profile", response_model=UserProfileOut)
def patch_my_profile(
    payload: UserProfilePatch,
    request: Request,
    response: Response,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UserProfileOut:
    row = _current_user(session, user)
    fields = set(payload.model_fields_set)
    links = (
        [
            ProfileLinkValue(kind=link.kind.value, url=link.url, label=link.label)
            for link in payload.links or []
        ]
        if "links" in fields
        else None
    )
    try:
        result = patch_user_profile(
            session,
            row,
            fields=fields,
            display_name=payload.display_name,
            full_name=payload.full_name,
            bio=payload.bio,
            timezone=payload.timezone,
            links=links,
        )
    except ProfileStorageUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    profile = result.profile
    assert profile is not None
    if result.full_name_changed:
        _audit(request, user_id=row.id, action="user.profile_name_change")
    links_rows = list_user_profile_links(session, row.id)
    response.headers["Cache-Control"] = PROFILE_CACHE_CONTROL
    return _serialize(row, profile, links_rows)


def _audit(request: Request, *, user_id: str, action: str, outcome: str = "ok") -> None:
    """One id-only identity event through the installed StudyAuditSink."""
    kit = getattr(request.app.state, "auth", None)
    if kit is None:  # pragma: no cover - the kit is installed with the app
        return
    record_profile_audit(kit.audit, user_id=user_id, action=action, outcome=outcome)


class AvatarUploadLimiter:
    """A tiny per-user sliding window (~10 uploads/minute)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True


def _limiter(request: Request) -> AvatarUploadLimiter:
    limiter = getattr(request.app.state, "avatar_upload_limiter", None)
    if limiter is None:
        limiter = AvatarUploadLimiter(AVATAR_UPLOADS_PER_MINUTE, _AVATAR_RATE_WINDOW_SECONDS)
        request.app.state.avatar_upload_limiter = limiter
    return limiter


def limit_avatar_uploads(
    request: Request, user: Principal = Depends(get_current_user)
) -> Principal:
    if not _limiter(request).allow(user.user_id):
        raise HTTPException(
            status_code=429,
            detail="too many avatar uploads; try again in a minute",
            headers={"Retry-After": "60"},
        )
    return user


async def _read_capped_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            megabytes = max(1, limit // (1024 * 1024))
            raise HTTPException(status_code=413, detail=f"avatar exceeds the {megabytes} MB limit")
        body.extend(chunk)
    return bytes(body)


@router.put("/profile/avatar", response_model=UserProfileOut)
async def put_my_avatar(
    request: Request,
    response: Response,
    user: Principal = Depends(limit_avatar_uploads),
    session: Session = Depends(get_session),
) -> UserProfileOut:
    row = _current_user(session, user)
    storage = request.app.state.storage_config
    limit = min(AVATAR_MAX_BYTES, int(storage.max_object_bytes))
    data = await _read_capped_body(request, limit)
    try:
        normalized, mime = await run_in_threadpool(normalize_avatar, data)
    except UnsupportedAvatarType as error:
        raise HTTPException(status_code=415, detail=str(error)) from error
    except InvalidAvatar as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except AvatarError as error:  # pragma: no cover - defensive base mapping
        raise HTTPException(status_code=422, detail=str(error)) from error

    try:
        change = store_user_avatar(session, request.app.state.blobs, row, normalized, mime)
        reclaim_avatar(session, request.app.state.blobs, change)
    except StorageError as error:
        raise storage_http_exception(error) from error
    _audit(request, user_id=row.id, action="user.profile_avatar_change", outcome="uploaded")
    links_rows = list_user_profile_links(session, row.id)
    response.headers["Cache-Control"] = PROFILE_CACHE_CONTROL
    return _serialize(row, change.profile, links_rows)


@router.delete("/profile/avatar", response_model=UserProfileOut)
def delete_my_avatar(
    request: Request,
    response: Response,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UserProfileOut:
    row = _current_user(session, user)
    try:
        change = clear_user_avatar(session, row)
        if change.previous_sha and change.previous_sha != change.profile.avatar_sha:
            reclaim_blob(session, request.app.state.blobs, change.previous_sha)
    except StorageError as error:
        raise storage_http_exception(error) from error
    if change.previous_sha is not None:
        _audit(request, user_id=row.id, action="user.profile_avatar_change", outcome="deleted")
    links_rows = list_user_profile_links(session, row.id)
    response.headers["Cache-Control"] = PROFILE_CACHE_CONTROL
    return _serialize(row, change.profile, links_rows)


@router.get("/profile/avatar")
def get_my_avatar(
    request: Request,
    user: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    """Serve the caller's own avatar bytes; never accept a user/hash param."""
    profile = session.get(UserProfile, user.user_id)
    sha256 = profile.avatar_sha if profile is not None else None
    if not sha256:
        raise HTTPException(status_code=404, detail="avatar not set")
    blob = session.get(Blob, sha256)
    if blob is None:
        raise HTTPException(status_code=404, detail="avatar not found")

    etag = f'"{sha256}"'
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "ETag": etag,
        "Cache-Control": AVATAR_CACHE_CONTROL,
        "Vary": "Cookie",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)

    iterator = request.app.state.blobs.stream(sha256)
    try:
        first = next(iterator)
    except StopIteration:
        first = b""
    except ObjectNotFound as error:
        raise HTTPException(status_code=404, detail="avatar content missing") from error
    except StorageError as error:
        raise storage_http_exception(error) from error

    # Derive the served type from the avatar's own bytes: the shared
    # content-addressed Blob row may have been created by another upload with
    # a different MIME. Only the three avatar image types are acceptable.
    mime = sniff_mime(first)
    if mime is None:
        close = getattr(iterator, "close", None)
        if close is not None:
            close()
        raise HTTPException(status_code=404, detail="avatar content invalid")

    def body() -> Iterator[bytes]:
        if first:
            yield first
        yield from iterator

    return StreamingResponse(body(), media_type=mime, headers=headers)
