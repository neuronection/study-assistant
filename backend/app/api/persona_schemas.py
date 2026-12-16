"""Request/response schemas for the profile-scoped persona API (plan 87b T3).

The request models are closed (``extra="forbid"``) so a client cannot smuggle
``scope``/``user_id``/``scope_ref``/``model``/``provider`` into a persona
payload. The server stamps ownership from the bound profile and the admin
gate. Version content is immutable; every save returns the new version.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

_LOCALE_PATTERN = r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$"
_LOCALE_PATTERN_RE = re.compile(_LOCALE_PATTERN)
PERSONA_LOCALIZE_MAX_TARGETS = 5


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonaToolRuleIn(_Closed):
    tool_key: str = Field(min_length=1, max_length=128)
    mode: str = "inherit"


class PersonaToolRuleOut(BaseModel):
    tool_key: str
    mode: str
    category: str = "retrieval"
    requires: list[str] = Field(default_factory=list)
    available: bool = True
    selectable: bool = True
    reason: str | None = None


class PersonaSkillDefaultIn(_Closed):
    skill_key: str = Field(min_length=1, max_length=80)
    skill_version_id: str | None = None
    activation: str = "off"
    variables: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=0, ge=0, le=1000)


class PersonaSkillDefaultOut(BaseModel):
    skill_key: str
    skill_version_id: str | None = None
    activation: str
    variables: dict[str, Any] = Field(default_factory=dict)
    priority: int = 0
    available: bool = True
    reason: str | None = None


class PersonaAvatarPayload(TypedDict):
    data_url: NotRequired[str]
    asset_id: NotRequired[str]
    url: NotRequired[str]


class PersonaAvatar(_Closed):
    data_url: str | None = None
    asset_id: str | None = None
    url: str | None = None


class PersonaAvatarOut(BaseModel):
    data_url: str | None = None
    asset_id: str | None = None
    url: str | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_fields(self, handler: Any) -> PersonaAvatarPayload:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}  # type: ignore[return-value]


class PersonaTagPayload(TypedDict):
    label: str
    icon: NotRequired[str]
    image_url: NotRequired[str]
    asset_id: NotRequired[str]
    url: NotRequired[str]


class PersonaTag(_Closed):
    label: str
    icon: str | None = None
    image_url: str | None = None
    asset_id: str | None = None
    url: str | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_fields(self, handler: Any) -> PersonaTagPayload:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}  # type: ignore[return-value]


class PersonaMediaAssetRead(BaseModel):
    asset_id: str
    kind: str
    url: str
    thumb_url: str
    width: int
    height: int
    bytes: int
    content_type: str
    sha256: str


class PersonaLocaleIn(_Closed):
    locale: str = Field(min_length=2, max_length=35, pattern=_LOCALE_PATTERN)
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=120)
    language_notes: str = Field(default="", max_length=500)
    prompt_template: str | None = None
    # `source` accepts only the machine provenance marker; authored/review
    # provenance stays server-controlled (ADR-0087).
    source: str | None = Field(default=None, max_length=32)


class PersonaLocaleOut(BaseModel):
    id: str
    locale: str
    revision: int
    name: str
    description: str = ""
    language_notes: str = ""
    status: str
    source: str
    source_hash: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    stale: bool | None = None
    content_hash: str


class PersonaVersionOut(BaseModel):
    id: str
    version: int
    default_locale: str
    prompt_template: str
    template_engine: str
    variables_schema: dict[str, Any] = Field(default_factory=dict)
    response_language: str
    language_notes: str
    generation_config: dict[str, Any] = Field(default_factory=dict)
    content_hash: str
    published_at: datetime | None = None
    created_at: datetime
    is_current: bool = False


class PersonaDraftOut(BaseModel):
    revision: int
    name: str
    description: str
    icon: str
    accent: str
    avatar: PersonaAvatarOut | None = None
    tags: list[PersonaTag] = Field(default_factory=list)
    copyable: bool
    version_id: str | None = None
    updated_at: datetime | None = None


class PersonaOut(BaseModel):
    id: str
    key: str
    scope: str
    name: str
    description: str
    icon: str
    accent: str
    avatar: PersonaAvatarOut | None = None
    tags: list[PersonaTag] = Field(default_factory=list)
    status: str
    copyable: bool
    forked_from_id: str | None = None
    created_at: datetime
    updated_at: datetime
    current_version: PersonaVersionOut | None = None
    latest_version: PersonaVersionOut | None = None
    draft: PersonaDraftOut | None = None
    is_default: bool | None = None
    inherited_default: bool | None = None
    default_source: str | None = None
    default_locked: bool | None = None


class PersonaDetailOut(PersonaOut):
    versions: list[PersonaVersionOut] = Field(default_factory=list)
    locales: list[PersonaLocaleOut] = Field(default_factory=list)
    tools: list[PersonaToolRuleOut] = Field(default_factory=list)
    skills: list[PersonaSkillDefaultOut] = Field(default_factory=list)


class PersonaDuplicateOut(PersonaDetailOut):
    dropped_tools: list[str] = Field(default_factory=list)


class PersonaCreate(_Closed):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=120)
    icon: str = "sparkles"
    accent: str = "neutral"
    avatar: PersonaAvatar | None = None
    tags: list[PersonaTag] = Field(default_factory=list)
    copyable: bool = True
    prompt_template: str = Field(default="", max_length=8192)
    variables_schema: dict[str, Any] = Field(default_factory=dict)
    template_engine: str | None = None
    response_language: str = "auto"
    default_locale: str | None = Field(
        default=None, min_length=2, max_length=35, pattern=_LOCALE_PATTERN
    )
    language_notes: str = Field(default="", max_length=500)
    generation_config: dict[str, Any] = Field(default_factory=dict)
    tools: list[PersonaToolRuleIn] = Field(default_factory=list)
    skills: list[PersonaSkillDefaultIn] = Field(default_factory=list)
    locales: list[PersonaLocaleIn] = Field(default_factory=list)
    status: str | None = None


class PersonaPatch(_Closed):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=120)
    icon: str | None = None
    accent: str | None = None
    avatar: PersonaAvatar | None = None
    tags: list[PersonaTag] | None = None
    copyable: bool | None = None
    prompt_template: str | None = Field(default=None, max_length=8192)
    variables_schema: dict[str, Any] | None = None
    template_engine: str | None = None
    response_language: str | None = None
    default_locale: str | None = Field(
        default=None, min_length=2, max_length=35, pattern=_LOCALE_PATTERN
    )
    language_notes: str | None = Field(default=None, max_length=500)
    generation_config: dict[str, Any] | None = None
    tools: list[PersonaToolRuleIn] | None = None
    skills: list[PersonaSkillDefaultIn] | None = None
    locales: list[PersonaLocaleIn] | None = None
    expected_revision: int | None = None


class PersonaDuplicateIn(_Closed):
    name: str | None = Field(default=None, min_length=1, max_length=40)


class PersonaToolsPut(_Closed):
    rules: list[PersonaToolRuleIn] = Field(default_factory=list)


class PersonaSkillsPut(_Closed):
    skills: list[PersonaSkillDefaultIn] = Field(default_factory=list)


class PersonaPreviewIn(_Closed):
    sample: dict[str, Any] = Field(default_factory=dict)
    prompt_template: str | None = Field(default=None, max_length=8192)
    variables_schema: dict[str, Any] | None = None
    language_notes: str | None = None
    response_language: str | None = None


class PersonaPreviewOut(BaseModel):
    rendered_persona_layer: str
    token_estimate: int
    unknown_variables: list[str] = Field(default_factory=list)
    error: str | None = None
    fallback: bool = False


class PersonaDefaultOut(BaseModel):
    scope: str
    persona_id: str | None = None
    locked: bool = False
    inherited: bool | None = None


class PersonaDefaultPut(_Closed):
    persona_id: str = Field(min_length=1)


class PersonaDefaultLockPut(_Closed):
    locked: bool


class PersonaToolCatalogEntryOut(BaseModel):
    tool_key: str
    category: str
    requires: list[str] = Field(default_factory=list)
    available: bool
    selectable: bool = True
    always_on: bool = False
    default_enabled: bool = True
    risk_class: str = "read-only"
    reason: str | None = None


class PersonaBootstrapOut(BaseModel):
    enabled: bool
    personas: list[PersonaOut] = Field(default_factory=list)
    default: PersonaOut | None = None
    pinned: PersonaOut | None = None
    tool_catalog: list[PersonaToolCatalogEntryOut] = Field(default_factory=list)
    unavailable_tools: list[PersonaToolCatalogEntryOut] = Field(default_factory=list)
    localize_available: bool = False
    localize_disabled_reason: Literal["disabled", "unassigned"] | None = None


class PersonaLocalizeSourceIn(_Closed):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(max_length=120)
    language_notes: str = Field(max_length=500)


class PersonaLocalizeIn(_Closed):
    source_locale: str = Field(min_length=2, max_length=35, pattern=_LOCALE_PATTERN)
    source: PersonaLocalizeSourceIn
    target_locales: list[str] = Field(min_length=1, max_length=PERSONA_LOCALIZE_MAX_TARGETS)
    phi_attestation: bool | None = None
    persona_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("target_locales")
    @classmethod
    def _validate_target_codes(cls, value: list[str]) -> list[str]:
        for code in value:
            if (
                not isinstance(code, str)
                or len(code) < 2
                or len(code) > 35
                or _LOCALE_PATTERN_RE.match(code) is None
            ):
                raise ValueError("target locales must be valid locale tags")
        return value

    @model_validator(mode="after")
    def _validate_target_set(self) -> PersonaLocalizeIn:
        if len(set(self.target_locales)) != len(self.target_locales):
            raise ValueError("target locales must be distinct")
        if self.source_locale in self.target_locales:
            raise ValueError("target locales must differ from the source locale")
        return self


class PersonaLocalizationPayload(TypedDict):
    locale: str
    name: str
    description: str
    language_notes: str
    source: Literal["machine"]
    warnings: NotRequired[list[str]]


class PersonaLocalizationOut(BaseModel):
    locale: str
    name: str
    description: str
    language_notes: str
    source: Literal["machine"] = "machine"
    warnings: list[str] | None = None

    @model_serializer(mode="wrap")
    def _omit_none(self, handler: Any) -> PersonaLocalizationPayload:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}  # type: ignore[return-value]


class PersonaLocalizeOut(BaseModel):
    localizations: list[PersonaLocalizationOut]


class AdminPersonaPublishIn(_Closed):
    change_note: str = Field(min_length=1, max_length=500)
    confirm_diff_hash: str = Field(min_length=1, max_length=128)
    expected_revision: int | None = None


class PersonaDiffOut(BaseModel):
    from_version: int | None = None
    to_version: int
    prompt: str
    tools: dict[str, Any]
    skills: dict[str, Any]
    identity: dict[str, Any] | None = None
    media: dict[str, Any] | None = None
    locales: dict[str, Any] | None = None
    default_locale: dict[str, Any] | None = None
    content_hash: str
    diff_hash: str
