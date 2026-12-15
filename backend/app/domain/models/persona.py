"""Scoped, versioned AI personas (plan 87b, ADR-0083).

A persona is a behavior preset, never a replacement system prompt: the
product base prompt stays code-owned and a persona is an additive overlay.
Identity rows are scoped ``system`` (instance) or ``user`` (the active study
profile via ``scope_ref → profiles.id``); content lives in immutable
``ai_persona_versions`` rows. Deleting a profile or user cascades the private
rows, while old conversations survive because the chat attribution FKs are
``SET NULL``.

Retention/erasure: persona rows are ``record`` lifecycle — erased with the
owning profile/user (CASCADE) or tombstoned by ``deleted_at`` until the
subject is erased. No prompt text is written to audit rows.
"""

from sqlalchemy.dialects.postgresql import JSONB

from ...core.vocab import (
    ContentLocaleSource,
    ContentLocaleStatus,
    PersonaMediaKind,
    PersonaScope,
    PersonaStatus,
    PersonaTemplateEngine,
    PersonaToolMode,
    SkillActivation,
)
from ..payloads import (
    PersonaAvatarDict,
    PersonaGenerationConfig,
    PersonaSkillVariables,
    PersonaTagList,
    PersonaVariablesSchema,
)
from ..schema_contract import vocab_check
from .core import (
    _UUID,
    JSON,
    Base,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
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
from .core import (
    false as false,
)
from .core import (
    true as true,
)

_JSON = JSON().with_variant(JSONB(), "postgresql")

_SYSTEM_ROW = "scope = 'system' AND deleted_at IS NULL"
_USER_ROW = "scope = 'user' AND deleted_at IS NULL"


class AiPersona(Base):
    """One scoped persona identity; the content lives in immutable versions."""

    __tablename__ = "ai_personas"
    __table_args__ = (
        Index(
            "uq_ai_personas_system_key",
            "key",
            unique=True,
            sqlite_where=text(_SYSTEM_ROW),
            postgresql_where=text(_SYSTEM_ROW),
        ),
        Index(
            "uq_ai_personas_system_name",
            "name_normalized",
            unique=True,
            sqlite_where=text(_SYSTEM_ROW),
            postgresql_where=text(_SYSTEM_ROW),
        ),
        Index(
            "uq_ai_personas_user_key",
            "user_id",
            "scope_ref",
            "key",
            unique=True,
            sqlite_where=text(_USER_ROW),
            postgresql_where=text(_USER_ROW),
        ),
        Index(
            "uq_ai_personas_user_name",
            "user_id",
            "scope_ref",
            "name_normalized",
            unique=True,
            sqlite_where=text(_USER_ROW),
            postgresql_where=text(_USER_ROW),
        ),
        Index(
            "uq_ai_personas_seed_key",
            "seed_key",
            unique=True,
            sqlite_where=text("seed_key IS NOT NULL"),
            postgresql_where=text("seed_key IS NOT NULL"),
        ),
        Index("ix_ai_personas_user_status", "user_id", "scope_ref", "status"),
        Index("ix_ai_personas_scope_status", "scope", "status"),
        vocab_check("scope", PersonaScope),
        vocab_check("status", PersonaStatus),
        CheckConstraint(
            "(scope = 'system' AND user_id IS NULL AND scope_ref IS NULL) OR "
            "(scope = 'user' AND user_id IS NOT NULL AND scope_ref IS NOT NULL)",
            name="scope_owner_consistent",
        ),
        CheckConstraint("key <> '' AND name_normalized <> ''", name="key_nonempty"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    key: Mapped[str] = mapped_column(String(80))
    seed_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    scope: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    # Study-local profile binding (S1): user personas are private to one
    # workspace profile, not shared across a user's profiles.
    scope_ref: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(40))
    name_normalized: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(
        String(120), default="", server_default="", nullable=False
    )
    icon: Mapped[str] = mapped_column(
        String(40), default="sparkles", server_default="sparkles", nullable=False
    )
    accent: Mapped[str] = mapped_column(
        String(20), default="neutral", server_default="neutral", nullable=False
    )
    avatar: Mapped[PersonaAvatarDict | None] = mapped_column(_JSON, nullable=True)
    tags: Mapped[PersonaTagList] = mapped_column(
        _JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(12), default=PersonaStatus.PUBLISHED, server_default="published", nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Plain UUID, app-enforced publish pointer; a circular FK would make the
    # create/version insert order unmanageable.
    current_version_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    forked_from_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("ai_personas.id", ondelete="SET NULL"), nullable=True
    )
    copyable: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AiPersonaVersion(Base):
    """Immutable persona content; publishing moves ``AiPersona.current_version_id``."""

    __tablename__ = "ai_persona_versions"
    __table_args__ = (
        UniqueConstraint("persona_id", "version", name="uq_ai_persona_versions_persona_version"),
        CheckConstraint("version >= 1", name="version_positive"),
        vocab_check("template_engine", PersonaTemplateEngine),
        CheckConstraint(
            "response_language = 'auto' OR length(response_language) BETWEEN 2 AND 35",
            name="response_language_valid",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    persona_id: Mapped[str] = mapped_column(_UUID, ForeignKey("ai_personas.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    default_locale: Mapped[str] = mapped_column(
        String(35), default="en", server_default="en", nullable=False
    )
    prompt_template: Mapped[str] = mapped_column(
        Text, default="", server_default="", nullable=False
    )
    template_engine: Mapped[str] = mapped_column(
        String(20),
        default=PersonaTemplateEngine.RESTRICTED,
        server_default="restricted",
        nullable=False,
    )
    variables_schema: Mapped[PersonaVariablesSchema] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    response_language: Mapped[str] = mapped_column(
        String(35), default="auto", server_default="auto", nullable=False
    )
    language_notes: Mapped[str] = mapped_column(
        String(500), default="", server_default="", nullable=False
    )
    # Bounded server JSON Schema; stored/validated only in v1 (S5) — never a
    # provider/model/secret back door.
    generation_config: Mapped[PersonaGenerationConfig] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiPersonaLocale(Base):
    """Immutable locale metadata variant; v1 localizes name/description/notes only."""

    __tablename__ = "ai_persona_locales"
    __table_args__ = (
        UniqueConstraint(
            "version_id",
            "locale",
            "revision",
            name="uq_ai_persona_locales_version_locale_revision",
        ),
        Index("ix_ai_persona_locales_version_locale", "version_id", "locale"),
        CheckConstraint("revision >= 1", name="revision_positive"),
        vocab_check("status", ContentLocaleStatus),
        vocab_check("source", ContentLocaleSource),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    version_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("ai_persona_versions.id", ondelete="CASCADE")
    )
    locale: Mapped[str] = mapped_column(String(35))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    name: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(
        String(120), default="", server_default="", nullable=False
    )
    language_notes: Mapped[str] = mapped_column(
        String(500), default="", server_default="", nullable=False
    )
    # Reserved for a later locale-prompt deliverable; a non-null value is
    # rejected at the API boundary in v1, never a user-authored prompt store.
    prompt_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(12),
        default=ContentLocaleStatus.PUBLISHED,
        server_default="published",
        nullable=False,
    )
    source: Mapped[str] = mapped_column(
        String(10), default=ContentLocaleSource.AUTHORED, server_default="authored", nullable=False
    )
    source_hash: Mapped[str] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))


class AiPersonaToolRule(Base):
    """A persona's tool intent; the runtime intersection remains the authority."""

    __tablename__ = "ai_persona_tool_rules"
    __table_args__ = (
        UniqueConstraint("version_id", "tool_key", name="uq_ai_persona_tool_rules_version_tool"),
        vocab_check("mode", PersonaToolMode),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    version_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("ai_persona_versions.id", ondelete="CASCADE")
    )
    tool_key: Mapped[str] = mapped_column(String(200))
    mode: Mapped[str] = mapped_column(
        String(10), default=PersonaToolMode.INHERIT, server_default="inherit", nullable=False
    )


class AiPersonaSkillDefault(Base):
    """A persona's default skill set; references the existing skill store only."""

    __tablename__ = "ai_persona_skill_defaults"
    __table_args__ = (
        UniqueConstraint(
            "version_id", "skill_key", name="uq_ai_persona_skill_defaults_version_skill"
        ),
        Index(
            "ix_ai_persona_skill_defaults_version_priority",
            "version_id",
            "priority",
        ),
        vocab_check("activation", SkillActivation),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    version_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("ai_persona_versions.id", ondelete="CASCADE")
    )
    skill_key: Mapped[str] = mapped_column(String(80))
    # SET NULL keeps a persona usable after a pinned skill version is removed;
    # the resolver then falls back to the current published version.
    skill_version_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("skill_versions.id", ondelete="SET NULL"), nullable=True
    )
    activation: Mapped[str] = mapped_column(
        String(10), default=SkillActivation.OFF, server_default="off", nullable=False
    )
    variables: Mapped[PersonaSkillVariables] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)


class AiPersonaDefault(Base):
    """One default persona per profile, or one instance-wide system default."""

    __tablename__ = "ai_persona_defaults"
    __table_args__ = (
        Index(
            "uq_ai_persona_defaults_user",
            "user_id",
            "scope_ref",
            unique=True,
            sqlite_where=text("scope = 'user'"),
            postgresql_where=text("scope = 'user'"),
        ),
        Index(
            "uq_ai_persona_defaults_system",
            "scope",
            unique=True,
            sqlite_where=text("scope = 'system'"),
            postgresql_where=text("scope = 'system'"),
        ),
        vocab_check("scope", PersonaScope),
        CheckConstraint(
            "(scope = 'system' AND user_id IS NULL AND scope_ref IS NULL) OR "
            "(scope = 'user' AND user_id IS NOT NULL AND scope_ref IS NOT NULL)",
            name="scope_owner_consistent",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    scope: Mapped[str] = mapped_column(String(10))
    user_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    scope_ref: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), nullable=True
    )
    persona_id: Mapped[str] = mapped_column(_UUID, ForeignKey("ai_personas.id", ondelete="CASCADE"))
    locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiPersonaMediaAsset(Base):
    """Content-addressed uploaded persona image with a bounded thumbnail.

    ``asset_id`` is the SHA-256 of the canonical re-encoded bytes and identifies
    the asset in the contract media path; rows are owner-scoped so a foreign
    user's asset is indistinguishable from a missing one. The blob columns are
    RESTRICT foreign keys into the shared blob store, so reclaiming one row
    never deletes bytes another row or reference still needs.
    """

    __tablename__ = "ai_persona_media_assets"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "asset_id",
            "kind",
            name="uq_ai_persona_media_assets_owner_asset_kind",
        ),
        Index("ix_ai_persona_media_assets_asset_id", "asset_id"),
        Index("ix_ai_persona_media_assets_owner_user_id", "owner_user_id"),
        vocab_check("kind", PersonaMediaKind),
        CheckConstraint(
            "width > 0 AND height > 0 AND thumb_width > 0 AND thumb_height > 0 AND bytes > 0",
            name="media_dimensions_positive",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    asset_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    owner_user_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    owner_profile_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="SET NULL"), nullable=True
    )
    blob_sha: Mapped[str] = mapped_column(
        String(64), ForeignKey("blobs.sha256", ondelete="RESTRICT"), nullable=False
    )
    thumb_blob_sha: Mapped[str] = mapped_column(
        String(64), ForeignKey("blobs.sha256", ondelete="RESTRICT"), nullable=False
    )
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    thumb_width: Mapped[int] = mapped_column(Integer, nullable=False)
    thumb_height: Mapped[int] = mapped_column(Integer, nullable=False)
    bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiPersonaDraft(Base):
    """Per-persona draft staging identity/media and a working version pointer.

    Published persona identity columns and the current published version stay
    untouched until the atomic publish promotes this row and clears it. Scope
    is inherited from ``persona_id -> ai_personas`` (no independent owner).
    """

    __tablename__ = "ai_persona_drafts"
    __table_args__ = (
        UniqueConstraint("persona_id", name="uq_ai_persona_drafts_persona_id"),
        CheckConstraint("revision >= 1", name="revision_positive"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    persona_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("ai_personas.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    name: Mapped[str] = mapped_column(String(40))
    name_normalized: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(
        String(120), default="", server_default="", nullable=False
    )
    icon: Mapped[str] = mapped_column(
        String(40), default="sparkles", server_default="sparkles", nullable=False
    )
    accent: Mapped[str] = mapped_column(
        String(20), default="neutral", server_default="neutral", nullable=False
    )
    avatar: Mapped[PersonaAvatarDict | None] = mapped_column(_JSON, nullable=True)
    tags: Mapped[PersonaTagList] = mapped_column(
        _JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    copyable: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    version_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("ai_persona_versions.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


__all__ = [
    "AiPersona",
    "AiPersonaDefault",
    "AiPersonaDraft",
    "AiPersonaLocale",
    "AiPersonaMediaAsset",
    "AiPersonaSkillDefault",
    "AiPersonaToolRule",
    "AiPersonaVersion",
]
