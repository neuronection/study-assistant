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

import base64
import binascii
import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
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
    ContentLocaleSource,
    ContentLocaleStatus,
    LanguagePolicy,
    PersonaScope,
    PersonaStatus,
    PersonaToolMode,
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
    ChatProposal,
    ChatSession,
    Course,
    CourseType,
    InstanceSetting,
    SkillVersion,
    User,
    utcnow,
)
from ...domain.payloads import PersonaAvatarDict, PersonaTagList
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
        name: tuple(metadata.get("requires", ())) for name, metadata in CHAT_TOOL_METADATA.items()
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
        ({"tool_key": rule.tool_key, "mode": rule.mode} for rule in rules),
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
    """Reject a save that names a tool outside the caller-visible catalog.

    Existence is not enough: an internal, always-on or non-selectable
    infrastructure row is not persona-authorable even if it exists in the
    registry.
    """
    entries = {entry.tool_key: entry for entry in tool_registry(runtime)}
    for key in tool_keys:
        entry = entries.get(key)
        if entry is None or entry.internal or entry.always_on or not entry.persona_selectable:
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


def _latest_published_version(db: Session, persona_id: str) -> AiPersonaVersion | None:
    return db.scalars(
        select(AiPersonaVersion)
        .where(
            AiPersonaVersion.persona_id == persona_id,
            AiPersonaVersion.published_at.is_not(None),
        )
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
    override_version_id: str | None = None,
    override_snapshot: dict[str, Any] | None = None,
) -> PersonaSnapshot | None:
    """Resolve the turn's persona once; flag off returns ``None``.

    Selection order: regenerate ``override`` → conversation pin → profile
    user default → system default → built-in seed. A missing/deleted pinned
    persona raises ``PersonaUnavailable`` (the API maps it to 409); an invalid
    override falls back to the next scope with a recorded fallback.

    ``override_version_id`` is the regenerate/HITL replay input: when it
    belongs to the overridden persona, that immutable version is used even
    after a publish moved the current pointer (the turn keeps its version).

    ``override_snapshot`` freezes the original turn's runtime variables
    (``now``/course/user/locale) so a replay renders the same overlay and the
    same prompt hash instead of re-reading the clock and session context.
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
    forced_version: AiPersonaVersion | None = None

    def variables_for(locale_value: str, response_language: str = "auto") -> dict[str, Any]:
        if override_snapshot is not None:
            return cast(dict[str, Any], _bounded_context_value(dict(override_snapshot)))
        return build_variable_snapshot(
            now=resolved_now,
            user=user,
            course=course,
            course_type=course_type,
            locale=locale_value,
            ui_locale=ui_locale or "en",
            response_language=response_language,
        )

    if override:
        candidate = _visible_persona(db, override, user_id=user_id, profile_id=profile_id)
        if candidate is not None and candidate.status in _PERSONA_ACTIVE_STATUSES:
            persona = candidate
            if override_version_id:
                replay = db.get(AiPersonaVersion, override_version_id)
                if replay is not None and replay.persona_id == candidate.id:
                    forced_version = replay
        else:
            fallback_from = "override"
    if persona is None and pinned_id:
        pinned = db.get(AiPersona, pinned_id)
        if pinned is None or pinned.deleted_at is not None:
            raise PersonaUnavailable()
        visible = _visible_persona(db, pinned_id, user_id=user_id, profile_id=profile_id)
        if visible is None:
            raise PersonaUnavailable()
        if visible.status not in _PERSONA_ACTIVE_STATUSES:
            # A persona moved back to draft keeps existing conversations on
            # its last published version; only new conversations (which never
            # pin a draft) lose it.
            last_published = (
                _latest_published_version(db, visible.id)
                if visible.status == PersonaStatus.DRAFT.value
                else None
            )
            if last_published is not None:
                persona = visible
                forced_version = last_published
            else:
                fallback_from = "pinned_draft"
        else:
            persona = visible
    if persona is None:
        persona, selected_from = _default_persona(db, user_id=user_id, profile_id=profile_id)
        if fallback_from is not None:
            fallback_to = selected_from

    if persona is None:
        policy = resolve_tool_policy(runtime, [])
        variables = variables_for(requested_locale or "en")
        return _empty_snapshot(
            fallback_from=fallback_from,
            fallback_to=fallback_to or "base",
            policy=policy,
            variable_snapshot=variables,
        )

    version: AiPersonaVersion | None = None
    if forced_version is not None:
        version = forced_version
    elif persona.current_version_id:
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
        variables = variables_for(requested_locale or "en")
        return _empty_snapshot(
            fallback_from=fallback_from or "version_missing",
            fallback_to=fallback_to or "base",
            policy=policy,
            variable_snapshot=variables,
        )

    effective_locale, locale_row = _locale_variant(db, version, requested=requested_locale)
    rules = list(
        db.scalars(select(AiPersonaToolRule).where(AiPersonaToolRule.version_id == version.id))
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
    variables = variables_for(effective_locale, response_language or "auto")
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
        fallback_template=_fallback_template(db, persona.id, before_version=version.version),
    )
    return snapshot


# ---------------------------------------------------------------------------
# Hashes and attribution
# ---------------------------------------------------------------------------


def prompt_hash(messages: Sequence[Message]) -> str:
    """SHA-256 over the ordered message list the model receives."""
    parts: list[str] = []
    for message in messages:
        content = (
            message.content
            if isinstance(message.content, str)
            else json.dumps(
                [getattr(part, "text", "") for part in message.content],
                separators=(",", ":"),
            )
        )
        parts.append(f"{message.role}\x1f{content}")
    digest = hashlib.sha256(("\x1e".join(parts) + "\x1e" + PROMPT_HASH_FORMAT).encode("utf-8"))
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
    """The `chat_messages.trace["persona"]` document.

    Ids/hashes plus the frozen runtime variable snapshot (never rendered
    prompt text) so regenerate/HITL replay can render the same overlay.
    """
    if snapshot is None:
        return {}
    return {
        "id": snapshot.persona_id,
        "version_id": snapshot.version_id,
        "locale": snapshot.locale,
        "locale_id": snapshot.locale_id,
        "prompt_hash": prompt_sha,
        "variable_snapshot": dict(snapshot.variable_snapshot),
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


# ---------------------------------------------------------------------------
# CRUD (T3): validation at the boundary, immutable versions, tombstones
# ---------------------------------------------------------------------------

PERSONA_ICONS: Final[frozenset[str]] = frozenset(
    {
        "sparkles",
        "compass",
        "briefcase",
        "graduation-cap",
        "heart-pulse",
        "search",
        "focus",
        "book-open",
        "message-circle",
        "wand",
    }
)
PERSONA_ACCENTS: Final[frozenset[str]] = frozenset(
    {"primary", "ai", "success", "warning", "neutral"}
)
CONTENT_LOCALE_RE: Final = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
PERSONA_NAME_MAX: Final = 40
PERSONA_DESCRIPTION_MAX: Final = 120
PERSONA_NOTES_MAX: Final = 500
PERSONA_TAGS_MAX: Final = 8
PERSONA_TAG_LABEL_MAX: Final = 32
PERSONA_TAG_ICON_MAX: Final = 16
PERSONA_AVATAR_MAX_BYTES: Final = 96 * 1024
PERSONA_TAG_IMAGE_MAX_BYTES: Final = 32 * 1024
IMAGE_DATA_URL_RE: Final = re.compile(
    r"^data:image/(?P<kind>png|jpeg|webp);base64,(?P<data>[A-Za-z0-9+/]+={0,2})$"
)
GENERATION_CONFIG_KEYS: Final[frozenset[str]] = frozenset(
    {"temperature", "top_p", "max_tokens", "stop"}
)


class _AvatarOmitted:
    pass


_AVATAR_OMITTED: Final = _AvatarOmitted()


def normalize_persona_name(value: str) -> str:
    """Trim + NFKC + casefold + collapse, the DB's uniqueness key."""
    return " ".join(unicodedata.normalize("NFKC", value).strip().casefold().split())


def persona_key_base(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return (slug[:56] or "persona").strip("-")


def _unique_key(
    db: Session,
    base: str,
    *,
    scope: str,
    user_id: str | None,
    profile_id: str | None,
) -> str:
    candidate = base
    suffix = 2
    while True:
        statement = select(AiPersona).where(
            AiPersona.key == candidate,
            AiPersona.scope == scope,
            AiPersona.deleted_at.is_(None),
        )
        if scope == PersonaScope.USER.value:
            statement = statement.where(
                AiPersona.user_id == user_id, AiPersona.scope_ref == profile_id
            )
        if db.scalars(statement).first() is None:
            return candidate
        candidate = f"{base[:70]}-{suffix}"
        suffix += 1


def _ensure_unique_name(
    db: Session,
    normalized: str,
    *,
    scope: str,
    user_id: str | None,
    profile_id: str | None,
    exclude_id: str | None = None,
) -> None:
    statement = select(AiPersona).where(
        AiPersona.name_normalized == normalized,
        AiPersona.scope == scope,
        AiPersona.deleted_at.is_(None),
    )
    if scope == PersonaScope.USER.value:
        statement = statement.where(AiPersona.user_id == user_id, AiPersona.scope_ref == profile_id)
    if exclude_id is not None:
        statement = statement.where(AiPersona.id != exclude_id)
    if db.scalars(statement).first() is not None:
        raise PersonaError("duplicate_name", "a persona with that name already exists")


def validate_persona_metadata(
    *,
    name: str,
    description: str,
    icon: str,
    accent: str,
    language_notes: str,
) -> tuple[str, str]:
    cleaned_name = name.strip()
    if not 1 <= len(cleaned_name) <= PERSONA_NAME_MAX:
        raise PersonaError("invalid_name", f"name must be 1-{PERSONA_NAME_MAX} characters")
    if len(description) > PERSONA_DESCRIPTION_MAX:
        raise PersonaError(
            "invalid_description",
            f"description must be at most {PERSONA_DESCRIPTION_MAX} characters",
        )
    if icon not in PERSONA_ICONS:
        raise PersonaError("invalid_icon", f"unknown icon '{icon}'")
    if accent not in PERSONA_ACCENTS:
        raise PersonaError("invalid_accent", f"unknown accent '{accent}'")
    if len(language_notes) > PERSONA_NOTES_MAX:
        raise PersonaError(
            "invalid_language_notes",
            f"language_notes must be at most {PERSONA_NOTES_MAX} characters",
        )
    return cleaned_name, description


def _matches_image_magic(kind: str, decoded: bytes) -> bool:
    if kind == "png":
        return decoded.startswith(b"\x89PNG\r\n\x1a\n")
    if kind == "jpeg":
        return decoded.startswith(b"\xff\xd8\xff")
    return len(decoded) >= 12 and decoded[:4] == b"RIFF" and decoded[8:12] == b"WEBP"


def _validate_image_data_url(raw: Any, *, max_bytes: int, field_label: str, code: str) -> str:
    if not isinstance(raw, str):
        raise PersonaError(code, f"{field_label} must be a png, jpeg or webp data URL")
    match = IMAGE_DATA_URL_RE.match(raw)
    if match is None:
        raise PersonaError(code, f"{field_label} must be a png, jpeg or webp data URL")
    try:
        decoded = base64.b64decode(match.group("data"), validate=True)
    except (binascii.Error, ValueError) as error:
        raise PersonaError(code, f"{field_label} is not valid base64") from error
    if len(decoded) > max_bytes:
        raise PersonaError(code, f"{field_label} exceeds {max_bytes // 1024} KiB")
    if not _matches_image_magic(match.group("kind"), decoded):
        raise PersonaError(code, f"{field_label} does not match its declared image type")
    return raw


def validate_persona_avatar(value: Any) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise PersonaError("invalid_avatar", "avatar must be an object or null")
    unknown = set(value) - {"data_url"}
    if unknown:
        raise PersonaError("invalid_avatar", "avatar may only contain data_url")
    data_url = _validate_image_data_url(
        value.get("data_url"),
        max_bytes=PERSONA_AVATAR_MAX_BYTES,
        field_label="avatar",
        code="invalid_avatar",
    )
    return {"data_url": data_url}


def validate_persona_tags(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise PersonaError("invalid_tags", "tags must be a list")
    if len(value) > PERSONA_TAGS_MAX:
        raise PersonaError("invalid_tags", f"at most {PERSONA_TAGS_MAX} tags are allowed")
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, Mapping):
            raise PersonaError("invalid_tags", "each tag must be an object")
        unknown = set(entry) - {"label", "icon", "image_url"}
        if unknown:
            raise PersonaError("invalid_tags", "tag may only contain label, icon and image_url")
        raw_label = entry.get("label")
        if not isinstance(raw_label, str):
            raise PersonaError("invalid_tags", "tag label is required")
        label = raw_label.strip()
        if not 1 <= len(label) <= PERSONA_TAG_LABEL_MAX:
            raise PersonaError(
                "invalid_tags", f"tag label must be 1-{PERSONA_TAG_LABEL_MAX} characters"
            )
        key = unicodedata.normalize("NFKC", label).casefold()
        if key in seen:
            raise PersonaError("invalid_tags", f"duplicate tag label '{label}'")
        seen.add(key)
        clean_tag: dict[str, str] = {"label": label}
        raw_icon = entry.get("icon")
        if raw_icon is not None:
            if not isinstance(raw_icon, str):
                raise PersonaError("invalid_tags", "tag icon must be a string")
            icon = raw_icon.strip()
            if icon:
                if len(icon) > PERSONA_TAG_ICON_MAX:
                    raise PersonaError(
                        "invalid_tags",
                        f"tag icon must be at most {PERSONA_TAG_ICON_MAX} characters",
                    )
                clean_tag["icon"] = icon
        raw_image = entry.get("image_url")
        if raw_image is not None:
            if not isinstance(raw_image, str):
                raise PersonaError("invalid_tags", "tag image_url must be a string")
            if raw_image.strip():
                clean_tag["image_url"] = _validate_image_data_url(
                    raw_image,
                    max_bytes=PERSONA_TAG_IMAGE_MAX_BYTES,
                    field_label="tag image_url",
                    code="invalid_tags",
                )
        cleaned.append(clean_tag)
    return cleaned


def validate_response_language(value: str | None) -> str:
    cleaned = (value or "auto").strip()
    if not cleaned or cleaned.lower() == "auto":
        return "auto"
    try:
        normalise_language_tag(cleaned)
    except ValueError as error:
        raise PersonaError("response_language_invalid", str(error)) from error
    return cleaned


def validate_generation_config(value: dict[str, Any] | None) -> dict[str, Any]:
    """Bounded server config; model/provider/secret keys are rejected (S5/S7)."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PersonaError("generation_config_invalid", "generation_config must be an object")
    unknown = set(value) - GENERATION_CONFIG_KEYS
    if unknown:
        raise PersonaError(
            "generation_config_invalid",
            f"unknown generation_config key(s): {', '.join(sorted(unknown))}",
        )
    cleaned: dict[str, Any] = {}
    for key, raw in value.items():
        if key == "temperature":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 <= raw <= 2:
                raise PersonaError("generation_config_invalid", "temperature must be 0-2")
            cleaned[key] = float(raw)
        elif key == "top_p":
            if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 <= raw <= 1:
                raise PersonaError("generation_config_invalid", "top_p must be 0-1")
            cleaned[key] = float(raw)
        elif key == "max_tokens":
            if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 200_000:
                raise PersonaError("generation_config_invalid", "max_tokens must be 1-200000")
            cleaned[key] = raw
        elif key == "stop":
            if (
                not isinstance(raw, list)
                or len(raw) > 4
                or any(not isinstance(item, str) or len(item) > 100 for item in raw)
            ):
                raise PersonaError(
                    "generation_config_invalid", "stop must be up to 4 short strings"
                )
            cleaned[key] = list(raw)
    return cleaned


def validate_tool_rules(
    rules: Sequence[dict[str, Any]],
) -> list[tuple[str, str]]:
    cleaned: list[tuple[str, str]] = []
    seen: set[str] = set()
    for rule in rules:
        key = str(rule.get("tool_key", "")).strip()
        mode = str(rule.get("mode", "inherit")).strip()
        if not key or mode not in {
            PersonaToolMode.INHERIT.value,
            PersonaToolMode.ALLOW.value,
            PersonaToolMode.DENY.value,
        }:
            raise PersonaError("tool_rule_invalid", "tool_key and a valid mode are required")
        if key in seen:
            raise PersonaError("tool_rule_invalid", f"duplicate tool rule '{key}'")
        seen.add(key)
        cleaned.append((key, mode))
    return cleaned


def validate_skill_defaults(db: Session, skills: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    if not skills:
        return []
    service = SkillService(db)
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in skills:
        key = str(entry.get("skill_key", "")).strip()
        if not key or key in seen:
            raise PersonaError("skill_default_invalid", "skill_key is required and unique")
        seen.add(key)
        try:
            skill = service.skill(key)
        except SkillsError as error:
            raise PersonaError("not_chat_skill", str(error)) from error
        if skill.task != "chat":
            raise PersonaError("not_chat_skill", f"'{key}' is not a chat skill")
        activation = str(entry.get("activation", "off"))
        check_skill_activation(activation, task_skill=key == "chat.answer")
        pinned = entry.get("skill_version_id")
        if pinned:
            version = db.get(SkillVersion, str(pinned))
            if version is None or version.skill_id != skill.id:
                raise PersonaError("skill_version_invalid", "pinned skill version is unknown")
        variables = entry.get("variables") or {}
        if not isinstance(variables, dict) or any(
            not isinstance(value, (str, int, float, bool)) for value in variables.values()
        ):
            raise PersonaError("skill_variables_invalid", "skill variables must be a scalar map")
        cleaned.append(
            {
                "skill_key": key,
                "skill_version_id": str(pinned) if pinned else None,
                "activation": activation,
                "variables": dict(variables),
                "priority": int(entry.get("priority", 0)),
            }
        )
    return cleaned


def validate_locales(
    locales: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in locales:
        locale = str(entry.get("locale", "")).strip()
        if not CONTENT_LOCALE_RE.match(locale):
            raise PersonaError("locale_invalid", f"invalid locale '{locale}'")
        if locale in seen:
            raise PersonaError("locale_invalid", f"duplicate locale '{locale}'")
        seen.add(locale)
        if entry.get("prompt_template") is not None:
            raise PersonaError(
                "localized_prompt_unsupported",
                "localized prompt templates are not supported in v1",
            )
        name = str(entry.get("name", "")).strip()
        if not 1 <= len(name) <= 80:
            raise PersonaError("locale_invalid", "localized name must be 1-80 characters")
        description = str(entry.get("description", ""))
        if len(description) > PERSONA_DESCRIPTION_MAX:
            raise PersonaError("locale_invalid", "localized description is too long")
        notes = str(entry.get("language_notes", ""))
        if len(notes) > PERSONA_NOTES_MAX:
            raise PersonaError("locale_invalid", "localized language notes are too long")
        cleaned.append(
            {
                "locale": locale,
                "name": name,
                "description": description,
                "language_notes": notes,
            }
        )
    return cleaned


def _version_content_hash(
    *,
    prompt_template: str,
    template_engine: str,
    variables_schema: dict[str, Any],
    response_language: str,
    language_notes: str,
    generation_config: dict[str, Any],
    rules: Sequence[tuple[str, str]],
    skills: Sequence[dict[str, Any]],
) -> str:
    payload = {
        "prompt_template": prompt_template,
        "template_engine": template_engine,
        "variables_schema": variables_schema,
        "response_language": response_language,
        "language_notes": language_notes,
        "generation_config": generation_config,
        "tool_rules": sorted(rules),
        "skill_defaults": sorted(
            (
                {
                    "skill_key": entry["skill_key"],
                    "skill_version_id": entry.get("skill_version_id"),
                    "activation": entry["activation"],
                    "variables": entry.get("variables") or {},
                    "priority": entry.get("priority", 0),
                }
                for entry in skills
            ),
            key=lambda item: item["skill_key"],
        ),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _write_locales(
    db: Session,
    version: AiPersonaVersion,
    locales: Sequence[dict[str, Any]],
) -> None:
    """Insert new immutable locale revisions (never mutate an old row)."""
    for entry in locales:
        previous = db.scalars(
            select(AiPersonaLocale)
            .where(
                AiPersonaLocale.version_id == version.id,
                AiPersonaLocale.locale == entry["locale"],
            )
            .order_by(AiPersonaLocale.revision.desc())
        ).first()
        revision = (previous.revision + 1) if previous is not None else 1
        db.add(
            AiPersonaLocale(
                version_id=version.id,
                locale=entry["locale"],
                revision=revision,
                name=entry["name"],
                description=entry["description"],
                language_notes=entry["language_notes"],
                prompt_template=None,
                status=ContentLocaleStatus.PUBLISHED.value,
                source=ContentLocaleSource.AUTHORED.value,
                source_hash=hashlib.sha256(
                    f"authored:{entry['locale']}:{revision}".encode()
                ).hexdigest(),
                content_hash=hashlib.sha256(
                    json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest(),
            )
        )


def _source_version(db: Session, persona: AiPersona) -> AiPersonaVersion | None:
    if persona.current_version_id:
        current = db.get(AiPersonaVersion, persona.current_version_id)
        if current is not None and current.persona_id == persona.id:
            return current
    return _latest_version(db, persona.id)


def _source_rules(db: Session, version: AiPersonaVersion | None) -> list[tuple[str, str]]:
    if version is None:
        return []
    return [
        (row.tool_key, row.mode)
        for row in db.scalars(
            select(AiPersonaToolRule).where(AiPersonaToolRule.version_id == version.id)
        )
    ]


def _source_skills(db: Session, version: AiPersonaVersion | None) -> list[dict[str, Any]]:
    if version is None:
        return []
    return [
        {
            "skill_key": row.skill_key,
            "skill_version_id": row.skill_version_id,
            "activation": row.activation,
            "variables": dict(row.variables or {}),
            "priority": row.priority,
        }
        for row in db.scalars(
            select(AiPersonaSkillDefault).where(AiPersonaSkillDefault.version_id == version.id)
        )
    ]


def _source_locales(db: Session, version: AiPersonaVersion | None) -> list[dict[str, Any]]:
    if version is None:
        return []
    return [
        {
            "locale": row.locale,
            "name": row.name,
            "description": row.description,
            "language_notes": row.language_notes,
        }
        for row in db.scalars(
            select(AiPersonaLocale)
            .where(
                AiPersonaLocale.version_id == version.id,
                AiPersonaLocale.status == ContentLocaleStatus.PUBLISHED.value,
            )
            .order_by(AiPersonaLocale.locale, AiPersonaLocale.revision)
        )
    ]


def _add_version(
    db: Session,
    persona: AiPersona,
    *,
    version: int,
    prompt_template: str,
    template_engine: str,
    variables_schema: dict[str, Any],
    response_language: str,
    language_notes: str,
    generation_config: dict[str, Any],
    rules: Sequence[tuple[str, str]],
    skills: Sequence[dict[str, Any]],
    locales: Sequence[dict[str, Any]],
    published: bool,
    created_by: str | None,
    now: datetime | None = None,
) -> AiPersonaVersion:
    moment = now or utcnow()
    row = AiPersonaVersion(
        persona_id=persona.id,
        version=version,
        default_locale="en",
        prompt_template=prompt_template,
        template_engine=template_engine,
        variables_schema=variables_schema,
        response_language=response_language,
        language_notes=language_notes,
        generation_config=generation_config,
        content_hash=_version_content_hash(
            prompt_template=prompt_template,
            template_engine=template_engine,
            variables_schema=variables_schema,
            response_language=response_language,
            language_notes=language_notes,
            generation_config=generation_config,
            rules=rules,
            skills=skills,
        ),
        published_at=moment if published else None,
        created_by=created_by,
    )
    db.add(row)
    db.flush()
    for tool_key, mode in rules:
        db.add(AiPersonaToolRule(version_id=row.id, tool_key=tool_key, mode=mode))
    for entry in skills:
        db.add(
            AiPersonaSkillDefault(
                version_id=row.id,
                skill_key=entry["skill_key"],
                skill_version_id=entry.get("skill_version_id"),
                activation=entry["activation"],
                variables=entry.get("variables") or {},
                priority=int(entry.get("priority", 0)),
            )
        )
    if locales:
        _write_locales(db, row, locales)
    db.flush()
    return row


def list_visible_personas(db: Session, *, user_id: str, profile_id: str) -> list[AiPersona]:
    """Own-profile rows (any status) plus published system rows."""
    own = list(
        db.scalars(
            select(AiPersona).where(
                AiPersona.scope == PersonaScope.USER.value,
                AiPersona.user_id == user_id,
                AiPersona.scope_ref == profile_id,
                AiPersona.deleted_at.is_(None),
            )
        )
    )
    system = list(
        db.scalars(
            select(AiPersona).where(
                AiPersona.scope == PersonaScope.SYSTEM.value,
                AiPersona.status == PersonaStatus.PUBLISHED.value,
                AiPersona.deleted_at.is_(None),
            )
        )
    )
    return own + system


def visible_persona(
    db: Session, persona_id: str, *, user_id: str, profile_id: str
) -> AiPersona | None:
    return _visible_persona(db, persona_id, user_id=user_id, profile_id=profile_id)


def persona_for_write(
    db: Session, persona_id: str, *, user_id: str, profile_id: str, admin: bool = False
) -> AiPersona:
    persona = db.get(AiPersona, persona_id)
    if persona is None or persona.deleted_at is not None:
        raise PersonaError("persona_not_found", "persona not found")
    if admin:
        if persona.scope != PersonaScope.SYSTEM.value:
            raise PersonaError("persona_not_found", "persona not found")
        return persona
    if (
        persona.scope != PersonaScope.USER.value
        or persona.user_id != user_id
        or persona.scope_ref != profile_id
    ):
        raise PersonaError("persona_not_found", "persona not found")
    return persona


def persona_for_read(
    db: Session, persona_id: str, *, user_id: str, profile_id: str, admin: bool = False
) -> AiPersona:
    persona = db.get(AiPersona, persona_id)
    if persona is None or persona.deleted_at is not None:
        raise PersonaError("persona_not_found", "persona not found")
    if admin:
        if persona.scope != PersonaScope.SYSTEM.value:
            raise PersonaError("persona_not_found", "persona not found")
        return persona
    if persona.scope == PersonaScope.SYSTEM.value:
        if persona.status != PersonaStatus.PUBLISHED.value:
            raise PersonaError("persona_not_found", "persona not found")
        return persona
    if persona.user_id != user_id or persona.scope_ref != profile_id:
        raise PersonaError("persona_not_found", "persona not found")
    return persona


def list_system_personas(db: Session, *, status: str | None = None) -> list[AiPersona]:
    statement = select(AiPersona).where(
        AiPersona.scope == PersonaScope.SYSTEM.value,
        AiPersona.deleted_at.is_(None),
    )
    if status is not None:
        if status not in {item.value for item in PersonaStatus}:
            raise PersonaError("invalid_status", f"unknown status '{status}'")
        statement = statement.where(AiPersona.status == status)
    return list(db.scalars(statement.order_by(AiPersona.name_normalized, AiPersona.id)))


def pointer_version(db: Session, persona: AiPersona) -> AiPersonaVersion | None:
    """The published pointer only (``None`` for a draft-only persona)."""
    if not persona.current_version_id:
        return None
    current = db.get(AiPersonaVersion, persona.current_version_id)
    if current is not None and current.persona_id == persona.id:
        return current
    return None


def current_version(db: Session, persona: AiPersona) -> AiPersonaVersion | None:
    return pointer_version(db, persona) or _latest_version(db, persona.id)


def latest_version(db: Session, persona: AiPersona) -> AiPersonaVersion | None:
    return _latest_version(db, persona.id)


def version_for_persona(db: Session, persona: AiPersona, version_id: str) -> AiPersonaVersion:
    row = db.get(AiPersonaVersion, version_id)
    if row is None or row.persona_id != persona.id:
        raise PersonaError("version_not_found", "version not found")
    return row


def persona_versions(db: Session, persona: AiPersona) -> list[AiPersonaVersion]:
    return list(
        db.scalars(
            select(AiPersonaVersion)
            .where(AiPersonaVersion.persona_id == persona.id)
            .order_by(AiPersonaVersion.version.desc())
        )
    )


def persona_tool_rules(db: Session, version: AiPersonaVersion) -> list[AiPersonaToolRule]:
    return list(
        db.scalars(
            select(AiPersonaToolRule)
            .where(AiPersonaToolRule.version_id == version.id)
            .order_by(AiPersonaToolRule.tool_key)
        )
    )


def persona_skill_defaults(db: Session, version: AiPersonaVersion) -> list[AiPersonaSkillDefault]:
    return list(
        db.scalars(
            select(AiPersonaSkillDefault)
            .where(AiPersonaSkillDefault.version_id == version.id)
            .order_by(AiPersonaSkillDefault.priority.desc(), AiPersonaSkillDefault.skill_key)
        )
    )


def persona_locales(db: Session, version: AiPersonaVersion) -> list[AiPersonaLocale]:
    return list(
        db.scalars(
            select(AiPersonaLocale)
            .where(AiPersonaLocale.version_id == version.id)
            .order_by(AiPersonaLocale.locale, AiPersonaLocale.revision)
        )
    )


def create_persona(
    db: Session,
    *,
    scope: str,
    user_id: str | None,
    profile_id: str | None,
    actor_id: str | None,
    name: str,
    description: str = "",
    icon: str = "sparkles",
    accent: str = "neutral",
    avatar: dict[str, Any] | None = None,
    tags: Sequence[dict[str, Any]] | None = None,
    copyable: bool = True,
    prompt_template: str = "",
    variables_schema: dict[str, Any] | None = None,
    template_engine: str | None = None,
    response_language: str = "auto",
    language_notes: str = "",
    generation_config: dict[str, Any] | None = None,
    tool_rules: Sequence[dict[str, Any]] | None = None,
    skill_defaults: Sequence[dict[str, Any]] | None = None,
    locales: Sequence[dict[str, Any]] | None = None,
    status: str | None = None,
    seed_key: str | None = None,
    forked_from_id: str | None = None,
) -> AiPersona:
    if scope not in {item.value for item in PersonaScope}:
        raise PersonaError("invalid_scope", "scope must be system or user")
    if scope == PersonaScope.USER.value and (not user_id or not profile_id):
        raise PersonaError("invalid_scope", "user personas need a caller and profile")
    if scope == PersonaScope.SYSTEM.value and (user_id or profile_id):
        raise PersonaError("invalid_scope", "system personas carry no owner")
    name, description = validate_persona_metadata(
        name=name,
        description=description,
        icon=icon,
        accent=accent,
        language_notes=language_notes,
    )
    clean_avatar = validate_persona_avatar(avatar)
    clean_tags = validate_persona_tags(tags)
    normalized = normalize_persona_name(name)
    _ensure_unique_name(
        db,
        normalized,
        scope=scope,
        user_id=user_id,
        profile_id=profile_id,
    )
    engine, schema = validate_persona_save(
        template=prompt_template,
        variables_schema=variables_schema,
        template_engine=template_engine,
    )
    generation = validate_generation_config(generation_config)
    response_language = validate_response_language(response_language)
    rules = validate_tool_rules(list(tool_rules or []))
    check_persona_tool_escalation([key for key, _mode in rules], ToolRuntime())
    skills = validate_skill_defaults(db, list(skill_defaults or []))
    clean_locales = validate_locales(list(locales or []))
    resolved_status = status or (
        PersonaStatus.PUBLISHED.value
        if scope == PersonaScope.USER.value
        else PersonaStatus.DRAFT.value
    )
    if resolved_status not in {item.value for item in PersonaStatus}:
        raise PersonaError("invalid_status", f"unknown status '{resolved_status}'")
    if scope == PersonaScope.USER.value and resolved_status != PersonaStatus.PUBLISHED.value:
        raise PersonaError("invalid_status", "personal personas are always published")
    persona = AiPersona(
        key=_unique_key(
            db,
            persona_key_base(name),
            scope=scope,
            user_id=user_id,
            profile_id=profile_id,
        ),
        seed_key=seed_key,
        scope=scope,
        user_id=user_id,
        scope_ref=profile_id,
        name=name,
        name_normalized=normalized,
        description=description,
        icon=icon,
        accent=accent,
        avatar=clean_avatar,
        tags=clean_tags,
        status=resolved_status,
        forked_from_id=forked_from_id,
        copyable=copyable,
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(persona)
    db.flush()
    published = resolved_status == PersonaStatus.PUBLISHED.value
    version = _add_version(
        db,
        persona,
        version=1,
        prompt_template=prompt_template,
        template_engine=engine,
        variables_schema=schema,
        response_language=response_language,
        language_notes=language_notes,
        generation_config=generation,
        rules=rules,
        skills=skills,
        locales=clean_locales,
        published=published,
        created_by=actor_id,
    )
    if published:
        persona.current_version_id = version.id
    db.flush()
    return persona


def update_persona(
    db: Session,
    persona: AiPersona,
    *,
    actor_id: str | None,
    name: str | None = None,
    description: str | None = None,
    icon: str | None = None,
    accent: str | None = None,
    avatar: dict[str, Any] | _AvatarOmitted | None = _AVATAR_OMITTED,
    tags: Sequence[dict[str, Any]] | None = None,
    copyable: bool | None = None,
    prompt_template: str | None = None,
    variables_schema: dict[str, Any] | None = None,
    template_engine: str | None = None,
    response_language: str | None = None,
    language_notes: str | None = None,
    generation_config: dict[str, Any] | None = None,
    tool_rules: Sequence[dict[str, Any]] | None = None,
    skill_defaults: Sequence[dict[str, Any]] | None = None,
    locales: Sequence[dict[str, Any]] | None = None,
) -> AiPersonaVersion:
    source = _source_version(db, persona)
    next_version = (source.version + 1) if source is not None else 1
    resolved_name = name if name is not None else persona.name
    resolved_description = description if description is not None else persona.description
    resolved_icon = icon if icon is not None else persona.icon
    resolved_accent = accent if accent is not None else persona.accent
    resolved_avatar = (
        validate_persona_avatar(avatar)
        if not isinstance(avatar, _AvatarOmitted)
        else (dict(persona.avatar) if persona.avatar is not None else None)
    )
    resolved_tags = (
        validate_persona_tags(tags)
        if tags is not None
        else [dict(tag) for tag in (persona.tags or [])]
    )
    resolved_name, resolved_description = validate_persona_metadata(
        name=resolved_name,
        description=resolved_description,
        icon=resolved_icon,
        accent=resolved_accent,
        language_notes=(
            language_notes
            if language_notes is not None
            else (source.language_notes if source is not None else "")
        ),
    )
    normalized = normalize_persona_name(resolved_name)
    _ensure_unique_name(
        db,
        normalized,
        scope=persona.scope,
        user_id=persona.user_id,
        profile_id=persona.scope_ref,
        exclude_id=persona.id,
    )
    prompt = (
        prompt_template
        if prompt_template is not None
        else (source.prompt_template if source is not None else "")
    )
    schema = (
        variables_schema
        if variables_schema is not None
        else (dict(source.variables_schema) if source is not None else {})
    )
    engine, schema = validate_persona_save(
        template=prompt,
        variables_schema=schema,
        template_engine=template_engine,
    )
    resolved_language = validate_response_language(
        response_language
        if response_language is not None
        else (source.response_language if source is not None else "auto")
    )
    notes = (
        language_notes
        if language_notes is not None
        else (source.language_notes if source is not None else "")
    )
    generation = validate_generation_config(
        generation_config
        if generation_config is not None
        else (dict(source.generation_config) if source is not None else {})
    )
    rules = (
        validate_tool_rules(list(tool_rules))
        if tool_rules is not None
        else _source_rules(db, source)
    )
    check_persona_tool_escalation([key for key, _mode in rules], ToolRuntime())
    skills = (
        validate_skill_defaults(db, list(skill_defaults))
        if skill_defaults is not None
        else _source_skills(db, source)
    )
    clean_locales = (
        validate_locales(list(locales)) if locales is not None else _source_locales(db, source)
    )
    published = persona.scope == PersonaScope.USER.value
    version = _add_version(
        db,
        persona,
        version=next_version,
        prompt_template=prompt,
        template_engine=engine,
        variables_schema=schema,
        response_language=resolved_language,
        language_notes=notes,
        generation_config=generation,
        rules=rules,
        skills=skills,
        locales=clean_locales,
        published=published,
        created_by=actor_id,
    )
    persona.name = resolved_name
    persona.name_normalized = normalized
    persona.description = resolved_description
    persona.icon = resolved_icon
    persona.accent = resolved_accent
    persona.avatar = cast(PersonaAvatarDict | None, resolved_avatar)
    persona.tags = cast(PersonaTagList, resolved_tags)
    if copyable is not None:
        persona.copyable = copyable
    persona.updated_by = actor_id
    if published:
        persona.current_version_id = version.id
        persona.status = PersonaStatus.PUBLISHED.value
    db.flush()
    return version


def replace_locales(
    db: Session,
    persona: AiPersona,
    *,
    actor_id: str | None,
    locales: Sequence[dict[str, Any]],
) -> AiPersonaVersion:
    source = _source_version(db, persona)
    if source is None:
        raise PersonaError("version_not_found", "persona has no version")
    clean = validate_locales(list(locales))
    _write_locales(db, source, clean)
    persona.updated_by = actor_id
    db.flush()
    return source


def delete_persona(db: Session, persona: AiPersona, *, actor_id: str | None) -> None:
    persona.deleted_at = utcnow()
    persona.updated_by = actor_id
    db.flush()


def duplicate_persona(
    db: Session,
    source: AiPersona,
    *,
    user_id: str,
    profile_id: str,
    actor_id: str,
    name: str | None = None,
) -> tuple[AiPersona, list[str]]:
    if not source.copyable:
        raise PersonaError("not_copyable", "this persona cannot be copied")
    version = _source_version(db, source)
    if version is None:
        raise PersonaError("version_not_found", "persona has no version")
    known_tools = {entry.tool_key for entry in tool_registry(ToolRuntime())}
    rules = _source_rules(db, version)
    kept_rules = [(key, mode) for key, mode in rules if key in known_tools]
    dropped = sorted(key for key, _mode in rules if key not in known_tools)
    target_name = (name or f"{source.name} copy").strip()[:PERSONA_NAME_MAX]
    counter = 2
    while (
        db.scalars(
            select(AiPersona).where(
                AiPersona.scope == PersonaScope.USER.value,
                AiPersona.user_id == user_id,
                AiPersona.scope_ref == profile_id,
                AiPersona.name_normalized == normalize_persona_name(target_name),
                AiPersona.deleted_at.is_(None),
            )
        ).first()
        is not None
    ):
        suffix = f" {counter}"
        target_name = f"{(name or source.name)[: PERSONA_NAME_MAX - len(suffix)]}{suffix}"
        counter += 1
    skills = _source_skills(db, version)
    locales = _source_locales(db, version)
    persona = create_persona(
        db,
        scope=PersonaScope.USER.value,
        user_id=user_id,
        profile_id=profile_id,
        actor_id=actor_id,
        name=target_name,
        description=source.description,
        icon=source.icon,
        accent=source.accent,
        avatar=dict(source.avatar) if source.avatar is not None else None,
        tags=[dict(tag) for tag in (source.tags or [])],
        copyable=True,
        prompt_template=version.prompt_template,
        variables_schema=dict(version.variables_schema or {}),
        # A copy is user-authored: the sandbox engine is seed-only, so never
        # carry it across the copy boundary. The restricted validator decides
        # whether the source text is copyable.
        template_engine=RESTRICTED_ENGINE,
        response_language=version.response_language,
        language_notes=version.language_notes,
        generation_config=dict(version.generation_config or {}),
        tool_rules=[{"tool_key": key, "mode": mode} for key, mode in kept_rules],
        skill_defaults=[
            {
                "skill_key": entry["skill_key"],
                "skill_version_id": entry.get("skill_version_id"),
                "activation": entry["activation"],
                "variables": entry.get("variables") or {},
                "priority": entry.get("priority", 0),
            }
            for entry in skills
        ],
        locales=locales,
        status=PersonaStatus.PUBLISHED.value,
        forked_from_id=source.id,
    )
    return persona, dropped


def set_user_default(
    db: Session,
    *,
    user_id: str,
    profile_id: str,
    persona_id: str,
    actor_id: str | None,
) -> AiPersonaDefault:
    ensure_user_default_change_allowed(db)
    persona = _visible_persona(db, persona_id, user_id=user_id, profile_id=profile_id)
    if persona is None or persona.status != PersonaStatus.PUBLISHED.value:
        raise PersonaError("persona_unavailable", "persona is not available")
    row = db.scalars(
        select(AiPersonaDefault).where(
            AiPersonaDefault.scope == PersonaScope.USER.value,
            AiPersonaDefault.user_id == user_id,
            AiPersonaDefault.scope_ref == profile_id,
        )
    ).first()
    if row is None:
        row = AiPersonaDefault(
            scope=PersonaScope.USER.value,
            user_id=user_id,
            scope_ref=profile_id,
            persona_id=persona.id,
            created_by=actor_id,
        )
        db.add(row)
    else:
        row.persona_id = persona.id
    db.flush()
    return row


def set_system_default(
    db: Session,
    *,
    persona_id: str,
    actor_id: str | None,
    locked: bool | None = None,
) -> AiPersonaDefault:
    persona = db.get(AiPersona, persona_id)
    if (
        persona is None
        or persona.deleted_at is not None
        or persona.scope != PersonaScope.SYSTEM.value
        or persona.status != PersonaStatus.PUBLISHED.value
    ):
        raise PersonaError("persona_unavailable", "persona is not available")
    row = db.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == PersonaScope.SYSTEM.value)
    ).first()
    if row is None:
        row = AiPersonaDefault(
            scope=PersonaScope.SYSTEM.value,
            persona_id=persona.id,
            created_by=actor_id,
            locked=bool(locked),
        )
        db.add(row)
    else:
        row.persona_id = persona.id
        if locked is not None:
            row.locked = locked
    db.flush()
    return row


def set_system_default_locked(db: Session, *, locked: bool) -> AiPersonaDefault:
    row = db.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == PersonaScope.SYSTEM.value)
    ).first()
    if row is None:
        raise PersonaError("default_not_found", "no system default is set")
    row.locked = locked
    db.flush()
    return row


def default_for_user(
    db: Session, *, user_id: str, profile_id: str
) -> tuple[AiPersona | None, AiPersonaDefault | None, str]:
    row = db.scalars(
        select(AiPersonaDefault).where(
            AiPersonaDefault.scope == PersonaScope.USER.value,
            AiPersonaDefault.user_id == user_id,
            AiPersonaDefault.scope_ref == profile_id,
        )
    ).first()
    if row is not None:
        persona = _visible_persona(db, row.persona_id, user_id=user_id, profile_id=profile_id)
        if persona is not None and persona.status == PersonaStatus.PUBLISHED.value:
            return persona, row, "user"
    system_row = db.scalars(
        select(AiPersonaDefault).where(AiPersonaDefault.scope == PersonaScope.SYSTEM.value)
    ).first()
    if system_row is not None:
        persona = _visible_persona(
            db, system_row.persona_id, user_id=user_id, profile_id=profile_id
        )
        if persona is not None and persona.status == PersonaStatus.PUBLISHED.value:
            return persona, system_row, "system"
    persona, source = _default_persona(db, user_id=user_id, profile_id=profile_id)
    return persona, system_row, source


def publish_persona(
    db: Session,
    persona: AiPersona,
    *,
    actor_id: str | None,
    confirm_diff_hash: str,
) -> AiPersonaVersion:
    current = pointer_version(db, persona)
    latest = _latest_version(db, persona.id)
    if latest is None:
        raise PersonaError("version_not_found", "persona has no version")
    if current is not None and latest.id == current.id:
        raise PersonaError("no_draft", "there is no draft version to publish")
    expected = persona_diff_hash(db, persona)
    if confirm_diff_hash != expected:
        raise PersonaError("diff_changed", "the diff changed; reload before publishing")
    latest.published_at = utcnow()
    persona.current_version_id = latest.id
    persona.status = PersonaStatus.PUBLISHED.value
    persona.updated_by = actor_id
    db.flush()
    return latest


def archive_persona(db: Session, persona: AiPersona, *, actor_id: str | None) -> None:
    persona.status = PersonaStatus.ARCHIVED.value
    persona.updated_by = actor_id
    db.flush()


def restore_persona_version(
    db: Session,
    persona: AiPersona,
    *,
    source_version: AiPersonaVersion,
    actor_id: str | None,
) -> AiPersonaVersion:
    latest = latest_version(db, persona)
    next_version = (latest.version + 1) if latest is not None else 1
    engine, schema = validate_persona_save(
        template=source_version.prompt_template,
        variables_schema=dict(source_version.variables_schema or {}),
        template_engine=source_version.template_engine,
    )
    generation = validate_generation_config(dict(source_version.generation_config or {}))
    version = _add_version(
        db,
        persona,
        version=next_version,
        prompt_template=source_version.prompt_template,
        template_engine=engine,
        variables_schema=schema,
        response_language=validate_response_language(source_version.response_language),
        language_notes=source_version.language_notes,
        generation_config=generation,
        rules=_source_rules(db, source_version),
        skills=_source_skills(db, source_version),
        locales=_source_locales(db, source_version),
        published=False,
        created_by=actor_id,
    )
    persona.updated_by = actor_id
    db.flush()
    return version


def move_persona_to_draft(
    db: Session,
    persona: AiPersona,
    *,
    actor_id: str | None,
) -> AiPersonaVersion:
    """Move a published/archived persona back to draft without mutating history.

    A new immutable version is copied from the current published pointer, the
    pointer is cleared and the persona status becomes ``draft``. New
    conversations therefore fall back to the next scope (a draft is never
    selectable), while existing pinned conversations keep resolving the last
    published version (``resolve_turn_persona``). Historical versions,
    locales, tool rules and skills are never touched.
    """
    source = pointer_version(db, persona)
    if source is None or source.published_at is None:
        raise PersonaError(
            "no_published_version",
            "persona has no published version to move to draft",
        )
    latest = latest_version(db, persona)
    next_version = (latest.version + 1) if latest is not None else 1
    engine, schema = validate_persona_save(
        template=source.prompt_template,
        variables_schema=dict(source.variables_schema or {}),
        template_engine=source.template_engine,
    )
    generation = validate_generation_config(dict(source.generation_config or {}))
    version = _add_version(
        db,
        persona,
        version=next_version,
        prompt_template=source.prompt_template,
        template_engine=engine,
        variables_schema=schema,
        response_language=validate_response_language(source.response_language),
        language_notes=source.language_notes,
        generation_config=generation,
        rules=_source_rules(db, source),
        skills=_source_skills(db, source),
        locales=_source_locales(db, source),
        published=False,
        created_by=actor_id,
    )
    persona.current_version_id = None
    persona.status = PersonaStatus.DRAFT.value
    persona.updated_by = actor_id
    db.flush()
    return version


def persona_diff_hash(db: Session, persona: AiPersona) -> str:
    current = pointer_version(db, persona)
    latest = latest_version(db, persona)
    payload = {
        "persona_id": persona.id,
        "current_version_id": current.id if current is not None else None,
        "current_hash": current.content_hash if current is not None else None,
        "latest_version_id": latest.id if latest is not None else None,
        "latest_hash": latest.content_hash if latest is not None else None,
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def persona_version_diff(
    db: Session, persona: AiPersona, version: AiPersonaVersion
) -> dict[str, Any]:
    import difflib

    base = pointer_version(db, persona)
    base_prompt = base.prompt_template if base is not None else ""
    prompt_diff = "\n".join(
        difflib.unified_diff(
            base_prompt.splitlines(),
            version.prompt_template.splitlines(),
            fromfile=f"v{base.version}" if base is not None else "empty",
            tofile=f"v{version.version}",
            lineterm="",
        )
    )
    return {
        "from_version": base.version if base is not None else None,
        "to_version": version.version,
        "prompt": prompt_diff,
        "tools": {
            "before": _source_rules(db, base),
            "after": _source_rules(db, version),
        },
        "skills": {
            "before": [
                {key: entry[key] for key in ("skill_key", "activation", "priority")}
                for entry in _source_skills(db, base)
            ],
            "after": [
                {key: entry[key] for key in ("skill_key", "activation", "priority")}
                for entry in _source_skills(db, version)
            ],
        },
        "content_hash": version.content_hash,
        "diff_hash": persona_diff_hash(db, persona),
    }


def proposal_persona_replay(db: Session, proposal: ChatProposal) -> dict[str, Any]:
    """Replay args for a HITL proposal: use its frozen turn snapshot.

    Study applies proposals deterministically, so approval does not render a
    prompt; if a resume/replay path needs one, this is the only accepted
    source of the persona/version/locale/variables (never a re-read clock).
    """
    version = (
        db.get(AiPersonaVersion, proposal.persona_version_id)
        if proposal.persona_version_id
        else None
    )
    return {
        "persona_override": version.persona_id if version is not None else None,
        "persona_override_locale": proposal.persona_locale,
        "persona_override_version": version.id if version is not None else None,
        "persona_override_snapshot": (
            dict(proposal.variable_snapshot) if proposal.variable_snapshot else None
        ),
    }


def check_pinned_persona(
    db: Session,
    chat_session: ChatSession,
    *,
    user_id: str,
    profile_id: str,
) -> None:
    """Block send when the conversation's pinned persona is gone.

    Archived personas keep working; a tombstoned/deleted or foreign pin is
    ``persona_unavailable`` (409).
    """
    if chat_session.persona_id is None:
        return
    pinned = db.get(AiPersona, chat_session.persona_id)
    if pinned is None or pinned.deleted_at is not None:
        raise PersonaUnavailable()
    if (
        _visible_persona(db, chat_session.persona_id, user_id=user_id, profile_id=profile_id)
        is None
    ):
        raise PersonaUnavailable()


def persona_tool_catalog(runtime: ToolRuntime) -> list[ToolRegistryEntry]:
    """The caller-visible catalog: only persona-selectable rows."""
    return [entry for entry in tool_registry(runtime) if entry.persona_selectable]


def persona_tool_runtime_from_profile(
    db: Session,
    profile_id: str,
    *,
    has_course: bool = False,
    has_registry: bool = False,
    quizme: bool = False,
) -> ToolRuntime:
    """Per-turn availability from the bound profile's provider config."""
    from ...extensions.search.discovery import resolve_providers
    from ...extensions.search.provider import list_search_providers

    providers = list_search_providers(db, profile_id)
    has_search = any(provider.get("enabled", True) for provider in providers)
    has_discovery = bool(resolve_providers(db, profile_id))
    return ToolRuntime(
        has_course=has_course,
        has_registry=has_registry,
        has_search=has_search,
        has_discovery=has_discovery,
        quizme=quizme,
    )


__all__ = [
    "FULL_TOOL_DOC_VERSION",
    "PERSONAS_FLAG_KEY",
    "PERSONA_ACCENTS",
    "PERSONA_ICONS",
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
    "archive_persona",
    "assign_template_engine",
    "attribution_fields",
    "audit_persona_selection",
    "build_variable_snapshot",
    "check_persona_tool_escalation",
    "check_pinned_persona",
    "check_skill_activation",
    "compose_system_base",
    "create_persona",
    "current_version",
    "default_for_user",
    "delete_persona",
    "duplicate_persona",
    "effective_persona_variables",
    "ensure_user_default_change_allowed",
    "latest_version",
    "list_system_personas",
    "list_visible_personas",
    "normalize_persona_name",
    "persona_diff_hash",
    "persona_for_read",
    "persona_for_write",
    "persona_key_base",
    "persona_language",
    "persona_locales",
    "persona_skill_defaults",
    "persona_tool_catalog",
    "persona_tool_rules",
    "persona_tool_runtime_from_profile",
    "persona_version_diff",
    "persona_versions",
    "personas_enabled",
    "pointer_version",
    "prompt_hash",
    "proposal_persona_replay",
    "publish_persona",
    "quiz_doc_for",
    "record_persona_audit",
    "record_persona_tool_denial",
    "render_persona_overlay",
    "replace_locales",
    "resolve_tool_policy",
    "resolve_turn_persona",
    "restore_persona_version",
    "runtime_entitlement",
    "set_system_default",
    "set_system_default_locked",
    "set_user_default",
    "system_default_locked",
    "tool_registry",
    "tool_surface",
    "trace_persona",
    "update_persona",
    "validate_generation_config",
    "validate_locales",
    "validate_persona_avatar",
    "validate_persona_metadata",
    "validate_persona_save",
    "validate_persona_tags",
    "validate_persona_template",
    "validate_persona_variables_schema",
    "validate_response_language",
    "validate_skill_defaults",
    "validate_tool_rules",
    "version_for_persona",
    "visible_persona",
]
