"""Request/response schemas for the profile-scoped persona API (plan 87b T3).

The request models are closed (``extra="forbid"``) so a client cannot smuggle
``scope``/``user_id``/``scope_ref``/``model``/``provider`` into a persona
payload. The server stamps ownership from the bound profile and the admin
gate. Version content is immutable; every save returns the new version.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field, model_serializer


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonaToolRuleIn(_Closed):
    tool_key: str = Field(min_length=1, max_length=200)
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
    priority: int = 0


class PersonaSkillDefaultOut(BaseModel):
    skill_key: str
    skill_version_id: str | None = None
    activation: str
    variables: dict[str, Any] = Field(default_factory=dict)
    priority: int = 0
    available: bool = True
    reason: str | None = None


class PersonaAvatar(_Closed):
    data_url: str


class PersonaTagPayload(TypedDict):
    label: str
    icon: NotRequired[str]
    image_url: NotRequired[str]


class PersonaTag(_Closed):
    label: str
    icon: str | None = None
    image_url: str | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_fields(self, handler: Any) -> PersonaTagPayload:
        data = handler(self)
        return {key: value for key, value in data.items() if value is not None}  # type: ignore[return-value]


class PersonaLocaleIn(_Closed):
    locale: str = Field(min_length=2, max_length=35)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=160)
    language_notes: str = Field(default="", max_length=500)
    prompt_template: str | None = None


class PersonaLocaleOut(BaseModel):
    id: str
    locale: str
    revision: int
    name: str
    description: str = ""
    language_notes: str = ""
    status: str
    source: str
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


class PersonaOut(BaseModel):
    id: str
    key: str
    scope: str
    name: str
    description: str
    icon: str
    accent: str
    avatar: PersonaAvatar | None = None
    tags: list[PersonaTag] = Field(default_factory=list)
    status: str
    copyable: bool
    forked_from_id: str | None = None
    created_at: datetime
    updated_at: datetime
    current_version: PersonaVersionOut | None = None
    latest_version: PersonaVersionOut | None = None


class PersonaDetailOut(PersonaOut):
    versions: list[PersonaVersionOut] = Field(default_factory=list)
    locales: list[PersonaLocaleOut] = Field(default_factory=list)
    tools: list[PersonaToolRuleOut] = Field(default_factory=list)
    skills: list[PersonaSkillDefaultOut] = Field(default_factory=list)


class PersonaDuplicateOut(PersonaDetailOut):
    dropped_tools: list[str] = Field(default_factory=list)


class PersonaCreate(_Closed):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field(default="", max_length=160)
    icon: str = "sparkles"
    accent: str = "neutral"
    avatar: PersonaAvatar | None = None
    tags: list[PersonaTag] = Field(default_factory=list)
    copyable: bool = True
    prompt_template: str = ""
    variables_schema: dict[str, Any] = Field(default_factory=dict)
    template_engine: str | None = None
    response_language: str = "auto"
    language_notes: str = Field(default="", max_length=500)
    generation_config: dict[str, Any] = Field(default_factory=dict)
    tools: list[PersonaToolRuleIn] = Field(default_factory=list)
    skills: list[PersonaSkillDefaultIn] = Field(default_factory=list)
    locales: list[PersonaLocaleIn] = Field(default_factory=list)
    status: str | None = None


class PersonaPatch(_Closed):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=160)
    icon: str | None = None
    accent: str | None = None
    avatar: PersonaAvatar | None = None
    tags: list[PersonaTag] | None = None
    copyable: bool | None = None
    prompt_template: str | None = None
    variables_schema: dict[str, Any] | None = None
    template_engine: str | None = None
    response_language: str | None = None
    language_notes: str | None = Field(default=None, max_length=500)
    generation_config: dict[str, Any] | None = None
    tools: list[PersonaToolRuleIn] | None = None
    skills: list[PersonaSkillDefaultIn] | None = None
    locales: list[PersonaLocaleIn] | None = None


class PersonaDuplicateIn(_Closed):
    name: str | None = Field(default=None, min_length=1, max_length=40)


class PersonaToolsPut(_Closed):
    rules: list[PersonaToolRuleIn] = Field(default_factory=list)


class PersonaSkillsPut(_Closed):
    skills: list[PersonaSkillDefaultIn] = Field(default_factory=list)


class PersonaPreviewIn(_Closed):
    sample: dict[str, Any] = Field(default_factory=dict)
    prompt_template: str | None = None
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


class AdminPersonaPublishIn(_Closed):
    change_note: str = Field(min_length=1, max_length=500)
    confirm_diff_hash: str = Field(min_length=1, max_length=128)


class PersonaDiffOut(BaseModel):
    from_version: int | None = None
    to_version: int
    prompt: str
    tools: dict[str, Any]
    skills: dict[str, Any]
    content_hash: str
    diff_hash: str
