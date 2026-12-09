"""The account-level user profile (plan 85, ADR-0081).

This is the user's own profile — bio, timezone and links — not the AI study
workspace (`profiles`, which scopes courses/materials). One row per user,
keyed by `users.id`; links are typed child rows because they are a closed,
ordered list, not open JSON.
"""

from datetime import datetime
from typing import Any

from sqlalchemy.dialects.postgresql import JSONB

from ...core.vocab import ProfileLinkKind
from ..payloads import UserProfileDetails
from ..schema_contract import vocab_check
from .core import (
    _UUID,
    JSON,
    Base,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Mapped,
    String,
    Text,
    mapped_column,
    new_uuid,
    text,
    utcnow,
)

_JSON = JSON().with_variant(JSONB(), "postgresql")

DEFAULT_PROFILE_DETAILS: UserProfileDetails = {
    "schemaVersion": 1,
    "product": "study",
}


def default_profile_details() -> UserProfileDetails:
    """A fresh default `details` object (never a shared mutable dict)."""
    fresh: UserProfileDetails = {
        "schemaVersion": DEFAULT_PROFILE_DETAILS["schemaVersion"],
        "product": DEFAULT_PROFILE_DETAILS["product"],
    }
    return fresh


class UserProfile(Base):
    """One account profile per user (`user_id` is the PK and the FK)."""

    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    display_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    bio: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Plan 86 Phase 1: the avatar is a content-addressed reference into the
    # shared blob store, never bytes on this row. RESTRICT makes a referenced
    # blob un-deletable; erasure is reference-aware (app.storage.blob_refs).
    avatar_sha: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("blobs.sha256", ondelete="RESTRICT"), nullable=True
    )
    avatar_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    details: Mapped[UserProfileDetails | dict[str, Any]] = mapped_column(
        _JSON,
        default=default_profile_details,
        nullable=False,
        server_default=text('\'{"schemaVersion": 1, "product": "study"}\''),
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class UserProfileLink(Base):
    """An ordered, typed profile link (max 8 enforced at the service edge)."""

    __tablename__ = "user_profile_links"
    __table_args__ = (
        CheckConstraint("sort_order >= 0", name="sort_order_non_negative"),
        vocab_check("kind", ProfileLinkKind),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    user_profile_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("user_profiles.user_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    label: Mapped[str] = mapped_column(String(120), default="", server_default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


__all__ = [
    "DEFAULT_PROFILE_DETAILS",
    "UserProfile",
    "UserProfileLink",
    "default_profile_details",
]
