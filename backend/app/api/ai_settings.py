import json
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from nx_auth.stepup import StepUpAction, require_step_up
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..ai.decide import is_decision_slot, probe_decision_provider
from ..ai.decide.systemone.probe import DecisionProbeInput, DecisionProbeResult
from ..ai.decide.types import decision_slot_capability
from ..ai.providers import (
    ALL_PRESETS,
    DEFAULT_REQUIRES,
    CrossProviderModelError,
    ProviderConflictError,
    ProviderError,
    ProvidersService,
    SetupError,
    SetupOptions,
    UnknownPresetError,
    assign_course_default_task,
    assign_course_task,
    assign_default_task,
    assign_task,
    decision_probe_model_id,
    fetch_remote_models,
    list_assignments,
    list_course_assignments,
    list_course_default_assignments,
    list_default_assignments,
    sanitize_provider_error,
    set_default_model,
    setup_provider_from_preset,
)
from ..ai.providers import (
    detect_local_engines as probe_local_engines,
)
from ..ai.resolution import resolve_task_models
from ..ai.tasks import TASK_DEFS, TaskDef, default_scope_policy
from ..core.secrets import get_secret
from ..core.vocab import DecisionTransport, ProviderScope, TaskScopePolicy
from ..domain.models import (
    AiModel,
    AuditEvent,
    Course,
    CourseDefaultTaskAssignment,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    Profile,
    Provider,
    TaskAssignment,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)
from ..domain.payloads import PresetDecisionModel, PresetModelRef, TaskParams
from ..extensions.search import (
    SearchError,
    delete_search_provider,
    list_search_providers,
    move_search_provider,
    probe_provider,
    provider_key_ref,
    search_provider_views,
    upsert_search_provider,
)
from .deprecations import deprecation_headers
from .deps import get_session, require_admin
from .schemas import (
    CourseDefaultTaskOut,
    CourseTaskOut,
    DefaultTaskOut,
    ModelCreateIn,
    ModelOut,
    ModelUpdate,
    ProviderCreate,
    ProviderOut,
    ProviderUpdate,
    RemoteModelOut,
    TaskAssignmentIn,
    TaskOut,
)

router = APIRouter(tags=["ai"])
providers_router = APIRouter(tags=["ai"])
models_router = APIRouter(tags=["ai"])
tasks_router = APIRouter(tags=["ai"])
search_router = APIRouter(tags=["ai"])
courses_router = APIRouter(tags=["ai"])


_ai_config_step_up = require_step_up(StepUpAction.AI_CONFIG)


def _require_ai_config_proof(request: Request, actor: Principal) -> None:
    """Demand a fresh AI_CONFIG proof after authz/scope resolution.

    Study's `ai.tasks` admin surface is system-scoped, so every mutating
    AI-config route is an admin mutation: a live admin session is not proof
    of presence. Callers resolve the target row (or its 404) first so a
    missing/foreign row and a non-admin both answer before the challenge.
    """
    _ai_config_step_up(request=request, principal=actor)


def _audit_ai(session: Session, actor: Principal, action: str, resource: str) -> None:
    """Append one AI-config audit row in the mutation transaction.

    Resources are UUIDs/task names only — never a provider key, masked key
    or request body.
    """
    session.add(
        AuditEvent(
            actor=actor.user_id[:200],
            action=action[:100],
            resource=resource[:500],
            outcome="ok",
        )
    )


def _system_provider_or_404(session: Session, provider_id: str) -> Provider:
    provider = session.get(Provider, provider_id)
    if (
        provider is None
        or getattr(provider, "scope", ProviderScope.SYSTEM.value) != ProviderScope.SYSTEM.value
        or provider.user_id is not None
    ):
        raise HTTPException(status_code=404, detail="provider not found")
    return provider


def _system_model_or_404(session: Session, model_id: str) -> AiModel:
    model = session.get(AiModel, model_id)
    if model is None:
        raise HTTPException(status_code=404, detail="model not found")
    provider = session.get(Provider, model.provider_id)
    if (
        provider is None
        or getattr(provider, "scope", ProviderScope.SYSTEM.value) != ProviderScope.SYSTEM.value
        or provider.user_id is not None
    ):
        raise HTTPException(status_code=404, detail="model not found")
    return model


def _system_model_labels(session: Session) -> dict[str, str]:
    return {
        model.id: model.label
        for model in session.scalars(
            select(AiModel)
            .join(Provider, Provider.id == AiModel.provider_id)
            .where(
                Provider.scope == ProviderScope.SYSTEM.value,
                Provider.user_id.is_(None),
            )
        )
    }


def _visible_course_models(
    session: Session, actor: Principal, course_owner_id: str | None
) -> tuple[dict[str, str], dict[str, str]]:
    """Labels and scopes a course viewer may see.

    System models are always visible; the course owner's personal models are
    visible only to that owner. A foreign admin sees neither labels nor IDs
    for the owner's personal models (the callers redact hidden IDs to None).
    """
    actor_is_owner = course_owner_id is not None and str(actor.user_id) == str(course_owner_id)
    rows = session.execute(
        select(AiModel, Provider).join(Provider, Provider.id == AiModel.provider_id)
    ).all()
    labels: dict[str, str] = {}
    scopes: dict[str, str] = {}
    for model, provider in rows:
        if provider.scope == ProviderScope.SYSTEM.value and provider.user_id is None:
            labels[model.id] = model.label
            scopes[model.id] = "system"
        elif (
            actor_is_owner
            and provider.scope == ProviderScope.USER.value
            and course_owner_id is not None
            and str(provider.user_id) == str(course_owner_id)
        ):
            labels[model.id] = model.label
            scopes[model.id] = "user"
    return labels, scopes


class SearchProviderOut(BaseModel):
    id: str
    name: str
    type: str
    enabled: bool = True
    base_url: str | None = None
    google_cx: str | None = None
    key_hint: str | None = None
    timeout_ms: int = 8000
    max_results: int = 5
    key_set: bool = False


class SearchProviderIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    type: str | None = None
    base_url: str | None = Field(default=None, max_length=500)
    google_cx: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    max_results: int | None = Field(default=None, ge=1, le=10)
    timeout_ms: int | None = Field(default=None, ge=500, le=30000)
    # absent = keep the stored key, "" = clear it, value = store it
    api_key: str | None = Field(default=None, max_length=500)


class SearchProvidersOut(BaseModel):
    providers: list[SearchProviderOut]


class SearchProviderProbeOut(BaseModel):
    status: str
    latency_ms: int
    result_count: int | None = None
    error: str | None = None


def _provider_view(view: dict[str, Any]) -> SearchProviderOut:
    return SearchProviderOut.model_validate(view)


def _ensure_profile(session: Session) -> Profile:
    from ..services.platform.profiles import ensure_default_profile

    return ensure_default_profile(session)


# Family web-search contract (ADR-0035 / plan 28): ordered multi-provider
# list; the catalog (labels, key URLs, base-URL rules) is the vendored
# contracts/search-providers.json copy — data-once, never edited here.
_CATALOG_PATH = (
    Path(__file__).resolve().parents[1] / "extensions" / "search" / "providers_catalog.json"
)


@search_router.get("", response_model=SearchProvidersOut)
def get_search_providers(session: Session = Depends(get_session)) -> SearchProvidersOut:
    profile = _ensure_profile(session)
    return SearchProvidersOut(
        providers=[_provider_view(view) for view in search_provider_views(session, profile.id)]
    )


@search_router.get("/catalog", response_model=dict[str, Any])
def search_provider_catalog() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(_CATALOG_PATH.read_text(encoding="utf-8")))


@search_router.post("", response_model=SearchProviderOut, status_code=201)
def create_search_provider(
    body: SearchProviderIn, session: Session = Depends(get_session)
) -> SearchProviderOut:
    profile = _ensure_profile(session)
    try:
        view = upsert_search_provider(
            session,
            profile.id,
            dict(body.model_dump()),
        )
    except SearchError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return _provider_view(view)


@search_router.put("/{provider_id}", response_model=SearchProviderOut)
def update_search_provider(
    provider_id: str, body: SearchProviderIn, session: Session = Depends(get_session)
) -> SearchProviderOut:
    profile = _ensure_profile(session)
    try:
        view = upsert_search_provider(
            session,
            profile.id,
            dict(body.model_dump()),
            provider_id=provider_id,
        )
    except SearchError as error:
        raise HTTPException(
            status_code=404 if "not found" in str(error) else 422, detail=str(error)
        ) from error
    return _provider_view(view)


class SearchProviderMoveIn(BaseModel):
    direction: str = Field(pattern="^(up|down)$")


@search_router.post("/{provider_id}/move", response_model=SearchProvidersOut)
def reorder_search_provider(
    provider_id: str,
    body: SearchProviderMoveIn,
    session: Session = Depends(get_session),
) -> SearchProvidersOut:
    profile = _ensure_profile(session)
    try:
        views = move_search_provider(session, profile.id, provider_id, body.direction)
    except SearchError as error:
        raise HTTPException(
            status_code=404 if "not found" in str(error) else 422, detail=str(error)
        ) from error
    return SearchProvidersOut(providers=[_provider_view(view) for view in views])


@search_router.delete("/{provider_id}", status_code=204)
def remove_search_provider(provider_id: str, session: Session = Depends(get_session)) -> None:
    profile = _ensure_profile(session)
    if not delete_search_provider(session, profile.id, provider_id):
        raise HTTPException(status_code=404, detail="provider not found")


@search_router.post("/{provider_id}/test", response_model=SearchProviderProbeOut)
def test_search_provider(
    provider_id: str, request: Request, session: Session = Depends(get_session)
) -> SearchProviderProbeOut:
    profile = _ensure_profile(session)
    provider = next(
        (
            entry
            for entry in list_search_providers(session, profile.id)
            if entry["id"] == provider_id
        ),
        None,
    )
    if provider is None:
        raise HTTPException(status_code=404, detail="provider not found")
    result = probe_provider(
        provider,
        api_key=get_secret(provider_key_ref(provider_id)) or "",
        transport=getattr(request.app.state, "search_transport", None),
    )
    return SearchProviderProbeOut.model_validate(result)


def _provider_out(service: ProvidersService, provider: Provider) -> ProviderOut:
    return ProviderOut(
        id=provider.id,
        name=provider.name,
        type=provider.type,
        base_url=provider.base_url,
        preset_key=provider.preset_key,
        enabled=provider.enabled,
        is_local=provider.is_local,
        country=provider.country,
        masked_key=service.masked_key(provider),
        status=provider.status,
        created_at=provider.created_at,
        scope=str(provider.scope),
    )


class PresetOut(BaseModel):
    name: str
    type: str
    base_url: str
    fixed_base: bool
    local: bool
    key_url: str | None = None
    preferred_model: PresetModelRef | None = None
    curated_models: list[str] | None = None
    stt_model: str | None = None
    decision_models: list[PresetDecisionModel] | None = None
    decision_default: str | None = None
    provisional: bool | None = None
    steps: list[str] | None = None
    free_tier_note: str | None = None


@providers_router.get("/providers/presets", response_model=dict[str, PresetOut])
def provider_presets() -> dict[str, PresetOut]:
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
    }


class SetupOptionsIn(BaseModel):
    curated_ids: list[str] | None = Field(default=None, max_length=100)
    bind_chat: bool = True
    bind_vision: bool = True
    bind_stt: bool = True
    bind_embeddings: bool = True
    bind_decision: bool = True


class ProviderSetupIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=120)
    options: SetupOptionsIn | None = None


class SetupOut(BaseModel):
    ok: bool
    provider: ProviderOut
    catalog_count: int
    curated_missed: bool
    assigned_chat_model: str | None = None
    assigned_vision_model: str | None = None
    assigned_stt_model: str | None = None
    assigned_embeddings_model: str | None = None
    assigned_decision_slots: dict[str, str] | None = None


@providers_router.post(
    "/providers/{preset_key}/setup",
    response_model=SetupOut,
    dependencies=[Depends(require_admin)],
)
def setup_preset_provider(
    preset_key: str,
    body: ProviderSetupIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> SetupOut:
    _require_ai_config_proof(request, actor)
    service = ProvidersService(session)
    options = None
    if body.options is not None:
        options = SetupOptions(
            curated_ids=body.options.curated_ids,
            bind_chat=body.options.bind_chat,
            bind_vision=body.options.bind_vision,
            bind_stt=body.options.bind_stt,
            bind_embeddings=body.options.bind_embeddings,
            bind_decision=body.options.bind_decision,
        )
    try:
        outcome = setup_provider_from_preset(
            session,
            preset_key,
            body.api_key,
            name=body.name,
            options=options,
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
    _audit_ai(session, actor, "admin.ai.provider_setup", outcome.provider_id)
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
        assigned_embeddings_model=outcome.assigned_embeddings_model,
        assigned_decision_slots=outcome.assigned_decision_slots,
    )


class SetDefaultIn(BaseModel):
    model_name: str = Field(min_length=1, max_length=200)
    task: str = Field(default="chat", max_length=40)


@providers_router.put(
    "/providers/{provider_id}/set-default",
    response_model=TaskOut,
    dependencies=[Depends(require_admin)],
)
def set_provider_default(
    provider_id: str,
    body: SetDefaultIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TaskOut:
    _system_provider_or_404(session, provider_id)
    _require_ai_config_proof(request, actor)
    try:
        set_default_model(session, provider_id, body.model_name, body.task)
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    except CrossProviderModelError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    _audit_ai(session, actor, "admin.ai.default.set", f"{provider_id}:{body.task}")
    session.commit()
    labels = _system_model_labels(session)
    task_def = next(t for t in TASK_DEFS if t.task == body.task)
    assignment = session.get(TaskAssignment, body.task)
    default = session.get(DefaultTaskAssignment, task_def.requires)
    return _task_out(task_def, assignment, default, labels)


class LocalEngineHitOut(BaseModel):
    preset_id: str
    name: str
    base_url: str
    models: list[str]


@providers_router.get(
    "/providers/detect-local",
    response_model=list[LocalEngineHitOut],
    dependencies=[Depends(require_admin)],
)
def detect_local(session: Session = Depends(get_session)) -> list[LocalEngineHitOut]:
    configured = set(
        session.scalars(
            select(Provider.base_url).where(
                Provider.scope == ProviderScope.SYSTEM.value,
                Provider.user_id.is_(None),
            )
        ).all()
    )
    hits = probe_local_engines(configured_base_urls=configured)
    return [
        LocalEngineHitOut(
            preset_id=hit.preset_id,
            name=hit.name,
            base_url=hit.base_url,
            models=list(hit.models),
        )
        for hit in hits
    ]


@providers_router.get(
    "/providers",
    response_model=list[ProviderOut],
    dependencies=[Depends(require_admin)],
)
def list_providers(session: Session = Depends(get_session)) -> list[ProviderOut]:
    service = ProvidersService(session)
    return [
        _provider_out(service, provider)
        for provider in session.scalars(
            select(Provider)
            .where(
                Provider.scope == ProviderScope.SYSTEM.value,
                Provider.user_id.is_(None),
            )
            .order_by(Provider.created_at, Provider.id)
        )
    ]


@providers_router.post(
    "/providers",
    response_model=ProviderOut,
    status_code=201,
    dependencies=[Depends(require_admin)],
)
def create_provider(
    body: ProviderCreate,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProviderOut:
    _require_ai_config_proof(request, actor)
    service = ProvidersService(session)
    provider: Provider | None = None
    try:
        provider = service.create(
            name=body.name,
            provider_type=body.type,
            base_url=body.base_url,
            api_key=body.api_key,
        )
        provider.is_local = body.is_local
        provider.country = (body.country or "").strip() or None
        remote = service.discover(provider)
        service.record_status(provider, ok=True, error=None, model_count=len(remote))
    except ProviderConflictError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ProviderError as error:
        session.rollback()
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    except Exception as error:
        if provider is None:
            session.rollback()
            raise HTTPException(
                status_code=422,
                detail=sanitize_provider_error(error),
            ) from error
        service.record_status(
            provider,
            ok=False,
            error=sanitize_provider_error(error, api_key=service.api_key(provider)),
        )
    _audit_ai(session, actor, "admin.ai.provider_create", provider.id)
    session.commit()
    return _provider_out(service, provider)


@providers_router.patch(
    "/providers/{provider_id}",
    response_model=ProviderOut,
    dependencies=[Depends(require_admin)],
)
def update_provider(
    provider_id: str,
    body: ProviderUpdate,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProviderOut:
    _system_provider_or_404(session, provider_id)
    _require_ai_config_proof(request, actor)
    service = ProvidersService(session)
    try:
        provider = service.update(
            provider_id,
            name=body.name,
            base_url=body.base_url,
            enabled=body.enabled,
            api_key=body.api_key,
            scope=ProviderScope.SYSTEM.value,
        )
        if provider is not None:
            if "is_local" in body.model_fields_set:
                provider.is_local = body.is_local
            if "country" in body.model_fields_set:
                provider.country = (body.country or "").strip() or None
    except ProviderConflictError as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    if provider is None:
        raise HTTPException(status_code=404, detail="provider not found")
    _audit_ai(session, actor, "admin.ai.provider_update", provider_id)
    session.commit()
    return _provider_out(service, provider)


@providers_router.delete(
    "/providers/{provider_id}",
    status_code=204,
    dependencies=[Depends(require_admin)],
)
def delete_provider(
    provider_id: str,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    _system_provider_or_404(session, provider_id)
    _require_ai_config_proof(request, actor)
    service = ProvidersService(session)
    try:
        deleted = service.delete(provider_id, scope=ProviderScope.SYSTEM.value)
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    if not deleted:
        raise HTTPException(status_code=404, detail="provider not found")
    _audit_ai(session, actor, "admin.ai.provider_delete", provider_id)
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    service.purge_deleted_secrets()


@providers_router.post(
    "/providers/{provider_id}/test",
    response_model=ProviderOut,
    dependencies=[Depends(require_admin)],
)
def test_provider(
    provider_id: str,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ProviderOut:
    service = ProvidersService(session)
    provider = _system_provider_or_404(session, provider_id)
    _require_ai_config_proof(request, actor)
    if provider.type == "decision":
        probe = _probe_provider(session, provider)
        service.record_status(
            provider,
            ok=probe.ok,
            error=None if probe.ok else (probe.error or "decision probe failed"),
        )
        _audit_ai(session, actor, "admin.ai.provider_test", provider_id)
        session.commit()
        return _provider_out(service, provider)
    try:
        remote = fetch_remote_models(provider.type, provider.base_url, service.api_key(provider))
        service.record_status(provider, ok=True, error=None, model_count=len(remote))
    except Exception as error:
        service.record_status(provider, ok=False, error=sanitize_provider_error(error))
    _audit_ai(session, actor, "admin.ai.provider_test", provider_id)
    session.commit()
    return _provider_out(service, provider)


def _probe_provider(session: Session, provider: Provider) -> DecisionProbeResult:
    api_key = ProvidersService(session).api_key(provider)
    model = session.scalars(
        select(AiModel)
        .where(AiModel.provider_id == provider.id)
        .order_by(AiModel.discovered_at, AiModel.id)
    ).first()
    if model is None:
        # §15 single-source: a key-only probe derives its model id from the
        # provider's preset stamp in the synced canonical data — never a
        # code literal. A decision provider with neither models nor a
        # declarable preset gets an actionable failure, not an invented id.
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
            decision_transport="systemone",
        )
    return probe_decision_provider(
        DecisionProbeInput(provider=provider, model=model, api_key=api_key or "")
    )


def _remote_error_detail(service: ProvidersService, provider: Provider, error: Exception) -> str:
    api_key = service.api_key(provider)
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (401, 403):
        if api_key is None:
            state = "no API key is stored for this provider"
        else:
            state = "the stored API key was rejected by the provider"
        return (
            f"{error.response.status_code} — {state}. Fix the key with the "
            "provider's Edit button, or add the model manually."
        )
    return sanitize_provider_error(error, api_key=api_key)


@providers_router.post(
    "/providers/{provider_id}/models",
    response_model=list[ModelOut],
    dependencies=[Depends(require_admin)],
)
def discover_models(
    provider_id: str,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ModelOut]:
    service = ProvidersService(session)
    provider = _system_provider_or_404(session, provider_id)
    _require_ai_config_proof(request, actor)
    try:
        models = service.discover(provider)
        service.record_status(provider, ok=True, error=None, model_count=len(models))
    except Exception as error:
        detail = _remote_error_detail(service, provider, error)
        service.record_status(provider, ok=False, error=detail)
        raise HTTPException(status_code=502, detail=detail) from error
    _audit_ai(session, actor, "admin.ai.provider_models_discover", provider_id)
    session.commit()
    return [_model_out(model) for model in models]


@providers_router.get(
    "/providers/{provider_id}/remote-models",
    response_model=list[RemoteModelOut],
    dependencies=[Depends(require_admin)],
)
def remote_models(
    provider_id: str, session: Session = Depends(get_session)
) -> list[RemoteModelOut]:
    service = ProvidersService(session)
    provider = _system_provider_or_404(session, provider_id)
    try:
        remote = fetch_remote_models(provider.type, provider.base_url, service.api_key(provider))
    except Exception as error:
        raise HTTPException(
            status_code=502, detail=_remote_error_detail(service, provider, error)
        ) from error
    return [RemoteModelOut(external_id=item.external_id, caps=list(item.caps)) for item in remote]


def _model_out(model: AiModel) -> ModelOut:
    return ModelOut(
        id=model.id,
        provider_id=model.provider_id,
        external_id=model.external_id,
        label=model.label,
        caps=list(model.caps or []),
        decision_transport=model.decision_transport,
        enabled=model.enabled,
        missing=model.missing,
        reasoning_effort=model.reasoning_effort,
        temperature=model.temperature,
        max_tokens=model.max_tokens,
    )


@models_router.get("/models", response_model=list[ModelOut])
def list_models(
    provider_id: str | None = None, session: Session = Depends(get_session)
) -> list[ModelOut]:
    query = (
        select(AiModel)
        .join(Provider, Provider.id == AiModel.provider_id)
        .where(
            Provider.scope == ProviderScope.SYSTEM.value,
            Provider.user_id.is_(None),
        )
        .order_by(AiModel.provider_id, AiModel.external_id)
    )
    if provider_id is not None:
        query = query.where(AiModel.provider_id == provider_id)
    return [_model_out(model) for model in session.scalars(query)]


@models_router.post(
    "/models",
    response_model=ModelOut,
    dependencies=[Depends(require_admin)],
)
def create_model(
    body: ModelCreateIn,
    response: Response,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ModelOut:
    from ..ai.providers import infer_caps

    provider = _system_provider_or_404(session, body.provider_id)
    _require_ai_config_proof(request, actor)
    external_id = body.external_id.strip()
    if not external_id:
        raise HTTPException(status_code=422, detail="external_id is required")
    label = (body.label or external_id).strip() or external_id
    # Re-adding the same wire id is the documented idempotent re-enable /
    # revive path; a *different* model claiming the same display name is a
    # well-defined conflict (HTTP 409).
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
    # The decision transport seam (D2): decision-only providers imply it;
    # an explicit decision capability on any provider row stamps the
    # payload's transport or the one shipping transport; without the
    # capability there is no transport to carry.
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
    _audit_ai(session, actor, "admin.ai.model_create", model.id)
    session.commit()
    response.status_code = status_code
    return _model_out(model)


@models_router.delete(
    "/models/{model_id}",
    status_code=204,
    dependencies=[Depends(require_admin)],
)
def delete_model(
    model_id: str,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    model = _system_model_or_404(session, model_id)
    _require_ai_config_proof(request, actor)
    for assignment in session.scalars(select(TaskAssignment)):
        if assignment.model_id == model_id:
            assignment.model_id = None
        if assignment.fallback_model_id == model_id:
            assignment.fallback_model_id = None
    for default_assignment in session.scalars(select(DefaultTaskAssignment)):
        if default_assignment.model_id == model_id:
            default_assignment.model_id = None
        # ADR-0037: only decision kind overrides carry fallbacks, but the
        # null-out is safe for every row kind.
        if default_assignment.fallback_model_id == model_id:
            default_assignment.fallback_model_id = None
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
    _audit_ai(session, actor, "admin.ai.model_delete", model_id)
    session.delete(model)
    session.commit()


@models_router.patch(
    "/models/{model_id}",
    response_model=ModelOut,
    dependencies=[Depends(require_admin)],
)
def update_model(
    model_id: str,
    body: ModelUpdate,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ModelOut:
    model = _system_model_or_404(session, model_id)
    _require_ai_config_proof(request, actor)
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
        model.caps = body.caps
    if body.reasoning_effort is not None:
        model.reasoning_effort = body.reasoning_effort.strip() or None
    if "temperature" in body.model_fields_set:
        model.temperature = body.temperature
    if "max_tokens" in body.model_fields_set:
        model.max_tokens = body.max_tokens
    effective_caps = body.caps if body.caps is not None else model.caps
    provider_row = session.get(Provider, model.provider_id)
    decision_kept = "decision" in effective_caps or (
        provider_row is not None and provider_row.type == "decision"
    )
    if decision_kept:
        model.decision_transport = body.decision_transport or DecisionTransport.SYSTEMONE.value
    elif "decision_transport" in body.model_fields_set or body.caps is not None:
        # caps changed away from decision (or the transport was set
        # explicitly) — nothing to carry without the capability.
        model.decision_transport = body.decision_transport
    _audit_ai(session, actor, "admin.ai.model_update", model_id)
    session.commit()
    return _model_out(model)


def _task_out(
    task_def: TaskDef,
    assignment: TaskAssignment | None,
    default: DefaultTaskAssignment | None,
    labels: dict[str, str],
    monthly_cap: float | None = None,
) -> TaskOut:
    model_id = assignment.model_id if assignment else None
    fallback_id = assignment.fallback_model_id if assignment else None
    # ADR-0037: capability defaults are single-slot — the task row's own
    # fallback is the only fallback leg left; no inherited-fallback label.
    return TaskOut(
        task=task_def.task,
        description=task_def.description,
        requires=task_def.requires,
        model_id=model_id,
        fallback_model_id=fallback_id,
        model_label=labels.get(model_id) if model_id is not None else None,
        fallback_model_label=(labels.get(fallback_id) if fallback_id is not None else None),
        inherits_default=model_id is None and default is not None,
        default_model_label=(
            labels.get(default.model_id)
            if default is not None and default.model_id is not None
            else None
        ),
        monthly_cap_usd=monthly_cap,
    )


@tasks_router.get("/tasks", response_model=list[TaskOut])
def list_tasks(session: Session = Depends(get_session)) -> list[TaskOut]:
    assignments = list_assignments(session)
    defaults = list_default_assignments(session)
    labels = _system_model_labels(session)
    result: list[TaskOut] = []
    for task_def in TASK_DEFS:
        assignment = assignments.get(task_def.task)
        cap_micros = (assignment.params or {}).get("monthly_cap_micros") if assignment else None
        monthly_cap = (int(cap_micros) / 1_000_000) if cap_micros is not None else None
        result.append(
            _task_out(
                task_def,
                assignment,
                defaults.get(task_def.requires),
                labels,
                monthly_cap=monthly_cap,
            )
        )
    return result


@tasks_router.get("/tasks/defaults", response_model=list[DefaultTaskOut])
def list_task_defaults(session: Session = Depends(get_session)) -> list[DefaultTaskOut]:
    defaults = list_default_assignments(session)
    labels = _system_model_labels(session)
    result: list[DefaultTaskOut] = []
    for requires in DEFAULT_REQUIRES:
        default = defaults.get(requires)
        model_id = default.model_id if default else None
        fallback_id = default.fallback_model_id if default else None
        result.append(
            DefaultTaskOut(
                requires=requires,
                model_id=model_id,
                fallback_model_id=fallback_id,
                model_label=labels.get(model_id) if model_id is not None else None,
                fallback_model_label=(labels.get(fallback_id) if fallback_id is not None else None),
                resolved_inherit_label=(
                    _decision_inherit_label(session, requires)
                    if is_decision_slot(requires)
                    else None
                ),
            )
        )
    return result


def _decision_inherit_label(session: Session, requires: str) -> str | None:
    """ADR-0036 §4: what the kind's labeled null option names — the model
    the `decision` default slot resolves to for this kind, or None when
    the inherit state honestly resolves to nothing."""
    from ..ai.decide import OffResolution, SystemOneResolution, resolve_decision_inherit

    capability = decision_slot_capability(requires)
    if capability is None:
        return None
    resolution = resolve_decision_inherit(capability, session)
    if isinstance(resolution, OffResolution):
        return None
    if not isinstance(resolution, SystemOneResolution):
        return None
    label = resolution.model.label or resolution.model.external_id
    return label or None


@tasks_router.put(
    "/tasks/defaults/{requires}",
    response_model=DefaultTaskOut,
    dependencies=[Depends(require_admin)],
)
def put_task_default(
    requires: str,
    body: TaskAssignmentIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> DefaultTaskOut:
    _require_ai_config_proof(request, actor)
    try:
        assignment = assign_default_task(session, requires, body.model_id, body.fallback_model_id)
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_ai(session, actor, "admin.ai.task_default", requires)
    session.commit()
    labels = _system_model_labels(session)
    return DefaultTaskOut(
        requires=requires,
        model_id=assignment.model_id,
        fallback_model_id=assignment.fallback_model_id,
        model_label=(labels.get(assignment.model_id) if assignment.model_id else None),
        fallback_model_label=(
            labels.get(assignment.fallback_model_id) if assignment.fallback_model_id else None
        ),
    )


class BudgetIn(BaseModel):
    monthly_cap_usd: float | None = Field(default=None, ge=0)


@tasks_router.put(
    "/tasks/{task}/budget",
    response_model=TaskOut,
    dependencies=[Depends(require_admin)],
)
def put_task_budget(
    task: str,
    body: BudgetIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TaskOut:
    from ..domain.models import TaskAssignment

    assignment = session.get(TaskAssignment, task)
    if assignment is None:
        raise HTTPException(status_code=404, detail="unknown task")
    _require_ai_config_proof(request, actor)
    params = dict(assignment.params or {})
    if body.monthly_cap_usd is None:
        params.pop("monthly_cap_micros", None)
    else:
        params["monthly_cap_micros"] = int(
            Decimal(str(body.monthly_cap_usd)) * 1_000_000 + Decimal("0.5")
        )
    assignment.params = cast(TaskParams, params)
    _audit_ai(session, actor, "admin.ai.task_budget", task)
    session.commit()
    labels = _system_model_labels(session)
    task_def = next((entry for entry in TASK_DEFS if entry.task == task), None)
    if task_def is None:
        raise HTTPException(status_code=404, detail="unknown task")
    default = session.get(DefaultTaskAssignment, task_def.requires)
    return _task_out(
        task_def,
        assignment,
        default,
        labels,
        monthly_cap=(
            int(str(params["monthly_cap_micros"])) / 1_000_000
            if params.get("monthly_cap_micros") is not None
            else None
        ),
    )


@tasks_router.put(
    "/tasks/{task}",
    response_model=TaskOut,
    dependencies=[Depends(require_admin)],
)
def put_task(
    task: str,
    body: TaskAssignmentIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TaskOut:
    _require_ai_config_proof(request, actor)
    try:
        assignment = assign_task(session, task, body.model_id, body.fallback_model_id)
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_ai(session, actor, "admin.ai.task_update", task)
    session.commit()
    labels = _system_model_labels(session)
    task_def = next(t for t in TASK_DEFS if t.task == task)
    default = session.get(DefaultTaskAssignment, task_def.requires)
    return _task_out(task_def, assignment, default, labels)


def _course_owner_id(session: Session, course_id: str) -> str | None:
    course = session.get(Course, course_id)
    if course is None:
        return None
    profile = session.get(Profile, course.profile_id)
    return str(profile.user_id) if profile is not None and profile.user_id else None


def _course_inherited_meta(
    session: Session,
    task_def: TaskDef,
    course_id: str,
    actor: Principal,
) -> tuple[str | None, str | None, str | None, str | None]:
    """What a task uses when the course sets no per-task override.

    Chain (low → high): system capability default → system task assignment
    → user capability default → user task override → course capability
    default. Course-owner personal labels/IDs stay hidden for foreign admins;
    the scope pair only names a visible model ("system" or "user").
    """
    owner = _course_owner_id(session, course_id)
    resolution = resolve_task_models(
        session,
        task_def.task,
        course_id=course_id,
        include_course_task=False,
    )
    labels, scopes = _visible_course_models(session, actor, owner)
    primary_id = resolution.primary.model_id
    fallback_id = resolution.fallback.model_id
    return (
        labels.get(primary_id) if primary_id is not None else None,
        scopes.get(primary_id) if primary_id is not None else None,
        labels.get(fallback_id) if fallback_id is not None else None,
        scopes.get(fallback_id) if fallback_id is not None else None,
    )


def _global_task_labels(session: Session, task_def: TaskDef) -> tuple[str | None, str | None]:
    assignment = session.get(TaskAssignment, task_def.task)
    default = session.get(DefaultTaskAssignment, task_def.requires)
    global_model_id = (
        assignment.model_id
        if assignment and assignment.model_id is not None
        else default.model_id
        if default
        else None
    )
    # ADR-0037: the fallback leg is the task's own assignment only.
    global_fallback_id = (
        assignment.fallback_model_id
        if assignment and assignment.fallback_model_id is not None
        else None
    )
    labels = _system_model_labels(session)
    return (
        labels.get(global_model_id) if global_model_id is not None else None,
        labels.get(global_fallback_id) if global_fallback_id is not None else None,
    )


def _course_task_out(
    session: Session,
    task_def: TaskDef,
    override: CourseTaskAssignment | None,
    course_id: str,
    actor: Principal,
) -> CourseTaskOut:
    owner = _course_owner_id(session, course_id)
    is_owner = owner is not None and str(actor.user_id) == str(owner)
    labels, scopes = _visible_course_models(session, actor, owner)
    (
        inherited_model_label,
        inherited_model_scope,
        inherited_fallback_label,
        inherited_fallback_scope,
    ) = _course_inherited_meta(session, task_def, course_id, actor)
    raw_model_id = override.model_id if override else None
    raw_fallback_id = override.fallback_model_id if override else None
    has_override = override is not None and (
        raw_model_id is not None or raw_fallback_id is not None
    )
    model_id = raw_model_id if raw_model_id is not None and raw_model_id in scopes else None
    fallback_id = (
        raw_fallback_id if raw_fallback_id is not None and raw_fallback_id in scopes else None
    )
    return CourseTaskOut(
        task=task_def.task,
        description=task_def.description,
        requires=task_def.requires,
        model_id=model_id,
        fallback_model_id=fallback_id,
        model_label=labels.get(model_id) if model_id is not None else None,
        fallback_model_label=(labels.get(fallback_id) if fallback_id is not None else None),
        model_scope=scopes.get(model_id) if model_id is not None else None,
        fallback_scope=scopes.get(fallback_id) if fallback_id is not None else None,
        is_owner=is_owner,
        has_override=has_override,
        global_model_label=inherited_model_label,
        global_fallback_model_label=inherited_fallback_label,
        global_model_scope=inherited_model_scope,
        global_fallback_model_scope=inherited_fallback_scope,
    )


def _course_default_out(
    session: Session,
    requires: str,
    row: CourseDefaultTaskAssignment | None,
    course_id: str,
    actor: Principal,
) -> CourseDefaultTaskOut:
    owner = _course_owner_id(session, course_id)
    is_owner = owner is not None and str(actor.user_id) == str(owner)
    labels, scopes = _visible_course_models(session, actor, owner)
    # ADR-0037: course defaults are single-slot; the inherited view is the
    # user default (when set) else the system default primary.
    inherited_id: str | None = None
    if owner is not None and default_scope_policy(requires) is TaskScopePolicy.USER_OVERRIDABLE:
        user_default = session.get(UserDefaultTaskAssignment, (owner, requires))
        if user_default is not None and user_default.model_id is not None:
            inherited_id = user_default.model_id
    if inherited_id is None:
        default = session.get(DefaultTaskAssignment, requires)
        inherited_id = default.model_id if default is not None else None
    raw_model_id = row.model_id if row else None
    has_override = row is not None and raw_model_id is not None
    model_id = raw_model_id if raw_model_id is not None and raw_model_id in scopes else None
    inherited_visible_id = (
        inherited_id if inherited_id is not None and inherited_id in scopes else None
    )
    return CourseDefaultTaskOut(
        requires=requires,
        model_id=model_id,
        model_label=labels.get(model_id) if model_id is not None else None,
        model_scope=scopes.get(model_id) if model_id is not None else None,
        is_owner=is_owner,
        has_override=has_override,
        global_model_label=(
            labels.get(inherited_visible_id) if inherited_visible_id is not None else None
        ),
        global_model_scope=(
            scopes.get(inherited_visible_id) if inherited_visible_id is not None else None
        ),
    )


def _get_course_or_404(course_id: str, session: Session, actor: Principal | None = None) -> Course:
    """Course-owner scope: `Course.profile_id → Profile.user_id == actor`.

    A foreign course is hidden-404 and the server never trusts a raw
    header for ownership. Admin callers may manage any course.
    """
    course = session.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if actor is not None and not actor.is_admin:
        profile = session.get(Profile, course.profile_id)
        if profile is None or profile.user_id != actor.user_id:
            raise HTTPException(status_code=404, detail="course not found")
    return course


@courses_router.get("/courses/{course_id}/tasks", response_model=list[CourseTaskOut])
def list_course_tasks(
    course_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[CourseTaskOut]:
    _get_course_or_404(course_id, session, actor)
    overrides = list_course_assignments(session, course_id)
    return [
        _course_task_out(session, task_def, overrides.get(task_def.task), course_id, actor)
        for task_def in TASK_DEFS
        if task_def.scope_policy is TaskScopePolicy.USER_OVERRIDABLE
    ]


@courses_router.get(
    "/courses/{course_id}/tasks/defaults",
    response_model=list[CourseDefaultTaskOut],
)
def list_course_task_defaults(
    course_id: str,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[CourseDefaultTaskOut]:
    _get_course_or_404(course_id, session, actor)
    rows = list_course_default_assignments(session, course_id)
    return [
        _course_default_out(session, requires, rows.get(requires), course_id, actor)
        for requires in DEFAULT_REQUIRES
        if default_scope_policy(requires) is TaskScopePolicy.USER_OVERRIDABLE
    ]


@courses_router.put(
    "/courses/{course_id}/tasks/defaults/{requires}",
    response_model=CourseDefaultTaskOut,
)
def put_course_task_default(
    course_id: str,
    requires: str,
    body: TaskAssignmentIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CourseDefaultTaskOut:
    # ADR-0037: course capability defaults are single-slot — face the
    # same actionable rejection as the global defaults endpoint.
    if body.fallback_model_id is not None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"capability defaults are single-slot: '{requires}' carries no fallback — "
                "only decision:<kind> overrides do"
            ),
        )
    _get_course_or_404(course_id, session, actor)
    owner = _course_owner_id(session, course_id)
    allow_personal = owner is not None and str(actor.user_id) == str(owner)
    try:
        row = assign_course_default_task(
            session,
            course_id,
            requires,
            body.model_id,
            allow_personal=allow_personal,
        )
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_ai(session, actor, "admin.ai.course_task_default", f"{course_id}:{requires}")
    session.commit()
    return _course_default_out(session, requires, row, course_id, actor)


@courses_router.put("/courses/{course_id}/tasks/{task}", response_model=CourseTaskOut)
def put_course_task(
    course_id: str,
    task: str,
    body: TaskAssignmentIn,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CourseTaskOut:
    _get_course_or_404(course_id, session, actor)
    owner = _course_owner_id(session, course_id)
    allow_personal = owner is not None and str(actor.user_id) == str(owner)
    try:
        override = assign_course_task(
            session,
            course_id,
            task,
            body.model_id,
            body.fallback_model_id,
            allow_personal=allow_personal,
        )
    except ProviderError as error:
        raise HTTPException(status_code=422, detail=sanitize_provider_error(error)) from error
    _audit_ai(session, actor, "admin.ai.course_task_update", f"{course_id}:{task}")
    session.commit()
    task_def = next(t for t in TASK_DEFS if t.task == task)
    return _course_task_out(session, task_def, override, course_id, actor)


# Plan 89-2 (ADR-0084): resource-first canonical paths, with the old root
# paths as duplicate-route aliases. Each sub-router is the *same object*
# included twice inside this parent, so the alias fingerprint equals the
# canonical (handler, dependencies, rate bucket) and only the Deprecation /
# Sunset headers and the OpenAPI old-path flag differ.
router.include_router(providers_router, prefix="/ai")
router.include_router(
    providers_router,
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
router.include_router(models_router, prefix="/ai")
router.include_router(
    models_router,
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
router.include_router(tasks_router, prefix="/ai")
router.include_router(
    tasks_router,
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
router.include_router(search_router, prefix="/tools/web-search")
router.include_router(
    search_router,
    prefix="/search-providers",
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
# Course task overrides are product-specific and have no family canonical.
router.include_router(courses_router)
