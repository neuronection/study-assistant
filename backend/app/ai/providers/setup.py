from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core import secrets
from ...core.vocab import Capability, ProviderScope, TaskScopePolicy
from ...domain.models import (
    AiModel,
    DefaultTaskAssignment,
    Provider,
    TaskAssignment,
    User,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)
from ..decide.systemone.probe import DecisionProbeInput, probe_decision_provider
from ..decide.types import DECISION_DEFAULT_SLOT
from ..scope import (
    expected_keyring_ref,
    read_provider_secret,
    validate_provider_scope,
)
from ..tasks import TASKS_BY_NAME, capability_scope_policy, default_scope_policy
from .errors import (
    ClassifiedProviderError,
    classify_provider_error,
    sanitize_provider_error,
)
from .presets import ALL_PRESETS, decision_probe_model_id
from .service import (
    ProviderConflictError,
    ProviderError,
    _check_capability,
    fetch_remote_models,
    infer_caps,
    provider_name_taken,
    system_only_default_error,
    system_only_task_error,
)


class UnknownPresetError(Exception):
    pass


class CrossProviderModelError(Exception):
    pass


class SetupError(Exception):
    def __init__(self, classified: ClassifiedProviderError, vendor_message: str) -> None:
        super().__init__(vendor_message)
        self.classified = classified
        self.vendor_message = vendor_message


@dataclass
class SetupOptions:
    curated_ids: list[str] | None = None
    bind_chat: bool = True
    bind_vision: bool = True
    bind_stt: bool = True
    bind_embeddings: bool = True
    bind_decision: bool = True


@dataclass(frozen=True)
class SetupOutcome:
    provider_id: str
    catalog_count: int
    curated_missed: bool
    assigned_chat_model: str | None = None
    assigned_vision_model: str | None = None
    assigned_stt_model: str | None = None
    assigned_embeddings_model: str | None = None
    assigned_decision_slots: dict[str, str] | None = None


@dataclass
class _PersistedModel:
    external_id: str
    caps: list[str]
    model_id: str = ""


def _resolve_target_row(
    session: Session,
    preset_key: str,
    preset: dict[str, Any],
    *,
    scope: str = ProviderScope.SYSTEM.value,
    owner_user_id: str | None = None,
) -> Provider | None:
    scope_clause = (
        Provider.user_id == owner_user_id
        if scope == ProviderScope.USER.value
        else Provider.user_id.is_(None)
    )
    existing = session.scalars(
        select(Provider)
        .where(
            Provider.preset_key == preset_key,
            Provider.scope == scope,
            scope_clause,
        )
        .order_by(Provider.created_at, Provider.id)
    ).first()
    if existing is not None:
        return existing
    return session.scalars(
        select(Provider)
        .where(
            Provider.preset_key.is_(None),
            Provider.scope == scope,
            scope_clause,
            Provider.type == preset["type"],
            Provider.base_url == preset["base_url"],
        )
        .order_by(Provider.created_at, Provider.id)
    ).first()


def _upsert_persisted_models(
    session: Session,
    provider: Provider,
    persist_catalog: list[_PersistedModel],
) -> None:
    existing = {
        model.external_id: model
        for model in session.scalars(select(AiModel).where(AiModel.provider_id == provider.id))
    }
    for item in persist_catalog:
        model = existing.get(item.external_id)
        if model is None:
            model = AiModel(
                provider_id=provider.id,
                external_id=item.external_id,
                label=item.external_id,
                caps=list(item.caps),
                enabled=True,
                missing=False,
            )
            session.add(model)
            session.flush()
        elif not model.caps:
            model.caps = list(item.caps)
        item.model_id = model.id


def _slot_alive(
    session: Session,
    requires: str,
    *,
    scope: str = ProviderScope.SYSTEM.value,
    owner_user_id: str | None = None,
) -> tuple[DefaultTaskAssignment | UserDefaultTaskAssignment, AiModel | None]:
    if scope == ProviderScope.USER.value:
        if default_scope_policy(requires) is TaskScopePolicy.SYSTEM_ONLY:
            raise system_only_default_error(requires)
        assert owner_user_id is not None
        user_row = session.get(UserDefaultTaskAssignment, (owner_user_id, requires))
        if user_row is None:
            user_row = UserDefaultTaskAssignment(
                user_id=owner_user_id,
                requires=requires,
                model_id=None,
                fallback_model_id=None,
            )
            session.add(user_row)
            session.flush()
            return user_row, None
        row: DefaultTaskAssignment | UserDefaultTaskAssignment = user_row
    else:
        system_row = session.get(DefaultTaskAssignment, requires)
        if system_row is None:
            system_row = DefaultTaskAssignment(
                requires=requires, model_id=None, fallback_model_id=None
            )
            session.add(system_row)
            session.flush()
            return system_row, None
        row = system_row
    if row.model_id is None:
        return row, None
    model = session.get(AiModel, row.model_id)
    if model is None:
        return row, None
    return row, model


def _match_curated(model_id: str, curated: list[str]) -> str | None:
    for curated_id in curated:
        if model_id == curated_id or model_id.startswith(f"{curated_id}-"):
            return curated_id
    return None


def _decision_model_specs(preset: dict[str, Any]) -> list[dict[str, Any]]:
    models = preset.get("decision_models") or []
    return [dict(entry) for entry in models]


def _upsert_decision_models(
    session: Session,
    provider: Provider,
    specs: list[dict[str, Any]],
) -> dict[str, AiModel]:
    persisted: dict[str, AiModel] = {}
    existing = {
        model.external_id: model
        for model in session.scalars(select(AiModel).where(AiModel.provider_id == provider.id))
    }
    for entry in specs:
        external_id = str(entry["id"])
        transport = str(entry.get("transport") or "systemone")
        model = existing.get(external_id)
        if model is None:
            model = AiModel(
                provider_id=provider.id,
                external_id=external_id,
                label=str(entry.get("name") or external_id),
                caps=["decision"],
                decision_transport=transport,
                enabled=True,
                missing=False,
            )
            session.add(model)
            session.flush()
        else:
            model.caps = list(dict.fromkeys([*(model.caps or []), "decision"]))
            model.decision_transport = transport
            model.missing = False
        persisted[external_id] = model
    return persisted


def _probe_decision_preset(provider: Provider, api_key: str, preset: dict[str, Any]) -> None:
    external_id = decision_probe_model_id(preset)
    model = AiModel(
        provider_id=provider.id,
        external_id=external_id,
        label=external_id,
        caps=["decision"],
        decision_transport="systemone",
    )
    result = probe_decision_provider(
        DecisionProbeInput(provider=provider, model=model, api_key=api_key)
    )
    if result.ok:
        return
    if result.kind == "timeout":
        raise httpx.ReadTimeout(result.error or "decision probe timed out") from None
    if result.status is not None:
        request = httpx.Request("POST", provider.base_url)
        response = httpx.Response(
            result.status, request=request, text=result.error or "decision probe failed"
        )
        raise httpx.HTTPStatusError(
            f"Client error {result.status}", request=request, response=response
        ) from None
    raise RuntimeError(result.error or "decision probe failed") from None


def setup_provider_from_preset(
    session: Session,
    preset_key: str,
    api_key: str | None,
    *,
    name: str | None = None,
    options: SetupOptions | None = None,
    transport: httpx.BaseTransport | None = None,
    owner_user_id: str | None = None,
) -> SetupOutcome:
    scope = ProviderScope.USER.value if owner_user_id is not None else ProviderScope.SYSTEM.value
    if owner_user_id is not None and session.get(User, owner_user_id) is None:
        raise ProviderError("provider owner not found")
    if owner_user_id is not None:
        options = options or SetupOptions(bind_embeddings=False)
        requested_slots = [
            requires
            for enabled, requires in (
                (options.bind_chat, Capability.TEXT.value),
                (options.bind_vision, Capability.VISION.value),
                (options.bind_stt, Capability.STT.value),
                (options.bind_embeddings, Capability.EMBEDDINGS.value),
                (options.bind_decision, DECISION_DEFAULT_SLOT),
            )
            if enabled
        ]
        for requires in requested_slots:
            if default_scope_policy(requires) is TaskScopePolicy.SYSTEM_ONLY:
                raise system_only_default_error(requires)
    else:
        options = options or SetupOptions()
    preset = ALL_PRESETS.get(preset_key)
    if preset is None:
        raise UnknownPresetError(f"unknown provider preset '{preset_key}'")
    if owner_user_id is not None and preset.get("local"):
        raise ProviderError("local providers are not available for personal AI settings")

    decision_only = preset["type"] == "decision"
    existing = _resolve_target_row(
        session,
        preset_key,
        preset,
        scope=scope,
        owner_user_id=owner_user_id,
    )
    key = "" if (preset["local"] and not decision_only) else (api_key or "").strip()
    if key:
        from ..decide.registry import clear_decision_resolution_cache

        clear_decision_resolution_cache()
    if not key and existing is not None:
        try:
            key = read_provider_secret(session, existing) or ""
        except Exception as error:
            from ..scope import InvalidProviderScope

            if isinstance(error, InvalidProviderScope):
                raise ProviderError("provider credential reference is invalid") from error
            raise

    resolved_base = preset["base_url"]
    if existing is not None:
        existing.type = preset["type"]
        existing.base_url = resolved_base
        provider = existing
    else:
        provider_name = (name or "").strip() or preset["name"]
        if provider_name_taken(session, provider_name, scope=scope, user_id=owner_user_id):
            raise ProviderConflictError(f"A provider named '{provider_name}' already exists.")
        provider = Provider(
            name=provider_name,
            type=preset["type"],
            base_url=resolved_base,
            keyring_ref="pending",
            scope=scope,
            user_id=owner_user_id,
            enabled=True,
            is_local=preset["local"],
            status=None,
        )
        session.add(provider)
        session.flush()
        provider.keyring_ref = expected_keyring_ref(scope, str(provider.id), owner_user_id)
    provider.preset_key = preset_key
    session.flush()

    decision_specs = _decision_model_specs(preset)
    catalog: list[_PersistedModel] = []
    try:
        if decision_only:
            _probe_decision_preset(provider, key, preset)
        else:
            for remote in fetch_remote_models(
                provider.type, provider.base_url, key or None, transport=transport
            ):
                catalog.append(
                    _PersistedModel(external_id=remote.external_id, caps=list(remote.caps))
                )
    except Exception as error:
        classified = classify_provider_error(
            error,
            local_provider=bool(preset["local"]),
            api_key=key or None,
            attempted_preset=preset_key,
        )
        session.rollback()
        raise SetupError(classified, sanitize_provider_error(error, api_key=key or None)) from error

    use_preset_curated = options.curated_ids is None
    curated = preset["curated_models"] if use_preset_curated else options.curated_ids
    curated = curated or []
    persist_catalog = catalog
    for item in persist_catalog:
        if not item.caps:
            item.caps = infer_caps(item.external_id)
    if scope == ProviderScope.USER.value:
        # System-only capabilities (shared embeddings) never enter personal catalogs.
        persist_catalog = [
            item
            for item in persist_catalog
            if not any(
                capability_scope_policy(cap) is TaskScopePolicy.SYSTEM_ONLY for cap in item.caps
            )
        ]

    def curated_match(item: _PersistedModel) -> str | None:
        return _match_curated(item.external_id, curated)

    any_curated_match = any(curated_match(item) is not None for item in persist_catalog)
    if curated:
        if any_curated_match:
            persist_catalog = [item for item in persist_catalog if curated_match(item)]
        elif not use_preset_curated:
            persist_catalog = []
    elif not use_preset_curated:
        persist_catalog = []
    curated_missed = bool(use_preset_curated and curated and not any_curated_match)

    _upsert_persisted_models(session, provider, persist_catalog)
    if key:
        validate_provider_scope(session, provider)
        secrets.set_secret(provider.keyring_ref, key)
        from ..decide.registry import clear_decision_resolution_cache

        clear_decision_resolution_cache()
    session.flush()

    def slot(
        requires: str,
    ) -> tuple[DefaultTaskAssignment | UserDefaultTaskAssignment, AiModel | None]:
        return _slot_alive(session, requires, scope=scope, owner_user_id=owner_user_id)

    assigned_chat: str | None = None
    assigned_vision: str | None = None
    assigned_stt: str | None = None
    assigned_embeddings: str | None = None
    by_wire_id = {item.external_id: item for item in persist_catalog}

    preferred = preset["preferred_model"]
    preferred_model_id = preferred["id"] if preferred else None
    preferred_resolved_id = None
    if preferred_model_id:
        preferred_resolved_id = next(
            (
                item.external_id
                for item in persist_catalog
                if item.external_id == preferred_model_id
                or _match_curated(item.external_id, curated) == preferred_model_id
            ),
            None,
        )
    fallback_candidate_id = next(
        (
            item.external_id
            for curated_id in curated
            for item in persist_catalog
            if _match_curated(item.external_id, curated) == curated_id
        ),
        None,
    )
    assignment_candidate_id = preferred_resolved_id or fallback_candidate_id
    if preferred_resolved_id:
        assignment_vision_capable = bool(preferred and "vision" in (preferred.get("caps") or []))
    elif assignment_candidate_id:
        assignment_vision_capable = "vision" in by_wire_id[assignment_candidate_id].caps
    else:
        assignment_vision_capable = False

    chat_row, chat_model = slot("text")
    vision_candidate_id: str | None = None
    vision_capable_flag = False
    chat_wire_id = chat_model.external_id if chat_model is not None else None
    if chat_wire_id and chat_wire_id in by_wire_id and "vision" in by_wire_id[chat_wire_id].caps:
        vision_candidate_id = chat_wire_id
        vision_capable_flag = True
    if vision_candidate_id is None and assignment_candidate_id:
        vision_candidate_id = assignment_candidate_id
        vision_capable_flag = assignment_vision_capable

    if options.bind_chat and assignment_candidate_id and chat_model is None:
        assigned_chat = assignment_candidate_id
        chat_row.model_id = by_wire_id[assignment_candidate_id].model_id
        session.flush()
    if options.bind_vision and vision_candidate_id and vision_capable_flag:
        vision_row, vision_model = slot("vision")
        if vision_model is None:
            assigned_vision = vision_candidate_id
            vision_row.model_id = by_wire_id[vision_candidate_id].model_id
            session.flush()

    stt_model_id = preset["stt_model"]
    stt_resolved_id = None
    if stt_model_id:
        stt_resolved_id = next(
            (
                item.external_id
                for item in persist_catalog
                if item.external_id == stt_model_id
                or _match_curated(item.external_id, curated) == stt_model_id
            ),
            None,
        )
    if options.bind_stt and stt_resolved_id:
        stt_row, stt_model = slot("stt")
        if stt_model is None:
            assigned_stt = stt_resolved_id
            stt_row.model_id = by_wire_id[stt_resolved_id].model_id
            session.flush()

    embeddings_model_id = preset["embeddings_model"]
    embeddings_resolved_id = None
    if embeddings_model_id:
        embeddings_resolved_id = next(
            (
                item.external_id
                for item in persist_catalog
                if item.external_id == embeddings_model_id
                or _match_curated(item.external_id, curated) == embeddings_model_id
            ),
            None,
        )
    if scope == ProviderScope.SYSTEM.value and options.bind_embeddings and embeddings_resolved_id:
        embeddings_row, embeddings_model = slot("embeddings")
        if embeddings_model is None:
            assigned_embeddings = embeddings_resolved_id
            embeddings_row.model_id = by_wire_id[embeddings_resolved_id].model_id
            session.flush()

    decision_rows: dict[str, AiModel] = {}
    if decision_specs:
        decision_rows = _upsert_decision_models(session, provider, decision_specs)
        session.flush()

    assigned_decision: dict[str, str] = {}
    decision_default = preset.get("decision_default")
    if options.bind_decision and decision_rows and decision_default:
        candidate = decision_rows.get(str(decision_default))
        if candidate is None:
            candidate = next(iter(decision_rows.values()))
        # ADR-0036 §3: setup binds the `decision` default slot only — one
        # assignment, one review row; kind slots inherit (their per-kind
        # fill is retired). Empty slot only, never clobbering a live row.
        row, live_model = slot(DECISION_DEFAULT_SLOT)
        if live_model is None:
            assigned_decision[DECISION_DEFAULT_SLOT] = candidate.external_id
            row.model_id = candidate.id
            session.flush()

    return SetupOutcome(
        provider_id=provider.id,
        catalog_count=len(persist_catalog) + len(decision_rows),
        curated_missed=curated_missed,
        assigned_chat_model=assigned_chat,
        assigned_vision_model=assigned_vision,
        assigned_stt_model=assigned_stt,
        assigned_embeddings_model=assigned_embeddings,
        assigned_decision_slots=assigned_decision or None,
    )


def set_default_model(
    session: Session,
    provider_id: str,
    model_name: str,
    task: str = "chat",
    *,
    owner_user_id: str | None = None,
) -> AiModel:
    provider = session.get(Provider, provider_id)
    if provider is None:
        raise ProviderError("provider not found")
    scope = ProviderScope.USER.value if owner_user_id is not None else ProviderScope.SYSTEM.value
    if provider.scope != scope:
        raise ProviderError("provider not found")
    if scope == ProviderScope.USER.value and str(provider.user_id) != str(owner_user_id):
        raise ProviderError("provider not found")
    if scope == ProviderScope.SYSTEM.value and provider.user_id is not None:
        raise ProviderError("provider not found")
    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise ProviderError(f"unknown task '{task}'")
    if scope == ProviderScope.USER.value and task_def.scope_policy is TaskScopePolicy.SYSTEM_ONLY:
        raise system_only_task_error(task)
    model_name = model_name.strip()
    if not model_name:
        raise ProviderError("model_name is required")

    model = session.scalars(
        select(AiModel).where(AiModel.provider_id == provider_id, AiModel.external_id == model_name)
    ).first()
    if model is None:
        elsewhere = session.scalars(
            select(AiModel).where(AiModel.external_id == model_name)
        ).first()
        if elsewhere is not None:
            raise CrossProviderModelError(f"model '{model_name}' belongs to another provider")
        decision_provider = provider.type == "decision"
        model = AiModel(
            provider_id=provider_id,
            external_id=model_name,
            label=model_name,
            caps=["decision"] if decision_provider else infer_caps(model_name),
            decision_transport="systemone" if decision_provider else None,
            enabled=True,
            missing=False,
        )
        session.add(model)
        session.flush()
    _check_capability(
        session,
        model.id,
        task_def.requires,
        "assigned",
        system_only=scope == ProviderScope.SYSTEM.value,
        owner_user_id=owner_user_id,
        allow_personal=scope == ProviderScope.USER.value,
    )

    if scope == ProviderScope.USER.value:
        assert owner_user_id is not None
        user_assignment = session.get(UserTaskAssignment, (owner_user_id, task))
        if user_assignment is None:
            user_assignment = UserTaskAssignment(
                user_id=owner_user_id, task=task, model_id=model.id, fallback_model_id=None
            )
            session.add(user_assignment)
        else:
            user_assignment.model_id = model.id
        session.flush()
        return model

    assignment = session.get(TaskAssignment, task)
    if assignment is None:
        assignment = TaskAssignment(task=task, model_id=model.id, fallback_model_id=None)
        session.add(assignment)
    else:
        assignment.model_id = model.id
    session.flush()
    return model
