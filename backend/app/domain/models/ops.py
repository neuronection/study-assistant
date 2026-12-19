from ...core.vocab import (
    ContentLocaleSource as ContentLocaleSource,
)
from ...core.vocab import (
    ContentLocaleStatus as ContentLocaleStatus,
)
from ...core.vocab import (
    GoalUnit as GoalUnit,
)
from ...core.vocab import (
    ItemFlag as ItemFlag,
)
from ...core.vocab import (
    JobStatus as JobStatus,
)
from ...core.vocab import (
    JobType as JobType,
)
from ...core.vocab import (
    PriceSource as PriceSource,
)
from ...core.vocab import (
    ProviderScope as ProviderScope,
)
from ...core.vocab import (
    SkillActivation as SkillActivation,
)
from ...core.vocab import (
    UsageSource as UsageSource,
)
from ..payloads import (
    AiInteractionMetadata,
    DistractorSelection,
    JobPayload,
    JobResult,
    ProviderStatus,
    RunProgressDetail,
    SkillContract,
    SkillParams,
    SkillVariablesSchema,
    StringList,
    TaskParams,
    TrashPayload,
)
from ..schema_contract import vocab_check as vocab_check
from .core import (
    _UUID as _UUID,
)
from .core import (
    JSON as JSON,
)
from .core import (
    Any as Any,
)
from .core import (
    Base as Base,
)
from .core import (
    BigInteger as BigInteger,
)
from .core import (
    Boolean as Boolean,
)
from .core import (
    CheckConstraint as CheckConstraint,
)
from .core import (
    DateTime as DateTime,
)
from .core import (
    Float as Float,
)
from .core import (
    ForeignKey as ForeignKey,
)
from .core import (
    Index as Index,
)
from .core import (
    Integer as Integer,
)
from .core import (
    Mapped as Mapped,
)
from .core import (
    SmallInteger as SmallInteger,
)
from .core import (
    String as String,
)
from .core import (
    Text as Text,
)
from .core import (
    UniqueConstraint as UniqueConstraint,
)
from .core import (
    datetime as datetime,
)
from .core import (
    mapped_column as mapped_column,
)
from .core import (
    new_uuid as new_uuid,
)
from .core import (
    relationship as relationship,
)
from .core import (
    text as text,
)
from .core import (
    utcnow as utcnow,
)

_ACTIVE_JOB_STATUS = "status IN ('queued', 'running')"


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        vocab_check("type", JobType),
        vocab_check("status", JobStatus),
        Index(
            "uq_jobs_idempotency_active",
            "type",
            "idempotency_key",
            unique=True,
            sqlite_where=text(f"idempotency_key IS NOT NULL AND {_ACTIVE_JOB_STATUS}"),
            postgresql_where=text(f"idempotency_key IS NOT NULL AND {_ACTIVE_JOB_STATUS}"),
        ),
        Index(
            "uq_jobs_lock_key_active",
            "lock_key",
            unique=True,
            sqlite_where=text(f"lock_key IS NOT NULL AND {_ACTIVE_JOB_STATUS}"),
            postgresql_where=text(f"lock_key IS NOT NULL AND {_ACTIVE_JOB_STATUS}"),
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    type: Mapped[str] = mapped_column(String(50))
    payload: Mapped[JobPayload | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str | None] = mapped_column(String(120))
    result: Mapped[JobResult | None] = mapped_column(JSON)
    progress_detail: Mapped[RunProgressDetail | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    lock_key: Mapped[str | None] = mapped_column(String(120))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Provider(Base):
    __tablename__ = "providers"
    __table_args__ = (
        vocab_check("scope", ProviderScope),
        CheckConstraint(
            "(scope = 'system' AND user_id IS NULL) OR (scope = 'user' AND user_id IS NOT NULL)",
            name="scope_user_consistent",
        ),
        Index(
            "uq_providers_system_name",
            "name",
            unique=True,
            sqlite_where=text("scope = 'system'"),
            postgresql_where=text("scope = 'system'"),
        ),
        Index(
            "uq_providers_user_name",
            "user_id",
            "name",
            unique=True,
            sqlite_where=text("scope = 'user'"),
            postgresql_where=text("scope = 'user'"),
        ),
        Index("ix_providers_scope_user_id", "scope", "user_id"),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(30))
    base_url: Mapped[str] = mapped_column(String(300))
    keyring_ref: Mapped[str] = mapped_column(String(200))
    scope: Mapped[ProviderScope] = mapped_column(
        String(10), default=ProviderScope.SYSTEM, server_default="system"
    )
    user_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey("users.id", ondelete="CASCADE", name="fk_providers_user_id"),
        nullable=True,
    )
    preset_key: Mapped[str | None] = mapped_column(String(40))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_local: Mapped[bool | None] = mapped_column(Boolean)
    country: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[ProviderStatus | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiModel(Base):
    __tablename__ = "models"
    __table_args__ = (
        Index("uq_models_provider_external", "provider_id", "external_id", unique=True),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    provider_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("providers.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(200))
    label: Mapped[str] = mapped_column(String(200))
    caps: Mapped[StringList] = mapped_column(JSON)
    decision_transport: Mapped[str | None] = mapped_column(String(20))
    ctx_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_effort: Mapped[str | None] = mapped_column(String(20))
    temperature: Mapped[float | None] = mapped_column(Float)
    max_tokens: Mapped[int | None] = mapped_column(Integer)
    # ADR-0039: the OpenAI API surface seam ('responses' | 'completions';
    # NULL/anything else = auto = chat completions). Honored only when the
    # base URL rides OpenAI's own API.
    chat_transport: Mapped[str | None] = mapped_column(String(20))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    missing: Mapped[bool] = mapped_column(Boolean, default=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskAssignment(Base):
    __tablename__ = "task_assignments"

    task: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )
    fallback_model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )
    params: Mapped[TaskParams | None] = mapped_column(JSON)


class DefaultTaskAssignment(Base):
    __tablename__ = "default_task_assignments"

    requires: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )
    # ADR-0037: capability defaults (incl. `decision`) are single-slot —
    # this stays populated only on the decision kind override rows, which
    # are specialist assignments.
    fallback_model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )


class UserTaskAssignment(Base):
    __tablename__ = "user_task_assignments"
    __table_args__ = (CheckConstraint("task <> 'embeddings'", name="task_not_embeddings"),)

    user_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("users.id", ondelete="CASCADE", name="fk_user_task_assignments_user_id"),
        primary_key=True,
    )
    task: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey("models.id", ondelete="SET NULL", name="fk_user_task_assignments_model_id"),
    )
    fallback_model_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey(
            "models.id", ondelete="SET NULL", name="fk_user_task_assignments_fallback_model_id"
        ),
    )


class UserDefaultTaskAssignment(Base):
    __tablename__ = "user_default_task_assignments"
    __table_args__ = (CheckConstraint("requires <> 'embeddings'", name="requires_not_embeddings"),)

    user_id: Mapped[str] = mapped_column(
        _UUID,
        ForeignKey("users.id", ondelete="CASCADE", name="fk_user_default_task_assignments_user_id"),
        primary_key=True,
    )
    requires: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey(
            "models.id", ondelete="SET NULL", name="fk_user_default_task_assignments_model_id"
        ),
    )
    fallback_model_id: Mapped[str | None] = mapped_column(
        _UUID,
        ForeignKey(
            "models.id",
            ondelete="SET NULL",
            name="fk_user_default_task_assignments_fallback_model_id",
        ),
    )


class CourseTaskAssignment(Base):
    __tablename__ = "course_task_assignments"
    __table_args__ = (CheckConstraint("task <> 'embeddings'", name="task_not_embeddings"),)

    course_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    task: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )
    fallback_model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )


class CourseDefaultTaskAssignment(Base):
    __tablename__ = "course_default_task_assignments"
    __table_args__ = (CheckConstraint("requires <> 'embeddings'", name="requires_not_embeddings"),)

    # ADR-0037: capability defaults (global and per-course) are
    # single-slot — no fallback. Only specialist assignments carry one.
    course_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True
    )
    requires: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("models.id", ondelete="SET NULL")
    )


class DeletedItem(Base):
    __tablename__ = "deleted_items"

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), index=True
    )
    entity_type: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    payload: Mapped[TrashPayload] = mapped_column(JSON)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConceptSkillStat(Base):
    __tablename__ = "concept_skill_stats"
    __table_args__ = (
        Index("uq_concept_skill_stats", "profile_id", "concept", "skill", unique=True),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(_UUID, ForeignKey("profiles.id", ondelete="CASCADE"))
    concept: Mapped[str] = mapped_column(String(200))
    concept_id: Mapped[str | None] = mapped_column(_UUID)
    skill: Mapped[str] = mapped_column(String(20))
    n: Mapped[int] = mapped_column(Integer)
    accuracy: Mapped[float] = mapped_column(Float)
    avg_time_ratio: Mapped[float | None] = mapped_column(Float)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    weakness_score: Mapped[float] = mapped_column(Float)


class DailyRollup(Base):
    __tablename__ = "daily_rollups"
    __table_args__ = (Index("uq_daily_rollups", "profile_id", "day", unique=True),)

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(_UUID, ForeignKey("profiles.id", ondelete="CASCADE"))
    day: Mapped[str] = mapped_column(String(10))
    answers_n: Mapped[int] = mapped_column(Integer)
    correct_n: Mapped[int] = mapped_column(Integer)
    cards_reviewed: Mapped[int] = mapped_column(Integer)
    minutes: Mapped[float] = mapped_column(Float)
    study_seconds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    xp: Mapped[int] = mapped_column(Integer)


class ItemStat(Base):
    __tablename__ = "item_stats"
    __table_args__ = (
        Index("uq_item_stats", "question_id", unique=True),
        vocab_check("flag", ItemFlag),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    question_id: Mapped[str] = mapped_column(_UUID, ForeignKey("questions.id", ondelete="CASCADE"))
    n_attempts: Mapped[int] = mapped_column(Integer)
    p_correct: Mapped[float] = mapped_column(Float)
    avg_time_ms: Mapped[float | None] = mapped_column(Float)
    avg_time_ratio: Mapped[float | None] = mapped_column(Float)
    distractor_selection: Mapped[DistractorSelection | None] = mapped_column(JSON)
    flag: Mapped[str] = mapped_column(String(10), default="ok")
    rating: Mapped[float | None] = mapped_column(Float)
    rating_count: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConceptSkillRating(Base):
    __tablename__ = "concept_skill_ratings"
    __table_args__ = (
        Index(
            "uq_concept_skill_ratings",
            "profile_id",
            "concept",
            "skill",
            unique=True,
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    profile_id: Mapped[str] = mapped_column(_UUID, ForeignKey("profiles.id", ondelete="CASCADE"))
    concept: Mapped[str] = mapped_column(String(200))
    skill: Mapped[str] = mapped_column(String(20))
    rating: Mapped[float | None] = mapped_column(Float)
    rating_count: Mapped[int | None] = mapped_column(Integer)


class StudyGoal(Base):
    __tablename__ = "study_goals"
    __table_args__ = (vocab_check("unit", GoalUnit),)

    profile_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("profiles.id", ondelete="CASCADE"), primary_key=True
    )
    answers_per_day: Mapped[int] = mapped_column(Integer, default=20)
    unit: Mapped[str] = mapped_column(String(10), default="answers", server_default="answers")
    minutes_per_day: Mapped[int] = mapped_column(Integer, default=30, server_default="30")


class Skill(Base):
    __tablename__ = "skills"
    __table_args__ = (Index("uq_skills_key", "key", unique=True),)

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    task: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)

    versions: Mapped[list["SkillVersion"]] = relationship(
        back_populates="skill", cascade="all, delete-orphan"
    )


class SkillVersion(Base):
    __tablename__ = "skill_versions"
    __table_args__ = (
        Index(
            "uq_skill_versions",
            "skill_id",
            "scope_type",
            "scope_ref",
            "version",
            unique=True,
        ),
        Index(
            "uq_skill_versions_global",
            "skill_id",
            "scope_type",
            "version",
            unique=True,
            sqlite_where=text("scope_ref IS NULL"),
            postgresql_where=text("scope_ref IS NULL"),
        ),
        vocab_check("activation", SkillActivation),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    skill_id: Mapped[str] = mapped_column(_UUID, ForeignKey("skills.id", ondelete="CASCADE"))
    scope_type: Mapped[str] = mapped_column(String(20))
    scope_ref: Mapped[str | None] = mapped_column(_UUID)
    version: Mapped[int] = mapped_column(Integer)
    system_template: Mapped[str] = mapped_column(Text)
    user_template: Mapped[str] = mapped_column(Text)
    params: Mapped[SkillParams | None] = mapped_column(JSON)
    contract: Mapped[SkillContract | None] = mapped_column(JSON)
    # Persona/skill contract extension (plan 87b §5.3). Defaults preserve the
    # non-chat resolution behavior for every pre-existing version.
    default_locale: Mapped[str] = mapped_column(
        String(20), default="en", server_default="en", nullable=False
    )
    activation: Mapped[str] = mapped_column(
        String(10), default=SkillActivation.OFF, server_default="off", nullable=False
    )
    tool_keys: Mapped[StringList] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    variables_schema: Mapped[SkillVariablesSchema] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    risk_class: Mapped[str] = mapped_column(
        String(20), default="read-only", server_default="read-only", nullable=False
    )
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    skill: Mapped[Skill] = relationship(back_populates="versions")
    locales: Mapped[list["SkillVersionLocale"]] = relationship(
        back_populates="version", cascade="all, delete-orphan"
    )


class SkillVersionLocale(Base):
    """Immutable localized skill metadata; v1 writes name/description only."""

    __tablename__ = "skill_version_locales"
    __table_args__ = (
        UniqueConstraint(
            "version_id",
            "locale",
            "revision",
            name="uq_skill_version_locales_version_locale_revision",
        ),
        Index("ix_skill_version_locales_version_locale", "version_id", "locale"),
        CheckConstraint("revision >= 1", name="revision_positive"),
        vocab_check("status", ContentLocaleStatus),
        vocab_check("source", ContentLocaleSource),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    version_id: Mapped[str] = mapped_column(
        _UUID, ForeignKey("skill_versions.id", ondelete="CASCADE")
    )
    locale: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(
        String(160), default="", server_default="", nullable=False
    )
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

    version: Mapped[SkillVersion] = relationship(back_populates="locales")


class AiInteraction(Base):
    __tablename__ = "ai_interactions"
    __table_args__ = (
        Index("ix_ai_interactions_context", "context_type", "context_id"),
        Index("ix_ai_interactions_task", "task"),
        CheckConstraint(
            "usage_source IN ('provider', 'estimated', 'partial', 'unknown')",
            name="usage_source_allowed",
        ),
        CheckConstraint(
            "price_source IN ('user', 'builtin', 'local', 'unknown')",
            name="price_source_allowed",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    context_type: Mapped[str] = mapped_column(String(30))
    context_id: Mapped[str | None] = mapped_column(_UUID)
    direction: Mapped[str | None] = mapped_column(Text)
    task: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(200))
    model_external_id: Mapped[str | None] = mapped_column(String(200))
    provider_key: Mapped[str | None] = mapped_column(String(40))
    skill_version_id: Mapped[str | None] = mapped_column(_UUID)
    # Persona attribution (plan 87b §5.2). Deliberately no FKs: the
    # operational ledger outlives persona rows; ids are plain columns.
    persona_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    persona_version_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    persona_locale: Mapped[str | None] = mapped_column(String(20), nullable=True)
    persona_locale_id: Mapped[str | None] = mapped_column(_UUID, nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    skill_version_ids: Mapped[StringList | None] = mapped_column(JSON, nullable=True)
    bound_tool_keys: Mapped[StringList | None] = mapped_column(JSON, nullable=True)
    tool_policy_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fallback_from: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fallback_to: Mapped[str | None] = mapped_column(String(40), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_micros: Mapped[int | None] = mapped_column(BigInteger)
    usage_source: Mapped[str] = mapped_column(
        String(20), default=UsageSource.UNKNOWN.value, server_default="unknown"
    )
    estimate_method: Mapped[str | None] = mapped_column(String(40))
    price_source: Mapped[str] = mapped_column(
        String(20), default=PriceSource.UNKNOWN.value, server_default="unknown"
    )
    price_version: Mapped[str | None] = mapped_column(String(120))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    # The mapped attribute cannot be named ``metadata`` (SQLAlchemy reserves
    # it); the schema-contract payload wall resolves the DB column to this
    # attribute.
    metadata_json: Mapped[AiInteractionMetadata] = mapped_column(
        "metadata",
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    metadata_schema_version: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default="1"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AiPriceOverride(Base):
    """Owner-maintained price override (plan 58; admin/deployment scope)."""

    __tablename__ = "ai_price_overrides"
    __table_args__ = (
        UniqueConstraint(
            "provider_key",
            "provider_ref",
            "model",
            "match",
            name="uq_ai_price_overrides_scope",
        ),
        CheckConstraint("match IN ('exact', 'prefix')", name="match_allowed"),
        CheckConstraint(
            "metering IN ('tokens', 'input_only', 'output_only')",
            name="metering_allowed",
        ),
    )

    id: Mapped[str] = mapped_column(_UUID, primary_key=True, default=new_uuid)
    provider_key: Mapped[str | None] = mapped_column(String(40))
    provider_ref: Mapped[str | None] = mapped_column(
        _UUID, ForeignKey("providers.id", ondelete="CASCADE")
    )
    model: Mapped[str] = mapped_column(String(200))
    match: Mapped[str] = mapped_column(String(10), default="exact", server_default="exact")
    input_micros_per_million: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    output_micros_per_million: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default="0"
    )
    metering: Mapped[str] = mapped_column(String(20), default="tokens", server_default="tokens")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
