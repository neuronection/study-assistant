from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import event
from sqlalchemy.orm import Session

from ...core import secrets
from ...core.vocab import Capability, DecisionCapability, DecisionTransport, ProviderScope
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
)
from ..resolution import (
    DecisionSlotSelection,
    ScopeMismatchError,
    effective_scope,
    resolve_decision_candidates,
    resolve_decision_default_candidates,
)
from ..scope import (
    InvalidProviderScope,
    validate_provider_scope,
)
from .systemone.client import (
    KEYLESS_SYSTEMONE_API_KEY,
    SystemOneClient,
    preset_is_keyless,
    resolve_systemone_base_url,
)
from .systemone.engine import SystemOneDecisionEngine, SystemOneEngineParams
from .systemone.probe import DecisionProbeInput, DecisionProbeResult, probe_decision_provider
from .types import (
    DECISION_DEFAULT_SLOT,
    DECISION_SLOTS,
    SYSTEMONE_DECISION_CAPS,
    DecisionEngine,
    decision_slot,
)


@dataclass
class DecisionEngineDeps:
    session: Session
    get_api_key: Callable[[Provider], str | None] | None = None
    config_revision: Callable[[Session], str] | None = None
    observe_resolved_model: Callable[[str, str], None] | None = None
    client: SystemOneClient | None = None
    transport: object | None = None
    owner_user_id: str | None = None
    course_id: str | None = None

    def api_key_of(self, provider: Provider) -> str | None:
        validate_provider_scope(self.session, provider)
        if self.get_api_key is not None:
            return self.get_api_key(provider)
        return secrets.get_secret(str(provider.keyring_ref))


@dataclass(frozen=True)
class OffResolution:
    kind = "off"


@dataclass(frozen=True)
class UnconfiguredResolution:
    kind = "unconfigured"
    reason: str


@dataclass(frozen=True)
class UnavailableResolution:
    kind = "unavailable"
    reason: str
    code: str | None = None
    provider_id: str | None = None


@dataclass(frozen=True)
class SystemOneResolution:
    kind = "systemone"
    provider: Provider
    model: AiModel
    base_url: str


DecisionResolution = (
    OffResolution | UnconfiguredResolution | UnavailableResolution | SystemOneResolution
)


@dataclass(frozen=True)
class AuditMeta:
    provider_id: str | None
    model: str


@dataclass(frozen=True)
class DecisionTransportRegistration:
    transport: DecisionTransport
    capabilities: frozenset[DecisionCapability]
    display_name: str
    resolve_candidate: Callable[[Provider, AiModel, DecisionEngineDeps], DecisionResolution]
    create: Callable[[DecisionResolution, DecisionEngineDeps], DecisionEngine]
    audit: Callable[[DecisionResolution], AuditMeta | None]
    probe: Callable[[DecisionProbeInput], DecisionProbeResult]


def _resolve_systemone_candidate(
    provider: Provider, model: AiModel, deps: DecisionEngineDeps
) -> DecisionResolution:
    base_url = resolve_systemone_base_url(provider, model)
    if base_url is None:
        return UnavailableResolution(reason="The provider base URL is missing or invalid.")
    api_key = deps.api_key_of(provider)
    if not api_key and not preset_is_keyless(provider.preset_key):
        return UnavailableResolution(
            reason="No API key is set for the decision provider.",
            code="needs-key",
            provider_id=provider.id,
        )
    # Never keep the decrypted key in a resolution object: the cache stores
    # this key-free resolution and the engine resolves the credential again
    # on every call (rotation/user-deletion/restore stay honest).
    return SystemOneResolution(provider=provider, model=model, base_url=base_url)


def _effective_systemone_api_key(provider: Provider, deps: DecisionEngineDeps) -> str:
    api_key = deps.api_key_of(provider)
    if api_key:
        return api_key
    if preset_is_keyless(provider.preset_key):
        return KEYLESS_SYSTEMONE_API_KEY
    raise ValueError("No API key is set for the decision provider.")


def _create_systemone(resolution: DecisionResolution, deps: DecisionEngineDeps) -> DecisionEngine:
    if not isinstance(resolution, SystemOneResolution):
        raise ValueError("systemone registration received a non-systemone resolution")
    return SystemOneDecisionEngine(
        SystemOneEngineParams(
            api_key=_effective_systemone_api_key(resolution.provider, deps),
            base_url=resolution.base_url,
            model=resolution.model.external_id,
            client=deps.client,
            transport=deps.transport,
        )
    )


def _audit_systemone(resolution: DecisionResolution) -> AuditMeta | None:
    if not isinstance(resolution, SystemOneResolution):
        return None
    return AuditMeta(provider_id=resolution.provider.id, model=resolution.model.external_id)


SYSTEMONE_REGISTRATION = DecisionTransportRegistration(
    transport=DecisionTransport.SYSTEMONE,
    capabilities=frozenset(SYSTEMONE_DECISION_CAPS),
    display_name="TypeSafe System One",
    resolve_candidate=_resolve_systemone_candidate,
    create=_create_systemone,
    audit=_audit_systemone,
    probe=probe_decision_provider,
)

REGISTRATIONS: dict[DecisionTransport, DecisionTransportRegistration] = {
    DecisionTransport.SYSTEMONE: SYSTEMONE_REGISTRATION,
}


def get_decision_transport_registration(
    transport: DecisionTransport,
) -> DecisionTransportRegistration:
    return REGISTRATIONS[transport]


def decision_transport_capabilities(
    transport: DecisionTransport,
) -> frozenset[DecisionCapability]:
    return REGISTRATIONS[transport].capabilities


def decision_transport_display_name(transport: DecisionTransport) -> str:
    return REGISTRATIONS[transport].display_name


def decision_transport_of(provider: Provider, model: AiModel) -> DecisionTransport | None:
    if model.decision_transport:
        try:
            return DecisionTransport(model.decision_transport)
        except ValueError:
            return None
    if provider.type == "decision":
        return DecisionTransport.SYSTEMONE
    return None


def _slot_candidates(session: Session, slot: str) -> list[dict[str, object]]:
    row = session.get(DefaultTaskAssignment, slot)
    if row is None:
        return []
    candidates: list[dict[str, object]] = []
    for field_name in ("model_id", "fallback_model_id"):
        model_id = getattr(row, field_name)
        if isinstance(model_id, str) and model_id:
            candidates.append({"model_id": model_id, "field": field_name, "source": "system"})
    return candidates


def _selection_candidates(selection: DecisionSlotSelection) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []
    source = selection.source or "system"
    for field_name, slot_ref in (
        ("model_id", selection.primary),
        ("fallback_model_id", selection.fallback),
    ):
        if slot_ref.model_id is not None:
            candidates.append(
                {
                    "model_id": slot_ref.model_id,
                    "field": field_name,
                    "source": source,
                }
            )
    return candidates


def _assigned_candidates(
    session: Session,
    capability: DecisionCapability,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> list[dict[str, object]]:
    selection = resolve_decision_candidates(
        session,
        capability,
        owner_user_id=owner_user_id,
        course_id=course_id,
    )
    return _selection_candidates(selection)


def _default_slot_candidates(
    session: Session,
    capability: DecisionCapability | None = None,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> list[dict[str, object]]:
    if capability is None:
        return _slot_candidates(session, DECISION_DEFAULT_SLOT)
    selection = resolve_decision_default_candidates(
        session,
        capability,
        owner_user_id=owner_user_id,
        course_id=course_id,
    )
    return _selection_candidates(selection)


def _slot_revision_part(session: Session, slot: str) -> str:
    row = session.get(DefaultTaskAssignment, slot)
    if row is None:
        return f"{slot}:-"
    entries = []
    for model_id in (row.model_id, row.fallback_model_id):
        if model_id is None:
            entries.append("none")
            continue
        model = session.get(AiModel, model_id)
        if model is None:
            entries.append("dead")
            continue
        provider = session.get(Provider, model.provider_id)
        entries.append(
            ":".join(
                str(value)
                for value in (
                    model.id,
                    int(model.enabled),
                    model.decision_transport or "-",
                    provider.enabled if provider is not None else "-",
                )
            )
        )
    return f"{slot}={','.join(entries)}"


def _user_revision_part(session: Session, user_id: str, slot: str) -> str:
    row = session.get(UserDefaultTaskAssignment, (user_id, slot))
    if row is None:
        return f"user:{user_id}:{slot}:-"
    return _revision_from_row(session, f"user:{user_id}:{slot}", row)


def _course_revision_part(session: Session, course_id: str, slot: str) -> str:
    row = session.get(CourseDefaultTaskAssignment, (course_id, slot))
    if row is None:
        return f"course:{course_id}:{slot}:-"
    return _revision_from_row(session, f"course:{course_id}:{slot}", row)


def _revision_from_row(session: Session, label: str, row: object) -> str:
    entries = []
    for model_id in (
        getattr(row, "model_id", None),
        getattr(row, "fallback_model_id", None),
    ):
        if model_id is None:
            entries.append("none")
            continue
        model = session.get(AiModel, model_id)
        if model is None:
            entries.append("dead")
            continue
        provider = session.get(Provider, model.provider_id)
        entries.append(
            ":".join(
                str(value)
                for value in (
                    model.id,
                    int(model.enabled),
                    model.decision_transport or "-",
                    provider.enabled if provider is not None else "-",
                )
            )
        )
    return f"{label}={','.join(entries)}"


def default_config_revision(
    session: Session,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> str:
    # The `decision` default row and any owner/course decision rows are
    # part of every kind's resolution chain, so all of them participate in
    # the cache revision.
    effective_owner, effective_course = effective_scope(
        session, owner_user_id=owner_user_id, course_id=course_id
    )
    parts: list[str] = []
    for slot in (DECISION_DEFAULT_SLOT, *DECISION_SLOTS):
        parts.append(_slot_revision_part(session, slot))
        if effective_owner is not None:
            parts.append(_user_revision_part(session, effective_owner, slot))
        if effective_course is not None:
            parts.append(_course_revision_part(session, effective_course, slot))
    return ";".join(parts)


_RESOLUTION_CACHE_MAX_ENTRIES = 256
_RESOLUTION_CACHE: OrderedDict[str, tuple[str, DecisionResolution]] = OrderedDict()
_INVALIDATING_MODELS = (
    Provider,
    AiModel,
    TaskAssignment,
    DefaultTaskAssignment,
    UserTaskAssignment,
    UserDefaultTaskAssignment,
    CourseTaskAssignment,
    CourseDefaultTaskAssignment,
    User,
)


def clear_decision_resolution_cache() -> None:
    _RESOLUTION_CACHE.clear()


@event.listens_for(Session, "after_flush")
def _invalidate_decision_resolution_cache_on_flush(session: Session, flush_context: object) -> None:
    del flush_context
    if any(
        isinstance(obj, _INVALIDATING_MODELS)
        for obj in (*session.new, *session.dirty, *session.deleted)
    ):
        clear_decision_resolution_cache()


def _refresh_cached_resolution(
    resolution: DecisionResolution, session: Session, deps: DecisionEngineDeps
) -> DecisionResolution | None:
    """Rehydrate session-bound rows and re-check credentials per call.

    The cache holds only key-free resolutions; a cached systemone entry is
    rebound to the caller's session and its provider/model/key availability
    and base URL are revalidated before reuse (rotation without a DB mutation
    is observed; a removed key falls back to a fresh candidate resolution).
    """
    if not isinstance(resolution, SystemOneResolution):
        return resolution
    provider = session.get(Provider, resolution.provider.id)
    model = session.get(AiModel, resolution.model.id)
    if provider is None or model is None or model.provider_id != provider.id:
        return None
    base_url = resolve_systemone_base_url(provider, model)
    if base_url is None:
        return None
    if not deps.api_key_of(provider) and not preset_is_keyless(provider.preset_key):
        return None
    return SystemOneResolution(provider=provider, model=model, base_url=base_url)


def _resolve_candidates(
    candidates: list[dict[str, object]],
    capability: DecisionCapability,
    session: Session,
    deps: DecisionEngineDeps,
    *,
    owner_user_id: str | None = None,
) -> DecisionResolution:
    rejections: list[str] = []
    last_index = len(candidates) - 1
    for index, candidate in enumerate(candidates):
        model_id = str(candidate["model_id"])
        model = session.get(AiModel, model_id)
        if model is None:
            rejections.append(f"Model '{model_id}' is not registered.")
            continue
        provider = session.get(Provider, model.provider_id)
        if provider is None:
            rejections.append(f"Model '{model.external_id}' has no provider.")
            continue
        source = str(candidate.get("source") or "")
        try:
            validate_provider_scope(session, provider)
        except InvalidProviderScope:
            rejections.append(
                f"Model '{model.external_id}' has an invalid provider credential reference."
            )
            continue
        system_layer = source.startswith("system")
        if system_layer:
            if provider.scope != ProviderScope.SYSTEM.value:
                rejections.append(f"Model '{model.external_id}' is not available.")
                continue
        elif provider.scope == ProviderScope.USER.value and (
            owner_user_id is None or str(provider.user_id) != str(owner_user_id)
        ):
            rejections.append(f"Model '{model.external_id}' is not available.")
            continue
        transport = decision_transport_of(provider, model)
        is_decision_model = Capability.DECISION.value in (model.caps or [])
        if transport is None or not is_decision_model:
            rejections.append(f"Model '{model.external_id}' is not a decision model.")
            continue
        registration = REGISTRATIONS[transport]
        if capability not in registration.capabilities:
            rejections.append(
                f"The transport of '{model.external_id}' does not serve "
                f"{decision_slot(capability)}."
            )
            continue
        try:
            resolution = registration.resolve_candidate(provider, model, deps)
        except InvalidProviderScope:
            rejections.append(
                f"Model '{model.external_id}' has an invalid provider credential reference."
            )
            continue
        if isinstance(resolution, UnavailableResolution) and index != last_index:
            rejections.append(resolution.reason)
            continue
        return resolution
    return UnconfiguredResolution(
        reason=rejections[0] if rejections else "No decision model is assigned."
    )


def _compute_resolution(
    capability: DecisionCapability, session: Session, deps: DecisionEngineDeps
) -> DecisionResolution:
    effective_owner, effective_course = effective_scope(
        session,
        owner_user_id=deps.owner_user_id,
        course_id=deps.course_id,
    )
    candidates = _assigned_candidates(
        session,
        capability,
        owner_user_id=effective_owner,
        course_id=effective_course,
    )
    if not candidates:
        return OffResolution()
    return _resolve_candidates(
        candidates,
        capability,
        session,
        deps,
        owner_user_id=effective_owner,
    )


def _cached_resolution(
    cache_key: str,
    compute: Callable[[], DecisionResolution],
    session: Session,
    deps: DecisionEngineDeps,
    *,
    revision_scope: tuple[str | None, str | None] | None = None,
) -> DecisionResolution:
    revision_source: Callable[[Session], str]
    if deps.config_revision is not None:
        revision_source = deps.config_revision
    else:
        revision_owner, revision_course = (
            revision_scope if revision_scope is not None else (deps.owner_user_id, deps.course_id)
        )

        def _bounded_revision(current: Session) -> str:
            return default_config_revision(
                current,
                owner_user_id=revision_owner,
                course_id=revision_course,
            )

        revision_source = _bounded_revision

    revision = revision_source(session)
    cached = _RESOLUTION_CACHE.get(cache_key)
    if cached is not None and cached[0] == revision:
        refreshed = _refresh_cached_resolution(cached[1], session, deps)
        if refreshed is not None:
            _RESOLUTION_CACHE.move_to_end(cache_key)
            return refreshed
    resolution = compute()
    _RESOLUTION_CACHE[cache_key] = (revision, resolution)
    _RESOLUTION_CACHE.move_to_end(cache_key)
    while len(_RESOLUTION_CACHE) > _RESOLUTION_CACHE_MAX_ENTRIES:
        _RESOLUTION_CACHE.popitem(last=False)
    return resolution


def _scope_cache_key(deps: DecisionEngineDeps) -> str:
    return f"{deps.owner_user_id or '-'}:{deps.course_id or '-'}"


def resolve_decision(
    capability: DecisionCapability,
    session: Session,
    deps: DecisionEngineDeps | None = None,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> DecisionResolution:
    deps = deps or DecisionEngineDeps(session=session)
    if owner_user_id is not None or course_id is not None:
        deps.owner_user_id = owner_user_id
        deps.course_id = course_id
    try:
        effective_owner, effective_course = effective_scope(
            session,
            owner_user_id=deps.owner_user_id,
            course_id=deps.course_id,
        )
    except ScopeMismatchError as error:
        return UnconfiguredResolution(reason=str(error))
    scope_key = _scope_cache_key(deps)
    return _cached_resolution(
        f"{capability.value}:{scope_key}",
        lambda: _compute_resolution(capability, session, deps),
        session,
        deps,
        revision_scope=(effective_owner, effective_course),
    )


def resolve_decision_inherit(
    capability: DecisionCapability,
    session: Session,
    deps: DecisionEngineDeps | None = None,
    *,
    owner_user_id: str | None = None,
    course_id: str | None = None,
) -> DecisionResolution:
    """The inherit view of a kind (ADR-0036 §2/§4): what serves it when the
    kind slot carries no override — the `decision` default slot's candidates
    in the same owner/course scope chain."""
    deps = deps or DecisionEngineDeps(session=session)
    if owner_user_id is not None or course_id is not None:
        deps.owner_user_id = owner_user_id
        deps.course_id = course_id
    try:
        effective_owner, effective_course = effective_scope(
            session,
            owner_user_id=deps.owner_user_id,
            course_id=deps.course_id,
        )
    except ScopeMismatchError as error:
        return UnconfiguredResolution(reason=str(error))
    candidates = _default_slot_candidates(
        session,
        capability,
        owner_user_id=effective_owner,
        course_id=effective_course,
    )
    if not candidates:
        return OffResolution()
    scope_key = _scope_cache_key(deps)
    return _cached_resolution(
        f"inherit:{capability.value}:{scope_key}",
        lambda: _resolve_candidates(
            candidates,
            capability,
            session,
            deps,
            owner_user_id=effective_owner,
        ),
        session,
        deps,
        revision_scope=(effective_owner, effective_course),
    )


def engine_readiness(resolution: DecisionResolution) -> dict[str, str | None]:
    if isinstance(resolution, (SystemOneResolution,)):
        return {"state": "ready", "reason": None}
    if isinstance(resolution, OffResolution):
        return {"state": "unavailable", "reason": "No decision model is assigned."}
    if isinstance(resolution, UnavailableResolution) and resolution.code == "needs-key":
        return {
            "state": "needs-key",
            "reason": f"provider:{resolution.provider_id or ''}",
        }
    if isinstance(resolution, UnavailableResolution):
        return {"state": "unavailable", "reason": resolution.reason}
    assert isinstance(resolution, UnconfiguredResolution)
    return {"state": "unavailable", "reason": resolution.reason}
