from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...storage.db import Base as Base
from ..payloads import AuditDetails, StringList
from .core import utcnow as utcnow

_UUID = Uuid(as_uuid=False)
_JSON = JSON().with_variant(JSONB(), "postgresql")


class User(Base):
    """Family-normative `users` (identity-auth §5)."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("oidc_issuer", "oidc_subject"),)

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=lambda: str(uuid4()))
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, default=1)
    oidc_issuer: Mapped[str | None] = mapped_column(String(500), nullable=True)
    oidc_subject: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AuthSession(Base):
    """Family-normative `auth_sessions` — refresh families."""

    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    refresh_jti_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    client_label: Mapped[str] = mapped_column(String(200), default="")
    # Device facts (§5/§12, plan 86d.1 personal data): captured at issuance,
    # cleared on revoke (ip/user_agent) and on natural expiry when listed
    # (ip/user_agent/last_seen_at); a revoked row keeps last_seen_at until
    # purge. `last_seen_at` is the throttled activity stamp.
    # Nullable — rows predating migration 0039 read NULL (never a default).
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Product-added column (identity-auth §5 allows additions): the
    # device list (§12 `GET /api/v1/me/sessions`) shows when each family
    # was created. Nullable — rows predating migration 0067 have none.
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=utcnow)


class StepUpProof(Base):
    """Fresh re-authentication proofs (auth-kit 0.8 `StepUpProofStore`).

    One row per ``(session family, action)``: a password proof minted by
    ``POST /api/v1/auth/step-up`` authorizes exactly that action in exactly
    that family until ``expires_at``. The family FK cascades, so a revoked
    family cannot leave a reusable proof behind. Proofs are product-owned
    (the kit owns only the protocol): never store the password itself —
    just the fact that this family re-authenticated for this action.
    """

    __tablename__ = "step_up_proofs"
    __table_args__ = (
        UniqueConstraint("family_id", "action", name="uq_step_up_proofs_family_action"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=lambda: str(uuid4()))
    family_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("auth_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    methods: Mapped[StringList] = mapped_column(_JSON, nullable=False, default=list)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


class InstanceSetting(Base):
    """Family-normative `instance_settings` — auth_mode / demo_mode."""

    __tablename__ = "instance_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AuditEvent(Base):
    """Family-normative `audit_events` — append-only to the app role."""

    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=lambda: str(uuid4()))
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(100), index=True)
    resource: Mapped[str] = mapped_column(String(500), default="")
    tenant_id: Mapped[str | None] = mapped_column(_UUID, nullable=True, index=True)
    outcome: Mapped[str] = mapped_column(String(50))
    # Additive non-secret display metadata from the auth kit (is_admin /
    # is_active on admin mutations); never credentials.
    details: Mapped[AuditDetails | None] = mapped_column(_JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


__all__ = ["Any", "AuditEvent", "AuthSession", "InstanceSetting", "StepUpProof", "User"]
