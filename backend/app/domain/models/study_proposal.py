"""External-harness Study proposals and their typed evidence links (plan 243 H1A).

Proposals are Class-B: a scoped client binding may create a bounded pending
note/card proposal against owned evidence, but only the native Study UI can
approve it. Approval writes the note/card through the native create semantics
and records the result id; the payload holds only validated proposal content
and never credentials or raw provider material.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...core.vocab import (
    EvidenceCreatedVia,
    EvidenceRetention,
    McpClientKind,
    OperationResultKind,
    StudyProposalKind,
    StudyProposalStaleReason,
    StudyProposalStatus,
)
from ...storage.db import Base as Base
from ..payloads import StudyProposalPayload
from ..schema_contract import vocab_check as vocab_check
from .core import new_uuid as new_uuid
from .core import utcnow as utcnow

_UUID = Uuid(as_uuid=False)
_JSON = JSON().with_variant(JSONB(), "postgresql")


class StudyProposal(Base):
    """One pending or decided external-harness proposal owned by a profile."""

    __tablename__ = "study_proposals"
    __table_args__ = (
        UniqueConstraint("id", "profile_id", name="uq_study_proposals_id_profile"),
        Index(
            "uq_study_proposals_binding_operation",
            "binding_id",
            "client_operation_id",
            unique=True,
        ),
        Index("ix_study_proposals_profile_created", "profile_id", "created_at"),
        Index("ix_study_proposals_profile_status", "profile_id", "status"),
        Index("ix_study_proposals_course", "course_id"),
        Index("ix_study_proposals_node", "node_id"),
        Index("ix_study_proposals_expires", "expires_at"),
        CheckConstraint("client_id <> ''", name="client_id_nonempty"),
        CheckConstraint("client_operation_id <> ''", name="client_operation_id_nonempty"),
        CheckConstraint("request_digest <> ''", name="request_digest_nonempty"),
        CheckConstraint("evidence_digest <> ''", name="evidence_digest_nonempty"),
        CheckConstraint(
            "evidence_count >= 1 AND evidence_count <= 10",
            name="evidence_count_bounded",
        ),
        vocab_check("created_via", EvidenceCreatedVia),
        vocab_check("kind", StudyProposalKind),
        vocab_check("status", StudyProposalStatus),
        vocab_check("client_kind", McpClientKind),
        vocab_check("result_kind", OperationResultKind, nullable=True),
        vocab_check("stale_reason", StudyProposalStaleReason, nullable=True),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    binding_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("mcp_bindings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    client_id: Mapped[str] = mapped_column(String(200), nullable=False)
    client_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    created_via: Mapped[str] = mapped_column(
        String(30), nullable=False, default=EvidenceCreatedVia.EXTERNAL_HARNESS.value
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=StudyProposalStatus.PENDING.value
    )
    client_operation_id: Mapped[str] = mapped_column(String(120), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[StudyProposalPayload] = mapped_column(_JSON, nullable=False)
    course_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("courses.id", ondelete="CASCADE"), nullable=False
    )
    node_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    result_kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    result_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    stale_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class StudyProposalEvidence(Base):
    """Typed profile-scoped evidence link for a proposal (retention snapshot)."""

    __tablename__ = "study_proposal_evidence"
    __table_args__ = (
        Index(
            "uq_study_proposal_evidence_proposal_ordinal",
            "proposal_id",
            "ordinal",
            unique=True,
        ),
        Index(
            "uq_study_proposal_evidence_proposal_evidence",
            "proposal_id",
            "evidence_id",
            unique=True,
        ),
        Index(
            "uq_study_proposal_evidence_proposal_handle",
            "proposal_id",
            "handle",
            unique=True,
        ),
        Index("ix_study_proposal_evidence_proposal_id", "proposal_id"),
        Index("ix_study_proposal_evidence_evidence_id", "evidence_id"),
        ForeignKeyConstraint(
            ["proposal_id", "profile_id"],
            ["study_proposals.id", "study_proposals.profile_id"],
            ondelete="CASCADE",
            name="fk_study_proposal_evidence_proposal_profile",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_study_proposal_evidence_evidence_profile",
        ),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("handle <> ''", name="handle_nonempty"),
        vocab_check("retention", EvidenceRetention),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    proposal_id: Mapped[str] = mapped_column(_UUID, nullable=False)
    evidence_id: Mapped[str] = mapped_column(_UUID, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    handle: Mapped[str] = mapped_column(String(64), nullable=False)
    retention: Mapped[str] = mapped_column(String(20), nullable=False)


__all__ = ["StudyProposal", "StudyProposalEvidence"]
