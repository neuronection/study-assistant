from ...core.vocab import (
    SourceFormat,
    SourceProjectionStatus,
    SourceRefusalCode,
    SourceUnitKind,
)
from ..payloads import SourceLineStarts, SourceUnitEnrichment
from ..schema_contract import vocab_check
from .core import (
    _UUID,
    JSON,
    Base,
    Boolean,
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
    false,
    mapped_column,
    new_uuid,
    utcnow,
)


class SourceRevision(Base):
    __tablename__ = "source_revisions"
    __table_args__ = (
        UniqueConstraint(
            "material_id",
            "revision_key",
            "projector_version",
            name="uq_source_revisions_material_revision_projector",
        ),
        UniqueConstraint("id", "profile_id", name="uq_source_revisions_id_profile"),
        ForeignKeyConstraint(
            ["material_id", "profile_id"],
            ["materials.id", "materials.profile_id"],
            ondelete="CASCADE",
            name="fk_source_revisions_material_profile",
        ),
        Index("ix_source_revisions_profile_id", "profile_id"),
        Index("ix_source_revisions_material_created", "material_id", "created_at"),
        CheckConstraint("revision_key <> ''", name="revision_key_nonempty"),
        CheckConstraint("projector_version <> ''", name="projector_version_nonempty"),
        CheckConstraint(
            "(projection_status = 'refused' AND refusal_code IS NOT NULL) OR "
            "(projection_status != 'refused' AND refusal_code IS NULL)",
            name="refusal_code_matches_status",
        ),
        vocab_check("format_id", SourceFormat),
        vocab_check("projection_status", SourceProjectionStatus),
        vocab_check("refusal_code", SourceRefusalCode, nullable=True),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("profiles.id", ondelete="CASCADE", name="fk_source_revisions_profile_id"),
        nullable=False,
    )
    material_id: Mapped[str] = mapped_column(_UUID, nullable=False)
    revision_key: Mapped[str] = mapped_column(String(128))
    original_blob_sha: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey(
            "blobs.sha256",
            ondelete="RESTRICT",
            name="fk_source_revisions_original_blob_sha",
        ),
    )
    format_id: Mapped[str] = mapped_column(String(20))
    projector_version: Mapped[str] = mapped_column(String(20))
    projection_status: Mapped[str] = mapped_column(
        String(20),
        default=SourceProjectionStatus.PENDING.value,
        server_default=SourceProjectionStatus.PENDING.value,
    )
    refusal_code: Mapped[str | None] = mapped_column(String(40))
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SourceUnit(Base):
    __tablename__ = "source_units"
    __table_args__ = (
        ForeignKeyConstraint(
            ["revision_id", "profile_id"],
            ["source_revisions.id", "source_revisions.profile_id"],
            ondelete="CASCADE",
            name="fk_source_units_revision_profile",
        ),
        UniqueConstraint("revision_id", "ordinal", name="uq_source_units_revision_ordinal"),
        Index("ix_source_units_profile_id", "profile_id"),
        CheckConstraint("unit_key <> ''", name="unit_key_nonempty"),
        CheckConstraint("ordinal >= 0", name="ordinal_nonnegative"),
        CheckConstraint("byte_length >= 0", name="byte_length_nonnegative"),
        CheckConstraint("line_count >= 0", name="line_count_nonnegative"),
        vocab_check("kind", SourceUnitKind),
    )

    revision_id: Mapped[str] = mapped_column(_UUID, primary_key=True)
    unit_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    profile_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("profiles.id", ondelete="CASCADE", name="fk_source_units_profile_id"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(Text)
    byte_length: Mapped[int] = mapped_column(Integer)
    source_digest: Mapped[str] = mapped_column(String(64))
    line_starts: Mapped[SourceLineStarts] = mapped_column(JSON)
    line_count: Mapped[int] = mapped_column(Integer)
    enrichment: Mapped[SourceUnitEnrichment | None] = mapped_column(JSON)
