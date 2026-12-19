from dataclasses import dataclass
from typing import Any, cast

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core import secrets
from ...core.vocab import Capability, ProviderScope, TaskScopePolicy
from ...domain.models import (
    AiModel,
    CourseDefaultTaskAssignment,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    Provider,
    TaskAssignment,
    User,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
    utcnow,
)
from ...domain.payloads import ProviderStatus
from ..decide.types import (
    DECISION_DEFAULT_SLOT,
    DECISION_SLOT_PREFIX,
    DECISION_SLOTS,
    decision_slot_capability,
    transport_decision_caps,
)
from ..scope import (
    expected_keyring_ref,
    read_provider_secret,
    validate_provider_scope,
)
from ..tasks import capability_scope_policy, default_scope_policy
from .errors import sanitize_provider_error

PROVIDER_TYPES = ("google", "openai_compatible", "anthropic", "decision")

CAPABILITY_REQUIRES = tuple(
    capability.value for capability in Capability if capability is not Capability.DECISION
)

# ADR-0036 §1: the `decision` default slot joins the vocabulary beside the
# four kind overrides — one `DefaultTaskAssignment` on requires='decision'.
DEFAULT_REQUIRES = (*CAPABILITY_REQUIRES, DECISION_DEFAULT_SLOT, *DECISION_SLOTS)

DEFAULT_BASE_URLS: dict[str, str] = {
    "google": "https://generativelanguage.googleapis.com",
    "anthropic": "https://api.anthropic.com",
}

DETECT_TARGETS: dict[str, tuple[str, ...]] = {
    "ollama": ("http://localhost:11434/v1",),
    "llama_cpp": ("http://localhost:8080/v1", "http://localhost:8081/v1"),
    "lm_studio": ("http://localhost:1234/v1",),
}

DETECT_ENGINE_NAMES: dict[str, str] = {
    "ollama": "Ollama (local)",
    "llama_cpp": "llama.cpp (local)",
    "lm_studio": "LM Studio (local)",
}

DETECT_CONNECT_TIMEOUT = 0.3
DETECT_READ_TIMEOUT = 1.5


class ProviderError(ValueError):
    pass


def system_only_task_error(task: str) -> ProviderError:
    return ProviderError(f"task '{task}' is system-only and cannot be overridden")


def system_only_default_error(requires: str) -> ProviderError:
    return ProviderError(f"'{requires}' is system-only and cannot be overridden")


class ProviderConflictError(ProviderError):
    """A well-defined duplicate-name / duplicate-model conflict (HTTP 409)."""


def provider_name_taken(
    session: Session,
    name: str,
    *,
    exclude_id: str | None = None,
    scope: str = ProviderScope.SYSTEM.value,
    user_id: str | None = None,
) -> bool:
    """True when another provider in the same scope already carries ``name``."""
    if scope == ProviderScope.USER.value and user_id is None:
        raise ProviderError("personal provider requires an owner")
    stmt = select(Provider.id).where(
        func.lower(func.trim(Provider.name)) == name.strip().lower(),
        Provider.scope == scope,
    )
    if scope == ProviderScope.USER.value:
        stmt = stmt.where(Provider.user_id == user_id)
    else:
        stmt = stmt.where(Provider.user_id.is_(None))
    if exclude_id is not None:
        stmt = stmt.where(Provider.id != exclude_id)
    return session.scalars(stmt.limit(1)).first() is not None


def _normalize_owner(scope: str, user_id: str | None) -> tuple[str, str | None]:
    if scope == ProviderScope.USER.value:
        if not user_id:
            raise ProviderError("personal provider requires an owner")
        return scope, user_id
    if scope != ProviderScope.SYSTEM.value:
        raise ProviderError(f"provider scope must be one of system, user, not '{scope}'")
    return scope, None


@dataclass(frozen=True)
class RemoteModel:
    external_id: str
    caps: tuple[str, ...]


@dataclass(frozen=True)
class LocalEngineHit:
    preset_id: str
    name: str
    base_url: str
    models: tuple[str, ...]


def _probe_openai_shape(client: httpx.Client, base_url: str) -> tuple[str, ...] | None:
    try:
        response = client.get(f"{base_url}/models")
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return None
    return tuple(
        item["id"] for item in data if isinstance(item, dict) and isinstance(item.get("id"), str)
    )


def detect_local_engines(
    transport: httpx.BaseTransport | None = None,
    configured_base_urls: frozenset[str] | set[str] = frozenset(),
) -> list[LocalEngineHit]:
    hits: list[LocalEngineHit] = []
    with httpx.Client(
        timeout=httpx.Timeout(DETECT_READ_TIMEOUT, connect=DETECT_CONNECT_TIMEOUT),
        transport=transport,
    ) as client:
        for preset_id, base_urls in DETECT_TARGETS.items():
            for base_url in base_urls:
                if base_url in configured_base_urls:
                    break
                models = _probe_openai_shape(client, base_url)
                if models is None:
                    continue
                hits.append(
                    LocalEngineHit(
                        preset_id=preset_id,
                        name=DETECT_ENGINE_NAMES[preset_id],
                        base_url=base_url,
                        models=models,
                    )
                )
                break
    return hits


def infer_caps(external_id: str, methods: list[str] | None = None) -> list[str]:
    name = external_id.lower()
    if "embedding" in name or "bge" in name or (methods is not None and "embedContent" in methods):
        return ["embeddings"]
    stt_hints = ("whisper", "transcribe", "stt")
    if any(hint in name for hint in stt_hints):
        return ["stt"]
    tts_hints = ("tts", "speech", "voice")
    if any(hint in name for hint in tts_hints):
        return ["tts"]
    if methods is not None and "generateContent" not in methods:
        return []
    caps = ["text"]
    vision_hints = (
        "gemini",
        "gpt-4o",
        "gpt-4.1",
        "gpt-4-turbo",
        "gpt-5",
        "gpt-6",
        "claude-3",
        "claude-4",
        "claude-sonnet",
        "claude-opus",
        "claude-haiku",
        "vision",
        "-vl",
        "llava",
        "pixtral",
        "gemma3",
    )
    if any(hint in name for hint in vision_hints):
        caps.append("vision")
    tool_hints = (
        "gpt-4",
        "gpt-5",
        "gpt-6",
        "o3",
        "o4",
        "claude",
        "gemini",
        "deepseek",
        "qwen",
        "llama-3",
        "mistral",
    )
    if any(hint in name for hint in tool_hints):
        caps.append("tools")
    return caps


def fetch_remote_models(
    provider_type: str,
    base_url: str,
    api_key: str | None,
    transport: httpx.BaseTransport | None = None,
) -> list[RemoteModel]:
    with httpx.Client(timeout=30, transport=transport) as client:
        if provider_type == "google":
            headers = {"x-goog-api-key": api_key} if api_key else {}
            response = client.get(
                f"{base_url}/v1beta/models",
                params={"pageSize": 200},
                headers=headers,
            )
            response.raise_for_status()
            items: list[dict[str, Any]] = response.json().get("models", [])
            models = []
            for item in items:
                external_id = item.get("name", "").removeprefix("models/")
                if not external_id:
                    continue
                methods = item.get("supportedGenerationMethods", [])
                caps = infer_caps(external_id, methods)
                if caps:
                    models.append(RemoteModel(external_id=external_id, caps=tuple(caps)))
            return models
        if provider_type == "openai_compatible":
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            response = client.get(f"{base_url}/models", headers=headers)
            response.raise_for_status()
            data = response.json().get("data", [])
            return [
                RemoteModel(external_id=item["id"], caps=tuple(infer_caps(item["id"])))
                for item in data
                if item.get("id")
            ]
        if provider_type == "anthropic":
            headers = {"x-api-key": api_key or "", "anthropic-version": "2023-06-01"}
            response = client.get(f"{base_url}/v1/models", headers=headers)
            response.raise_for_status()
            data = response.json().get("data", [])
            return [
                RemoteModel(external_id=item["id"], caps=tuple(infer_caps(item["id"])))
                for item in data
                if item.get("id")
            ]
    raise ProviderError(f"unknown provider type '{provider_type}'")


class ProvidersService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._pending_secret_cleanups: list[tuple[str, str, str | None]] = []

    def _find(
        self,
        provider_id: str,
        *,
        scope: str = ProviderScope.SYSTEM.value,
        user_id: str | None = None,
    ) -> Provider | None:
        provider = self._session.get(Provider, provider_id)
        if provider is None:
            return None
        scope, user_id = _normalize_owner(scope, user_id)
        if provider.scope != scope:
            return None
        if scope == ProviderScope.USER.value and provider.user_id != user_id:
            return None
        if scope == ProviderScope.SYSTEM.value and provider.user_id is not None:
            return None
        return provider

    def create(
        self,
        *,
        name: str,
        provider_type: str,
        base_url: str | None,
        api_key: str | None,
        enabled: bool = True,
        scope: str = ProviderScope.SYSTEM.value,
        user_id: str | None = None,
    ) -> Provider:
        scope, user_id = _normalize_owner(scope, user_id)
        if scope == ProviderScope.USER.value and self._session.get(User, user_id) is None:
            raise ProviderError("provider owner not found")
        name = name.strip()
        if not name:
            raise ProviderError("provider name is required")
        if provider_name_taken(self._session, name, scope=scope, user_id=user_id):
            raise ProviderConflictError(f"A provider named '{name}' already exists.")
        if provider_type not in PROVIDER_TYPES:
            raise ProviderError(f"provider type must be one of {PROVIDER_TYPES}")
        if scope == ProviderScope.USER.value and provider_type == "decision":
            # Personal presets only; a decision-typed provider is still a
            # preset-owned shape, never a free-form personal create.
            raise ProviderError("personal providers must be created from a preset")
        resolved_base = (base_url or DEFAULT_BASE_URLS.get(provider_type) or "").strip().rstrip("/")
        if not resolved_base:
            raise ProviderError("base URL is required for openai_compatible providers")
        provider = Provider(
            name=name,
            type=provider_type,
            base_url=resolved_base,
            keyring_ref="pending",
            scope=scope,
            user_id=user_id,
            enabled=enabled,
            status=None,
        )
        self._session.add(provider)
        self._session.flush()
        provider.keyring_ref = expected_keyring_ref(scope, str(provider.id), user_id)
        if api_key:
            validate_provider_scope(self._session, provider)
            secrets.set_secret(provider.keyring_ref, api_key)
            from ..decide.registry import clear_decision_resolution_cache

            clear_decision_resolution_cache()
        self._session.flush()
        return provider

    def update(
        self,
        provider_id: str,
        *,
        name: str | None = None,
        base_url: str | None = None,
        enabled: bool | None = None,
        api_key: str | None = None,
        scope: str = ProviderScope.SYSTEM.value,
        user_id: str | None = None,
    ) -> Provider | None:
        provider = self._find(provider_id, scope=scope, user_id=user_id)
        if provider is None:
            return None
        if name is not None:
            name = name.strip()
            if not name:
                raise ProviderError("provider name is required")
            if provider_name_taken(
                self._session,
                name,
                exclude_id=provider.id,
                scope=provider.scope,
                user_id=str(provider.user_id) if provider.user_id else None,
            ):
                raise ProviderConflictError(f"A provider named '{name}' already exists.")
            provider.name = name
        if base_url is not None:
            if provider.scope != ProviderScope.SYSTEM.value:
                raise ProviderError("personal provider base URL cannot be changed")
            provider.base_url = base_url.strip().rstrip("/")
        if enabled is not None:
            provider.enabled = enabled
        if api_key:
            from ..scope import InvalidProviderScope

            try:
                validate_provider_scope(self._session, provider)
            except InvalidProviderScope as error:
                raise ProviderError("provider credential reference is invalid") from error
            secrets.set_secret(provider.keyring_ref, api_key)
            from ..decide.registry import clear_decision_resolution_cache

            clear_decision_resolution_cache()
        self._session.flush()
        return provider

    def delete(
        self,
        provider_id: str,
        *,
        scope: str = ProviderScope.SYSTEM.value,
        user_id: str | None = None,
    ) -> bool:
        provider = self._find(provider_id, scope=scope, user_id=user_id)
        if provider is None:
            return False
        try:
            validated_scope = validate_provider_scope(self._session, provider)
        except Exception as error:
            from ..scope import InvalidProviderScope

            if isinstance(error, InvalidProviderScope):
                raise ProviderError("provider credential reference is invalid") from error
            raise
        model_ids = list(
            self._session.scalars(select(AiModel.id).where(AiModel.provider_id == provider_id))
        )
        for assignment in self._session.scalars(select(TaskAssignment)):
            if assignment.model_id in model_ids:
                assignment.model_id = None
            if assignment.fallback_model_id in model_ids:
                assignment.fallback_model_id = None
        for default_assignment in self._session.scalars(select(DefaultTaskAssignment)):
            if default_assignment.model_id in model_ids:
                default_assignment.model_id = None
            if default_assignment.fallback_model_id in model_ids:
                default_assignment.fallback_model_id = None
        for user_assignment in self._session.scalars(select(UserTaskAssignment)):
            if user_assignment.model_id in model_ids:
                user_assignment.model_id = None
            if user_assignment.fallback_model_id in model_ids:
                user_assignment.fallback_model_id = None
        for user_default in self._session.scalars(select(UserDefaultTaskAssignment)):
            if user_default.model_id in model_ids:
                user_default.model_id = None
            if user_default.fallback_model_id in model_ids:
                user_default.fallback_model_id = None
        for course_assignment in self._session.scalars(select(CourseTaskAssignment)):
            if course_assignment.model_id in model_ids:
                course_assignment.model_id = None
            if course_assignment.fallback_model_id in model_ids:
                course_assignment.fallback_model_id = None
        for course_default in self._session.scalars(select(CourseDefaultTaskAssignment)):
            if course_default.model_id in model_ids:
                course_default.model_id = None
        for model in self._session.scalars(
            select(AiModel).where(AiModel.provider_id == provider_id)
        ):
            self._session.delete(model)
        owner_id = str(provider.user_id) if provider.user_id is not None else None
        self._session.delete(provider)
        self._session.flush()
        # Credential deletion is deferred until the DB transaction commits
        # (plan 243): a rollback must never lose a live key.
        from ..scope import schedule_provider_secret_cleanup

        schedule_provider_secret_cleanup(
            self._session,
            provider_id,
            scope=validated_scope,
            user_id=owner_id,
        )
        from ..decide.registry import clear_decision_resolution_cache

        clear_decision_resolution_cache()
        return True

    def purge_deleted_secrets(self) -> None:
        # Session after_commit performs the cleanup; kept for callers that
        # explicitly flush deferred work after a successful commit.
        self._pending_secret_cleanups.clear()

    def masked_key(self, provider: Provider) -> str | None:
        from ..scope import InvalidProviderScope

        try:
            key = read_provider_secret(self._session, provider)
        except InvalidProviderScope:
            return None
        if key is None:
            return None
        return f"••••{key[-4:]}"

    def api_key(self, provider: Provider) -> str | None:
        from ..scope import InvalidProviderScope

        try:
            return read_provider_secret(self._session, provider)
        except InvalidProviderScope:
            return None

    def record_status(
        self, provider: Provider, *, ok: bool, error: str | None, model_count: int | None = None
    ) -> None:
        safe_error = (
            sanitize_provider_error(error, api_key=self.api_key(provider))
            if error is not None
            else None
        )
        provider.status = cast(
            ProviderStatus,
            {
                "last_tested_at": utcnow().isoformat(),
                "ok": ok,
                "error": safe_error,
                "model_count": model_count,
            },
        )
        self._session.flush()

    def discover(
        self,
        provider: Provider,
        transport: httpx.BaseTransport | None = None,
    ) -> list[AiModel]:
        existing = list(
            self._session.scalars(select(AiModel).where(AiModel.provider_id == provider.id))
        )
        if provider.type == "decision":
            return existing
        remote = fetch_remote_models(
            provider.type, provider.base_url, self.api_key(provider), transport
        )
        known = {model.external_id: model for model in existing}
        seen: set[str] = set()
        personal = getattr(provider, "scope", "system") == "user"
        for item in remote:
            if personal and any(
                capability_scope_policy(cap) is TaskScopePolicy.SYSTEM_ONLY for cap in item.caps
            ):
                continue
            seen.add(item.external_id)
            model = known.get(item.external_id)
            if model is None:
                self._session.add(
                    AiModel(
                        provider_id=provider.id,
                        external_id=item.external_id,
                        label=item.external_id,
                        caps=list(item.caps),
                        enabled=False,
                        missing=False,
                        last_seen_at=utcnow(),
                    )
                )
            else:
                model.missing = False
                model.last_seen_at = utcnow()
        for external_id, model in known.items():
            if external_id not in seen:
                model.missing = True
        self._session.flush()
        return list(
            self._session.scalars(
                select(AiModel)
                .where(AiModel.provider_id == provider.id)
                .order_by(AiModel.external_id)
            )
        )


def _check_capability(
    session: Session,
    model_id: str | None,
    requires: str,
    field: str,
    *,
    system_only: bool = False,
    owner_user_id: str | None = None,
    allow_personal: bool = True,
) -> None:
    if model_id is None:
        return
    model = session.get(AiModel, model_id)
    if model is None:
        raise ProviderError(f"{field} model not found")
    if not model.enabled:
        raise ProviderError(f"{field} model is not enabled")
    provider = session.get(Provider, model.provider_id)
    if provider is None:
        raise ProviderError(f"{field} model not found")
    if system_only or provider.scope == ProviderScope.SYSTEM.value:
        if provider.scope != ProviderScope.SYSTEM.value:
            raise ProviderError(f"{field} model is not available")
    else:
        if (
            not allow_personal
            or owner_user_id is None
            or provider.scope != ProviderScope.USER.value
            or str(provider.user_id) != str(owner_user_id)
        ):
            raise ProviderError(f"{field} model is not available")
    if requires.startswith(DECISION_SLOT_PREFIX):
        capability = decision_slot_capability(requires)
        if capability is None:
            raise ProviderError(f"'{requires}' is not an assignable decision slot")
        if Capability.DECISION.value not in (model.caps or []):
            raise ProviderError("task requires the 'decision' capability")
        declared = transport_decision_caps(model.decision_transport)
        if capability not in declared:
            raise ProviderError(f"the model's transport does not serve '{requires}'")
        return
    if requires == DECISION_DEFAULT_SLOT:
        # ADR-0036 §7: the default must be an explicit decision model whose
        # transport declares decision capabilities; per-kind serviceability
        # is the resolver's honest per-kind check at resolution time.
        if Capability.DECISION.value not in (model.caps or []):
            raise ProviderError("task requires the 'decision' capability")
        if not transport_decision_caps(model.decision_transport):
            raise ProviderError("the model's transport declares no decision capabilities")
        return
    if Capability.DECISION.value in (model.caps or []):
        raise ProviderError("decision models are assigned to decision:* slots only")
    if requires not in (model.caps or []):
        raise ProviderError(f"task requires the '{requires}' capability")
    declared_kinds = [
        cap
        for cap in (model.caps or [])
        if cap in (Capability.EMBEDDINGS.value, Capability.STT.value, Capability.TTS.value)
    ]
    if declared_kinds and requires not in declared_kinds:
        kind = declared_kinds[0]
        raise ProviderError(f"{kind} models are assigned to {kind} tasks only")


def _course_owner_user_id(session: Session, course_id: str) -> str | None:
    from ...domain.models import Course, Profile

    course = session.get(Course, course_id)
    if course is None:
        raise ProviderError(f"course {course_id} not found")
    profile = session.get(Profile, course.profile_id)
    return str(profile.user_id) if profile is not None and profile.user_id else None


def assign_task(
    session: Session,
    task: str,
    model_id: str | None,
    fallback_model_id: str | None,
) -> TaskAssignment:
    from ..tasks import TASKS_BY_NAME

    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise ProviderError(f"unknown task '{task}'")

    _check_capability(session, model_id, task_def.requires, "assigned", system_only=True)
    _check_capability(session, fallback_model_id, task_def.requires, "fallback", system_only=True)
    assignment = session.get(TaskAssignment, task)
    if assignment is None:
        assignment = TaskAssignment(
            task=task, model_id=model_id, fallback_model_id=fallback_model_id
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
        assignment.fallback_model_id = fallback_model_id
    session.flush()
    return assignment


def assign_default_task(
    session: Session,
    requires: str,
    model_id: str | None,
    fallback_model_id: str | None = None,
) -> DefaultTaskAssignment:
    if requires not in DEFAULT_REQUIRES:
        raise ProviderError(f"unknown capability '{requires}'")
    # ADR-0037: capability defaults (incl. `decision`) are single-slot —
    # only the specialist `decision:<kind>` override rows carry fallbacks.
    if fallback_model_id is not None and requires not in DECISION_SLOTS:
        raise ProviderError(
            f"capability defaults are single-slot: '{requires}' carries no fallback — "
            "only decision:<kind> overrides do"
        )

    _check_capability(session, model_id, requires, "assigned", system_only=True)
    _check_capability(session, fallback_model_id, requires, "fallback", system_only=True)
    assignment = session.get(DefaultTaskAssignment, requires)
    if assignment is None:
        assignment = DefaultTaskAssignment(
            requires=requires, model_id=model_id, fallback_model_id=fallback_model_id
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
        assignment.fallback_model_id = fallback_model_id
    session.flush()
    return assignment


def _require_user(session: Session, user_id: str) -> None:
    if session.get(User, user_id) is None:
        raise ProviderError("user not found")


def assign_user_task(
    session: Session,
    user_id: str,
    task: str,
    model_id: str | None,
    fallback_model_id: str | None,
) -> UserTaskAssignment | None:
    from ..tasks import TASKS_BY_NAME

    _require_user(session, user_id)
    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise ProviderError(f"unknown task '{task}'")
    if task_def.scope_policy is TaskScopePolicy.SYSTEM_ONLY:
        raise system_only_task_error(task)
    _check_capability(
        session,
        model_id,
        task_def.requires,
        "assigned",
        owner_user_id=user_id,
        allow_personal=True,
    )
    _check_capability(
        session,
        fallback_model_id,
        task_def.requires,
        "fallback",
        owner_user_id=user_id,
        allow_personal=True,
    )
    assignment = session.get(UserTaskAssignment, (user_id, task))
    if model_id is None and fallback_model_id is None:
        if assignment is not None:
            session.delete(assignment)
            session.flush()
        return None
    if assignment is None:
        assignment = UserTaskAssignment(
            user_id=user_id,
            task=task,
            model_id=model_id,
            fallback_model_id=fallback_model_id,
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
        assignment.fallback_model_id = fallback_model_id
    session.flush()
    return assignment


def assign_user_default_task(
    session: Session,
    user_id: str,
    requires: str,
    model_id: str | None,
    fallback_model_id: str | None = None,
) -> UserDefaultTaskAssignment | None:
    _require_user(session, user_id)
    if requires not in DEFAULT_REQUIRES:
        raise ProviderError(f"unknown capability '{requires}'")
    if default_scope_policy(requires) is TaskScopePolicy.SYSTEM_ONLY:
        raise system_only_default_error(requires)
    if fallback_model_id is not None and requires not in DECISION_SLOTS:
        raise ProviderError(
            f"capability defaults are single-slot: '{requires}' carries no fallback — "
            "only decision:<kind> overrides do"
        )
    _check_capability(
        session,
        model_id,
        requires,
        "assigned",
        owner_user_id=user_id,
        allow_personal=True,
    )
    _check_capability(
        session,
        fallback_model_id,
        requires,
        "fallback",
        owner_user_id=user_id,
        allow_personal=True,
    )
    assignment = session.get(UserDefaultTaskAssignment, (user_id, requires))
    if model_id is None and fallback_model_id is None:
        if assignment is not None:
            session.delete(assignment)
            session.flush()
        return None
    if assignment is None:
        assignment = UserDefaultTaskAssignment(
            user_id=user_id,
            requires=requires,
            model_id=model_id,
            fallback_model_id=fallback_model_id,
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
        assignment.fallback_model_id = fallback_model_id
    session.flush()
    return assignment


def assign_course_task(
    session: Session,
    course_id: str,
    task: str,
    model_id: str | None,
    fallback_model_id: str | None,
    *,
    allow_personal: bool = True,
) -> CourseTaskAssignment:
    from ...domain.models import Course
    from ..tasks import TASKS_BY_NAME

    owner_user_id = _course_owner_user_id(session, course_id)
    if session.get(Course, course_id) is None:
        raise ProviderError(f"course {course_id} not found")
    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise ProviderError(f"unknown task '{task}'")
    if task_def.scope_policy is TaskScopePolicy.SYSTEM_ONLY:
        raise system_only_task_error(task)

    _check_capability(
        session,
        model_id,
        task_def.requires,
        "assigned",
        owner_user_id=owner_user_id,
        allow_personal=allow_personal,
    )
    _check_capability(
        session,
        fallback_model_id,
        task_def.requires,
        "fallback",
        owner_user_id=owner_user_id,
        allow_personal=allow_personal,
    )
    assignment = session.get(CourseTaskAssignment, (course_id, task))
    if assignment is None:
        assignment = CourseTaskAssignment(
            course_id=course_id,
            task=task,
            model_id=model_id,
            fallback_model_id=fallback_model_id,
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
        assignment.fallback_model_id = fallback_model_id
    session.flush()
    return assignment


def assign_course_default_task(
    session: Session,
    course_id: str,
    requires: str,
    model_id: str | None,
    *,
    allow_personal: bool = True,
) -> CourseDefaultTaskAssignment:
    from ...domain.models import Course

    # ADR-0037: course capability defaults are single-slot.
    if requires not in DEFAULT_REQUIRES:
        raise ProviderError(f"unknown capability '{requires}'")
    if default_scope_policy(requires) is TaskScopePolicy.SYSTEM_ONLY:
        raise system_only_default_error(requires)
    owner_user_id = _course_owner_user_id(session, course_id)
    if session.get(Course, course_id) is None:
        raise ProviderError(f"course {course_id} not found")

    _check_capability(
        session,
        model_id,
        requires,
        "assigned",
        owner_user_id=owner_user_id,
        allow_personal=allow_personal,
    )
    assignment = session.get(CourseDefaultTaskAssignment, (course_id, requires))
    if assignment is None:
        assignment = CourseDefaultTaskAssignment(
            course_id=course_id,
            requires=requires,
            model_id=model_id,
        )
        session.add(assignment)
    else:
        assignment.model_id = model_id
    session.flush()
    return assignment


def list_course_assignments(session: Session, course_id: str) -> dict[str, CourseTaskAssignment]:
    return {
        assignment.task: assignment
        for assignment in session.scalars(
            select(CourseTaskAssignment).where(CourseTaskAssignment.course_id == course_id)
        )
    }


def list_course_default_assignments(
    session: Session, course_id: str
) -> dict[str, CourseDefaultTaskAssignment]:
    return {
        assignment.requires: assignment
        for assignment in session.scalars(
            select(CourseDefaultTaskAssignment).where(
                CourseDefaultTaskAssignment.course_id == course_id
            )
        )
    }


def seed_default_task_assignments(session: Session) -> None:
    for requires in DEFAULT_REQUIRES:
        if session.get(DefaultTaskAssignment, requires) is None:
            session.add(
                DefaultTaskAssignment(requires=requires, model_id=None, fallback_model_id=None)
            )
    session.flush()


def list_assignments(session: Session) -> dict[str, TaskAssignment]:
    return {assignment.task: assignment for assignment in session.scalars(select(TaskAssignment))}


def list_default_assignments(session: Session) -> dict[str, DefaultTaskAssignment]:
    return {
        assignment.requires: assignment
        for assignment in session.scalars(select(DefaultTaskAssignment))
    }


def list_user_assignments(session: Session, user_id: str) -> dict[str, UserTaskAssignment]:
    return {
        assignment.task: assignment
        for assignment in session.scalars(
            select(UserTaskAssignment).where(UserTaskAssignment.user_id == user_id)
        )
    }


def list_user_default_assignments(
    session: Session, user_id: str
) -> dict[str, UserDefaultTaskAssignment]:
    return {
        assignment.requires: assignment
        for assignment in session.scalars(
            select(UserDefaultTaskAssignment).where(UserDefaultTaskAssignment.user_id == user_id)
        )
    }
