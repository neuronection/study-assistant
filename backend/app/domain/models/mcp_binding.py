"""Product-owned MCP bindings, grants, epochs, replay, revocations and audit.

Plan 258 T3.1 / ADR-0088. Subject/profile/tenant and course/node bounds are
server-derived from a verified ``mcp_bindings`` row; pairing codes and binding
tokens are stored as SHA-256 hex digests only, and the audit table carries
strictly redacted ids/refs/enums/hashes — never raw arguments or content.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...core.vocab import (
    McpAuditOutcome,
    McpAuditVia,
    McpClientKind,
    McpRevocationKind,
    McpScope,
)
from ...storage.db import Base as Base
from ..payloads import McpAuditDetails, StringList
from ..schema_contract import vocab_check as vocab_check
from .core import new_uuid as new_uuid
from .core import utcnow as utcnow

_UUID = Uuid(as_uuid=False)
_JSON = JSON().with_variant(JSONB(), "postgresql")


class McpBinding(Base):
    """A paired local MCP client credential bound to one user + profile."""

    __tablename__ = "mcp_bindings"
    __table_args__ = (
        Index("uq_mcp_bindings_id_profile", "id", "profile_id", unique=True),
        Index("uq_mcp_bindings_token_hash", "token_hash", unique=True),
        Index("ix_mcp_bindings_user_profile", "user_id", "profile_id"),
        Index("ix_mcp_bindings_profile", "profile_id"),
        CheckConstraint("token_hash <> ''", name="token_hash_nonempty"),
        CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        vocab_check("client_kind", McpClientKind),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[str] = mapped_column(String(200), nullable=False)
    client_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    client_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    client_key_thumbprint: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scopes: Mapped[StringList] = mapped_column(_JSON, nullable=False, default=list)
    allowed_course_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    allowed_node_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    legacy_local_only: Mapped[bool] = mapped_column(  # gate-allow: legacy
        Boolean, nullable=False, default=False
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class McpGrant(Base):
    """Per-scope grant with optional course/node allowlist bounds."""

    __tablename__ = "mcp_grants"
    __table_args__ = (
        Index("uq_mcp_grants_binding_scope", "binding_id", "scope", unique=True),
        Index("ix_mcp_grants_profile", "profile_id"),
        CheckConstraint("scope <> ''", name="scope_nonempty"),
        vocab_check("scope", McpScope),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    binding_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    scope: Mapped[str] = mapped_column(String(40), nullable=False)
    allowed_course_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    allowed_node_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class McpPairingCode(Base):
    """One-time hashed pairing code (<= 5 min, single-use, client/profile bound)."""

    __tablename__ = "mcp_pairing_codes"
    __table_args__ = (
        Index("uq_mcp_pairing_codes_code_hash", "code_hash", unique=True),
        Index("ix_mcp_pairing_codes_user", "user_id"),
        Index("ix_mcp_pairing_codes_profile", "profile_id"),
        Index("ix_mcp_pairing_codes_expires", "expires_at"),
        CheckConstraint("code_hash <> ''", name="code_hash_nonempty"),
        CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        vocab_check("client_kind", McpClientKind),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[str] = mapped_column(String(200), nullable=False)
    client_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    client_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scopes: Mapped[StringList] = mapped_column(_JSON, nullable=False, default=list)
    allowed_course_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    allowed_node_ids: Mapped[StringList | None] = mapped_column(_JSON, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class McpEpoch(Base):
    """Singleton epoch row plus deployment restore marker."""

    __tablename__ = "mcp_epochs"
    __table_args__ = (
        CheckConstraint("key = 'current'", name="key_current"),
        CheckConstraint("epoch >= 1", name="epoch_positive"),
        CheckConstraint("restore_marker <> ''", name="restore_marker_nonempty"),
    )

    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    restore_marker: Mapped[str] = mapped_column(String(128), nullable=False)
    last_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    initialized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class McpReplay(Base):
    """Single-use replay claim keyed atomically by ``(binding_id, jti)``."""

    __tablename__ = "mcp_replay"
    __table_args__ = (
        Index("uq_mcp_replay_binding_jti", "binding_id", "jti", unique=True),
        Index("ix_mcp_replay_expires", "expires_at"),
        CheckConstraint("jti <> ''", name="jti_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    binding_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="CASCADE"), nullable=False
    )
    jti: Mapped[str] = mapped_column(String(128), nullable=False)
    epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class McpRevocation(Base):
    """Revocation markers for bindings, tokens, epochs and restore artifacts."""

    __tablename__ = "mcp_revocations"
    __table_args__ = (
        Index("ix_mcp_revocations_kind_identifier", "kind", "identifier"),
        Index("ix_mcp_revocations_epoch", "epoch"),
        CheckConstraint("identifier <> ''", name="identifier_nonempty"),
        vocab_check("kind", McpRevocationKind),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    identifier: Mapped[str] = mapped_column(String(200), nullable=False)
    epoch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class McpReceipt(Base):
    """Transient MCP receipt artifacts; cleared on restore/epoch bump."""

    __tablename__ = "mcp_receipts"
    __table_args__ = (
        Index("ix_mcp_receipts_binding", "binding_id"),
        CheckConstraint("receipt_hash <> ''", name="receipt_hash_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    binding_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="CASCADE"), nullable=False
    )
    receipt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class McpPayload(Base):
    """Transient MCP payload-hash artifacts; cleared on restore/epoch bump."""

    __tablename__ = "mcp_payloads"
    __table_args__ = (
        Index("ix_mcp_payloads_binding", "binding_id"),
        CheckConstraint("payload_hash <> ''", name="payload_hash_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    binding_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="CASCADE"), nullable=False
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class McpAudit(Base):
    """Operational redacted audit trail for MCP calls and management actions."""

    __tablename__ = "mcp_audit"
    __table_args__ = (
        Index("ix_mcp_audit_binding_created", "binding_id", "created_at"),
        Index("ix_mcp_audit_user_created", "user_id", "created_at"),
        CheckConstraint("tool <> ''", name="tool_nonempty"),
        vocab_check("created_via", McpAuditVia),
        vocab_check("outcome", McpAuditOutcome),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    binding_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    profile_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True
    )
    created_via: Mapped[str] = mapped_column(String(20), nullable=False)
    tool: Mapped[str] = mapped_column(String(80), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    details: Mapped[McpAuditDetails | None] = mapped_column(_JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


__all__ = [
    "McpAudit",
    "McpBinding",
    "McpEpoch",
    "McpGrant",
    "McpPairingCode",
    "McpPayload",
    "McpReceipt",
    "McpReplay",
    "McpRevocation",
]
