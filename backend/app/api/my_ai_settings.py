"""Personal (account-scoped) AI settings API — ``/api/v1/me/ai``.

Owner-implicit surface keyed by the authenticated principal's ``users.id``
(shared across every profile of that account). No admin requirement and no
step-up challenge: an admin calling these routes manages their own personal
scope only. Every row lookup is scoped to that account and foreign/other
scope ids are hidden-404.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..ai.decide import (
    SystemOneResolution,
    probe_decision_provider,
    resolve_decision_inherit,
)
from ..ai.decide.systemone.probe import DecisionProbeInput, DecisionProbeResult
from ..ai.decide.types import decision_slot_capability, is_decision_slot
from ..ai.providers import (
    DEFAULT_REQUIRES,
    CrossProviderModelError,
    ProviderConflictError,
    ProviderError,
    ProvidersService,
    SetupError,
    SetupOptions,
    UnknownPresetError,
    assign_user_default_task,
    assign_user_task,
    fetch_remote_models,
    sanitize_provider_error,
    set_default_model,
    setup_provider_from_preset,
)
from ..ai.resolution import resolve_decision_candidates, resolve_task_models
from ..ai.tasks import capability_scope_policy, default_scope_policy
from ..core.vocab import Capability, DecisionTransport, ProviderScope, TaskScopePolicy
from ..domain.models import (
    AiModel,
    CourseDefaultTaskAssignment,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    Provider,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)
from .ai_settings import (
    PresetOut,
    SetupOut,
    _audit_ai,
    _model_out,
    _provider_out,
)
from .deps import get_session
from .schemas import (
    DefaultTaskOut,
    ModelCreateIn,
    ModelOut,
    ModelUpdate,
    ProviderOut,
    RemoteModelOut,
    TaskOut,
)

router = APIRouter(prefix="/me/ai", tags=["ai"])


def _audit_user(session: Session, actor: Principal, action: str, resource: str) -> None:
    _audit_ai(session, actor, action, resource)


class PersonalSetupOptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    curated_ids: list[str] | None = Field(default=None, max_length=100)
    bind_chat: bool = True
    bind_vision: bool = True
    bind_stt: bool = True
    bind_embeddings: bool = False
    bind_decision: bool = True


class PersonalProviderSetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=120)
    options: PersonalSetupOptionsIn | None = None


class PersonalProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    api_key: str | None = Field(default=None, max_length=500)


class PersonalSetDefaultIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_name: str = Field(min_length=1, max_length=200)
    task: str = Field(default="chat", max_length=40)


class PersonalTaskAssignmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: str | None = None
    fallback_model_id: str | None = None


class PersonalTaskOut(TaskOut):
    scope: str = "user"
    has_override: bool = False
    override_scope: str | None = None
    resolved_source: str | None = None
    effective_model_id: str | None = None
    effective_model_label: str | None = None
    effective_fallback_model_id: str | None = None
    effective_fallback_model_label: str | None = None
    inherited_model_label: str | None = None
    inherited_fallback_model_label: str | None = None
    system_model_label: str | None = None
    system_fallback_model_label: str | None = None


class PersonalDefaultTaskOut(DefaultTaskOut):
    scope: str = "user"
    has_override: bool = False
    override_scope: str | None = None
    resolved_source: str | None = None
    inherited_model_id: str | None = None
    inherited_model_label: str | None = None
    inherited_scope: str | None = None
    effective_model_id: str | None = None
    effective_model_label: str | None = None
    effective_fallback_model_id: str | None = None
    effective_fallback_model_label: str | None = None
    system_model_label: str | None = None


def _own_provider_or_404(session: Session, actor: Principal, provider_id: str) -> Provider:
    provider = session.get(Provider, provider_id)
    if (
        provider is None
        or getattr(provider, "scope", ProviderScope.SYSTEM.value) != ProviderScope.USER.value
        or str(provider.user_id) != str(actor.user_id)
    ):
        raise HTTPException(status_code=404, detail="provider not found")
    return provider


def _own_model_or_404(session: Session, actor: Principal, model_id: str) -> AiModel:
    model = session.get(AiModel, model_id)
    if model is None:
        raise HTTPException(status_code=404, detail="model not found")
    provider = session.get(Provider, model.provider_id)
    if (
        provider is None
        or getattr(provider, "scope", ProviderScope.SYSTEM.value) != ProviderScope.USER.value
        or str(provider.user_id) != str(actor.user_id)
    ):
        raise HTTPException(status_code=404, detail="model not found")
    return model


def _visible_model_or_404(session: Session, actor: Principal, model_id: str) -> AiModel:
    """System model or the actor's own personal model; anything else is 404."""
    model = session.get(AiModel, model_id)
    if model is None:
        raise HTTPException(status_code=404, detail="model not found")
    provider = session.get(Provider, model.provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="model not found")
    if provider.scope == ProviderScope.SYSTEM.value and provider.user_id is None:
        return model
    if provider.scope == ProviderScope.USER.value and str(provider.user_id) == str(actor.user_id):
        return model
    raise HTTPException(status_code=404, detail="model not found")


def _personal_labels(session: Session, actor: Principal) -> dict[str, str]:
    models = session.scalars(
        select(AiModel)
        .join(Provider, Provider.id == AiModel.provider_id)
        .where(
            ((Provider.scope == ProviderScope.SYSTEM.value) & Provider.user_id.is_(None))
            | ((Provider.scope == ProviderScope.USER.value) & (Provider.user_id == actor.user_id))
        )
    )
    return {model.id: model.label for model in models}


def _system_resolution(session: Session, task: str) -> Any:
    return resolve_task_models(session, task, owner_user_id=None)


def _personal_task_out(
    session: Session,
    actor: Principal,
    task_def: Any,
    labels: dict[str, str] | None = None,
) -> PersonalTaskOut:
    labels = labels or _personal_labels(session, actor)
    assignment = session.get(UserTaskAssignment, (actor.user_id, task_def.task))
    user_default = session.get(UserDefaultTaskAssignment, (actor.user_id, task_def.requires))
    resolution = resolve_task_models(session, task_def.task, owner_user_id=actor.user_id)
    system_res = _system_resolution(session, task_def.task)
    override_id = assignment.model_id if assignment else None
    override_fallback = assignment.fallback_model_id if assignment else None
    has_override = assignment is not None and (
        override_id is not None or override_fallback is not None
    )
    effective_id = resolution.primary.model_id
    effective_fallback = resolution.fallback.model_id
    return PersonalTaskOut(
        task=task_def.task,
        description=task_def.description,
        requires=task_def.requires,
        model_id=override_id,
        fallback_model_id=override_fallback,
        model_label=labels.get(override_id) if override_id is not None else None,
        fallback_model_label=(
            labels.get(override_fallback) if override_fallback is not None else None
        ),
        inherits_default=override_id is None and user_default is not None,
        default_model_label=(
            labels.get(user_default.model_id)
            if user_default is not None and user_default.model_id is not None
            else None
        ),
        monthly_cap_usd=None,
        scope="user",
        has_override=has_override,
        override_scope="user" if has_override else None,
        resolved_source=resolution.primary.source,
        effective_model_id=effective_id,
        effective_model_label=(labels.get(effective_id) if effective_id is not None else None),
        effective_fallback_model_id=effective_fallback,
        effective_fallback_model_label=(
            labels.get(effective_fallback) if effective_fallback is not None else None
        ),
        inherited_model_label=(
            labels.get(effective_id) if override_id is None and effective_id is not None else None
        ),
        inherited_fallback_model_label=(
            labels.get(effective_fallback)
            if override_fallback is None and effective_fallback is not None
            else None
        ),
        system_model_label=(
            labels.get(system_res.primary.model_id)
            if system_res.primary.model_id is not None
            else None
        ),
        system_fallback_model_label=(
            labels.get(system_res.fallback.model_id)
            if system_res.fallback.model_id is not None
            else None
        ),
    )


def _personal_decision_inherit_label(
    session: Session, actor: Principal, requires: str
) -> str | None:
    capability = decision_slot_capability(requires)
    if capability is None:
        return None
    resolution = resolve_decision_inherit(capability, session, owner_user_id=actor.user_id)
    if not isinstance(resolution, SystemOneResolution):
        return None
    return resolution.model.label or resolution.model.external_id


def _personal_default_out(
    session: Session,
    actor: Principal,
    requires: str,
    labels: dict[str, str],
    *,
    actor_labels: dict[str, str] | None = None,
) -> PersonalDefaultTaskOut:
    row = session.get(UserDefaultTaskAssignment, (actor.user_id, requires))
    model_id = row.model_id if row is not None else None
    fallback_id = row.fallback_model_id if row is not None else None
    has_override = row is not None and (model_id is not None or fallback_id is not None)

    system_row = session.get(DefaultTaskAssignment, requires)
    system_model_id = system_row.model_id if system_row is not None else None

    capability = decision_slot_capability(requires) if is_decision_slot(requires) else None
    effective_id: str | None = None
    effective_fallback: str | None = None
    resolved_source: str | None = None
    inherited_row_id: str | None = None
    inherited_scope: str | None = None

    if capability is not None:
        # A decision-kind row inherits the actual next selected layer in the
        # owner chain (user decision default → system kind override → system
        # decision default), never a mislabelled system default.
        effective_fallback = fallback_id
        if model_id is not None:
            effective_id = model_id
            resolved_source = "user_default"
        else:
            selection = resolve_decision_candidates(
                session, capability, owner_user_id=actor.user_id
            )
            if selection.primary.model_id is not None and selection.source:
                effective_id = selection.primary.model_id
                inherited_row_id = effective_id
                resolved_source = "decision_default"
                inherited_scope = (
                    "user"
                    if selection.source.startswith("user_")
                    else "course"
                    if selection.source.startswith("course_")
                    else "system"
                )
            if fallback_id is None and selection.fallback.model_id is not None:
                effective_fallback = selection.fallback.model_id
    else:
        effective_id = model_id if model_id is not None else system_model_id
        effective_fallback = fallback_id
        if fallback_id is None and model_id is None and system_row is not None:
            effective_fallback = system_row.fallback_model_id
        resolved_source = (
            "user_default"
            if model_id is not None
            else ("system_default" if system_model_id is not None else None)
        )
        if (row is None or model_id is None) and system_model_id is not None:
            inherited_row_id = system_model_id
            inherited_scope = "system"

    all_labels = actor_labels or labels
    return PersonalDefaultTaskOut(
        requires=requires,
        model_id=model_id,
        fallback_model_id=fallback_id,
        model_label=labels.get(model_id) if model_id is not None else None,
        fallback_model_label=labels.get(fallback_id) if fallback_id is not None else None,
        resolved_inherit_label=(
            _personal_decision_inherit_label(session, actor, requires)
            if is_decision_slot(requires)
            else None
        ),
        scope="user",
        has_override=has_override,
        override_scope="user" if has_override else None,
        resolved_source=resolved_source,
        inherited_model_id=inherited_row_id,
        inherited_model_label=(
            all_labels.get(inherited_row_id) if inherited_row_id is not None else None
        ),
        inherited_scope=inherited_scope,
        effective_model_id=effective_id,
        effective_model_label=(all_labels.get(effective_id) if effective_id is not None else None),
        effective_fallback_model_id=effective_fallback,
        effective_fallback_model_label=(
            all_labels.get(effective_fallback) if effective_fallback is not None else None
        ),
        system_model_label=(
            all_labels.get(system_model_id) if system_model_id is not None else None
        ),
    )


@router.get("/providers/presets", response_model=dict[str, PresetOut])
def personal_provider_presets() -> dict[str, PresetOut]:
    from ..ai.providers import ALL_PRESETS

    return {
        key: PresetOut(
            name=preset["name"],
            type=preset["type"],
            base_url=preset["base_url"],
            fixed_base=preset["fixed_base"],
            local=preset["local"],
            key_url=preset["key_url"],
            preferred_model=preset["preferred_model"],
            curated_models=preset["curated_models"],
            stt_model=preset["stt_model"],
            decision_models=preset["decision_models"],
            decision_default=preset["decision_default"],
            provisional=preset["provisional"],
            steps=preset["steps"],
            free_tier_note=preset["free_tier_note"],
        )
        for key, preset in ALL_PRESETS.items()
        if not preset.get("local")
    }


@router.post("/providers/{preset_key}/setup", response_model=SetupOut)
def personal_setup_provider(
    preset_key: str,
    body: PersonalProviderSetupIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SetupOut:
    from ..ai.providers import ALL_PRESETS

    preset = ALL_PRESETS.get(preset_key)
    if preset is None:
        raise HTTPException(status_code=404, detail=f"unknown provider preset '{preset_key}'")
    if preset.get("local"):
        raise HTTPException(
            status_code=422,
            detail="local providers are not available for personal AI settings",
        )
    if (
        body.options is not None
        and body.options.bind_embeddings
        and default_scope_policy(Capability.EMBEDDINGS.value) is TaskScopePolicy.SYSTEM_ONLY
    ):
        raise HTTPException(
            status_code=422,
            detail=f"{Capability.EMBEDDINGS.value} are system-only and cannot be overridden",
        )
    options = (
        SetupOptions(
            curated_ids=body.options.curated_ids,
            bind_chat=body.options.bind_chat,
            bind_vision=body.options.bind_vision,
            bind_stt=body.options.bind_stt,
            bind_embeddings=False,
            bind_decision=body.options.bind_decision,
        )
        if body.options is not None
        else SetupOptions(bind_embeddings=False)
    )
    service = ProvidersService(session)
    try:
        outcome = setup_provider_from_preset(
            session,
            preset_key,
            body.api_key,
            name=body.name,
            options=options,
            owner_user_id=actor.user_id,
        )
    except UnknownPresetError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except SetupError as error:
        session.rollback()
        raise HTTPException(
            status_code=422,
            detail={
                "code": error.classified.code.value,
                "suspected_vendor": error.classified.suspected_vendor,
                "detail": error.vendor_message,
            },
        ) from error
    except ProviderConflictError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ProviderError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_user(session, actor, "ai.user.provider_setup", outcome.provider_id)
    session.commit()
    provider = session.get(Provider, outcome.provider_id)
    assert provider is not None
    return SetupOut(
        ok=True,
        provider=_provider_out(service, provider),
        catalog_count=outcome.catalog_count,
        curated_missed=outcome.curated_missed,
        assigned_chat_model=outcome.assigned_chat_model,
        assigned_vision_model=outcome.assigned_vision_model,
        assigned_stt_model=outcome.assigned_stt_model,
        assigned_embeddings_model=None,
        assigned_decision_slots=outcome.assigned_decision_slots,
    )


@router.get("/providers", response_model=list[ProviderOut])
def personal_list_providers(
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ProviderOut]:
    service = ProvidersService(session)
    providers = session.scalars(
        select(Provider)
        .where(
            Provider.scope == ProviderScope.USER.value,
            Provider.user_id == actor.user_id,
        )
        .order_by(Provider.created_at, Provider.id)
    )
    return [_provider_out(service, provider) for provider in providers]


@router.patch("/providers/{provider_id}", response_model=ProviderOut)
def personal_update_provider(
    provider_id: str,
    body: PersonalProviderUpdate,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProviderOut:
    _own_provider_or_404(session, actor, provider_id)
    service = ProvidersService(session)
    try:
        provider = service.update(
            provider_id,
            name=body.name,
            enabled=body.enabled,
            api_key=body.api_key,
            scope=ProviderScope.USER.value,
            user_id=str(actor.user_id),
        )
    except ProviderConflictError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    if provider is None:
        raise HTTPException(status_code=404, detail="provider not found")
    _audit_user(session, actor, "ai.user.provider_update", provider_id)
    session.commit()
    return _provider_out(service, provider)


@router.delete("/providers/{provider_id}", status_code=204)
def personal_delete_provider(
    provider_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    _own_provider_or_404(session, actor, provider_id)
    service = ProvidersService(session)
    try:
        deleted = service.delete(
            provider_id, scope=ProviderScope.USER.value, user_id=str(actor.user_id)
        )
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    if not deleted:
        raise HTTPException(status_code=404, detail="provider not found")
    _audit_user(session, actor, "ai.user.provider_delete", provider_id)
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    service.purge_deleted_secrets()


@router.post("/providers/{provider_id}/test", response_model=ProviderOut)
def personal_test_provider(
    provider_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProviderOut:
    service = ProvidersService(session)
    provider = _own_provider_or_404(session, actor, provider_id)
    if provider.type == "decision":
        probe = _probe_provider(session, provider)
        service.record_status(
            provider,
            ok=probe.ok,
            error=None if probe.ok else (probe.error or "decision probe failed"),
        )
        _audit_user(session, actor, "ai.user.provider_test", provider_id)
        session.commit()
        return _provider_out(service, provider)
    try:
        remote = fetch_remote_models(provider.type, provider.base_url, service.api_key(provider))
        service.record_status(provider, ok=True, error=None, model_count=len(remote))
    except Exception as error:
        service.record_status(
            provider,
            ok=False,
            error=sanitize_provider_error(error, api_key=service.api_key(provider)),
        )
    _audit_user(session, actor, "ai.user.provider_test", provider_id)
    session.commit()
    return _provider_out(service, provider)


def _probe_provider(session: Session, provider: Provider) -> DecisionProbeResult:
    from ..ai.providers import ALL_PRESETS, decision_probe_model_id

    api_key = ProvidersService(session).api_key(provider)
    model = session.scalars(
        select(AiModel)
        .where(AiModel.provider_id == provider.id)
        .order_by(AiModel.discovered_at, AiModel.id)
    ).first()
    if model is None:
        preset = ALL_PRESETS.get(provider.preset_key) if provider.preset_key else None
        if preset is None:
            return DecisionProbeResult(
                ok=False,
                latency_ms=0,
                error="Add a decision model to this provider, then test again.",
            )
        external_id = decision_probe_model_id(preset)
        model = AiModel(
            provider_id=provider.id,
            external_id=external_id,
            label=external_id,
            caps=["decision"],
            decision_transport=DecisionTransport.SYSTEMONE.value,
        )
    return probe_decision_provider(
        DecisionProbeInput(provider=provider, model=model, api_key=api_key or "")
    )


@router.post("/providers/{provider_id}/models", response_model=list[ModelOut])
def personal_discover_models(
    provider_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ModelOut]:
    service = ProvidersService(session)
    provider = _own_provider_or_404(session, actor, provider_id)
    try:
        models = service.discover(provider)
        service.record_status(provider, ok=True, error=None, model_count=len(models))
    except Exception as error:
        detail = sanitize_provider_error(error, api_key=service.api_key(provider))
        service.record_status(provider, ok=False, error=detail)
        raise HTTPException(status_code=502, detail=detail) from error
    _audit_user(session, actor, "ai.user.provider_models_discover", provider_id)
    session.commit()
    return [_model_out(model) for model in models]


@router.get("/providers/{provider_id}/remote-models", response_model=list[RemoteModelOut])
def personal_remote_models(
    provider_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[RemoteModelOut]:
    service = ProvidersService(session)
    provider = _own_provider_or_404(session, actor, provider_id)
    try:
        remote = fetch_remote_models(provider.type, provider.base_url, service.api_key(provider))
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=sanitize_provider_error(error, api_key=service.api_key(provider)),
        ) from error
    return [
        RemoteModelOut(external_id=item.external_id, caps=list(item.caps))
        for item in remote
        if not any(capability_scope_policy(cap) is TaskScopePolicy.SYSTEM_ONLY for cap in item.caps)
    ]


@router.put("/providers/{provider_id}/set-default", response_model=PersonalTaskOut)
def personal_set_provider_default(
    provider_id: str,
    body: PersonalSetDefaultIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonalTaskOut:
    from ..ai.tasks import TASK_DEFS, TASKS_BY_NAME, TaskDef

    _own_provider_or_404(session, actor, provider_id)
    try:
        set_default_model(
            session,
            provider_id,
            body.model_name,
            body.task,
            owner_user_id=str(actor.user_id),
        )
    except ProviderError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    except CrossProviderModelError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error
    _audit_user(session, actor, "ai.user.default.set", f"{provider_id}:{body.task}")
    session.commit()
    task_def: TaskDef | None = TASKS_BY_NAME.get(body.task)
    if task_def is None:
        task_def = next(t for t in TASK_DEFS if t.task == body.task)
    return _personal_task_out(session, actor, task_def)


@router.post("/models", response_model=ModelOut)
def personal_create_model(
    body: ModelCreateIn,
    response: Response,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ModelOut:
    from ..ai.providers import infer_caps

    provider = _own_provider_or_404(session, actor, body.provider_id)
    external_id = body.external_id.strip()
    if not external_id:
        raise HTTPException(status_code=422, detail="external_id is required")
    label = (body.label or external_id).strip() or external_id
    label_conflict = session.scalars(
        select(AiModel).where(
            AiModel.provider_id == body.provider_id,
            func.lower(func.trim(AiModel.external_id)) != external_id.lower(),
            func.lower(func.trim(AiModel.label)) == label.lower(),
        )
    ).first()
    if label_conflict is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A model named '{label}' already exists on this provider.",
        )
    caps = body.caps
    decision_provider = provider.type == "decision"
    if caps is None:
        caps = ["decision"] if decision_provider else infer_caps(external_id)
    system_caps = [
        cap for cap in caps if capability_scope_policy(cap) is TaskScopePolicy.SYSTEM_ONLY
    ]
    if system_caps:
        raise HTTPException(
            status_code=422,
            detail=(
                f"{', '.join(system_caps)} are system-only and cannot be used for personal models"
            ),
        )
    if decision_provider or "decision" in caps:
        decision_transport = (
            body.decision_transport
            if body.decision_transport is not None
            else DecisionTransport.SYSTEMONE.value
        )
    else:
        decision_transport = None
    model = session.scalars(
        select(AiModel).where(
            AiModel.provider_id == body.provider_id,
            AiModel.external_id == external_id,
        )
    ).first()
    if model is None:
        model = AiModel(
            provider_id=body.provider_id,
            external_id=external_id,
            label=label,
            caps=caps,
            decision_transport=decision_transport,
            enabled=body.enabled,
            missing=False,
            reasoning_effort=(body.reasoning_effort or "").strip() or None,
        )
        session.add(model)
        status_code = 201
    else:
        model.missing = False
        model.caps = caps
        model.enabled = body.enabled
        model.decision_transport = decision_transport
        if body.label is not None:
            model.label = label
        if body.reasoning_effort is not None:
            model.reasoning_effort = body.reasoning_effort.strip() or None
        status_code = 200
    session.flush()
    _audit_user(session, actor, "ai.user.model_create", model.id)
    session.commit()
    response.status_code = status_code
    return _model_out(model)


@router.get("/models", response_model=list[ModelOut])
def personal_list_models(
    provider_id: str | None = None,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ModelOut]:
    provider_ids = list(
        session.scalars(
            select(Provider.id).where(
                Provider.scope == ProviderScope.USER.value,
                Provider.user_id == actor.user_id,
            )
        )
    )
    if not provider_ids:
        return []
    query = (
        select(AiModel)
        .where(AiModel.provider_id.in_(provider_ids))
        .order_by(AiModel.provider_id, AiModel.external_id)
    )
    if provider_id is not None:
        if provider_id not in provider_ids:
            return []
        query = query.where(AiModel.provider_id == provider_id)
    return [_model_out(model) for model in session.scalars(query)]


@router.patch("/models/{model_id}", response_model=ModelOut)
def personal_update_model(
    model_id: str,
    body: ModelUpdate,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ModelOut:
    model = _own_model_or_404(session, actor, model_id)
    if body.label is not None:
        label = body.label.strip()
        if not label:
            raise HTTPException(status_code=422, detail="label is required")
        conflict = session.scalars(
            select(AiModel).where(
                AiModel.provider_id == model.provider_id,
                AiModel.id != model.id,
                func.lower(func.trim(AiModel.label)) == label.lower(),
            )
        ).first()
        if conflict is not None:
            raise HTTPException(
                status_code=409,
                detail=f"A model named '{label}' already exists on this provider.",
            )
        model.label = label
    if body.enabled is not None:
        model.enabled = body.enabled
    if body.caps is not None:
        system_caps = [
            cap for cap in body.caps if capability_scope_policy(cap) is TaskScopePolicy.SYSTEM_ONLY
        ]
        if system_caps:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{', '.join(system_caps)} are system-only and cannot be used "
                    "for personal models"
                ),
            )
        model.caps = body.caps
    if body.reasoning_effort is not None:
        model.reasoning_effort = body.reasoning_effort.strip() or None
    if "temperature" in body.model_fields_set:
        model.temperature = body.temperature
    if "max_tokens" in body.model_fields_set:
        model.max_tokens = body.max_tokens
    effective_caps = body.caps if body.caps is not None else model.caps
    provider = session.get(Provider, model.provider_id)
    decision_kept = "decision" in (effective_caps or []) or (
        provider is not None and provider.type == "decision"
    )
    if decision_kept:
        model.decision_transport = body.decision_transport or DecisionTransport.SYSTEMONE.value
    elif "decision_transport" in body.model_fields_set or body.caps is not None:
        model.decision_transport = body.decision_transport
    _audit_user(session, actor, "ai.user.model_update", model_id)
    session.commit()
    return _model_out(model)


@router.delete("/models/{model_id}", status_code=204)
def personal_delete_model(
    model_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    model = _own_model_or_404(session, actor, model_id)
    for user_assignment in session.scalars(select(UserTaskAssignment)):
        if user_assignment.model_id == model_id:
            user_assignment.model_id = None
        if user_assignment.fallback_model_id == model_id:
            user_assignment.fallback_model_id = None
    for user_default in session.scalars(select(UserDefaultTaskAssignment)):
        if user_default.model_id == model_id:
            user_default.model_id = None
        if user_default.fallback_model_id == model_id:
            user_default.fallback_model_id = None
    for course_assignment in session.scalars(select(CourseTaskAssignment)):
        if course_assignment.model_id == model_id:
            course_assignment.model_id = None
        if course_assignment.fallback_model_id == model_id:
            course_assignment.fallback_model_id = None
    for course_default in session.scalars(select(CourseDefaultTaskAssignment)):
        if course_default.model_id == model_id:
            course_default.model_id = None
    _audit_user(session, actor, "ai.user.model_delete", model_id)
    session.delete(model)
    session.commit()


@router.get("/tasks", response_model=list[PersonalTaskOut])
def personal_list_tasks(
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[PersonalTaskOut]:
    from ..ai.tasks import TASK_DEFS

    labels = _personal_labels(session, actor)
    return [
        _personal_task_out(session, actor, task_def, labels)
        for task_def in TASK_DEFS
        if task_def.scope_policy is TaskScopePolicy.USER_OVERRIDABLE
    ]


@router.get("/tasks/defaults", response_model=list[PersonalDefaultTaskOut])
def personal_list_task_defaults(
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[PersonalDefaultTaskOut]:
    labels = _personal_labels(session, actor)
    return [
        _personal_default_out(session, actor, requires, labels)
        for requires in DEFAULT_REQUIRES
        if default_scope_policy(requires) is TaskScopePolicy.USER_OVERRIDABLE
    ]


@router.put("/tasks/defaults/{requires}", response_model=PersonalDefaultTaskOut)
def personal_put_task_default(
    requires: str,
    body: PersonalTaskAssignmentIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonalDefaultTaskOut:
    if default_scope_policy(requires) is TaskScopePolicy.SYSTEM_ONLY:
        raise HTTPException(
            status_code=422,
            detail=f"'{requires}' is system-only and cannot be overridden",
        )
    for model_id in (body.model_id, body.fallback_model_id):
        if model_id is not None:
            _visible_model_or_404(session, actor, model_id)
    try:
        assign_user_default_task(
            session,
            str(actor.user_id),
            requires,
            body.model_id,
            body.fallback_model_id,
        )
    except ProviderError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_user(session, actor, "ai.user.task_default", requires)
    session.commit()
    labels = _personal_labels(session, actor)
    return _personal_default_out(session, actor, requires, labels)


@router.put("/tasks/{task}", response_model=PersonalTaskOut)
def personal_put_task(
    task: str,
    body: PersonalTaskAssignmentIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PersonalTaskOut:
    from ..ai.tasks import TASKS_BY_NAME

    task_def = TASKS_BY_NAME.get(task)
    if task_def is None:
        raise HTTPException(status_code=422, detail=f"unknown task '{task}'")
    if task_def.scope_policy is TaskScopePolicy.SYSTEM_ONLY:
        raise HTTPException(
            status_code=422,
            detail=f"task '{task}' is system-only and cannot be overridden",
        )
    for model_id in (body.model_id, body.fallback_model_id):
        if model_id is not None:
            _visible_model_or_404(session, actor, model_id)
    try:
        assign_user_task(
            session,
            str(actor.user_id),
            task,
            body.model_id,
            body.fallback_model_id,
        )
    except ProviderError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_user(session, actor, "ai.user.task_update", task)
    session.commit()
    return _personal_task_out(session, actor, task_def)
