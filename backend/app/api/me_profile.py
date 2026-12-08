"""The account-profile API (plan 85 / ADR-0081).

`GET/PATCH /api/v1/me/profile` is user-scoped: it uses the principal's
`user_id`, never `X-Profile-Id`, `get_profile_id` or
`get_settings_profile_id`. The response is the family envelope (camelCase)
and is private/no-store because it carries personal data.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Response
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session

from ..core.vocab import ProfileLinkKind
from ..domain.models import User, UserProfile, UserProfileLink, utcnow
from ..domain.models.user_profile import DEFAULT_PROFILE_DETAILS
from ..services.platform.user_profiles import (
    ProfileLinkValue,
    ProfileStorageUnavailable,
    ensure_user_profile,
    list_user_profile_links,
    patch_user_profile,
)
from .deps import get_session

router = APIRouter(prefix="/me", tags=["me"])

PROFILE_CACHE_CONTROL = "private, no-store"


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
    bio: str | None = Field(default=None, max_length=2000)
    timezone: str | None = Field(default=None, max_length=64)
    links: list[ProfileLinkIn] | None = Field(default=None, max_length=8)

    @field_validator("timezone")
    @classmethod
    def _iana_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip()
        if not candidate:
            return None
        try:
            ZoneInfo(candidate)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("timezone must be a valid IANA zone name") from None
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
        avatar_url=None,
        bio=(profile.bio if profile is not None else "") or "",
        timezone=profile.timezone if profile is not None else None,
        links=[
            ProfileLinkOut(kind=link.kind, url=link.url, label=link.label) for link in links
        ],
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
        profile = patch_user_profile(
            session,
            row,
            fields=fields,
            display_name=payload.display_name,
            bio=payload.bio,
            timezone=payload.timezone,
            links=links,
        )
    except ProfileStorageUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    assert profile is not None
    links_rows = list_user_profile_links(session, row.id)
    response.headers["Cache-Control"] = PROFILE_CACHE_CONTROL
    return _serialize(row, profile, links_rows)
