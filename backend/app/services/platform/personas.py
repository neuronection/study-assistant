"""Persona resolution, composition, tool policy and audit (plan 87b T2).

A persona is an additive behavior overlay: the base/task prompt stays
code-owned, and a persona can only *narrow* the chat tool catalog. This module
owns the read path (resolution, locale fallback, render, composition, policy
hash) and the audit rows; the API and turn wiring live in T3.

The tool-policy formula is the vendored family resolver (``ai/personas/
policy.py``) driven by study's catalog metadata. The returned ``bound`` set is
the single authority for the native binder and both executor paths; a
persona rule can never add a tool the runtime did not entitle.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...ai.language import LanguageSelection, effective_selection
from ...ai.languages import normalise_language_tag
from ...ai.mcp_resources import RESOURCE_TOOLS, build_resource_tool_doc
from ...ai.personas import policy as persona_policy
from ...ai.personas import render as persona_render
from ...ai.tools import (
    CHAT_TOOL_CATALOG,
    CHAT_TOOL_DOC,
    CHAT_TOOL_METADATA,
    QUIZ_TOOL,
    QUIZ_TOOL_DOC,
    build_tool_doc,
)
from ...ai.types import Message
from ...core.vocab import (
    ContentLocaleStatus,
    LanguagePolicy,
    PersonaScope,
    PersonaStatus,
    SkillActivation,
)
from ...domain.models import (
    AiPersona,
    AiPersonaDefault,
    AiPersonaLocale,
    AiPersonaSkillDefault,
    AiPersonaToolRule,
    AiPersonaVersion,
    AuditEvent,
    ChatSession,
    Course,
    CourseType,
    InstanceSetting,
    SkillVersion,
    User,
    utcnow,
)
from .skills import SkillsError, SkillService

PERSONAS_FLAG_KEY: Final = "ai.personas_enabled"
BUILTIN_DEFAULT_KEY: Final = "study-tutor"

#: Prompt/version seams. A proper-subset tool surface is generated text, so
#: the doc version is part of the prompt hash and an explicit re-bless point.
FULL_TOOL_DOC_VERSION: Final = "chat-tools-full-v1"
PERSONA_TOOL_SUBSET_DOC_VERSION: Final = "persona-tool-subset-v1"
PROMPT_HASH_FORMAT: Final = "persona-prompt-v1"
POLICY_HASH_FORMAT: Final = "persona-tool-policy-v1"

PERSONA_SELECT_ACTION: Final = "persona.select"
PERSONA_FALLBACK_ACTION: Final = "persona.fallback"
PERSONA_TOOL_DENIED_ACTION: Final = "persona.tool_denied"

#: Study projection of the family variable allowlist (plan 87b §8.2).
#: ``conversation.title`` and ``page.route`` are deliberately absent: a
#: session title or a route can carry personal data (security review).
#: The stored ``variables_schema`` can only narrow this list, never widen it.
PERSONA_VARIABLE_ALLOWLIST: Final[tuple[str, ...]] = (
    "now",
    "today",
    "time",
    "timezone",
    "day_of_week",
    "locale",
    "ui_locale",
    "user.display_name",
    "user.first_name",
    "product.name",
    "product.version",
    "response_language",
    "course.name",
    "course.type",
)

#: Engine assignment is server-only. Study v1 has no engineer seed that uses
#: the sandbox seam, and no request path may select it.
RESTRICTED_ENGINE: Final = "restricted"
SEED_ENGINE: Final = "jinja_sandboxed"
ASSIGNABLE_ENGINES: Final[frozenset[str]] = frozenset({RESTRICTED_ENGINE, SEED_ENGINE})

RESOURCE_TOOL_METADATA: Final[dict[str, dict[str, Any]]] = {
    tool["keyword"]: {"category": "retrieval", "requires": ("course_context",)}
    for tool in RESOURCE_TOOLS
}

_PERSONA_ACTIVE_STATUSES: Final[frozenset[str]] = frozenset(
    {PersonaStatus.PUBLISHED.value, PersonaStatus.ARCHIVED.value}
)
_PERSONA_DEFAULT_STATUSES: Final[frozenset[str]] = frozenset({PersonaStatus.PUBLISHED.value})


class PersonaError(ValueError):
    """A persona request is outside the contract, with a typed code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PersonaUnavailable(PersonaError):
    """A pinned persona is deleted/tombstoned; the turn must block (409)."""

    def __init__(self) -> None:
        super().__init__("persona_unavailable", "persona is unavailable")


@dataclass(frozen=True)
class ToolRuntime:
    """Per-turn availability inputs supplied by the chat turn (T3)."""

    has_course: bool = False
    has_registry: bool = False
    has_search: bool = False
    has_discovery: bool = False
    quizme: bool = False


@dataclass(frozen=True)
class ToolRegistryEntry:
    tool_key: str
    category: str
    requires: tuple[str, ...]
    available: bool
    internal: bool = False
    persona_selectable: bool = True
    always_on: bool = False
    default_enabled: bool = True
    risk_class: str = "read-only"

    def policy_dict(self) -> dict[str, Any]:
        return {
            "tool_key": self.tool_key,
            "category": self.category,
            "internal": self.internal,
            "persona_selectable": self.persona_selectable,
            "always_on": self.always_on,
            "requires_deferred": False,
            "default_enabled": self.default_enabled,
            "risk_class": self.risk_class,
            "requires": list(self.requires),
            "available": self.available,
        }


@dataclass(frozen=True)
class ToolPolicyResult:
    bound: frozenset[str]
    dropped: tuple[tuple[str, str], ...]
    warnings: tuple[str, ...]
    registry: tuple[ToolRegistryEntry, ...]
    entitlement: frozenset[str]
    policy_hash: str


@dataclass(frozen=True)
class ToolSurface:
    tool_doc: str
    resource_doc: str
    subset: bool
    doc_version: str


@dataclass(frozen=True)
class OverlayResult:
    text: str
    used_fallback: bool = False
    error: str | None = None
    fallback_from: str | None = None
    fallback_to: str | None = None


@dataclass(frozen=True)
class PersonaSnapshot:
    """One resolved turn persona; immutable for the whole turn."""

    enabled: bool
    persona_id: str | None
    version_id: str | None
    version: int | None
    scope: str | None
    key: str | None
    name: str
    description: str
    icon: str
    accent: str
    status: str | None
    locale: str | None
    locale_id: str | None
    prompt_template: str
    template_engine: str
    variables_schema: dict[str, Any]
    language_notes: str
    response_language: str | None
    content_hash: str | None
    bound_tool_keys: frozenset[str]
    dropped_tools: tuple[tuple[str, str], ...]
    warnings: tuple[str, ...]
    tool_policy_hash: str
    fallback_from: str | None
    fallback_to: str | None
    variable_snapshot: dict[str, Any]
    fallback_template: str | None = field(default=None, repr=False)

    @property
    def tool_doc_version(self) -> str:
        catalog_names = frozenset(str(tool["name"]) for tool in CHAT_TOOL_CATALOG)
        resource_names = frozenset(str(tool["keyword"]) for tool in RESOURCE_TOOLS)
        if catalog_names <= self.bound_tool_keys and resource_names <= self.bound_tool_keys:
            return FULL_TOOL_DOC_VERSION
        return PERSONA_TOOL_SUBSET_DOC_VERSION


# ---------------------------------------------------------------------------
# Flag
# ---------------------------------------------------------------------------


def personas_enabled(db: Session) -> bool:
    """Read `ai.personas_enabled` from the instance settings (default off)."""
    row = db.get(InstanceSetting, PERSONAS_FLAG_KEY)
    if row is None:
        return False
    return str(row.value).strip().lower() in {"1", "true", "on", "yes"}


# ---------------------------------------------------------------------------
# Registry and tool policy
# ---------------------------------------------------------------------------


def _requirement_met(requirement: str, runtime: ToolRuntime) -> bool:
    if requirement == "course_context":
        return runtime.has_course or runtime.has_registry
    if requirement == "search_provider":
        return runtime.has_search
    if requirement == "discovery_provider":
        return runtime.has_discovery
    if requirement == "quizme":
        return runtime.quizme
    return False


def runtime_entitlement(runtime: ToolRuntime) -> frozenset[str]:
    """The runtime ceiling: catalog tools this session can actually use."""
    return frozenset(entry.tool_key for entry in tool_registry(runtime) if entry.available)


def tool_registry(runtime: ToolRuntime) -> tuple[ToolRegistryEntry, ...]:
    entries: list[ToolRegistryEntry] = []
    chat_requires = {
        name: tuple(metadata.get("requires", ()))
        for name, metadata in CHAT_TOOL_METADATA.items()
    }
    chat_categories = {
        name: str(metadata.get("category", "retrieval"))
        for name, metadata in CHAT_TOOL_METADATA.items()
    }
    for tool in CHAT_TOOL_CATALOG:
        name = str(tool["name"])
        requires = chat_requires.get(name, ())
        entries.append(
            ToolRegistryEntry(
                tool_key=name,
                category=chat_categories.get(name, "retrieval"),
                requires=requires,
                available=all(_requirement_met(item, runtime) for item in requires),
            )
        )
    quiz_requires = tuple(CHAT_TOOL_METADATA["QUIZ"]["requires"])
    entries.append(
        ToolRegistryEntry(
            tool_key=str(QUIZ_TOOL["name"]),
            category=str(CHAT_TOOL_METADATA["QUIZ"]["category"]),
            requires=quiz_requires,
            available=all(_requirement_met(item, runtime) for item in quiz_requires),
        )
    )
    for tool in RESOURCE_TOOLS:
        name = str(tool["keyword"])
        requires = tuple(RESOURCE_TOOL_METADATA[name]["requires"])
        entries.append(
            ToolRegistryEntry(
                tool_key=name,
                category=str(RESOURCE_TOOL_METADATA[name]["category"]),
                requires=requires,
                available=all(_requirement_met(item, runtime) for item in requires),
            )
        )
    return tuple(entries)


def _rule_payload(rules: Sequence[AiPersonaToolRule]) -> list[dict[str, str]]:
    return sorted(
        (
            {"tool_key": rule.tool_key, "mode": rule.mode}
            for rule in rules
        ),
        key=lambda payload: payload["tool_key"],
    )


def _policy_hash(
    registry: Sequence[ToolRegistryEntry],
    entitlement: frozenset[str],
    rules: Sequence[dict[str, str]],
    bound: frozenset[str],
    warnings: Sequence[str],
) -> str:
    payload = {
        "format": POLICY_HASH_FORMAT,
        "registry": [
            {
                "tool_key": entry.tool_key,
                "available": entry.available,
                "default_enabled": entry.default_enabled,
            }
            for entry in registry
        ],
        "entitlement": sorted(entitlement),
        "rules": list(rules),
        "bound": sorted(bound),
        "warnings": list(warnings),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def resolve_tool_policy(
    runtime: ToolRuntime,
    rules: Sequence[AiPersonaToolRule],
) -> ToolPolicyResult:
    """Intersect the study catalog with the runtime and the persona rules."""
    registry = tool_registry(runtime)
    entitlement = frozenset(entry.tool_key for entry in registry if entry.available)
    rule_payload = _rule_payload(rules)
    document: dict[str, Any] = {
        "schema_version": 1,
        "kind": "tool-policy",
        "registry": [entry.policy_dict() for entry in registry],
        "entitlement": {"granted": sorted(entitlement)},
        "scope_policies": [],
        "persona": {"tool_rules": rule_payload},
        "disabled_infrastructure": [],
        "deferred_tools": False,
    }
    try:
        result = persona_policy.resolve(document)
    except persona_policy.PolicyError as error:
        raise PersonaError("tool_policy_invalid", str(error)) from error
    bound = frozenset(cast(list[str], result["bound"]))
    dropped = tuple(
        sorted(
            (
                (cast(str, entry["tool_key"]), cast(str, entry["reason"]))
                for entry in cast(list[dict[str, Any]], result["dropped"])
            ),
            key=lambda item: item[0],
        )
    )
    warnings = tuple(cast(list[str], result["warnings"]))
    policy_hash = _policy_hash(registry, entitlement, rule_payload, bound, warnings)
    return ToolPolicyResult(
        bound=bound,
        dropped=dropped,
        warnings=warnings,
        registry=registry,
        entitlement=entitlement,
        policy_hash=policy_hash,
    )


def system_default_locked(db: Session) -> bool:
    row = db.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == PersonaScope.SYSTEM.value)
    ).first()
    return bool(row.locked) if row is not None else False


def ensure_user_default_change_allowed(db: Session) -> None:
    if system_default_locked(db):
        raise PersonaError(
            "default_locked",
            "the system default is locked by an administrator",
        )


def check_persona_tool_escalation(
    tool_keys: Sequence[str],
    runtime: ToolRuntime,
) -> None:
    """Reject a save that names a tool outside the caller-visible catalog."""
    names = {entry.tool_key for entry in tool_registry(runtime)}
    for key in tool_keys:
        if key not in names:
            raise PersonaError("tool_unavailable", f"tool '{key}' is not available")


def check_skill_activation(activation: str, *, task_skill: bool = False) -> None:
    """Study accepts `always|off` only (S4); the task skill cannot be off."""
    if activation not in {SkillActivation.ALWAYS.value, SkillActivation.OFF.value}:
        raise PersonaError(
            "activation_unsupported",
            "study supports only always|off skill activation",
        )
    if task_skill and activation == SkillActivation.OFF.value:
        raise PersonaError("task_skill_protected", "the task skill cannot be disabled")


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------


def compose_system_base(
    base: str,
    *,
    overlay: str = "",
    always_skill_texts: Sequence[str] = (),
) -> str:
    """The first system message body before the tool/widget docs.

    With no persona the result is the task/base prompt byte-identically: an
    empty overlay and no always-skills add nothing.
    """
    parts = [base]
    if overlay.strip():
        parts.append(overlay)
    parts.extend(text for text in always_skill_texts if text.strip())
    return "\n\n".join(parts)


def tool_surface(bound_tool_keys: frozenset[str] | None = None) -> ToolSurface:
    """Tool docs for the bound set; the full set keeps today's exact text."""
    if bound_tool_keys is None:
        return ToolSurface(
            tool_doc=CHAT_TOOL_DOC,
            resource_doc=build_resource_tool_doc(),
            subset=False,
            doc_version=FULL_TOOL_DOC_VERSION,
        )
    catalog_names = frozenset(str(tool["name"]) for tool in CHAT_TOOL_CATALOG)
    resource_names = frozenset(str(tool["keyword"]) for tool in RESOURCE_TOOLS)
    if catalog_names <= bound_tool_keys and resource_names <= bound_tool_keys:
        return ToolSurface(
            tool_doc=CHAT_TOOL_DOC,
            resource_doc=build_resource_tool_doc(),
            subset=False,
            doc_version=FULL_TOOL_DOC_VERSION,
        )
    filtered = [tool for tool in CHAT_TOOL_CATALOG if str(tool["name"]) in bound_tool_keys]
    return ToolSurface(
        tool_doc=build_tool_doc(filtered),
        resource_doc=build_resource_tool_doc(bound_tool_keys),
        subset=True,
        doc_version=PERSONA_TOOL_SUBSET_DOC_VERSION,
    )


def quiz_doc_for(
    bound_tool_keys: frozenset[str] | None,
    *,
    quizme: bool,
) -> str:
    if not quizme:
        return ""
    if bound_tool_keys is not None and str(QUIZ_TOOL["name"]) not in bound_tool_keys:
        return ""
    return QUIZ_TOOL_DOC


# ---------------------------------------------------------------------------
# Rendering and language
# ---------------------------------------------------------------------------


def assign_template_engine(requested: str | None, *, seed: bool = False) -> str:
    """Server-assigned engine: a request can only ever get ``restricted``.

    ``jinja_sandboxed`` is reserved for immutable engineer seed rows and is
    not reachable from create/update/import/duplicate/restore.
    """
    if requested is None or requested == RESTRICTED_ENGINE:
        return RESTRICTED_ENGINE
    if requested == SEED_ENGINE and seed:
        return SEED_ENGINE
    if requested not in ASSIGNABLE_ENGINES:
        raise PersonaError("engine_invalid", f"unknown template engine '{requested}'")
    raise PersonaError(
        "engine_not_assignable",
        "template_engine is server-assigned; only engineer seeds may use the sandbox",
    )


def validate_persona_variables_schema(variables_schema: dict[str, Any] | None) -> dict[str, Any]:
    """Reject a schema key outside the code-owned allowlist (never widen)."""
    if variables_schema is None:
        return {}
    if not isinstance(variables_schema, dict):
        raise PersonaError("invalid_variables_schema", "variables_schema must be an object")
    for key in variables_schema:
        if not isinstance(key, str) or key not in PERSONA_VARIABLE_ALLOWLIST:
            raise PersonaError(
                "unknown_variable", f"variable '{key}' is not in the persona allowlist"
            )
    return dict(variables_schema)


def effective_persona_variables(variables_schema: dict[str, Any] | None) -> frozenset[str]:
    """The intersection a render may substitute: version schema ∩ code list."""
    if not variables_schema:
        return frozenset()
    return frozenset(
        key
        for key in variables_schema
        if isinstance(key, str) and key in PERSONA_VARIABLE_ALLOWLIST
    )


def validate_persona_save(
    *,
    template: str,
    variables_schema: dict[str, Any] | None,
    template_engine: str | None = None,
    seed: bool = False,
) -> tuple[str, dict[str, Any]]:
    """The save/import gate: engine, schema and the restricted validator.

    Returns the server-assigned engine and the validated schema. The
    restricted validator enforces the 8 KiB byte cap, the 100-substitution
    cap, unsupported syntax and unknown variables (including multibyte
    overruns) before any row is written.
    """
    engine = assign_template_engine(template_engine, seed=seed)
    schema = validate_persona_variables_schema(variables_schema)
    try:
        persona_render.validate_template(template, effective_persona_variables(schema))
    except persona_render.TemplateError as error:
        raise PersonaError(error.code, error.message) from error
    return engine, schema


def validate_persona_template(template: str) -> None:
    """Raise the vendored typed error unless the template is allowlisted."""
    try:
        persona_render.validate_template(template, PERSONA_VARIABLE_ALLOWLIST)
    except persona_render.TemplateError as error:
        raise PersonaError(error.code, error.message) from error


_MAX_CONTEXT_VALUE_BYTES: Final = persona_render.MAX_RENDERED_BYTES


def _bounded_context_value(value: Any) -> Any:
    """Bound context values *before* substitution (never post-hoc OOM)."""
    if isinstance(value, str):
        encoded = value.encode("utf-8")
        if len(encoded) > _MAX_CONTEXT_VALUE_BYTES:
            return encoded[:_MAX_CONTEXT_VALUE_BYTES].decode("utf-8", errors="ignore")
        return value
    if isinstance(value, dict):
        return {str(key): _bounded_context_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_bounded_context_value(item) for item in value[:100]]
    return value


def render_persona_overlay(
    snapshot: PersonaSnapshot | None,
    *,
    context: dict[str, Any] | None = None,
) -> OverlayResult:
    """Render the persona layer with a same-persona last-good fallback."""
    if snapshot is None or (
        not snapshot.prompt_template.strip() and not snapshot.language_notes.strip()
    ):
        return OverlayResult(text="")
    values = _bounded_context_value(
        dict(context) if context is not None else dict(snapshot.variable_snapshot)
    )
    # The vendored API derives the allowed set itself:
    #   set(version["variables_schema"]) & set(code_allowlist)
    # Product code never supplies a free allowlist, and a request/import can
    # never widen it. The sandbox engine is unreachable from this path (only
    # `render_engineer_seed` may use it, and study has no such seed).
    if snapshot.template_engine != RESTRICTED_ENGINE:
        notes = snapshot.language_notes.strip()
        return OverlayResult(
            text=notes,
            used_fallback=True,
            error="engine_not_assignable",
            fallback_from=snapshot.fallback_from or "render_error",
            fallback_to="base",
        )
    version = {
        "prompt_template": snapshot.prompt_template,
        "variables_schema": dict(snapshot.variables_schema),
    }
    fallback_version = (
        {
            "prompt_template": snapshot.fallback_template,
            "variables_schema": dict(snapshot.variables_schema),
        }
        if snapshot.fallback_template is not None
        else None
    )
    outcome = persona_render.render_persona_with_fallback(
        version,
        values,
        PERSONA_VARIABLE_ALLOWLIST,
        fallback_version,
    )
    used_fallback = bool(outcome.get("used_fallback"))
    error: str | None = None
    if outcome["ok"]:
        rendered = cast(str, outcome["output"])
        if used_fallback:
            primary = cast(dict[str, Any], outcome.get("primary_error") or {})
            error = cast(str | None, primary.get("code"))
    else:
        rendered = ""
        typed = cast(dict[str, Any], outcome.get("error") or {})
        error = cast(str | None, typed.get("code"))
    notes = snapshot.language_notes.strip()
    if notes:
        rendered = f"{rendered}\n\n{notes}" if rendered else notes
    fallback_from = snapshot.fallback_from
    fallback_to = snapshot.fallback_to
    if used_fallback:
        fallback_from = fallback_from or "render_error"
        fallback_to = fallback_to or "last_good"
    elif not outcome["ok"]:
        fallback_from = fallback_from or "render_error"
        fallback_to = fallback_to or "base"
    return OverlayResult(
        text=rendered,
        used_fallback=used_fallback or not bool(outcome["ok"]),
        error=error,
        fallback_from=fallback_from,
        fallback_to=fallback_to,
    )


def persona_language(
    existing: LanguageSelection | None,
    snapshot: PersonaSnapshot | None,
) -> LanguageSelection:
    """Apply a persona response-language default only when the turn is auto."""
    selection = effective_selection("chat", existing)
    if snapshot is None or not snapshot.response_language:
        return selection
    if selection.mode is LanguagePolicy.CONTENT_FIRST and selection.tag is None:
        try:
            return LanguageSelection.fixed(snapshot.response_language, "persona")
        except ValueError:
            return selection
    return selection


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _visible_persona(
    db: Session,
    persona_id: str | None,
    *,
    user_id: str | None,
    profile_id: str | None,
) -> AiPersona | None:
    if not persona_id:
        return None
    persona = db.get(AiPersona, persona_id)
    if persona is None or persona.deleted_at is not None:
        return None
    if persona.scope == PersonaScope.SYSTEM.value:
        return persona
    if (
        persona.scope == PersonaScope.USER.value
        and persona.user_id == user_id
        and persona.scope_ref == profile_id
    ):
        return persona
    return None


def _default_persona(
    db: Session,
    *,
    user_id: str | None,
    profile_id: str | None,
) -> tuple[AiPersona | None, str]:
    if user_id and profile_id:
        user_default = db.scalars(
            select(AiPersonaDefault).where(
                AiPersonaDefault.scope == PersonaScope.USER.value,
                AiPersonaDefault.user_id == user_id,
                AiPersonaDefault.scope_ref == profile_id,
            )
        ).first()
        if user_default is not None:
            persona = _visible_persona(
                db, user_default.persona_id, user_id=user_id, profile_id=profile_id
            )
            if persona is not None and persona.status in _PERSONA_DEFAULT_STATUSES:
                return persona, "user_default"
    system_default = db.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == PersonaScope.SYSTEM.value)
    ).first()
    if system_default is not None:
        persona = _visible_persona(
            db, system_default.persona_id, user_id=user_id, profile_id=profile_id
        )
        if persona is not None and persona.status in _PERSONA_DEFAULT_STATUSES:
            return persona, "system_default"
    builtin = db.scalars(
        select(AiPersona).where(
            AiPersona.key == BUILTIN_DEFAULT_KEY,
            AiPersona.scope == PersonaScope.SYSTEM.value,
            AiPersona.deleted_at.is_(None),
        )
    ).first()
    if builtin is not None and builtin.status in _PERSONA_DEFAULT_STATUSES:
        return builtin, "builtin"
    return None, "none"


def _latest_version(db: Session, persona_id: str) -> AiPersonaVersion | None:
    return db.scalars(
        select(AiPersonaVersion)
        .where(AiPersonaVersion.persona_id == persona_id)
        .order_by(AiPersonaVersion.version.desc())
    ).first()


def _fallback_template(
    db: Session,
    persona_id: str,
    *,
    before_version: int,
) -> str | None:
    previous = db.scalars(
        select(AiPersonaVersion)
        .where(
            AiPersonaVersion.persona_id == persona_id,
            AiPersonaVersion.version < before_version,
        )
        .order_by(AiPersonaVersion.version.desc())
    ).first()
    if previous is None or not previous.prompt_template.strip():
        return None
    return previous.prompt_template


def _content_locale(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None
    if not cleaned.replace("-", "").isalnum():
        return None
    return cleaned


def _locale_variant(
    db: Session,
    version: AiPersonaVersion,
    *,
    requested: str | None,
) -> tuple[str, AiPersonaLocale | None]:
    requested_tag = _content_locale(requested)
    default_tag = _content_locale(version.default_locale) or "en"
    effective = requested_tag or default_tag
    candidates = [effective]
    base = effective.split("-", 1)[0]
    if base != effective:
        candidates.append(base)
    for locale in candidates:
        row = db.scalars(
            select(AiPersonaLocale)
            .where(
                AiPersonaLocale.version_id == version.id,
                AiPersonaLocale.locale == locale,
                AiPersonaLocale.status == ContentLocaleStatus.PUBLISHED.value,
            )
            .order_by(AiPersonaLocale.revision.desc())
        ).first()
        if row is not None:
            return effective, row
    return effective, None


def _response_language(value: str) -> tuple[str | None, str | None]:
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "auto":
        return None, None
    try:
        normalise_language_tag(cleaned)
    except ValueError:
        return None, "response_language_invalid"
    return cleaned, None


def _course_type_key(db: Session, course: Course | None) -> str:
    if course is None or course.course_type_id is None:
        return ""
    course_type = db.get(CourseType, course.course_type_id)
    return course_type.key if course_type is not None else ""


def build_variable_snapshot(
    *,
    now: datetime,
    user: User | None = None,
    course: Course | None = None,
    course_type: str = "",
    locale: str = "en",
    ui_locale: str = "en",
    response_language: str = "auto",
    product_name: str = "Study Assistant",
    product_version: str = "",
) -> dict[str, Any]:
    """Freeze the runtime values a persona overlay may substitute."""
    moment = now.astimezone(UTC)
    display_name = (user.full_name if user is not None else "") or ""
    first_name = display_name.split()[0] if display_name else ""
    return {
        "now": moment.isoformat(timespec="seconds"),
        "today": moment.date().isoformat(),
        "time": moment.strftime("%H:%M"),
        "timezone": "UTC",
        "day_of_week": moment.strftime("%A"),
        "locale": locale,
        "ui_locale": ui_locale,
        "user": {"display_name": display_name, "first_name": first_name},
        "product": {"name": product_name, "version": product_version},
        "response_language": response_language,
        "course": {
            "name": course.title if course is not None else "",
            "type": course_type,
        },
    }


def _empty_snapshot(
    *,
    fallback_from: str | None,
    fallback_to: str | None,
    policy: ToolPolicyResult,
    variable_snapshot: dict[str, Any],
) -> PersonaSnapshot:
    return PersonaSnapshot(
        enabled=True,
        persona_id=None,
        version_id=None,
        version=None,
        scope=None,
        key=None,
        name="",
        description="",
        icon="sparkles",
        accent="neutral",
        status=None,
        locale=None,
        locale_id=None,
        prompt_template="",
        template_engine=RESTRICTED_ENGINE,
        variables_schema={},
        language_notes="",
        response_language=None,
        content_hash=None,
        bound_tool_keys=policy.bound,
        dropped_tools=policy.dropped,
        warnings=policy.warnings,
        tool_policy_hash=policy.policy_hash,
        fallback_from=fallback_from,
        fallback_to=fallback_to,
        variable_snapshot=variable_snapshot,
        fallback_template=None,
    )


def resolve_turn_persona(
    db: Session,
    *,
    chat_session: ChatSession | None,
    user_id: str | None,
    profile_id: str | None,
    runtime: ToolRuntime,
    now: datetime | None = None,
    locale: str | None = None,
    ui_locale: str | None = None,
    override: str | None = None,
    override_locale: str | None = None,
) -> PersonaSnapshot | None:
    """Resolve the turn's persona once; flag off returns ``None``.

    Selection order: regenerate ``override`` → conversation pin → profile
    user default → system default → built-in seed. A missing/deleted pinned
    persona raises ``PersonaUnavailable`` (the API maps it to 409); an invalid
    override falls back to the next scope with a recorded fallback.
    """
    if not personas_enabled(db):
        return None
    resolved_now = now or utcnow()
    user = db.get(User, user_id) if user_id else None
    course = (
        db.get(Course, chat_session.course_id)
        if chat_session is not None and chat_session.course_id is not None
        else None
    )
    course_type = _course_type_key(db, course)
    pinned_id = chat_session.persona_id if chat_session is not None else None
    requested_locale = (
        override_locale
        or (chat_session.persona_locale if chat_session is not None else None)
        or locale
    )
    fallback_from: str | None = None
    fallback_to: str | None = None
    persona: AiPersona | None = None

    if override:
        candidate = _visible_persona(
            db, override, user_id=user_id, profile_id=profile_id
        )
        if candidate is not None and candidate.status in _PERSONA_ACTIVE_STATUSES:
            persona = candidate
        else:
            fallback_from = "override"
    if persona is None and pinned_id:
        pinned = db.get(AiPersona, pinned_id)
        if pinned is None or pinned.deleted_at is not None:
            raise PersonaUnavailable()
        visible = _visible_persona(
            db, pinned_id, user_id=user_id, profile_id=profile_id
        )
        if visible is None:
            raise PersonaUnavailable()
        if visible.status not in _PERSONA_ACTIVE_STATUSES:
            fallback_from = "pinned_draft"
        else:
            persona = visible
    if persona is None:
        persona, selected_from = _default_persona(
            db, user_id=user_id, profile_id=profile_id
        )
        if fallback_from is not None:
            fallback_to = selected_from

    if persona is None:
        policy = resolve_tool_policy(runtime, [])
        variables = build_variable_snapshot(
            now=resolved_now,
            user=user,
            course=course,
            course_type=course_type,
            locale=requested_locale or "en",
            ui_locale=ui_locale or "en",
        )
        return _empty_snapshot(
            fallback_from=fallback_from,
            fallback_to=fallback_to or "base",
            policy=policy,
            variable_snapshot=variables,
        )

    version: AiPersonaVersion | None = None
    if persona.current_version_id:
        current = db.get(AiPersonaVersion, persona.current_version_id)
        if current is not None and current.persona_id == persona.id:
            version = current
        else:
            fallback_from = fallback_from or "version_missing"
    if version is None:
        version = _latest_version(db, persona.id)
        if version is not None:
            fallback_from = fallback_from or "version_missing"
            fallback_to = fallback_to or f"v{version.version}"
    if version is None:
        policy = resolve_tool_policy(runtime, [])
        variables = build_variable_snapshot(
            now=resolved_now,
            user=user,
            course=course,
            course_type=course_type,
            locale=requested_locale or "en",
            ui_locale=ui_locale or "en",
        )
        return _empty_snapshot(
            fallback_from=fallback_from or "version_missing",
            fallback_to=fallback_to or "base",
            policy=policy,
            variable_snapshot=variables,
        )

    effective_locale, locale_row = _locale_variant(db, version, requested=requested_locale)
    rules = list(
        db.scalars(
            select(AiPersonaToolRule).where(AiPersonaToolRule.version_id == version.id)
        )
    )
    policy = resolve_tool_policy(runtime, rules)
    response_language, language_warning = _response_language(version.response_language)
    warnings = list(policy.warnings)
    if language_warning is not None:
        warnings.append(language_warning)
        fallback_from = fallback_from or "response_language_invalid"
        fallback_to = fallback_to or "auto"
    name = (locale_row.name if locale_row is not None else persona.name) or persona.name
    description = (
        locale_row.description if locale_row is not None else persona.description
    ) or persona.description
    language_notes = (
        locale_row.language_notes if locale_row is not None else version.language_notes
    ) or ""
    variables = build_variable_snapshot(
        now=resolved_now,
        user=user,
        course=course,
        course_type=course_type,
        locale=effective_locale,
        ui_locale=ui_locale or "en",
        response_language=response_language or "auto",
    )
    snapshot = PersonaSnapshot(
        enabled=True,
        persona_id=persona.id,
        version_id=version.id,
        version=version.version,
        scope=persona.scope,
        key=persona.key,
        name=name,
        description=description,
        icon=persona.icon,
        accent=persona.accent,
        status=persona.status,
        locale=effective_locale,
        locale_id=locale_row.id if locale_row is not None else None,
        prompt_template=version.prompt_template,
        template_engine=version.template_engine,
        variables_schema=dict(version.variables_schema or {}),
        language_notes=language_notes,
        response_language=response_language,
        content_hash=version.content_hash,
        bound_tool_keys=policy.bound,
        dropped_tools=policy.dropped,
        warnings=tuple(warnings),
        tool_policy_hash=policy.policy_hash,
        fallback_from=fallback_from,
        fallback_to=fallback_to,
        variable_snapshot=variables,
        fallback_template=_fallback_template(
            db, persona.id, before_version=version.version
        ),
    )
    return snapshot


# ---------------------------------------------------------------------------
# Hashes and attribution
# ---------------------------------------------------------------------------


def prompt_hash(messages: Sequence[Message]) -> str:
    """SHA-256 over the ordered message list the model receives."""
    parts: list[str] = []
    for message in messages:
        content = message.content if isinstance(message.content, str) else json.dumps(
            [getattr(part, "text", "") for part in message.content],
            separators=(",", ":"),
        )
        parts.append(f"{message.role}\x1f{content}")
    digest = hashlib.sha256(
        ("\x1e".join(parts) + "\x1e" + PROMPT_HASH_FORMAT).encode("utf-8")
    )
    return digest.hexdigest()


def attribution_fields(
    snapshot: PersonaSnapshot | None,
    *,
    prompt_sha: str,
    skill_version_ids: Sequence[str] = (),
    model: str | None = None,
) -> dict[str, Any]:
    """Typed `ai_interactions` attribution; ids and hashes only."""
    if snapshot is None:
        return {}
    return {
        "persona_id": snapshot.persona_id,
        "persona_version_id": snapshot.version_id,
        "persona_locale": snapshot.locale,
        "persona_locale_id": snapshot.locale_id,
        "prompt_hash": prompt_sha,
        "skill_version_ids": list(skill_version_ids),
        "bound_tool_keys": sorted(snapshot.bound_tool_keys),
        "tool_policy_hash": snapshot.tool_policy_hash,
        "fallback_from": snapshot.fallback_from,
        "fallback_to": snapshot.fallback_to,
        "model": model,
    }


def trace_persona(
    snapshot: PersonaSnapshot | None,
    *,
    prompt_sha: str,
) -> dict[str, Any]:
    """The `chat_messages.trace["persona"]` document (ids only)."""
    if snapshot is None:
        return {}
    return {
        "id": snapshot.persona_id,
        "version_id": snapshot.version_id,
        "locale": snapshot.locale,
        "locale_id": snapshot.locale_id,
        "prompt_hash": prompt_sha,
    }


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def record_persona_audit(
    db: Session,
    *,
    action: str,
    resource: str,
    outcome: str = "ok",
    actor: str = "system",
) -> None:
    """Append one persona audit row in the caller's transaction.

    ``resource`` carries ids/keys only. Prompt text, rendered overlays and
    variable values never reach the audit ledger.
    """
    db.add(
        AuditEvent(
            actor=actor[:200],
            action=action[:100],
            resource=resource[:500],
            outcome=outcome[:50],
        )
    )
    db.flush()


def audit_persona_selection(
    db: Session,
    *,
    snapshot: PersonaSnapshot | None,
    session_id: str | None,
    actor: str = "system",
) -> None:
    if snapshot is None:
        return
    action = PERSONA_FALLBACK_ACTION if snapshot.fallback_from else PERSONA_SELECT_ACTION
    outcome = snapshot.fallback_to or "ok"
    resource = ":".join(
        part
        for part in (
            session_id or "-",
            snapshot.persona_id or "-",
            snapshot.version_id or "-",
        )
    )
    record_persona_audit(
        db,
        action=action,
        resource=resource,
        outcome=outcome,
        actor=actor,
    )


def record_persona_tool_denial(
    db: Session,
    *,
    session_id: str,
    tool_key: str,
    actor: str = "system",
) -> None:
    """One typed denial row; session id and tool key only."""
    record_persona_audit(
        db,
        action=PERSONA_TOOL_DENIED_ACTION,
        resource=f"{session_id}:{tool_key}",
        outcome="tool_not_available",
        actor=actor,
    )


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------


def always_skill_texts(
    db: Session,
    snapshot: PersonaSnapshot | None,
    *,
    context: dict[str, Any] | None = None,
) -> tuple[str, ...]:
    """Render a persona's `always` chat skills (empty in study v1)."""
    if snapshot is None or snapshot.version_id is None:
        return ()
    rows = list(
        db.scalars(
            select(AiPersonaSkillDefault)
            .where(
                AiPersonaSkillDefault.version_id == snapshot.version_id,
                AiPersonaSkillDefault.activation == SkillActivation.ALWAYS.value,
            )
            .order_by(AiPersonaSkillDefault.priority.desc(), AiPersonaSkillDefault.skill_key)
        )
    )
    if not rows:
        return ()
    service = SkillService(db)
    rendered: list[str] = []
    values = context or snapshot.variable_snapshot
    for row in rows:
        try:
            skill = service.skill(row.skill_key)
        except SkillsError as error:
            raise PersonaError("not_chat_skill", str(error)) from error
        if skill.task != "chat":
            raise PersonaError("not_chat_skill", f"'{row.skill_key}' is not a chat skill")
        version: SkillVersion | None = None
        if row.skill_version_id is not None:
            pinned = db.get(SkillVersion, row.skill_version_id)
            if pinned is not None and pinned.skill_id == skill.id:
                version = pinned
        if version is None:
            version = service.resolve(row.skill_key)
        if version is None:
            continue
        system, _user = service.render(version, values)
        rendered.append(system)
    return tuple(rendered)


__all__ = [
    "FULL_TOOL_DOC_VERSION",
    "PERSONAS_FLAG_KEY",
    "PERSONA_TOOL_SUBSET_DOC_VERSION",
    "PERSONA_VARIABLE_ALLOWLIST",
    "OverlayResult",
    "PersonaError",
    "PersonaSnapshot",
    "PersonaUnavailable",
    "ToolPolicyResult",
    "ToolRegistryEntry",
    "ToolRuntime",
    "ToolSurface",
    "always_skill_texts",
    "assign_template_engine",
    "attribution_fields",
    "audit_persona_selection",
    "build_variable_snapshot",
    "check_persona_tool_escalation",
    "check_skill_activation",
    "compose_system_base",
    "effective_persona_variables",
    "ensure_user_default_change_allowed",
    "persona_language",
    "personas_enabled",
    "prompt_hash",
    "quiz_doc_for",
    "record_persona_audit",
    "record_persona_tool_denial",
    "render_persona_overlay",
    "resolve_tool_policy",
    "resolve_turn_persona",
    "runtime_entitlement",
    "system_default_locked",
    "tool_registry",
    "tool_surface",
    "trace_persona",
    "validate_persona_save",
    "validate_persona_template",
    "validate_persona_variables_schema",
]
