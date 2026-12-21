from sqlalchemy.dialects.postgresql import JSONB

from ...core.vocab import (
    EvidenceCreatedVia,
    EvidenceKind,
    EvidenceRetention,
    OperationResultKind,
    OperationStatus,
    VerificationState,
)
from ..payloads import EvidenceLocator
from ..schema_contract import vocab_check
from .core import (
    _UUID,
    JSON,
    Base,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Mapped,
    String,
    Text,
    UniqueConstraint,
    datetime,
    mapped_column,
    new_uuid,
    text,
    utcnow,
)

_JSON = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")


class StudyEvidence(Base):
    __tablename__ = "study_evidence"
    __table_args__ = (
        Index("ix_study_evidence_profile_created", "profile_id", "created_at"),
        Index("ix_study_evidence_profile_kind", "profile_id", "evidence_kind"),
        UniqueConstraint("id", "profile_id", name="uq_study_evidence_id_profile"),
        vocab_check("evidence_kind", EvidenceKind),
        vocab_check("retention", EvidenceRetention),
        vocab_check("verification_state", VerificationState, nullable=True),
        vocab_check("created_via", EvidenceCreatedVia),
        CheckConstraint("safe_label <> ''", name="safe_label_nonempty"),
        CheckConstraint(
            "(evidence_kind != 'paste' OR "
            "(material_id IS NULL AND note_id IS NULL AND anchor_id IS NULL "
            "AND revision_id IS NULL)) AND "
            "(material_id IS NULL OR note_id IS NULL) AND "
            "(evidence_kind != 'note' OR "
            "(material_id IS NULL AND anchor_id IS NULL AND revision_id IS NULL)) AND "
            "(evidence_kind != 'material' OR note_id IS NULL)",
            name="target_kind_consistent",
        ),
        CheckConstraint(
            "retention != 'reference_only' OR quote IS NULL",
            name="reference_only_quote_null",
        ),
        CheckConstraint(
            "retention != 'redacted' OR locator IS NULL",
            name="redacted_locator_null",
        ),
        CheckConstraint(
            "retention != 'redacted' OR quote IS NULL",
            name="redacted_quote_null",
        ),
        CheckConstraint(
            "retention != 'redacted' OR quote_mac IS NULL",
            name="redacted_quote_mac_null",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    material_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("materials.id", ondelete="SET NULL"), index=True
    )
    note_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("notes.id", ondelete="SET NULL"), index=True
    )
    anchor_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("document_anchors.id", ondelete="SET NULL"), index=True
    )
    revision_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey(
            "source_revisions.id",
            ondelete="SET NULL",
            name="fk_study_evidence_revision_id",
        ),
        index=True,
    )
    evidence_kind: Mapped[str] = mapped_column(String(20))
    format_id: Mapped[str | None] = mapped_column(String(40))
    safe_label: Mapped[str] = mapped_column(String(300))
    retention: Mapped[str] = mapped_column(
        String(20), default=EvidenceRetention.EXCERPT.value, server_default="excerpt"
    )
    quote: Mapped[str | None] = mapped_column(Text)
    quote_mac: Mapped[str | None] = mapped_column(String(64))
    mac_key_version: Mapped[str | None] = mapped_column(String(20))
    locator_schema_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default=text("1")
    )
    locator: Mapped[EvidenceLocator | None] = mapped_column(_JSON)
    verification_state: Mapped[str | None] = mapped_column(String(20))
    created_via: Mapped[str] = mapped_column(
        String(30), default=EvidenceCreatedVia.STUDY_UI.value, server_default="study_ui"
    )
    client_binding_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey(
            "mcp_bindings.id",
            ondelete="SET NULL",
            name="fk_study_evidence_client_binding_id",
        ),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChatMessageEvidence(Base):
    __tablename__ = "chat_message_evidence"
    __table_args__ = (
        Index(
            "uq_chat_message_evidence_message_ordinal",
            "message_id",
            "ordinal",
            unique=True,
        ),
        Index(
            "uq_chat_message_evidence_message_evidence",
            "message_id",
            "evidence_id",
            unique=True,
        ),
        Index(
            "uq_chat_message_evidence_message_handle",
            "message_id",
            "handle",
            unique=True,
        ),
        ForeignKeyConstraint(
            ["message_id", "profile_id"],
            ["chat_messages.id", "chat_messages.profile_id"],
            ondelete="CASCADE",
            name="fk_chat_message_evidence_message_profile",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_chat_message_evidence_evidence_profile",
        ),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("handle <> ''", name="handle_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    message_id: Mapped[str] = mapped_column(_UUID, index=True)
    evidence_id: Mapped[str] = mapped_column(_UUID, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    handle: Mapped[str] = mapped_column(String(64))


class NoteEvidence(Base):
    __tablename__ = "note_evidence"
    __table_args__ = (
        Index("uq_note_evidence_note_ordinal", "note_id", "ordinal", unique=True),
        Index("uq_note_evidence_note_evidence", "note_id", "evidence_id", unique=True),
        Index("uq_note_evidence_note_handle", "note_id", "handle", unique=True),
        ForeignKeyConstraint(
            ["note_id", "profile_id"],
            ["notes.id", "notes.profile_id"],
            ondelete="CASCADE",
            name="fk_note_evidence_note_profile",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_note_evidence_evidence_profile",
        ),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("handle <> ''", name="handle_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    note_id: Mapped[str] = mapped_column(_UUID, index=True)
    evidence_id: Mapped[str] = mapped_column(_UUID, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    handle: Mapped[str] = mapped_column(String(64))


class CardEvidence(Base):
    __tablename__ = "card_evidence"
    __table_args__ = (
        Index("uq_card_evidence_card_ordinal", "card_id", "ordinal", unique=True),
        Index("uq_card_evidence_card_evidence", "card_id", "evidence_id", unique=True),
        Index("uq_card_evidence_card_handle", "card_id", "handle", unique=True),
        ForeignKeyConstraint(
            ["card_id", "profile_id"],
            ["exercises.id", "exercises.profile_id"],
            ondelete="CASCADE",
            name="fk_card_evidence_card_profile",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "profile_id"],
            ["study_evidence.id", "study_evidence.profile_id"],
            ondelete="CASCADE",
            name="fk_card_evidence_evidence_profile",
        ),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("handle <> ''", name="handle_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    card_id: Mapped[str] = mapped_column(_UUID, index=True)
    evidence_id: Mapped[str] = mapped_column(_UUID, index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    handle: Mapped[str] = mapped_column(String(64))


class OperationLedger(Base):
    __tablename__ = "operation_ledger"
    __table_args__ = (
        Index(
            "uq_operation_ledger_profile_action_op",
            "profile_id",
            "action",
            "client_operation_id",
            unique=True,
        ),
        Index("ix_operation_ledger_profile_created", "profile_id", "created_at"),
        Index("ix_operation_ledger_expires_at", "expires_at"),
        vocab_check("status", OperationStatus),
        vocab_check("result_kind", OperationResultKind),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(80))
    client_operation_id: Mapped[str] = mapped_column(String(120))
    request_digest: Mapped[str] = mapped_column(String(64))
    request_mac_version: Mapped[str] = mapped_column(String(20), default="v1", server_default="v1")
    status: Mapped[str] = mapped_column(
        String(20), default=OperationStatus.COMPLETED.value, server_default="completed"
    )
    result_kind: Mapped[str] = mapped_column(String(30))
    result_id: Mapped[str] = mapped_column(_UUID)
    result_job_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
