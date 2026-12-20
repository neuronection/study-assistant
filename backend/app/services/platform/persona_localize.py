"""Stateless AI-assisted persona metadata localization (ADR-0087 / plan 250).

Metadata only (name, description, language_notes); never prompts, policies,
tools, skills or tags. The service performs no persona/locale/version writes.
Gateway usage/cost flows through the normal ``persona_localize`` task and
``TaskRunner`` audit row; this module never logs or returns source/generated
text in errors.
"""

from __future__ import annotations

import hashlib
import json
import threading
import unicodedata
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal

import httpx
from sqlalchemy.orm import Session

from ...ai.gateway import BudgetExceeded, LLMGateway, ProviderError, TaskUnassigned
from ...ai.runner import AuditRef, TaskRunner
from ...ai.skills import PERSONA_LOCALIZE_SYSTEM
from ...ai.structured import PersonaLocalizeOut
from ...ai.tasks import TASKS_BY_NAME
from ...core.vocab import ContentLocaleSource, TaskScopePolicy
from ...domain.models import InstanceSetting, TaskAssignment
from .personas import (
    CONTENT_LOCALE_RE,
    PERSONA_DESCRIPTION_MAX,
    PERSONA_LOCALE_CODE_MAX,
    PERSONA_LOCALE_NAME_MAX,
    PERSONA_NAME_MAX,
    PERSONA_NOTES_MAX,
)

PERSONA_LOCALIZE_TASK = "persona_localize"
PERSONA_LOCALIZE_FLAG_KEY = "ai.personas_localize_enabled"
PERSONA_LOCALIZE_MAX_TARGETS = 5
PERSONA_LOCALIZE_RATE_LIMIT = 10
PERSONA_LOCALIZE_RATE_WINDOW_SECONDS = 60.0


class PersonaLocalizeError(ValueError):
    """A typed localization failure with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class LocalizeResult:
    localizations: list[dict[str, str]]
    model_label: str | None = None


class SlidingWindowLimiter:
    """Small per-user sliding-window limiter (thread-safe)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self._limit = limit
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self._window:
                hits.popleft()
            if len(hits) >= self._limit:
                return False
            hits.append(now)
            return True


class InFlightGuard:
    """Short-lived request-hash dedupe for concurrent duplicate requests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: set[tuple[str, str]] = set()

    def acquire(self, key: tuple[str, str]) -> bool:
        with self._lock:
            if key in self._keys:
                return False
            self._keys.add(key)
            return True

    def release(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._keys.discard(key)


_INFLIGHT = InFlightGuard()


def persona_localize_enabled(db: Session) -> bool:
    row = db.get(InstanceSetting, PERSONA_LOCALIZE_FLAG_KEY)
    if row is None:
        return False
    return str(row.value).strip().lower() in {"1", "true", "on", "yes"}


def localize_task_assigned(db: Session, owner_user_id: str | None = None) -> bool:
    """Both the feature flag and a per-task model assignment are required."""
    task_def = TASKS_BY_NAME[PERSONA_LOCALIZE_TASK]
    can_use_owner = (
        task_def.scope_policy is TaskScopePolicy.USER_OVERRIDABLE and owner_user_id is not None
    )
    if can_use_owner:
        from ...domain.models import UserTaskAssignment

        user_assignment = db.get(UserTaskAssignment, (owner_user_id, PERSONA_LOCALIZE_TASK))
        if user_assignment is not None and (
            user_assignment.model_id is not None or user_assignment.fallback_model_id is not None
        ):
            return True
    assignment = db.get(TaskAssignment, PERSONA_LOCALIZE_TASK)
    if assignment is None:
        return False
    return assignment.model_id is not None or assignment.fallback_model_id is not None


def localize_availability(
    db: Session, *, owner_user_id: str | None = None
) -> tuple[bool, Literal["disabled", "unassigned"] | None]:
    if not persona_localize_enabled(db):
        return False, "disabled"
    if not localize_task_assigned(db, owner_user_id=owner_user_id):
        return False, "unassigned"
    return True, None


def _invalid(message: str) -> PersonaLocalizeError:
    return PersonaLocalizeError("localize_invalid_request", message)


def _clean_metadata_text(
    value: Any,
    *,
    label: str,
    max_length: int,
    allow_empty: bool,
) -> str:
    if not isinstance(value, str):
        raise _invalid(f"{label} must be a string")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    for character in normalized:
        if character in {"<", ">"}:
            raise _invalid(f"{label} must be plain text")
        if unicodedata.category(character) in {"Cc", "Cf", "Cs"}:
            if character in {"\n", "\t"} and label != "name":
                continue
            raise _invalid(f"{label} contains unsupported control characters")
    cleaned = " ".join(normalized.split())
    if len(cleaned) > max_length:
        raise _invalid(f"{label} exceeds {max_length} characters")
    if not allow_empty and not cleaned:
        raise _invalid(f"{label} must not be empty")
    return cleaned


def _clean_locale_code(value: Any, *, label: str = "locale") -> str:
    if not isinstance(value, str):
        raise _invalid(f"{label} must be a string")
    code = value.strip()
    if len(code) > PERSONA_LOCALE_CODE_MAX or CONTENT_LOCALE_RE.match(code) is None:
        raise _invalid(f"{label} is not a valid locale tag")
    return code


def _validate_request(
    *,
    source_locale: str,
    source: Mapping[str, Any],
    target_locales: Sequence[str],
) -> tuple[str, dict[str, str], list[str]]:
    clean_source_locale = _clean_locale_code(source_locale, label="source_locale")
    if not isinstance(source, Mapping):
        raise _invalid("source metadata must be an object")
    allowed_source_fields = {"name", "description", "language_notes"}
    if set(source) - allowed_source_fields:
        raise _invalid("source metadata contains unknown fields")
    clean_source = {
        "name": _clean_metadata_text(
            source.get("name"),
            label="source name",
            max_length=PERSONA_NAME_MAX,
            allow_empty=False,
        ),
        "description": _clean_metadata_text(
            source.get("description", ""),
            label="source description",
            max_length=PERSONA_DESCRIPTION_MAX,
            allow_empty=True,
        ),
        "language_notes": _clean_metadata_text(
            source.get("language_notes", ""),
            label="source language_notes",
            max_length=PERSONA_NOTES_MAX,
            allow_empty=True,
        ),
    }
    if not isinstance(target_locales, Sequence) or isinstance(target_locales, (str, bytes)):
        raise _invalid("target_locales must be a list")
    if not 1 <= len(target_locales) <= PERSONA_LOCALIZE_MAX_TARGETS:
        raise _invalid(f"target_locales must contain 1-{PERSONA_LOCALIZE_MAX_TARGETS} locales")
    clean_targets: list[str] = []
    for raw in target_locales:
        code = _clean_locale_code(raw, label="target locale")
        if code == clean_source_locale:
            raise _invalid("target locales must differ from the source locale")
        if code in clean_targets:
            raise _invalid("target locales must be distinct")
        clean_targets.append(code)
    return clean_source_locale, clean_source, clean_targets


def _parse_output(
    draft: Any,
    targets: Sequence[str],
) -> tuple[list[dict[str, str]] | None, list[str]]:
    """Validate untrusted model output; return safe typed problem strings."""
    if not isinstance(draft, dict):
        return None, ["output must be a JSON object"]
    problems: list[str] = []
    if set(draft) - {"localizations"}:
        problems.append("output contains an unsupported top-level field")
    raw_items = draft.get("localizations")
    if not isinstance(raw_items, list):
        return None, [*problems, "localizations must be a list"]
    if len(raw_items) != len(targets):
        problems.append("localizations must contain exactly the requested target locales")
    allowed_item_fields = {"locale", "name", "description", "language_notes"}
    items_by_locale: dict[str, dict[str, str]] = {}
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            problems.append("each localization must be an object")
            continue
        if set(raw_item) - allowed_item_fields:
            problems.append("localization contains an unsupported field")
            continue
        raw_locale = raw_item.get("locale")
        if not isinstance(raw_locale, str):
            problems.append("localization locale must be a string")
            continue
        locale = raw_locale.strip()
        if locale not in targets:
            problems.append("localization returned an unrequested locale")
            continue
        if locale in items_by_locale:
            problems.append(f"localization {locale} is duplicated")
            continue
        raw_name = raw_item.get("name")
        raw_description = raw_item.get("description", "")
        raw_notes = raw_item.get("language_notes", "")
        if not all(isinstance(value, str) for value in (raw_name, raw_description, raw_notes)):
            problems.append(f"localization {locale} fields must be strings")
            continue
        try:
            name = _clean_metadata_text(
                raw_name,
                label="name",
                max_length=PERSONA_LOCALE_NAME_MAX,
                allow_empty=False,
            )
            description = _clean_metadata_text(
                raw_description,
                label="description",
                max_length=PERSONA_DESCRIPTION_MAX,
                allow_empty=True,
            )
            language_notes = _clean_metadata_text(
                raw_notes,
                label="language_notes",
                max_length=PERSONA_NOTES_MAX,
                allow_empty=True,
            )
        except PersonaLocalizeError:
            problems.append(f"localization {locale} contains invalid or unsafe text")
            continue
        items_by_locale[locale] = {
            "locale": locale,
            "name": name,
            "description": description,
            "language_notes": language_notes,
        }
    for target in targets:
        if target not in items_by_locale and not any(
            f"localization {target}" in problem for problem in problems
        ):
            problems.append(f"localization {target} is missing")
    if problems:
        return None, problems
    return [items_by_locale[target] for target in targets], []


def _request_hash(
    *,
    source_locale: str,
    source: Mapping[str, str],
    target_locales: Sequence[str],
) -> str:
    payload = {
        "source_locale": source_locale,
        "source": dict(source),
        "target_locales": sorted(target_locales),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def localize_persona_metadata(
    db: Session,
    gateway: LLMGateway,
    *,
    actor_id: str,
    owner_user_id: str | None = None,
    request_id: str,
    source_locale: str,
    source: Mapping[str, Any],
    target_locales: Sequence[str],
) -> LocalizeResult:
    clean_source_locale, clean_source, clean_targets = _validate_request(
        source_locale=source_locale,
        source=source,
        target_locales=target_locales,
    )
    available, reason = localize_availability(db, owner_user_id=owner_user_id)
    if not available:
        if reason == "disabled":
            raise PersonaLocalizeError(
                "localize_disabled", "AI persona localization is disabled by the administrator"
            )
        raise PersonaLocalizeError(
            "localize_unassigned",
            "no model is assigned to the persona localization task",
        )

    request_hash = _request_hash(
        source_locale=clean_source_locale,
        source=clean_source,
        target_locales=clean_targets,
    )
    key = (actor_id, request_hash)
    if not _INFLIGHT.acquire(key):
        raise PersonaLocalizeError(
            "localize_in_progress",
            "an identical localization request is already in progress",
        )
    try:
        user_payload = json.dumps(
            {
                "source_locale": clean_source_locale,
                "source": clean_source,
                "target_locales": clean_targets,
            },
            ensure_ascii=False,
            sort_keys=True,
        )

        def validate(draft: dict[str, Any]) -> list[str]:
            _items, problems = _parse_output(draft, clean_targets)
            return problems

        runner = TaskRunner(db, gateway, owner_user_id=owner_user_id)
        try:
            result = runner.run_json(
                task=PERSONA_LOCALIZE_TASK,
                prompt=user_payload,
                validate=validate,
                fallback_system=PERSONA_LOCALIZE_SYSTEM,
                max_rounds=1,
                schema=PersonaLocalizeOut,
                audit=AuditRef(PERSONA_LOCALIZE_TASK, request_id, "localize"),
            )
        except TaskUnassigned as error:
            raise PersonaLocalizeError(
                "localize_unassigned",
                "no model is assigned to the persona localization task",
            ) from error
        except BudgetExceeded as error:
            raise PersonaLocalizeError(
                "localize_budget_exceeded",
                "the persona localization task budget is exhausted",
            ) from error
        except ProviderError as error:
            raise PersonaLocalizeError(
                "localize_provider_error",
                "the localization provider is unavailable",
            ) from error
        except (TimeoutError, ConnectionError, httpx.HTTPError) as error:
            raise PersonaLocalizeError(
                "localize_provider_error",
                "the localization provider is unavailable",
            ) from error
        except PersonaLocalizeError:
            raise
        except ValueError as error:
            raise PersonaLocalizeError(
                "localize_invalid_output",
                "the model returned invalid localizations",
            ) from error
        items, problems = _parse_output(result.draft, clean_targets)
        if result.problems or problems or items is None:
            raise PersonaLocalizeError(
                "localize_invalid_output",
                "the model returned invalid localizations",
            )
        for item in items:
            item["source"] = ContentLocaleSource.MACHINE.value
        return LocalizeResult(localizations=items, model_label=result.model_label)
    finally:
        _INFLIGHT.release(key)


def localize_audit_resource(
    *,
    request_id: str,
    source_locale: str,
    target_locales: Sequence[str],
    persona_id: str | None = None,
    model_label: str | None = None,
) -> str:
    """Audit resource with ids/codes only — never source or generated text."""
    parts = [
        request_id,
        f"src={source_locale}",
        f"tgt={','.join(target_locales)}",
        f"n={len(target_locales)}",
    ]
    if persona_id:
        parts.append(f"persona={persona_id}")
    if model_label:
        parts.append(f"model={model_label}")
    return ":".join(parts)[:500]


__all__ = [
    "PERSONA_LOCALIZE_FLAG_KEY",
    "PERSONA_LOCALIZE_MAX_TARGETS",
    "PERSONA_LOCALIZE_RATE_LIMIT",
    "PERSONA_LOCALIZE_RATE_WINDOW_SECONDS",
    "PERSONA_LOCALIZE_TASK",
    "InFlightGuard",
    "LocalizeResult",
    "PersonaLocalizeError",
    "SlidingWindowLimiter",
    "localize_audit_resource",
    "localize_availability",
    "localize_persona_metadata",
    "localize_task_assigned",
    "persona_localize_enabled",
]
