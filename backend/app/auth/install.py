"""Family auth-kit installation (identity-auth §4/§5/§8/§10/§11).

`install_identity` mounts nx_auth at its exact §12 paths and wires the
ADR-0028 glue:

- init-only instance modes via `nx_auth.instance.initialize_instance`
  (DB authoritative, env flips ignored loudly, fail-closed; §4);
- the §16 knob set routed from `Settings` through
  `nx_auth.config.knob_overrides` so deployment `.env` values reach the
  kit config exactly like process-environment ones (OS env wins per key);
- one `KeyRing.load_for` resolution for signing AND secrets at rest (§8);
- the §11 shell gate: armed only when a shell actually attaches
  (`SA_SHELL=1`), disarmed with loud warnings otherwise (ADR-0023).

Knob routing (kit 0.3.2 migration note): every knob — `identity_mode`
included — resolves through the one getter (`SA_*` env name → `Settings`
field), and `require_shell_secret` is routed deliberately as the
**computed** §11 value (`shell_attached`: the gate arms iff a shell
actually attached, whatever `SA_REQUIRE_SHELL_SECRET` in the environment
says — it has no `Settings` field on purpose). Neither knob is passed as
an explicit `from_env` kwarg: the §16 map owns both now (explicit kwargs
collide with the routed dict — the kit CHANGELOG [0.3.2] breaking note).

Profile binding is separate middleware (`app.middleware`) and must be
registered **before** this call so session enforcement stays outermost.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from typing import Any

from fastapi import FastAPI
from nx_auth import AuthConfig, KeyRing
from nx_auth import install as install_auth_kit
from nx_auth.config import knob_overrides
from nx_auth.instance import IdentityMode, initialize_instance
from nx_auth.shell import generate_shell_secret

from ..core.config import Settings
from ..local import browser_entrypoint_enabled, ensure_browser_profile_loginable
from .route_rules import study_route_rules

logger = logging.getLogger(__name__)


def _machine_verifier(application: FastAPI, session_factory: Any) -> Any:
    """Fail-closed auth-kit machine-route seam for local binding tokens."""
    from ..services.mcp.bindings import make_machine_verifier

    def ready() -> bool:
        return bool(getattr(application.state, "mcp_store_ready", False))

    return make_machine_verifier(session_factory, readiness=ready)


def _settings_knob(settings: Settings, name: str) -> object | None:
    """§16 knob map getter (ADR-0028): env name → Settings field."""
    if name == "SA_COOKIE_SECURE":
        # Plan 64 §1.6: the kit receives the *derived* value (explicit
        # `SA_COOKIE_SECURE` wins inside the derivation; otherwise the
        # public scheme via `SA_PUBLIC_URL` / `SA_TLS`). Never None, so
        # the family default can never silently re-apply.
        return settings.effective_cookie_secure
    return getattr(settings, name.removeprefix("SA_").lower(), None)


def install_identity(
    application: FastAPI,
    settings: Settings,
    session_factory: Any,
    *,
    spa_build: bool = False,
) -> None:
    """Mount the family auth-kit (identity-auth §4/§5/§8/§10/§11)."""
    from .stores import (
        StudyAuditSink,
        StudyInstanceStore,
        StudyProfileStore,
        StudySessionStore,
        StudyStepUpStore,
        StudyUserStore,
    )

    def _clear_evidence_approvals(user_id: str) -> None:
        store = getattr(application.state, "evidence_approvals", None)
        if store is not None:
            store.clear_user(user_id)
        stage_store = getattr(application.state, "stage_selections", None)
        if stage_store is not None:
            clear_user = getattr(stage_store, "clear_user", None)
            if callable(clear_user):
                try:
                    clear_user(user_id)
                except Exception:
                    logger.warning("stage_user_invalidation_cleanup_failed")
        try:
            from ..services.study.stage_selection import expire_receipts_for_user

            with session_factory() as session:
                expire_receipts_for_user(session, user_id=user_id)
                session.commit()
        except Exception:
            logger.warning("stage_user_invalidation_cleanup_failed")

    instance_store = StudyInstanceStore(session_factory)
    # §4 init-only rules (ADR-0028): one family implementation — §4.4
    # open-on-server coercion, unknown values fail closed, post-init env
    # flips ignored loudly, demo_mode written explicitly.
    browser_entrypoint = (
        browser_entrypoint_enabled() and settings.identity_mode is IdentityMode.DESKTOP
    )
    auth_mode_env = settings.auth_mode
    if browser_entrypoint and not auth_mode_env:
        # Browser/dev entrypoints have no pywebview bridge: a fresh desktop
        # profile must initialize loginable rather than password-less open.
        auth_mode_env = "authenticated"
    effective_auth_mode = initialize_instance(
        instance_store,
        identity_mode=settings.identity_mode,
        auth_mode_env=auth_mode_env,
        demo_mode_env=settings.demo_mode,
        product="SA",
    )
    if browser_entrypoint:
        ensure_browser_profile_loginable(effective_auth_mode)

    # §11/§4.6 cookie shell gate arms only when a shell actually attaches:
    # shell.py sets SA_SHELL=1 before create_app. Shell-less desktop dev
    # (run-dev.sh: uvicorn + vite, ADR-0023) has no shell to arm the
    # boot-bound shell/marker cookies — arming the gate there would 403
    # every request from the dev SPA ("invalid shell session").
    shell_attached = (
        settings.identity_mode is IdentityMode.DESKTOP and os.environ.get("SA_SHELL") == "1"
    )
    if settings.identity_mode is IdentityMode.DESKTOP and not shell_attached:
        # Fail loud, not silent: this is the shell-less dev shape (ADR-0023)
        # — ungated + open-auth DIM. Safe on loopback only; a non-loopback
        # bind here exposes an owner-level API to the network.
        logger.warning(
            "desktop identity WITHOUT an attached shell (SA_SHELL unset) — "
            "the cookie shell gate is DISARMED (§11 / ADR-0023); bind the "
            "server to loopback only"
        )
        if effective_auth_mode != "open":
            # Init-only trap: a profile stamped `authenticated` under older
            # server-identity dev runs keeps it — the SPA shows the login
            # gate even though the §11 gate is disarmed (§4: mode changes
            # are admin actions, never launch-time).
            logger.warning(
                "local profile auth_mode=%r — the login gate applies to this "
                "instance; `./scripts/run-dev.sh --reset` wipes the local "
                "profile and re-initializes it open (backups kept)",
                effective_auth_mode,
            )
    shell_secret: str | None = None
    if shell_attached:
        shell_secret = settings.shell_secret or generate_shell_secret()

    def _knob(name: str) -> object | None:
        # One getter for every §16 knob (ADR-0028): `SA_IDENTITY_MODE`
        # resolves through Settings like the rest. `SA_REQUIRE_SHELL_SECRET`
        # is the computed §11 truth (`shell_attached`) — it always routes,
        # so the kit default can never silently apply, and the computed
        # value wins over any `SA_REQUIRE_SHELL_SECRET` env attempt (an
        # env flag must never arm a gate no shell can answer).
        if name == "SA_REQUIRE_SHELL_SECRET":
            return shell_attached
        return _settings_knob(settings, name)

    auth_config = AuthConfig.from_env(
        "SA",
        iss="study",
        # Per-app cookie names (kit 0.7): cookies are scoped by hostname —
        # ports are ignored — so co-located family apps need distinct names
        # to stop shadowing each other's sessions/CSRF jars. Code constant.
        cookie_prefix="sa_",
        # §16 knobs routed through Settings (ADR-0028): the `.env` file
        # and the process environment both reach the kit config (OS env
        # wins per key) — the kit's own `os.environ` read is the fallback.
        # `identity_mode`/`require_shell_secret` ride the same map (kit
        # 0.3.2) — see the module docstring for the routing note.
        **knob_overrides("SA", _knob),
    )
    resolved_public_origin = (settings.public_url or settings.app_url or "").strip() or None
    auth_config = replace(
        auth_config,
        # Plan 258: only exact /instance/config is public; update-check is a
        # session route. Route-class rules are the sole exemption authority;
        # the prefix exemption list stays empty so no sibling prefix (e.g.
        # /instance/config-extra) can inherit an exemption in any fallback.
        auth_exempt_prefixes=(),
        route_rules=study_route_rules(spa_build=spa_build),
        public_origin=resolved_public_origin,
    )

    def _reclaim_erased_persona_media(
        asset_ids: set[str], blob_shas: set[str], owner_user_id: str
    ) -> None:
        blobs = getattr(application.state, "blobs", None)
        if blobs is None:
            return
        from ..services.platform.persona_media import (
            reclaim_blob_shas,
            strip_persona_asset_references,
        )

        with session_factory() as session:
            strip_persona_asset_references(session, asset_ids, owner_user_id)
            reclaim_blob_shas(session, blobs, blob_shas)

    install_auth_kit(
        application,
        config=auth_config,
        ring=KeyRing.load_for(
            "SA",
            settings.config_dir,
            pinned=(settings.session_key, settings.refresh_key, settings.data_key),
        ),
        users=StudyUserStore(
            session_factory,
            language_seed=settings.content_language_seed,
            on_media_erased=_reclaim_erased_persona_media,
            on_user_invalidated=_clear_evidence_approvals,
        ),
        sessions=StudySessionStore(session_factory),
        instance=instance_store,
        profiles=StudyProfileStore(session_factory, language_seed=settings.content_language_seed),
        audit=StudyAuditSink(session_factory),
        # Plan 89: study adopts the kit's reusable password proof. The
        # store is product-owned SQL (`step_up_proofs`), so a proof minted
        # by one worker is seen by every worker; the kit builds the
        # PasswordStepUpVerifier and mounts POST /api/v1/auth/step-up.
        # Sensitive user-admin mutations (role/activation, reset-password,
        # force-logout) now refuse a missing/expired/wrong-action proof.
        # A familyless local-boot session cannot carry a family-bound proof
        # and fails closed with 403 step_up_unavailable.
        step_up_mode="mechanism",
        step_up_store=StudyStepUpStore(session_factory),
        shell_secret=shell_secret,
        # Navigation-served content (PDF iframes, <img>) is governed by the
        # route-class shell_exempt declarations (safe GET/HEAD only via the
        # Study shell-safe-method guard); no duplicate raw prefix list.
        shell_exempt_prefixes=(),
        machine_verifier=_machine_verifier(application, session_factory),
        owner_email="owner@local",
    )
