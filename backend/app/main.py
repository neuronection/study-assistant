"""Application factory (plan 20 Phase 4 split).

Wiring only: middleware registration, service construction, router and
scheduler mounting. Identity lives in `app.auth.install`, profile binding
and SPA fallback in `app.middleware`, per-boot seeding in `app.seeds`,
job handlers in `app.jobs.registry`, and migrations are an entrypoint
responsibility (`app.local` / the docker `migrate` service / test
fixtures — D6): `create_app` never runs them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware

from . import __version__
from .ai.describe import GatewayDescriber
from .ai.embeddings import GatewayEmbedder
from .ai.gateway import LLMGateway
from .ai.graphs.chat_turn_adapter import ChatTurnEngine
from .ai.graphs.checkpointer import open_checkpointer, prune_checkpoints
from .auth.install import install_identity
from .core.config import Settings, get_settings
from .core.events import EventBus
from .core.logging import setup_logging
from .jobs.registry import build_job_runner
from .jobs.runner import JobRunner
from .middleware import (
    LocalStagePreAuthMiddleware,
    PersonaBodyCapMiddleware,
    ProfileBindingMiddleware,
    RegistrationWindowMiddleware,
    RequestIdMiddleware,
    ShellSafeMethodGuardMiddleware,
    SpaStaticFiles,
    mount_rate_limiting,
)
from .ocr.gateway_ocr import GatewayOcr
from .seeds import run_startup_seeds
from .services.artifacts.daily import run_daily_briefs
from .services.mcp.local_stage_discovery import HandshakeNonceCache
from .services.platform.backup import (
    BackupScheduler,
    EffectiveBackupSettings,
    boot_integrity_check,
    load_effective_settings,
)
from .services.platform.evidence import (
    TrashBusyError,
    run_operation_ledger_purge,
    run_orphan_evidence_sweep,
)
from .services.platform.evidence_approvals import EvidenceApprovalStore
from .services.platform.external_source_scheduler import ExternalSourceScheduler
from .services.platform.scan_scheduler import ScanScheduler
from .services.retrieval.alerts import evaluate_retrieval_alerts
from .services.retrieval.telemetry import (
    QueryRollupRecorder,
    configure_recorder,
)
from .services.study.stage_selection import (
    expire_due_receipts_on_boot,
    run_stage_receipt_sweep,
)
from .services.study.stage_selection_store import StageSelectionStore
from .storage.blobs import BlobStore
from .storage.bootstrap import open_configured_store, resolve_storage_config
from .storage.db import make_engine, make_session_factory
from .storage.health import StorageHealthProbe
from .storage.object_storage import BACKEND_LOCAL


def disable_core_dumps() -> bool:
    try:
        import resource
    except ImportError:
        return False
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (OSError, ValueError):
        return False
    return True


def _request_id(request: Request) -> str | None:
    raw = getattr(request.state, "request_id", None)
    if raw is None:
        state = request.scope.get("state")
        if isinstance(state, dict):
            raw = state.get("request_id")
    return str(raw) if raw is not None else None


def _is_note_evidence_path(path: str) -> bool:
    parts = path.strip("/").split("/")
    return (
        len(parts) == 5
        and parts[0] == "api"
        and parts[1] == "v1"
        and parts[2] == "notes"
        and bool(parts[3])
        and parts[4] == "evidence"
    )


def _is_evidence_retention_path(path: str) -> bool:
    parts = path.strip("/").split("/")
    return (
        len(parts) == 5
        and parts[0] == "api"
        and parts[1] == "v1"
        and parts[2] == "evidence"
        and bool(parts[3])
        and parts[4] == "retention"
    )


def _is_note_or_card_create_path(method: str, path: str) -> bool:
    return method.upper() == "POST" and path in {"/api/v1/notes", "/api/v1/flashcards"}


_VALIDATION_MESSAGES = {
    "missing": "Field required",
    "extra_forbidden": "Extra inputs are not permitted",
    "string_too_long": "Input exceeds the maximum allowed length",
    "string_too_short": "Input is too short",
    "string_type": "Input should be a valid string",
    "int_parsing": "Input should be a valid integer",
    "int_type": "Input should be a valid integer",
    "float_parsing": "Input should be a valid number",
    "float_type": "Input should be a valid number",
    "bool_parsing": "Input should be a valid boolean",
    "bool_type": "Input should be a valid boolean",
    "literal_error": "Value is not allowed",
    "enum": "Value is not allowed",
    "union_tag_invalid": "Input does not match an allowed variant",
    "union_tag_not_found": "Input variant is required",
    "value_error": "Input is invalid",
    "json_invalid": "Request body is not valid JSON",
    "list_type": "Input should be a valid list",
    "list_too_long": "Input list exceeds the maximum allowed items",
    "dict_type": "Input should be a valid object",
    "model_type": "Input should be a valid object",
    "model_attributes_type": "Input should be a valid object",
    "too_long": "Input is too long",
    "too_short": "Input is too short",
    "greater_than_equal": "Input is below the allowed minimum",
    "less_than_equal": "Input exceeds the allowed maximum",
    "greater_than": "Input is below the allowed minimum",
    "less_than": "Input exceeds the allowed maximum",
}


def _sanitized_validation_detail(errors: Sequence[Any]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for error in errors:
        error_type = str(error.get("type") or "value_error")
        loc = list(error.get("loc") or ())
        if error_type in {"extra_forbidden", "union_tag_invalid"} and loc:
            loc = loc[:-1]
        safe_loc: list[str | int] = []
        for segment in loc:
            if isinstance(segment, int):
                safe_loc.append(segment)
            else:
                text = str(segment)
                if len(text) <= 64:
                    safe_loc.append(text)
        sanitized.append(
            {
                "type": error_type,
                "loc": safe_loc,
                "msg": _VALIDATION_MESSAGES.get(error_type, "Input is invalid"),
            }
        )
    return sanitized


def _find_spa_dist(settings: Settings) -> Path | None:
    if settings.spa_dist is not None:
        return settings.spa_dist if (settings.spa_dist / "index.html").is_file() else None
    import sys

    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        bundled = Path(sys._MEIPASS) / "frontend" / "dist"  # type: ignore[attr-defined]
        if (bundled / "index.html").is_file():
            return bundled
    candidates = [
        Path(__file__).resolve().parents[2] / "frontend" / "dist",
        Path.cwd() / "frontend" / "dist",
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    bus: EventBus = app.state.bus
    bus.bind_loop(asyncio.get_running_loop())
    async with AsyncExitStack() as stack:
        app.state.checkpointer = await stack.enter_async_context(
            open_checkpointer(
                app.state.engine.dialect.name,
                app.state.settings.checkpoints_path,
                postgres_uri=(
                    app.state.settings.db_url.replace("+psycopg", "")
                    if app.state.engine.dialect.name == "postgresql"
                    else None
                ),
            )
        )
        app.state.chat_turns = ChatTurnEngine(app.state.checkpointer, bus)
        prune_checkpoints(
            app.state.settings.checkpoints_path,
            app.state.settings.checkpoint_ttl_days,
            engine=app.state.engine,
        )
        from .services.platform.notifications import seed_notification_kinds

        with app.state.session_factory() as session:
            seed_notification_kinds(session)
            session.commit()
        from .services.capture import sweep_expired_captures
        from .services.platform.persona_media import sweep_unreferenced_persona_assets

        with app.state.session_factory() as session:
            sweep_expired_captures(session)
            session.commit()
            sweep_unreferenced_persona_assets(session, app.state.blobs)
        jobs: JobRunner = app.state.jobs
        jobs.start()
        scheduler: ScanScheduler = app.state.scans
        scheduler.start()
        external_scheduler: ExternalSourceScheduler = app.state.external_scans
        external_scheduler.start()
        backups = app.state.backups
        if backups is not None:
            backups.start()
        telemetry: QueryRollupRecorder = app.state.retrieval_telemetry
        telemetry.start()
        app.state.evidence_approvals.start_sweeper()
        stage_sweeper_start = getattr(app.state.stage_selections, "start_sweeper", None)
        if callable(stage_sweeper_start):
            stage_sweeper_start()
        # Plan 258 T3.1 / plan 243 H1B: ensure the MCP epoch/restore marker is
        # ready (fail-closed; bumps/revokes before serving on restore mismatch)
        # and the app owns the shared stage flag reset/snapshot.
        from .services.mcp.bindings import ensure_epoch_ready
        from .services.mcp.local_stage_discovery import (
            ALLOWED_LOOPBACK_HOSTS,
            is_supported_platform,
            new_capability,
            process_identity,
            remove_discovery,
            write_discovery,
        )
        from .services.mcp.stage_flag import force_stage_flag_off, seed_stage_flag_boot

        app.state.mcp_stage_flag_snapshot = None

        def _stage_snapshot_setter(snapshot: Any) -> None:
            app.state.mcp_stage_flag_snapshot = snapshot

        def _stage_flag_callback(session: Any, reason: str) -> bool:
            return force_stage_flag_off(
                session,
                reason=reason,
                audit_mode="savepoint",
                stage_store=getattr(app.state, "stage_selections", None),
                snapshot_setter=None,
            )

        app.state.mcp_epoch = ensure_epoch_ready(
            app.state.session_factory,
            data_dir=app.state.settings.data_dir,
            initialize_if_missing=True,
            manage_stage_flag=True,
            stage_flag_callback=_stage_flag_callback,
            snapshot_setter=_stage_snapshot_setter,
        )
        app.state.mcp_stage_flag_snapshot = seed_stage_flag_boot(
            app.state.session_factory,
            env_enabled=app.state.settings.mcp_stage_enabled,
        )
        stage_boot_clear = getattr(app.state.stage_selections, "clear_all", None)
        if callable(stage_boot_clear):
            stage_boot_clear()
        boot_snapshot = app.state.mcp_stage_flag_snapshot
        with app.state.session_factory() as session:
            expire_due_receipts_on_boot(
                session,
                flag_enabled=bool(boot_snapshot is not None and boot_snapshot[0] == "1"),
            )
        app.state.mcp_store_ready = True

        app.state.stage_ipc_capability = None
        app.state.stage_ipc_boot_id = str(getattr(app.state, "app_boot_id", "") or "")
        app.state.stage_ipc_pid = None
        app.state.stage_ipc_started_at = None
        app.state.stage_ipc_executable = None
        requested_host = getattr(app.state, "stage_ipc_host", None)
        requested_port = getattr(app.state, "stage_ipc_port", None)
        configured_mode = app.state.settings.identity_mode
        identity_mode = str(getattr(configured_mode, "value", configured_mode)).lower()
        if (
            identity_mode == "desktop"
            and is_supported_platform()
            and requested_host in ALLOWED_LOOPBACK_HOSTS
            and isinstance(requested_port, int)
            and not isinstance(requested_port, bool)
            and 1 <= requested_port <= 65535
        ):
            try:
                identity = process_identity()
                capability = new_capability()
                boot_id = app.state.stage_ipc_boot_id
                write_discovery(
                    app.state.settings.data_dir,
                    host=str(requested_host),
                    port=int(requested_port),
                    boot_id=boot_id,
                    capability=capability,
                    pid=identity.pid,
                    started_at=identity.started_at,
                    executable=identity.executable,
                )
                app.state.stage_ipc_capability = capability
                app.state.stage_ipc_pid = identity.pid
                app.state.stage_ipc_started_at = identity.started_at
                app.state.stage_ipc_executable = identity.executable
            except Exception:
                logging.getLogger(__name__).warning("stage_discovery_unavailable")
                app.state.stage_ipc_capability = None
                app.state.stage_ipc_pid = None
                app.state.stage_ipc_started_at = None
                app.state.stage_ipc_executable = None
        # /ready flips green only after boot completed (plan 64 §1.4):
        # sessions, sweeps, schedulers and the checkpointer are all up.
        app.state.boot_complete = True
        yield
        boot_id = getattr(app.state, "stage_ipc_boot_id", None)
        if isinstance(boot_id, str) and boot_id:
            with contextlib.suppress(Exception):
                remove_discovery(app.state.settings.data_dir, boot_id=boot_id)
        cache = getattr(app.state, "stage_ipc_handshake_cache", None)
        if isinstance(cache, HandshakeNonceCache):
            cache.clear()
        app.state.stage_ipc_capability = None
        stage_sweeper_stop = getattr(app.state.stage_selections, "stop_sweeper", None)
        if callable(stage_sweeper_stop):
            stage_sweeper_stop()
        stage_clear_all = getattr(app.state.stage_selections, "clear_all", None)
        if callable(stage_clear_all):
            with contextlib.suppress(Exception):
                stage_clear_all()
        app.state.evidence_approvals.stop_sweeper()
        telemetry.stop()
        if backups is not None:
            backups.stop()
        external_scheduler.stop()
        scheduler.stop()
        # `jobs.stop()` joins the runner's worker threads. A chat-turn worker
        # is blocked in ChatTurnEngine.run() waiting on a coroutine it
        # submitted to *this* loop, so joining it on the loop thread would
        # block the very loop that turn needs: shutdown would stall for the
        # full join timeout and then close the checkpointer/loop under the
        # still-live turn (aiosqlite's worker thread later posts to the closed
        # loop). Wait off-loop so in-flight turns can finish first.
        await asyncio.to_thread(jobs.stop)
    app.state.objects.close()
    app.state.engine.dispose()


def create_app(
    settings: Settings | None = None,
    gateway: LLMGateway | None = None,
    ocr: GatewayOcr | None = None,
    embedder: GatewayEmbedder | None = None,
    describer: GatewayDescriber | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    from .local import preflight_browser_entrypoint

    preflight_browser_entrypoint(settings=settings)
    if settings.mcp_remote_enabled:
        raise RuntimeError(
            "MCP remote/OAuth is not supported in H0; keep SA_MCP_REMOTE_ENABLED=false"
        )
    settings.ensure_dirs()
    setup_logging(settings.log_level)
    core_dumps_disabled = disable_core_dumps()
    storage_config = resolve_storage_config(settings)

    # Production boot guards (ADR-0028): fail fast on unsafe config —
    # partial/weak key pins, DEBUG/DEMO_MODE in production. Dev/test
    # boots are unaffected.
    from nx_auth.boot import validate_boot_config

    from .core.keys import data_key_previous

    for warning in validate_boot_config(
        production=settings.is_production,
        identity_mode=settings.identity_mode,
        session_key=settings.session_key,
        refresh_key=settings.refresh_key,
        data_key=settings.data_key,
        data_key_previous=data_key_previous(settings),
        key_env_prefix="SA",
        debug=settings.debug,
        demo_mode=settings.demo_mode,
    ):
        logging.getLogger(__name__).warning("boot guard: %s", warning)

    if storage_config.backend == BACKEND_LOCAL:
        recovery = boot_integrity_check(
            settings.db_path,
            settings.backups_dir,
            storage_config.local_root or settings.blobs_dir,
            database_url=settings.db_url,
        )
    else:
        # Boot integrity recovery is a local-filesystem/desktop affordance:
        # it writes blob bytes into the mounted data directory. Object
        # storage is provider-durable and has no local blob tree to repair.
        recovery = None
        logging.getLogger(__name__).info(
            "boot_integrity_check_skipped: object-storage backend %s",
            storage_config.backend,
        )
    if recovery is not None:
        import structlog

        logger = structlog.get_logger(__name__)
        logger.warning("boot_integrity_recovery", **recovery)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs" if settings.debug else None,
    )

    from .services.mcp.bindings import McpError

    @app.exception_handler(McpError)
    async def _mcp_error(request: Request, exc: McpError) -> JSONResponse:
        detail: dict[str, Any] = {"code": exc.code, "message": exc.detail}
        request_id = _request_id(request)
        if request_id is not None:
            detail["request_id"] = request_id
        return JSONResponse(
            status_code=exc.status,
            content={"detail": detail},
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(TrashBusyError)
    async def _trash_busy_error(request: Request, _exc: TrashBusyError) -> JSONResponse:
        detail: dict[str, Any] = {"code": "trash_busy", "message": "trash temporarily busy"}
        request_id = _request_id(request)
        if request_id is not None:
            detail["request_id"] = request_id
        return JSONResponse(
            status_code=503,
            content={"detail": detail},
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def _sanitized_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        request_id = _request_id(request)
        path = request.url.path.rstrip("/")
        if path in {"/api/v1/personas/localize", "/api/v1/admin/personas/localize"}:
            content: dict[str, Any] = {
                "detail": {
                    "code": "localize_invalid_request",
                    "message": "invalid persona localization request",
                }
            }
            if request_id is not None:
                content["request_id"] = request_id
            return JSONResponse(status_code=422, content=content)
        is_retention_update = _is_evidence_retention_path(path)
        is_staged_selection = path == "/api/v1/staged-selections" or path.startswith(
            "/api/v1/staged-selections/"
        )
        new_surface = (
            path == "/api/v1/evidence/preview"
            or (path.startswith("/api/v1/chat/sessions/") and path.endswith("/messages"))
            or is_staged_selection
            or _is_note_evidence_path(path)
            or is_retention_update
        )
        if path == "/api/v1/evidence":
            for error in errors:
                loc = tuple(error.get("loc") or ())
                if (
                    error.get("type") == "string_too_long"
                    and "body" in loc
                    and loc
                    and loc[-1] == "text"
                ):
                    content = {"detail": "text exceeds 65536 UTF-8 bytes"}
                    if request_id is not None:
                        content["request_id"] = request_id
                    return JSONResponse(status_code=413, content=content)
        if new_surface:
            no_store = {"Cache-Control": "no-store"}
            for error in errors:
                loc = tuple(error.get("loc") or ())
                if (
                    not is_retention_update
                    and not is_staged_selection
                    and error.get("type") in {"literal_error", "string_too_long"}
                    and "body" in loc
                    and loc
                    and loc[-1] == "retention"
                ):
                    retention_detail: dict[str, Any] = {
                        "code": "retention_requires_excerpt",
                        "message": "only excerpt retention can be used for inference",
                    }
                    content = {"detail": retention_detail}
                    if request_id is not None:
                        retention_detail["request_id"] = request_id
                        content["request_id"] = request_id
                    return JSONResponse(status_code=422, content=content, headers=no_store)
                if (
                    error.get("type") == "string_too_long"
                    and "body" in loc
                    and loc
                    and loc[-1] == "text"
                ):
                    too_large_detail: dict[str, Any] = {
                        "code": "evidence_too_large",
                        "message": "text exceeds 65536 UTF-8 bytes",
                    }
                    content = {"detail": too_large_detail}
                    if request_id is not None:
                        too_large_detail["request_id"] = request_id
                        content["request_id"] = request_id
                    return JSONResponse(status_code=413, content=content, headers=no_store)
            validation_detail: dict[str, Any] = {
                "code": "validation_error",
                "message": "request validation failed",
                "errors": _sanitized_validation_detail(errors),
            }
            content = {"detail": validation_detail}
            if request_id is not None:
                validation_detail["request_id"] = request_id
                content["request_id"] = request_id
            return JSONResponse(status_code=422, content=content, headers=no_store)
        sanitized = _sanitized_validation_detail(errors)
        content = {"detail": sanitized}
        if request_id is not None:
            content["request_id"] = request_id
        headers = (
            {"Cache-Control": "no-store"}
            if _is_note_or_card_create_path(request.method, path)
            else None
        )
        return JSONResponse(status_code=422, content=content, headers=headers)

    cors = [raw.strip().rstrip("/") for raw in settings.cors_origins.split(",") if raw.strip()]
    if cors:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["content-type", "x-profile-id", "x-csrf-token"],
        )
    # Route-scoped body cap stays inside auth-kit; the limiter/security
    # headers are mounted after install_identity below so they also wrap
    # auth-kit refusals (route-class/shell-gate/CSRF/session 4xx).
    app.add_middleware(PersonaBodyCapMiddleware)
    app.state.settings = settings
    app.state.core_dumps_disabled = core_dumps_disabled
    app.state.app_boot_id = secrets.token_urlsafe(16)
    app.state.mcp_stage_flag_snapshot = None
    app.state.stage_ipc_handshake_cache = HandshakeNonceCache()
    app.state.evidence_approvals = EvidenceApprovalStore()
    app.state.stage_selections = StageSelectionStore()
    app.state.bus = EventBus()
    app.state.engine = make_engine(settings.db_url)
    app.state.session_factory = make_session_factory(app.state.engine)
    app.state.retrieval_telemetry = QueryRollupRecorder(app.state.session_factory)
    configure_recorder(app.state.retrieval_telemetry)

    run_startup_seeds(
        app.state.session_factory,
        jobs_done_ttl_days=settings.jobs_done_ttl_days,
        data_dir=settings.data_dir,
    )

    # Profile binding registers before install so it runs inside the
    # kit's session enforcement (§15 runs inside SessionAuth).
    app.add_middleware(
        ProfileBindingMiddleware,
        session_factory=app.state.session_factory,
        identity_mode=settings.identity_mode,
        content_language_seed=settings.content_language_seed,
    )
    app.add_middleware(
        RegistrationWindowMiddleware,
        session_factory=app.state.session_factory,
        settings=settings,
    )
    install_identity(
        app,
        settings,
        app.state.session_factory,
        spa_build=_find_spa_dist(settings) is not None,
    )
    # Outer to auth-kit (hidden 404/403 on server/web + capability handshake),
    # inner to the general limiter/security headers and shell safe-method guard.
    app.add_middleware(LocalStagePreAuthMiddleware)
    # Outer to auth-kit's route-class/shell gate: safe-method shell-exempt
    # enforcement, then the general limiter + baseline security headers so
    # every auth-kit refusal carries them and is rate-accounted.
    app.add_middleware(ShellSafeMethodGuardMiddleware)
    mount_rate_limiting(app, settings)

    storage_config, objects = open_configured_store(settings)
    app.state.storage_config = storage_config
    app.state.objects = objects
    app.state.storage_health = StorageHealthProbe(storage_config, objects)
    app.state.blobs = BlobStore(objects)
    app.state.gateway = gateway if gateway is not None else LLMGateway(app.state.session_factory)
    from .services.platform.editor_ai import EditorTransformService

    app.state.editor_ai = EditorTransformService(app.state.session_factory, app.state.gateway)
    app.state.ocr = ocr if ocr is not None else GatewayOcr(app.state.gateway)
    app.state.embedder = embedder if embedder is not None else GatewayEmbedder(app.state.gateway)
    app.state.describer = (
        describer if describer is not None else GatewayDescriber(app.state.gateway)
    )

    app.state.jobs = build_job_runner(app)

    from .api import ws as ws_router
    from .api.desktop import router as desktop_router
    from .api.readiness import router as readiness_router
    from .api.router import api_router

    app.include_router(api_router, prefix="/api/v1")
    if settings.identity_mode == "desktop":
        app.include_router(desktop_router, prefix="/api/v1")
    app.include_router(ws_router.router)
    # /ready is a root-level ingress probe (plan 64 §1.4) — outside the
    # versioned API on purpose (no /api prefix, no session enforcement:
    # both middleware only ever touch /api/* paths).
    app.include_router(readiness_router)
    # Request-id wraps every other middleware (rate limits, body caps, auth
    # and handlers) so every HTTP response carries X-Request-ID.
    app.add_middleware(RequestIdMiddleware)
    app.state.boot_complete = False
    # MCP serving stays fail-closed until lifespan ensure_epoch_ready succeeds;
    # backup restore clears this before the DB swap and sets it only after
    # recovery completes.
    app.state.mcp_store_ready = False

    def _retrieval_alert_pass() -> dict[str, Any]:
        with app.state.session_factory() as session:
            return evaluate_retrieval_alerts(session)

    def _evidence_sweep_pass() -> int:
        return run_orphan_evidence_sweep(app.state.session_factory)

    def _ledger_sweep_pass() -> int:
        return run_operation_ledger_purge(app.state.session_factory)

    def _stage_receipt_sweep_pass() -> int:
        return run_stage_receipt_sweep(
            app.state.session_factory,
            stage_store=app.state.stage_selections,
        )

    app.state.scans = ScanScheduler(
        app.state.session_factory,
        app.state.blobs,
        app.state.jobs,
        app.state.bus.publish_threadsafe,
        interval_sec=settings.source_scan_interval_sec,
        inbox_dir=settings.inbox_dir,
        retrieval_alerts=_retrieval_alert_pass,
        daily_briefs=lambda: run_daily_briefs(app.state.session_factory),
        evidence_sweep=_evidence_sweep_pass,
        ledger_sweep=_ledger_sweep_pass,
        stage_receipt_sweep=_stage_receipt_sweep_pass,
        settings=settings,
    )
    app.state.external_scans = ExternalSourceScheduler(
        app.state.session_factory,
        app.state.bus.publish_threadsafe,
    )

    def _backup_settings() -> EffectiveBackupSettings:
        return load_effective_settings(
            EffectiveBackupSettings(
                auto=settings.auto_backup,
                interval_hours=settings.backup_interval_hours,
                keep_daily=settings.backup_keep_daily,
                keep_weekly=settings.backup_keep_weekly,
                sync_dir=str(settings.backup_sync_dir) if settings.backup_sync_dir else None,
            ),
            settings.data_dir,
        )

    if storage_config.is_object:
        # Local-filesystem archives are meaningless under s3/azure_blob;
        # never construct or start the scheduler (which would otherwise
        # raise UnsupportedOperation every cycle).
        logging.getLogger(__name__).info(
            "backup_scheduler_disabled: object-storage backend %s",
            storage_config.backend,
        )
        app.state.backups = None
    else:
        app.state.backups = BackupScheduler(
            _backup_settings,
            settings.db_path,
            app.state.blobs,
            settings.backups_dir,
            publish=app.state.bus.publish_threadsafe,
            database_url=settings.db_url,
        )

    dist = _find_spa_dist(settings)
    if dist is not None:
        app.mount("/", SpaStaticFiles(directory=dist, html=True), name="spa")
    else:

        @app.get("/")
        def root() -> dict[str, str]:
            return {"detail": "frontend not built; run `pnpm --filter frontend build`"}

    return app
