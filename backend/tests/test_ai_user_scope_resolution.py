"""Owner-aware AI resolution chain (plan 243 T1/T2)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.ai.decide import (
    DecisionEngineDeps,
    OffResolution,
    SystemOneResolution,
    UnconfiguredResolution,
    clear_decision_resolution_cache,
    resolve_decision,
    resolve_decision_inherit,
)
from app.ai.decide.types import DECISION_DEFAULT_SLOT
from app.ai.gateway import LLMGateway, TaskUnassigned
from app.ai.providers import (
    ProviderError,
    assign_course_default_task,
    assign_course_task,
    assign_default_task,
    assign_task,
    assign_user_default_task,
    assign_user_task,
)
from app.ai.resolution import (
    COURSE_DEFAULT,
    COURSE_TASK,
    SYSTEM_TASK,
    USER_DEFAULT,
    USER_TASK,
    resolve_task_models,
)
from app.ai.scope import InvalidProviderScope
from app.core import secrets
from app.core.vocab import DecisionCapability, DecisionTransport
from app.domain.models import (
    AiModel,
    Course,
    CourseDefaultTaskAssignment,
    CourseTaskAssignment,
    DefaultTaskAssignment,
    Profile,
    Provider,
    TaskAssignment,
    User,
    UserDefaultTaskAssignment,
    UserTaskAssignment,
)


def _user(session: Session, label: str) -> User:
    user = User(email=f"{label}-{uuid4().hex}@study.local", password_hash="x")
    session.add(user)
    session.flush()
    return user


def _profile(session: Session, user: User, name: str = "Default") -> Profile:
    profile = Profile(user_id=user.id, name=name, is_default=True)
    session.add(profile)
    session.flush()
    return profile


def _provider(
    session: Session,
    *,
    name: str | None = None,
    scope: str = "system",
    user_id: str | None = None,
    key: str | None = None,
) -> Provider:
    provider = Provider(
        name=name or f"p-{uuid4().hex[:8]}",
        type="openai_compatible",
        base_url="http://localhost/v1",
        keyring_ref="pending",
        scope=scope,
        user_id=user_id,
    )
    session.add(provider)
    session.flush()
    provider.keyring_ref = (
        f"user:{user_id}:provider:{provider.id}" if scope == "user" else f"provider:{provider.id}"
    )
    if key is not None:
        secrets.set_secret(provider.keyring_ref, key)
    session.flush()
    return provider


def _model(
    session: Session,
    provider: Provider,
    external_id: str,
    *,
    caps: list[str] | None = None,
) -> AiModel:
    model = AiModel(
        provider_id=provider.id,
        external_id=external_id,
        label=external_id,
        caps=caps or ["text"],
        enabled=True,
        missing=False,
    )
    session.add(model)
    session.flush()
    return model


def test_course_then_user_then_system_chain_and_fallback(db_session: Session) -> None:
    user_a = _user(db_session, "chain-a")
    user_b = _user(db_session, "chain-b")
    profile_a = _profile(db_session, user_a)
    profile_b = _profile(db_session, user_b, "Second")
    course = Course(profile_id=profile_a.id, title="Course A")
    db_session.add(course)
    db_session.flush()

    sys_p = _provider(db_session, key="sys-key")
    usr_p = _provider(db_session, scope="user", user_id=user_a.id, key="user-key")
    other_p = _provider(db_session, scope="user", user_id=user_b.id, key="other-key")

    sdef = _model(db_session, sys_p, "system-default")
    stask = _model(db_session, sys_p, "system-task")
    sfb = _model(db_session, sys_p, "system-fallback")
    udef = _model(db_session, usr_p, "user-default")
    utask = _model(db_session, usr_p, "user-task")
    ufb = _model(db_session, usr_p, "user-fallback")
    cdef = _model(db_session, usr_p, "course-default")
    ctask = _model(db_session, usr_p, "course-task")
    cfb = _model(db_session, usr_p, "course-fallback")
    other_model = _model(db_session, other_p, "other-user")

    db_session.add(DefaultTaskAssignment(requires="text", model_id=sdef.id))
    db_session.add(TaskAssignment(task="chat", model_id=stask.id, fallback_model_id=sfb.id))
    db_session.flush()

    assert resolve_task_models(db_session, "chat", owner_user_id=user_a.id) == (
        resolve_task_models(db_session, "chat", owner_user_id=user_a.id)
    )
    r = resolve_task_models(db_session, "chat", owner_user_id=user_a.id)
    assert (r.primary.model_id, r.primary.source) == (stask.id, SYSTEM_TASK)
    assert (r.fallback.model_id, r.fallback.source) == (sfb.id, SYSTEM_TASK)

    db_session.add(UserDefaultTaskAssignment(user_id=user_a.id, requires="text", model_id=udef.id))
    db_session.flush()
    r = resolve_task_models(db_session, "chat", owner_user_id=user_a.id)
    assert (r.primary.model_id, r.primary.source) == (udef.id, USER_DEFAULT)
    assert r.fallback.source == SYSTEM_TASK

    db_session.add(
        UserTaskAssignment(
            user_id=user_a.id, task="chat", model_id=utask.id, fallback_model_id=ufb.id
        )
    )
    db_session.flush()
    r = resolve_task_models(db_session, "chat", owner_user_id=user_a.id)
    assert (r.primary.model_id, r.primary.source) == (utask.id, USER_TASK)
    assert (r.fallback.model_id, r.fallback.source) == (ufb.id, USER_TASK)

    db_session.add(
        CourseDefaultTaskAssignment(course_id=course.id, requires="text", model_id=cdef.id)
    )
    db_session.flush()
    r = resolve_task_models(db_session, "chat", course_id=course.id)
    assert (r.primary.model_id, r.primary.source) == (cdef.id, COURSE_DEFAULT)
    assert (r.fallback.model_id, r.fallback.source) == (ufb.id, USER_TASK)

    db_session.add(
        CourseTaskAssignment(
            course_id=course.id,
            task="chat",
            model_id=ctask.id,
            fallback_model_id=cfb.id,
        )
    )
    db_session.flush()
    r = resolve_task_models(db_session, "chat", course_id=course.id)
    assert (r.primary.model_id, r.primary.source) == (ctask.id, COURSE_TASK)
    assert (r.fallback.model_id, r.fallback.source) == (cfb.id, COURSE_TASK)

    # Defense in depth: an explicit account that differs from the course
    # owner is rejected, never silently substituted or allowed to pin another
    # account's provider.
    from app.ai.resolution import ScopeMismatchError

    with pytest.raises(ScopeMismatchError):
        resolve_task_models(db_session, "chat", owner_user_id=user_b.id, course_id=course.id)
    # A course-only lookup still resolves against the course owner's account.
    r_course_only = resolve_task_models(db_session, "chat", course_id=course.id)
    assert r_course_only.owner_user_id == user_a.id
    assert r_course_only.primary.model_id == ctask.id
    assert r_course_only.primary.model_id != other_model.id

    # A second profile of the same account shares the same account scope.
    second_profile = Profile(user_id=user_a.id, name="Second A", is_default=False)
    db_session.add(second_profile)
    db_session.flush()
    course_two = Course(profile_id=second_profile.id, title="Course A second profile")
    db_session.add(course_two)
    db_session.flush()
    r_two = resolve_task_models(db_session, "chat", course_id=course_two.id)
    assert r_two.owner_user_id == user_a.id
    assert r_two.primary.model_id == utask.id
    assert r_two.primary.source == USER_TASK
    assert profile_b.user_id == user_b.id


def test_gateway_uses_course_owner_and_personal_chain(tmp_path: object) -> None:
    from alembic.config import Config

    from alembic import command
    from app.storage.db import make_engine, make_session_factory

    db_path = tmp_path / "resolution.db" if hasattr(tmp_path, "__truediv__") else None
    assert db_path is not None
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")
    factory = make_session_factory(make_engine(db_path))
    with factory() as session:
        user = _user(session, "gw")
        profile = _profile(session, user)
        course = Course(profile_id=profile.id, title="GW course")
        session.add(course)
        session.flush()
        sys_p = _provider(session, key="s")
        usr_p = _provider(session, scope="user", user_id=user.id, key="u")
        s_model = _model(session, sys_p, "sys")
        u_model = _model(session, usr_p, "usr")
        c_model = _model(session, usr_p, "course")
        session.add(DefaultTaskAssignment(requires="text", model_id=s_model.id))
        session.add(
            UserTaskAssignment(
                user_id=user.id, task="chat", model_id=u_model.id, fallback_model_id=s_model.id
            )
        )
        session.add(
            CourseTaskAssignment(
                course_id=course.id, task="chat", model_id=c_model.id, fallback_model_id=None
            )
        )
        session.commit()
        course_id = course.id
        user_id = user.id

    gateway = LLMGateway(factory)
    chain = gateway.resolve_chain("chat", course_id)
    assert [entry.external_id for entry in chain] == ["course", "sys"]
    personal = gateway.resolve_chain("chat", owner_user_id=user_id)
    assert [entry.external_id for entry in personal] == ["usr", "sys"]
    with factory() as session:
        from app.domain.models import CourseTaskAssignment as CTA

        row = session.get(CTA, (course_id, "chat"))
        assert row is not None
        session.delete(row)
        session.commit()
    chain = gateway.resolve_chain("chat", course_id)
    assert [entry.external_id for entry in chain] == ["usr", "sys"]


def test_embeddings_system_only_and_cross_scope_assignments_rejected(
    db_session: Session,
) -> None:
    user_a = _user(db_session, "emb-a")
    user_b = _user(db_session, "emb-b")
    profile_a = _profile(db_session, user_a)
    course = Course(profile_id=profile_a.id, title="Emb")
    db_session.add(course)
    db_session.flush()
    sys_p = _provider(db_session, key="s")
    a_p = _provider(db_session, scope="user", user_id=user_a.id, key="a")
    b_p = _provider(db_session, scope="user", user_id=user_b.id, key="b")
    sys_emb = _model(db_session, sys_p, "sys-emb", caps=["embeddings"])
    sys_text = _model(db_session, sys_p, "sys-text")
    a_model = _model(db_session, a_p, "a-text")
    b_model = _model(db_session, b_p, "b-text")

    with pytest.raises(ProviderError):
        assign_user_task(db_session, user_a.id, "embeddings", a_model.id, None)
    with pytest.raises(ProviderError):
        assign_user_default_task(db_session, user_a.id, "embeddings", a_model.id)
    with pytest.raises(ProviderError):
        assign_course_task(db_session, course.id, "embeddings", a_model.id, None)
    with pytest.raises(ProviderError):
        assign_course_default_task(db_session, course.id, "embeddings", a_model.id)

    with pytest.raises(ProviderError):
        assign_task(db_session, "chat", a_model.id, None)
    with pytest.raises(ProviderError):
        assign_default_task(db_session, "text", a_model.id, None)
    with pytest.raises(ProviderError):
        assign_user_task(db_session, user_a.id, "chat", b_model.id, None)
    with pytest.raises(ProviderError):
        assign_course_task(db_session, course.id, "chat", b_model.id, None, allow_personal=True)
    # Non-owner admin cannot select the owner's personal model.
    with pytest.raises(ProviderError):
        assign_course_task(db_session, course.id, "chat", a_model.id, None, allow_personal=False)

    # Owner may use their own personal model; system model remains selectable.
    assigned = assign_course_task(
        db_session, course.id, "chat", a_model.id, None, allow_personal=True
    )
    assert assigned.model_id == a_model.id
    assert sys_text.id
    # Embedding model stays system-only when resolving.
    db_session.add(DefaultTaskAssignment(requires="embeddings", model_id=sys_emb.id))
    db_session.flush()
    r = resolve_task_models(db_session, "embeddings", owner_user_id=user_a.id, course_id=course.id)
    assert r.system_only is True
    assert r.owner_user_id is None
    assert r.primary.model_id == sys_emb.id


def test_forged_provider_keyring_ref_rejected_before_decrypt(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = _user(db_session, "forged")
    provider = _provider(db_session, scope="user", user_id=user.id, key="real")
    model = _model(db_session, provider, "m")
    session = db_session
    session.add(UserTaskAssignment(user_id=user.id, task="chat", model_id=model.id))
    session.flush()
    provider.keyring_ref = "provider:other-provider"
    session.flush()

    called = []

    def forbid(ref: str) -> str | None:
        called.append(ref)
        raise AssertionError("secret read must not happen for forged ref")

    monkeypatch.setattr(secrets, "get_secret", forbid)
    # Exercise the resolver against the forged row directly (no factory).
    from app.ai.gateway import _resolve_model

    with pytest.raises(InvalidProviderScope):
        _resolve_model(session, model.id, owner_user_id=user.id)
    assert called == []


def test_decision_resolution_scope_chain_and_cache_partition(db_session: Session) -> None:
    user_a = _user(db_session, "dec-a")
    user_b = _user(db_session, "dec-b")
    sys_p = _provider(db_session, key="s")
    a_p = _provider(db_session, scope="user", user_id=user_a.id, key="a")
    b_p = _provider(db_session, scope="user", user_id=user_b.id, key="b")

    def decision_model(provider: Provider, ext: str) -> AiModel:
        model = _model(db_session, provider, ext, caps=["decision"])
        model.decision_transport = "systemone"
        db_session.flush()
        return model

    sys_kind = decision_model(sys_p, "sys-kind")
    sys_default = decision_model(sys_p, "sys-default")
    a_default = decision_model(a_p, "a-default")
    b_default = decision_model(b_p, "b-default")

    def set_system_slot(slot: str, model_id: str) -> None:
        row = db_session.get(DefaultTaskAssignment, slot)
        if row is None:
            row = DefaultTaskAssignment(requires=slot, model_id=model_id)
            db_session.add(row)
        else:
            row.model_id = model_id
        db_session.flush()

    set_system_slot("decision:tool-dispatch", sys_kind.id)
    set_system_slot(DECISION_DEFAULT_SLOT, sys_default.id)
    db_session.add(
        UserDefaultTaskAssignment(
            user_id=user_a.id, requires=DECISION_DEFAULT_SLOT, model_id=a_default.id
        )
    )
    db_session.add(
        UserDefaultTaskAssignment(
            user_id=user_b.id, requires=DECISION_DEFAULT_SLOT, model_id=b_default.id
        )
    )
    db_session.flush()
    clear_decision_resolution_cache()

    # User default beats the system kind override under the scope chain.
    res_a = resolve_decision(DecisionCapability.TOOL_DISPATCH, db_session, owner_user_id=user_a.id)
    res_b = resolve_decision(DecisionCapability.TOOL_DISPATCH, db_session, owner_user_id=user_b.id)
    assert isinstance(res_a, SystemOneResolution)
    assert isinstance(res_b, SystemOneResolution)
    assert res_a.model.id == a_default.id
    assert res_b.model.id == b_default.id
    assert res_a.model.id != res_b.model.id

    # Course-level decision default overrides the user chain.
    user_a_profile = _profile(db_session, user_a)
    course = Course(profile_id=user_a_profile.id, title="Decision course")
    db_session.add(course)
    db_session.flush()
    course_model = decision_model(sys_p, "course-default")
    db_session.add(
        CourseDefaultTaskAssignment(
            course_id=course.id,
            requires=DECISION_DEFAULT_SLOT,
            model_id=course_model.id,
        )
    )
    db_session.flush()
    clear_decision_resolution_cache()
    res_course = resolve_decision(
        DecisionCapability.TOOL_DISPATCH,
        db_session,
        owner_user_id=user_a.id,
        course_id=course.id,
    )
    assert isinstance(res_course, SystemOneResolution)
    assert res_course.model.id == course_model.id

    # Defense in depth: an explicit account owner that differs from the
    # course's owner is rejected rather than silently retargeted.
    mismatched = resolve_decision(
        DecisionCapability.TOOL_DISPATCH,
        db_session,
        owner_user_id=user_b.id,
        course_id=course.id,
    )
    assert isinstance(mismatched, UnconfiguredResolution)

    # System-only still resolves without an owner.
    res_sys = resolve_decision(DecisionCapability.TOOL_DISPATCH, db_session)
    assert isinstance(res_sys, SystemOneResolution)
    assert res_sys.model.id == sys_kind.id

    # Tampered user default pointing at another user's model is rejected.
    session_a_default = db_session.get(
        UserDefaultTaskAssignment, (user_a.id, DECISION_DEFAULT_SLOT)
    )
    assert session_a_default is not None
    session_a_default.model_id = b_default.id
    db_session.flush()
    clear_decision_resolution_cache()
    from app.ai.decide import resolve_decision as rd

    rejected = rd(DecisionCapability.TOOL_DISPATCH, db_session, owner_user_id=user_a.id)
    assert isinstance(rejected, UnconfiguredResolution)
    assert "not available" in rejected.reason


def test_unassigned_gateway_after_clearing_personal_override(tmp_path: object) -> None:
    from alembic.config import Config

    from alembic import command
    from app.storage.db import make_engine, make_session_factory

    db_path = tmp_path / "unassigned.db" if hasattr(tmp_path, "__truediv__") else None
    assert db_path is not None
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")
    factory = make_session_factory(make_engine(db_path))
    with factory() as session:
        user = _user(session, "clear")
        provider = _provider(session, scope="user", user_id=user.id, key="u")
        model = _model(session, provider, "only")
        assign_user_task(session, user.id, "chat", model.id, None)
        session.commit()
        user_id = user.id
        cleared = assign_user_task(session, user_id, "chat", None, None)
        assert cleared is None
        session.commit()
        assert session.get(UserTaskAssignment, (user_id, "chat")) is None
    gateway = LLMGateway(factory)
    with pytest.raises(TaskUnassigned):
        gateway.resolve("chat", owner_user_id=user_id)


def test_decision_cache_never_stores_key_and_rotation_uses_new_key_per_call(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai.decide import registry as registry_module

    user = _user(db_session, "cache-rotate")
    provider = _provider(db_session, scope="user", user_id=user.id)
    model = _model(db_session, provider, "decision-model", caps=["decision"])
    model.decision_transport = "systemone"
    db_session.flush()
    db_session.add(
        UserDefaultTaskAssignment(
            user_id=user.id, requires=DECISION_DEFAULT_SLOT, model_id=model.id
        )
    )
    db_session.flush()
    clear_decision_resolution_cache()

    current = {"key": "old-secret-key"}
    deps = DecisionEngineDeps(session=db_session, get_api_key=lambda p: current["key"])
    resolution = resolve_decision(
        DecisionCapability.TOOL_DISPATCH, db_session, deps, owner_user_id=user.id
    )
    assert resolution.kind == "systemone"
    assert "old-secret-key" not in repr(resolution)
    assert "old-secret-key" not in repr(registry_module._RESOLUTION_CACHE)

    # Rotate the credential without a DB mutation; the cached resolution is
    # key-free and the engine resolves the new key on each call.
    current["key"] = "new-secret-key"
    captured: list[str] = []

    class _FakeEngine:
        def __init__(self, params: object) -> None:
            captured.append(str(params.api_key))  # type: ignore[attr-defined]

        def decide(self, request: object) -> object:
            raise AssertionError("not called")

    monkeypatch.setattr(registry_module, "SystemOneDecisionEngine", _FakeEngine)
    refreshed = resolve_decision(
        DecisionCapability.TOOL_DISPATCH, db_session, deps, owner_user_id=user.id
    )
    assert refreshed.kind == "systemone"
    registration = registry_module.REGISTRATIONS[DecisionTransport.SYSTEMONE]
    registration.create(refreshed, deps)
    assert captured == ["new-secret-key"]
    assert "new-secret-key" not in repr(registry_module._RESOLUTION_CACHE)


def test_decision_cache_invalidation_on_provider_mutation_user_delete_and_lru(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai.decide import registry as registry_module

    user = _user(db_session, "cache-invalidate")
    provider = _provider(db_session, scope="user", user_id=user.id, key="k")
    model = _model(db_session, provider, "decision-model", caps=["decision"])
    model.decision_transport = "systemone"
    db_session.flush()
    db_session.add(
        UserDefaultTaskAssignment(
            user_id=user.id, requires=DECISION_DEFAULT_SLOT, model_id=model.id
        )
    )
    db_session.flush()
    clear_decision_resolution_cache()
    resolution = resolve_decision(
        DecisionCapability.TOOL_DISPATCH, db_session, owner_user_id=user.id
    )
    assert resolution.kind == "systemone"
    assert registry_module._RESOLUTION_CACHE

    # Provider mutation invalidates immediately (base URL is not part of the
    # revision string; flush listener evicts the cached resolution).
    provider.base_url = "http://mutated.local/v1"
    db_session.flush()
    assert not registry_module._RESOLUTION_CACHE
    mutated = resolve_decision(DecisionCapability.TOOL_DISPATCH, db_session, owner_user_id=user.id)
    assert isinstance(mutated, SystemOneResolution)
    assert mutated.kind == "systemone"
    assert mutated.base_url == "http://mutated.local"

    # User deletion invalidates too (the flush listener covers account erase).
    db_session.delete(user)
    db_session.flush()
    assert not registry_module._RESOLUTION_CACHE
    db_session.rollback()

    # Bounded LRU: inserting a third key evicts the least-recently used one.
    monkeypatch.setattr(registry_module, "_RESOLUTION_CACHE_MAX_ENTRIES", 2)
    deps = DecisionEngineDeps(session=db_session, config_revision=lambda s: "fixed")
    registry_module.clear_decision_resolution_cache()
    registry_module._cached_resolution("k1", lambda: OffResolution(), db_session, deps)
    registry_module._cached_resolution("k2", lambda: OffResolution(), db_session, deps)
    registry_module._cached_resolution("k1", lambda: OffResolution(), db_session, deps)
    registry_module._cached_resolution("k3", lambda: OffResolution(), db_session, deps)
    assert list(registry_module._RESOLUTION_CACHE) == ["k1", "k3"]


def test_resolve_decision_inherit_mismatched_scope_never_leaks_scope_error(
    db_session: Session,
) -> None:
    user_a = _user(db_session, "inherit-a")
    user_b = _user(db_session, "inherit-b")
    profile_a = _profile(db_session, user_a)
    course = Course(profile_id=profile_a.id, title="Inherit course")
    db_session.add(course)
    db_session.flush()
    provider = _provider(db_session, key="decision-key")
    model = _model(db_session, provider, "course-decision", caps=["decision"])
    model.decision_transport = "systemone"
    db_session.flush()
    row = db_session.get(DefaultTaskAssignment, DECISION_DEFAULT_SLOT)
    if row is None:
        row = DefaultTaskAssignment(
            requires=DECISION_DEFAULT_SLOT, model_id=model.id, fallback_model_id=None
        )
        db_session.add(row)
    else:
        row.model_id = model.id
    db_session.flush()
    clear_decision_resolution_cache()

    warm = resolve_decision_inherit(
        DecisionCapability.TOOL_DISPATCH,
        db_session,
        owner_user_id=user_a.id,
        course_id=course.id,
    )
    assert isinstance(warm, SystemOneResolution)

    mismatch = resolve_decision_inherit(
        DecisionCapability.TOOL_DISPATCH,
        db_session,
        owner_user_id=user_b.id,
        course_id=course.id,
    )
    assert isinstance(mismatch, UnconfiguredResolution)

    deps = DecisionEngineDeps(
        session=db_session,
        owner_user_id=user_b.id,
        course_id=course.id,
    )
    from_deps = resolve_decision_inherit(DecisionCapability.TOOL_DISPATCH, db_session, deps)
    assert isinstance(from_deps, UnconfiguredResolution)
