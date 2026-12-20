"""Account-profile persistence (plan 85 / ADR-0081).

The account profile is one row per user, provisioned with the user (and lazily
for pre-existing users). The read path is missing-table-safe so a deploy that
runs app code before migration `0037` still registers and reads users.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from ...domain.models import User, UserProfile, UserProfileLink, utcnow
from ...domain.models.user_profile import default_profile_details

__all__ = [
    "TIMEZONE_PATTERN",
    "ProfileLinkValue",
    "ProfilePatchResult",
    "ProfileStorageUnavailable",
    "contract_timezone_value",
    "ensure_user_profile",
    "is_contract_timezone",
    "is_missing_table_error",
    "list_user_profile_links",
    "patch_user_profile",
]

# Mirrors contracts/user-profile.schema.json: UTC or Area/City (one or more
# slash-separated IANA segments). Fixed abbreviations/aliases and offsets fail
# the pattern before zoneinfo is consulted.
TIMEZONE_PATTERN = re.compile(r"^(?:UTC|[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)+)$")
TIMEZONE_MAX_LENGTH = 64


def is_contract_timezone(value: str) -> bool:
    """True for a schema-valid IANA zone: ``UTC`` or ``Area/City``."""
    if not value or len(value) > TIMEZONE_MAX_LENGTH:
        return False
    if TIMEZONE_PATTERN.fullmatch(value) is None:
        return False
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


def contract_timezone_value(value: str | None) -> str | None:
    """Serialize only schema-valid zones; stored invalid/alias values -> null."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate or not is_contract_timezone(candidate):
        return None
    return candidate


class ProfileStorageUnavailable(RuntimeError):
    """The `user_profiles` tables are missing (migration not applied)."""


@dataclass(frozen=True)
class ProfileLinkValue:
    kind: str
    url: str
    label: str


@dataclass(frozen=True)
class ProfilePatchResult:
    """The patched profile plus whether `users.full_name` actually changed."""

    profile: UserProfile | None
    full_name_changed: bool = False


def is_missing_table_error(error: BaseException) -> bool:
    """True for SQLite's "no such table" / PostgreSQL's undefined-table.

    Used only around the account-profile writes/reads so a deploy that lands
    application code before migration 0037 degrades gracefully; any other
    database error keeps propagating.
    """
    original = getattr(error, "orig", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if sqlstate == "42P01":
        return True
    message = str(original or error).lower()
    return "no such table" in message or "undefinedtable" in message


def ensure_user_profile(session: Session, user: User) -> UserProfile | None:
    """Return the user's profile row, inserting one if it is missing.

    Returns ``None`` when the table does not exist yet (deploy-order
    fallback). The PK guards the one-to-one invariant; a concurrent insert is
    resolved by re-reading the row.
    """
    try:
        profile = session.get(UserProfile, user.id)
    except (OperationalError, ProgrammingError) as error:
        if is_missing_table_error(error):
            return None
        raise
    if profile is not None:
        return profile
    try:
        with session.begin_nested():
            profile = UserProfile(
                user_id=user.id,
                bio="",
                details=default_profile_details(),
            )
            session.add(profile)
            session.flush()
    except IntegrityError:
        profile = session.get(UserProfile, user.id)
        if profile is None:
            raise
        return profile
    except (OperationalError, ProgrammingError) as error:
        if is_missing_table_error(error):
            return None
        raise
    session.commit()
    return profile


def list_user_profile_links(session: Session, user_id: str) -> list[UserProfileLink]:
    return list(
        session.scalars(
            select(UserProfileLink)
            .where(UserProfileLink.user_profile_id == user_id)
            .order_by(UserProfileLink.sort_order, UserProfileLink.id)
        )
    )


def _replace_links(session: Session, user_id: str, links: list[ProfileLinkValue]) -> None:
    session.execute(delete(UserProfileLink).where(UserProfileLink.user_profile_id == user_id))
    for index, link in enumerate(links):
        session.add(
            UserProfileLink(
                user_profile_id=user_id,
                kind=link.kind,
                url=link.url,
                label=link.label,
                sort_order=index,
            )
        )
    session.flush()


def patch_user_profile(
    session: Session,
    user: User,
    *,
    fields: set[str],
    display_name: str | None,
    full_name: str | None,
    bio: str | None,
    timezone: str | None,
    links: list[ProfileLinkValue] | None,
) -> ProfilePatchResult:
    """Apply a PATCH to the caller's own profile.

    Only fields present in ``fields`` (``model_fields_set``) are touched; an
    omitted field is left unchanged, ``None`` clears a nullable value, and a
    links replacement is atomic (delete + insert in one transaction).
    ``full_name`` is identity data on ``users`` (plan 86 H6) and is written in
    the same transaction as the profile row.
    """
    profile = ensure_user_profile(session, user)
    if profile is None:
        raise ProfileStorageUnavailable("user profile storage is not initialized")
    full_name_changed = False
    if "display_name" in fields:
        cleaned = (display_name or "").strip()
        profile.display_name = cleaned[:160] or None
    if "full_name" in fields:
        cleaned = (full_name or "").strip()
        full_name_changed = cleaned != (user.full_name or "")
        user.full_name = cleaned
    if "bio" in fields:
        profile.bio = "" if bio is None else bio
    if "timezone" in fields:
        profile.timezone = timezone or None
    if "links" in fields:
        _replace_links(session, profile.user_id, links or [])
    if fields:
        profile.updated_at = utcnow()
        session.commit()
    return ProfilePatchResult(profile=profile, full_name_changed=full_name_changed)
