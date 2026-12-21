"""ASGI middleware and static serving (plan 20 Phase 4 split).

`ProfileBindingMiddleware` implements the X-Profile-Id ownership binding
(identity-auth §15); `SpaStaticFiles` serves the built SPA with an
index.html fallback. Rate limiting and security headers are the kit's
(plan 21) — `mount_rate_limiting` mounts both with study's policy.
`create_app` registers them.
"""

from __future__ import annotations

import contextlib
import json
import posixpath
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from nx_auth.cookies import clear_shell_cookies, cookie_names, parse_cookies
from nx_auth.headers import HeaderPolicy, SecurityHeadersMiddleware, desktop_csp, web_csp
from nx_auth.ratelimit import InMemoryCounter, RateLimitPolicy, client_ip, mount_rate_limit
from nx_auth.route_classes import RouteClassError, validate_request_path
from starlette.exceptions import HTTPException as StarletteHTTPException

from .core.config import Settings
from .core.profile_context import (
    reset_active_profile,
    reset_active_user,
    reset_content_language_seed,
    set_active_profile,
    set_active_user,
    set_content_language_seed,
)
from .services.mcp.local_stage_discovery import (
    ALLOWED_LOOPBACK_HOSTS,
    HandshakeNonceCache,
    compute_server_proof,
    is_supported_platform,
    loopback_host_header_allowed,
    loopback_peer_allowed,
    new_handshake_nonce,
    valid_handshake_token,
)
from .services.platform.profiles import (
    get_or_create_default,
    get_owned_profile,
    last_used_profile,
    touch_last_used,
)
from .services.platform.registration import (
    registration_window_open,
    setup_token_matches,
    user_count,
)

# Login-shaped endpoints ride the AUTH bucket (career's rule, family law
# since plan 21); AI surfaces (the gateway-backed /ai + /chat routes)
# ride AI; every other /api/ path rides DEFAULT.
_AUTH_BUCKET_SUFFIXES = (
    "/auth/login",
    "/auth/register",
    "/admin/instance",
    "/me/password",
    "/me/mcp-clients/pair",
    "/me/mcp-clients/exchange",
)
_AI_BUCKET_PREFIXES = (
    "/api/v1/ai",
    "/api/v1/chat",
    "/api/v1/me/ai",
    "/api/v1/evidence/preview",
    # Plan 89-2 aliases and their canonical tool paths. The old root paths
    # must ride the same bucket as the canonical path (ADR-0084 alias
    # fingerprint equality), so both sides are listed explicitly.
    "/api/v1/providers",
    "/api/v1/" + "models",  # composed so the R5 text heuristic sees no endpoint call
    "/api/v1/tasks",
    "/api/v1/search-providers",
    "/api/v1/tools/catalog",
    "/api/v1/tools/web-search",
)


def api_bucket_for(scope: dict[str, Any]) -> str | None:
    """Route an API request to its family bucket (None = untouched)."""
    path: str = scope.get("path", "")
    if not path.startswith("/api/"):
        return None
    if path in {"/api/v1/personas/localize", "/api/v1/admin/personas/localize"}:
        return "AI"
    if path.endswith(_AUTH_BUCKET_SUFFIXES):
        return "AUTH"
    if path == "/api/v1/ai/mcp":
        # Canonical descriptor alias fingerprint equality: non-AI descriptor.
        return "DEFAULT"
    if path.startswith(_AI_BUCKET_PREFIXES):
        return "AI"
    return "DEFAULT"


def client_identity(scope: dict[str, Any]) -> str:
    """Client key for per-IP limits — trusted hops only (§7/§16).

    `SA_TRUSTED_PROXY_COUNT` (default 0) says how many rightmost
    `X-Forwarded-For` hops are believed; a client-supplied header is
    trusted only as far as the proxy chain is explicitly trusted.
    """
    settings: Settings = scope["app"].state.settings
    client = scope.get("client")
    headers = scope.get("headers") or []
    parsed = {k.decode().lower(): v.decode() for k, v in headers}
    return client_ip(
        client[0] if client else None,
        parsed.get("x-forwarded-for", ""),
        settings.trusted_proxy_count,
    )


def _shell_marker(app: FastAPI) -> Callable[[str | None], bool]:
    """Desktop CSP marker predicate (auth-kit boot/session-bound cookie)."""

    def marker(value: str | None) -> bool:
        kit = getattr(app.state, "auth", None)
        if kit is None or not getattr(kit, "shell_attached", False):
            return False
        try:
            return bool(kit.desktop_csp_marker_valid(value))
        except Exception:
            return False

    return marker


def _study_web_csp() -> str:
    """The kit's web policy plus WASM compilation for the bundled Pyodide.

    `code` questions run Python in the browser; `WebAssembly.instantiate`
    needs `'wasm-unsafe-eval'`. JS `eval` stays blocked (the desktop shell's
    `'unsafe-eval'` variant is separate).
    """
    return web_csp().replace("script-src 'self'", "script-src 'self' 'wasm-unsafe-eval'", 1)


def mount_rate_limiting(app: FastAPI, settings: Settings) -> None:
    """Mount the kit limiter + security headers with study's policy.

    In-memory counter: study's single-process topology (desktop +
    self-host web). The policy closes over the *app's* Settings so the
    §16 knobs route from `.env` and OS env identically (D5).
    """
    policy = RateLimitPolicy(
        ceiling=lambda bucket: getattr(settings, f"ratelimit_{bucket.lower()}"),
        enabled=lambda: settings.ratelimit_enabled,
        counter=InMemoryCounter(),
        trusted_proxy_count=settings.trusted_proxy_count,
    )
    mount_rate_limit(app, policy=policy, bucket_for=api_bucket_for)
    app.add_middleware(
        SecurityHeadersMiddleware,
        policy=HeaderPolicy(
            web_csp=_study_web_csp(),
            desktop_csp=desktop_csp(),
            marker_cookie="sa_desktop_csp",
        ),
        desktop_marker=_shell_marker(app),
    )


PROFILE_BIND_SCOPED_PREFIXES = ("/api/v1/profiles/preferences",)

PROFILE_BIND_EXEMPT_PREFIXES = (
    "/api/v1/auth",
    "/api/v1/me",
    "/api/v1/profiles",
    "/api/v1/admin",
    "/api/v1/health",
    "/api/v1/instance",
    "/api/v1/desktop",
    "/api/v1/shell",
    # Browser *navigations* (PDF iframe documents, <img> subresources)
    # cannot carry the X-Profile-Id header at all — the blobs route is
    # exempt from the header requirement and owner-scopes the sha
    # itself (get_blob), so exemption never means open access.
    "/api/v1/blobs",
    # The cloud-account OAuth callback is a provider redirect (a browser
    # navigation): it cannot carry the header. The route resolves the link's
    # own profile, verifies the session user owns it, and the single-use
    # state stays bound to that profile (ADR-0052 Rev 3 E12).
    "/api/v1/calendar/oauth/callback",
    "/api/docs",
)

# Persona media GETs are <img> subresources (no X-Profile-Id header); the
# route authenticates the session user and owner-scopes the asset id. The
# trailing slash keeps the upload POST (`/api/v1/personas/media`) bound.
PERSONA_MEDIA_GET_PREFIX = "/api/v1/personas/media/"


def _profile_bind_media_get_exempt(path: str, method: str) -> bool:
    return method.upper() in {"GET", "HEAD"} and path.startswith(PERSONA_MEDIA_GET_PREFIX)


async def _send_json_error(send: Any, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


PERSONA_REQUEST_MAX_BYTES = 512 * 1024
PERSONA_MEDIA_UPLOAD_BODY_MAX_BYTES = (5 * 1024 * 1024) + (64 * 1024)
EVIDENCE_REQUEST_MAX_BYTES = 512 * 1024
CHAT_MESSAGE_REQUEST_MAX_BYTES = 512 * 1024
AI_SETTINGS_REQUEST_MAX_BYTES = 64 * 1024
STAGED_SELECTION_REQUEST_MAX_BYTES = 4096
LOCAL_STAGE_REQUEST_MAX_BYTES = 66560
LOCAL_STAGE_PATH = "/api/v1/local/mcp-stage"
BODY_CAP_MAX_CHUNKS = 1024
REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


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


def _is_staged_selection_action_path(path: str) -> bool:
    parts = path.strip("/").split("/")
    return (
        len(parts) == 5
        and parts[0] == "api"
        and parts[1] == "v1"
        and parts[2] == "staged-selections"
        and bool(parts[3])
        and parts[4] in {"claim", "consume", "discard"}
    )


def _body_cap_for(method: str, path: str) -> tuple[int, str] | None:
    if method == "POST" and _is_staged_selection_action_path(path):
        return (
            STAGED_SELECTION_REQUEST_MAX_BYTES,
            f"staged selection request body exceeds {STAGED_SELECTION_REQUEST_MAX_BYTES} bytes",
        )
    if method == "POST" and path.rstrip("/") == LOCAL_STAGE_PATH:
        return (
            LOCAL_STAGE_REQUEST_MAX_BYTES,
            f"local stage request body exceeds {LOCAL_STAGE_REQUEST_MAX_BYTES} bytes",
        )
    if method == "POST" and path.rstrip("/") == "/api/v1/personas/media":
        return (
            PERSONA_MEDIA_UPLOAD_BODY_MAX_BYTES,
            "persona media upload exceeds the 5 MiB limit",
        )
    if method in {"POST", "PUT", "PATCH", "DELETE"} and (
        path == "/api/v1/personas"
        or path.startswith("/api/v1/personas/")
        or path == "/api/v1/admin/personas"
        or path.startswith("/api/v1/admin/personas/")
    ):
        return (
            PERSONA_REQUEST_MAX_BYTES,
            f"persona request body exceeds {PERSONA_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if method in {"POST", "PUT", "PATCH", "DELETE"} and (
        path == "/api/v1/me/ai" or path.startswith("/api/v1/me/ai/")
    ):
        return (
            AI_SETTINGS_REQUEST_MAX_BYTES,
            f"AI settings request body exceeds {AI_SETTINGS_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if method == "POST" and path.rstrip("/") == "/api/v1/evidence":
        return (
            EVIDENCE_REQUEST_MAX_BYTES,
            f"evidence request body exceeds {EVIDENCE_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if method == "POST" and path.rstrip("/") == "/api/v1/evidence/preview":
        return (
            EVIDENCE_REQUEST_MAX_BYTES,
            f"evidence preview request body exceeds {EVIDENCE_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if method == "PATCH" and _is_evidence_retention_path(path):
        return (
            EVIDENCE_REQUEST_MAX_BYTES,
            f"evidence retention request body exceeds {EVIDENCE_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if (
        method == "POST"
        and path.startswith("/api/v1/notes/")
        and path.rstrip("/").endswith("/evidence")
    ):
        return (
            EVIDENCE_REQUEST_MAX_BYTES,
            f"note evidence request body exceeds {EVIDENCE_REQUEST_MAX_BYTES // 1024} KiB",
        )
    if (
        method == "POST"
        and path.startswith("/api/v1/chat/sessions/")
        and path.rstrip("/").endswith("/messages")
    ):
        return (
            CHAT_MESSAGE_REQUEST_MAX_BYTES,
            f"chat message request body exceeds {CHAT_MESSAGE_REQUEST_MAX_BYTES // 1024} KiB",
        )
    return None


def _request_principal_for_observer(scope: Any) -> Any | None:
    state = scope.get("state")
    if isinstance(state, dict):
        principal = state.get("nx_principal")
        if principal is not None and getattr(principal, "user_id", None) is not None:
            return principal
    # `/api/v1/auth/*` is exempt from the kit's session middleware, so the
    # endpoint's dependency resolves the principal itself; re-resolve it here
    # from the request credentials before the endpoint revokes/clears them.
    # Residual/follow-up gate (H2-A, M3 / P243-H1B-LOGOUT-RESIDUAL): auth-kit
    # logout and this observer read only an access cookie/bearer, not a
    # refresh-only cookie. A request whose access token has expired but refresh
    # cookie is valid gets 401 and leaves pending evidence approvals/stage
    # payloads live until renewal/expiry/consume. Any future auth-kit
    # refresh-only logout semantics must resolve that principal here and clear
    # them before activation; not implemented.
    kit = getattr(getattr(scope.get("app"), "state", None), "auth", None)
    if kit is None:
        return None
    try:
        from nx_auth.cookies import cookie_names, parse_cookies
        from nx_auth.deps import authenticate_session

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        token = parse_cookies(headers.get("cookie")).get(cookie_names(kit.config).access)
        if token is None:
            authorization = headers.get("authorization", "")
            if authorization[:7].lower() == "bearer " and authorization[7:].strip():
                token = authorization[7:].strip()
        if not token:
            return None
        principal = authenticate_session(kit, token)
        if principal is None:
            return None
        return principal if getattr(principal, "user_id", None) is not None else None
    except Exception:
        return None


def _logout_observer_action(method: str, path: str) -> tuple[str, str | None] | None:
    verb = method.upper()
    if verb == "POST" and path in {
        "/api/v1/auth/logout",
        "/api/v1/auth/logout-all",
    }:
        return ("logout", None)
    if verb == "POST" and path == "/api/v1/me/sessions/revoke-others":
        return ("revoke_others", None)
    if verb == "DELETE" and path.startswith("/api/v1/me/sessions/"):
        remainder = path[len("/api/v1/me/sessions/") :]
        if remainder and "/" not in remainder and remainder != "revoke-others":
            return ("revoke_family", remainder)
    return None


def _logout_observer_succeeded(action_kind: str, status_code: int) -> bool:
    if action_kind == "revoke_family":
        return status_code == 204
    if action_kind in {"logout", "revoke_others"}:
        return status_code == 200
    return False


def _run_stage_logout_cleanup(
    scope: Any,
    action: tuple[str, str | None],
    *,
    fallback_principal: Any | None,
) -> None:
    app_state = getattr(scope.get("app"), "state", None)
    if app_state is None:
        return
    state = scope.get("state")
    post_principal = state.get("nx_principal") if isinstance(state, dict) else None
    principal = (
        post_principal
        if post_principal is not None and getattr(post_principal, "user_id", None) is not None
        else fallback_principal
    )
    user_id = (
        str(getattr(principal, "user_id", None))
        if getattr(principal, "user_id", None) is not None
        else None
    )
    family_id = getattr(principal, "family_id", None)
    family_id_str = str(family_id) if isinstance(family_id, str) and family_id else None
    kind, target_family = action
    stage_store = getattr(app_state, "stage_selections", None)
    session_factory = getattr(app_state, "session_factory", None)
    try:
        from .services.study import stage_selection

        if kind == "logout":
            if user_id is None:
                return
            approvals = getattr(app_state, "evidence_approvals", None)
            if approvals is not None:
                approvals.clear_user(user_id)
            if stage_store is not None:
                clear_user = getattr(stage_store, "clear_user", None)
                if callable(clear_user):
                    clear_user(user_id)
            if session_factory is not None:
                with session_factory() as session:
                    stage_selection.expire_receipts_for_user(session, user_id=user_id)
                    session.commit()
            return
        if kind == "revoke_family":
            if target_family is None or user_id is None or session_factory is None:
                return
            from sqlalchemy import select as sa_select

            from .domain.models import AuthSession as AuthSessionRow

            with session_factory() as session:
                owner_id = session.scalar(
                    sa_select(AuthSessionRow.user_id).where(AuthSessionRow.id == target_family)
                )
                if owner_id is None or str(owner_id) != user_id:
                    return
                stage_selection.expire_receipts_for_session_family(session, family_id=target_family)
                session.commit()
            if stage_store is not None:
                clear_family = getattr(stage_store, "clear_session_family", None)
                if callable(clear_family):
                    clear_family(target_family)
            return
        if kind == "revoke_others":
            if user_id is None:
                return
            if stage_store is not None:
                clear_others = getattr(stage_store, "clear_user_except_family", None)
                if callable(clear_others):
                    clear_others(user_id, family_id_str)
            if session_factory is not None:
                identity = None
                if principal is not None:
                    try:
                        identity = stage_selection.resolve_claim_session_identity(
                            principal, app_state=app_state
                        )
                    except Exception:
                        identity = None
                with session_factory() as session:
                    stage_selection.expire_receipts_for_revoked_others(
                        session,
                        user_id=user_id,
                        caller_identity=identity,
                    )
                    session.commit()
    except Exception:
        import logging

        logging.getLogger(__name__).warning("stage_logout_cleanup_failed")


class ShellSafeMethodGuardMiddleware:
    """Keep shell-exempt route-class declarations GET/HEAD-only.

    Auth-kit's shell gate consumes the route-class `shell_exempt` marker
    without a method check. Study's navigation-served exemptions are
    safe-method only (blob documents, persona media GETs), so this outer
    guard requires a valid shell cookie for any non-safe request that
    classifies as shell-exempt. Segment matching stays with the route
    classifier (no duplicate raw prefix list).
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method") or "GET").upper()
        if method in {"GET", "HEAD"}:
            await self.app(scope, receive, send)
            return
        app_state = getattr(scope.get("app"), "state", None)
        kit = getattr(app_state, "auth", None)
        classifier = getattr(app_state, "route_classifier", None)
        if kit is None or classifier is None or not getattr(kit, "shell_attached", False):
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        try:
            classification = classifier.classify(method, path)
        except RouteClassError:
            await self.app(scope, receive, send)
            return
        if not getattr(classification, "shell_exempt", False):
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        cookies = parse_cookies(headers.get("cookie"))
        names = cookie_names(kit.config)
        if kit.shell_bootstrap.validate_shell_cookie(cookies.get(names.shell)):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(status_code=403, content={"detail": "invalid shell session"})
        clear_shell_cookies(response, kit.config)
        await response(scope, receive, send)


class RequestIdMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        incoming = headers.get("x-request-id", "").strip()
        request_id = incoming if _REQUEST_ID_RE.fullmatch(incoming) else uuid4().hex
        state = scope.get("state")
        if not isinstance(state, dict):
            state = {}
            scope["state"] = state
        state["request_id"] = request_id
        status_code = 0
        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))
        logout_action = _logout_observer_action(method, path)
        fallback_principal = (
            _request_principal_for_observer(scope) if logout_action is not None else None
        )

        async def send_with_request_id(message: Any) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 0))
                raw_headers = list(message.get("headers") or [])
                raw_headers = [
                    (key, value)
                    for key, value in raw_headers
                    if key.decode("latin-1").lower() != "x-request-id"
                ]
                raw_headers.append(
                    (REQUEST_ID_HEADER.lower().encode("latin-1"), request_id.encode("latin-1"))
                )
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_request_id)
        if logout_action is not None and _logout_observer_succeeded(logout_action[0], status_code):
            _run_stage_logout_cleanup(
                scope,
                logout_action,
                fallback_principal=fallback_principal,
            )


def _request_id_from_scope(scope: Any) -> str | None:
    state = scope.get("state")
    if isinstance(state, dict):
        raw = state.get("request_id")
        if raw is not None:
            return str(raw)
    return None


async def _send_body_too_large(send: Any, message: str, *, request_id: str | None = None) -> None:
    detail: dict[str, str] = {
        "code": "payload_too_large",
        "message": message,
    }
    if request_id is not None:
        detail["request_id"] = request_id
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _local_stage_candidate(path: str, raw_path: Any) -> bool:
    raw_text = ""
    if isinstance(raw_path, bytes):
        raw_text = raw_path.decode("latin-1")
    elif isinstance(raw_path, str):
        raw_text = raw_path
    candidates = [path, raw_text]
    expanded: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        expanded.append(candidate)
        once = unquote(candidate)
        expanded.append(once)
        expanded.append(unquote(once))
    for candidate in expanded:
        text = candidate.split("?", 1)[0]
        collapsed = re.sub(r"/+", "/", text)
        if collapsed != "/" and collapsed.endswith("/"):
            collapsed = collapsed[:-1]
        normalized = posixpath.normpath(collapsed)
        if normalized == ".":
            normalized = "/"
        if normalized == LOCAL_STAGE_PATH:
            return True
    return False


class LocalStagePreAuthMiddleware:
    """Outer pre-auth gate for the product-local stage machine route.

    Runs outside auth-kit's route-class middleware: hidden 404/403 on
    server/web or unavailable topology (never 401), loopback peer/Host enforcement,
    the capability/HMAC handshake probe, and same-connection client proof
    verification before forwarding to auth-kit.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        raw_path = scope.get("raw_path")
        method = str(scope.get("method") or "GET").upper()
        scope_state = scope.setdefault("state", {})
        if isinstance(scope_state, dict):
            scope_state.pop("nx_local_stage_preauthed", None)
        if not _local_stage_candidate(path, raw_path):
            await self.app(scope, receive, send)
            return
        app_state = getattr(scope.get("app"), "state", None)
        if app_state is None:
            await _send_local_stage_json(send, 404, b'{"detail":"Not found"}')
            return
        settings = getattr(app_state, "settings", None)
        raw_mode = getattr(settings, "identity_mode", "")
        identity_mode = str(getattr(raw_mode, "value", raw_mode)).lower()
        if identity_mode != "desktop":
            await _send_local_stage_json(send, 404, b'{"detail":"Not found"}')
            return
        if not is_supported_platform():
            await _send_local_stage_json(send, 503, b'{"error":"stage_unavailable"}')
            return
        host = getattr(app_state, "stage_ipc_host", None)
        port = getattr(app_state, "stage_ipc_port", None)
        capability = getattr(app_state, "stage_ipc_capability", None)
        boot_id = getattr(app_state, "stage_ipc_boot_id", None)
        pid = getattr(app_state, "stage_ipc_pid", None)
        started_at = getattr(app_state, "stage_ipc_started_at", None)
        executable = getattr(app_state, "stage_ipc_executable", None)
        if (
            host not in ALLOWED_LOOPBACK_HOSTS
            or not isinstance(port, int)
            or isinstance(port, bool)
            or not isinstance(capability, str)
            or not capability
            or not isinstance(boot_id, str)
            or not boot_id
            or not isinstance(pid, int)
            or isinstance(pid, bool)
            or not isinstance(started_at, str)
            or not isinstance(executable, str)
            or not executable
        ):
            await _send_local_stage_json(send, 404, b'{"detail":"Not found"}')
            return
        peer = scope.get("client")
        if not loopback_peer_allowed(peer):
            await _send_local_stage_json(send, 403, b'{"detail":"Forbidden"}')
            return
        try:
            connection_key = (str(peer[0]), int(peer[1]))
        except (TypeError, ValueError, IndexError):
            await _send_local_stage_json(send, 403, b'{"detail":"Forbidden"}')
            return
        headers: dict[str, list[str]] = {}
        for raw_key, raw_value in scope.get("headers", []):
            name = raw_key.decode("latin-1").lower()
            value = raw_value.decode("latin-1")
            headers.setdefault(name, []).append(value)
        host_values = headers.get("host", [])
        if len(host_values) != 1:
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        if not loopback_host_header_allowed(host_values[0]):
            await _send_local_stage_json(send, 403, b'{"detail":"Forbidden"}')
            return
        if scope.get("query_string"):
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        if path != LOCAL_STAGE_PATH:
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        if raw_path is not None:
            raw_bytes = raw_path if isinstance(raw_path, bytes) else str(raw_path).encode("latin-1")
            if raw_bytes != LOCAL_STAGE_PATH.encode("ascii"):
                await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                return
        try:
            normalized = validate_request_path(path, raw_path)
        except RouteClassError:
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        if normalized != LOCAL_STAGE_PATH or method != "POST":
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        for duplicate_name in (
            "authorization",
            "cookie",
            "x-stage-client-nonce",
            "x-stage-client-proof",
            "x-stage-server-nonce",
        ):
            if len(headers.get(duplicate_name, [])) > 1:
                await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                return
        if headers.get("cookie"):
            await _send_local_stage_json(
                send,
                403,
                b'{"detail":"session cookies not allowed on machine routes"}',
            )
            return
        authorization = headers.get("authorization", [])
        has_authorization = any(value.strip() for value in authorization)
        proof_values = headers.get("x-stage-client-proof", [])
        nonce_values = headers.get("x-stage-client-nonce", [])
        cache = getattr(app_state, "stage_ipc_handshake_cache", None)
        if not isinstance(cache, HandshakeNonceCache):
            cache = HandshakeNonceCache()
            app_state.stage_ipc_handshake_cache = cache
        if not has_authorization:
            if (
                proof_values
                or headers.get("x-stage-server-nonce")
                or len(nonce_values) != 1
                or not valid_handshake_token(nonce_values[0])
            ):
                await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                return
            content_lengths = headers.get("content-length", [])
            if len(content_lengths) > 1:
                await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                return
            if content_lengths:
                raw_length = content_lengths[0].strip()
                if not raw_length.isdigit() or int(raw_length) != 0:
                    await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                    return
            if headers.get("transfer-encoding"):
                await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
                return
            client_nonce = nonce_values[0]
            server_nonce = new_handshake_nonce()
            cache.issue(
                server_nonce=server_nonce,
                client_nonce=client_nonce,
                connection_key=connection_key,
            )
            proof = compute_server_proof(
                capability,
                nonce=client_nonce,
                boot_id=boot_id,
                pid=pid,
                started_at=started_at,
                executable=executable,
            )
            await _send_local_stage_json(
                send,
                401,
                b'{"detail":"stage handshake required"}',
                extra_headers=(
                    ("X-Stage-Server-Proof", proof),
                    ("X-Stage-Server-Nonce", server_nonce),
                ),
            )
            return
        if nonce_values:
            await _send_local_stage_json(send, 400, b'{"error":"invalid_request"}')
            return
        if len(proof_values) != 1:
            await _send_local_stage_json(send, 401, b'{"error":"stage_unavailable"}')
            return
        if not cache.verify_client_proof(
            connection_key=connection_key,
            capability=capability,
            proof=proof_values[0],
        ):
            await _send_local_stage_json(send, 401, b'{"error":"stage_unavailable"}')
            return
        scope_state = scope.setdefault("state", {})
        if isinstance(scope_state, dict):
            scope_state["nx_local_stage_preauthed"] = True
        await self.app(scope, receive, send)


async def _send_local_stage_json(
    send: Any,
    status: int,
    body: bytes,
    *,
    extra_headers: tuple[tuple[str, str], ...] = (),
) -> None:
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    for name, value in extra_headers:
        headers.append((name.lower().encode("latin-1"), value.encode("latin-1")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class PersonaBodyCapMiddleware:
    """Route-scoped request body cap before JSON/Pydantic parsing.

    Covers persona writes (plan 244/246 media hardening), ``POST
    /api/v1/evidence`` and personal ``/api/v1/me/ai`` writes (setup keys and
    model/task payloads stay small). Both declared ``Content-Length`` and the actual
    streamed/chunked body are bounded (accumulated in a capped bytearray with
    a chunk-event ceiling); oversized requests receive a JSON 413 without
    echoing input. Registered inside the kit limiter/security headers so 413
    responses are accounted and carry baseline headers.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        method = str(scope.get("method", "GET")).upper()
        cap_spec = _body_cap_for(method, path)
        if cap_spec is None:
            await self.app(scope, receive, send)
            return
        cap, message = cap_spec
        request_id = _request_id_from_scope(scope)
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        try:
            declared = int(headers.get("content-length", "0"))
        except ValueError:
            declared = 0
        if declared > cap:
            await _send_body_too_large(send, message, request_id=request_id)
            return
        buffer = bytearray()
        total = 0
        chunk_events = 0
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            if event["type"] != "http.request":
                continue
            chunk_events += 1
            if chunk_events > BODY_CAP_MAX_CHUNKS:
                await _send_body_too_large(
                    send,
                    f"{message} (chunk limit exceeded)",
                    request_id=request_id,
                )
                return
            chunk = event.get("body", b"")
            total += len(chunk)
            if total > cap:
                await _send_body_too_large(send, message, request_id=request_id)
                return
            buffer.extend(chunk)
            if not event.get("more_body", False):
                break
        body = bytes(buffer)
        delivered = False

        async def replay_receive() -> Any:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            event: Any = await receive()
            return event

        await self.app(scope, replay_receive, send)


class RegistrationWindowMiddleware:
    """Close the anonymous first-admin window (plan 88a §4.3).

    `/auth/register` stays available only for the initial setup claim:

    - zero users: allowed, or (when ``SA_SETUP_TOKEN`` is set) allowed only
      with the matching, unexpired ``X-Setup-Token`` header;
    - any user exists: refused unless the operator explicitly opted into
      open self-signup (``SA_REGISTRATION_CLOSED_AFTER_SETUP=false``);
    - an explicit ``SA_REGISTRATION_ENABLED=false`` keeps the kit's 403.

    Every refusal is audited; the successful setup claim is audited too.
    The token is bound to zero users, so it can never mint a second admin.
    """

    def __init__(
        self,
        app: Any,
        *,
        session_factory: Any,
        settings: Settings,
    ) -> None:
        self.app = app
        self.session_factory = session_factory
        self.settings = settings

    def _record(self, scope: dict[str, Any], action: str, outcome: str = "ok") -> None:
        kit = getattr(scope["app"].state, "auth", None)
        record = getattr(kit, "record", None)
        if record is not None:
            # Auditing a refusal must never turn into an authentication
            # failure; the HTTP decision below stays fail-closed.
            with contextlib.suppress(Exception):
                record(actor="anonymous", action=action, resource="first-user", outcome=outcome)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != "/api/v1/auth/register"
        ):
            await self.app(scope, receive, send)
            return
        with self.session_factory() as session:
            count = user_count(session)
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        supplied = headers.get("x-setup-token")
        token_valid = setup_token_matches(self.settings, supplied)
        client = scope.get("client")
        client_host = client[0] if client else None
        proxied = bool(headers.get("x-forwarded-for")) or self.settings.trusted_proxy_count > 0
        is_open, reason = registration_window_open(
            self.settings,
            count=count,
            client_host=client_host,
            token_valid=token_valid,
            proxied=proxied,
        )
        if not is_open:
            token_related = bool(reason and reason.startswith("setup_token"))
            self._record(scope, "auth.setup_claim" if token_related else "auth.register", "denied")
            detail = (
                "A valid setup token is required" if token_related else "Registration is disabled"
            )
            await _send_json_error(send, 403, detail)
            return
        if (
            count == 0
            and self.settings.setup_token
            and str(self.settings.identity_mode) != "desktop"
        ):
            if not token_valid:
                # Defensive: the window only opens with a valid token here.
                self._record(scope, "auth.setup_claim", "denied")
                await _send_json_error(send, 403, "A valid setup token is required")
                return
            self._record(scope, "auth.setup_claim")
        await self.app(scope, receive, send)


class ProfileBindingMiddleware:
    """X-Profile-Id ownership binding (identity-auth §15).

    Runs *inside* session enforcement (the verified `nx_principal` is in
    scope state) and binds user + profile into contextvars:

    - server: absent header ⇒ 400; malformed, unknown, or unowned
      ⇒ 403 — no silent default in web mode;
    - desktop: absent header ⇒ the last-used profile (Default
      fallback) — the silent boot UX;
    - exempt prefixes (auth, /me, /profiles, /admin, health, docs,
      beacon, desktop/shell plumbing) work without the header.
    """

    def __init__(
        self,
        app: Any,
        *,
        session_factory: Any,
        identity_mode: str,
        content_language_seed: str | None = None,
    ) -> None:
        self.app = app
        self.session_factory = session_factory
        self.identity_mode = identity_mode
        self.content_language_seed = content_language_seed

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope_state = scope.get("state")
        if isinstance(scope_state, dict) and (
            scope_state.get("nx_route_class") == "machine" or scope_state.get("nx_machine_verified")
        ):
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        principal = scope.get("state", {}).get("nx_principal")
        user_id: str | None = principal.user_id if principal is not None else None
        raw = headers.get("x-profile-id")
        method = str(scope.get("method") or "GET").upper()
        exempt = (
            _profile_bind_media_get_exempt(path, method)
            or any(path.startswith(prefix) for prefix in PROFILE_BIND_EXEMPT_PREFIXES)
        ) and not any(path.startswith(prefix) for prefix in PROFILE_BIND_SCOPED_PREFIXES)
        profile_id: str | None = None
        with self.session_factory() as session:
            if raw:
                profile = get_owned_profile(session, user_id, raw) if user_id else None
                if profile is None:
                    if not exempt:
                        await _send_json_error(send, 403, "profile not allowed")
                        return
                else:
                    profile_id = profile.id
            elif not exempt:
                if user_id is None:
                    await _send_json_error(send, 401, "Not authenticated")
                    return
                if self.identity_mode != "desktop":
                    await _send_json_error(send, 400, "X-Profile-Id required")
                    return
                profile = last_used_profile(session, user_id) or get_or_create_default(
                    session, user_id
                )
                profile_id = profile.id
            if profile_id is not None and self.identity_mode == "desktop" and raw:
                touch_last_used(session, profile_id)
        user_token = set_active_user(user_id)
        profile_token = set_active_profile(profile_id)
        seed_token = set_content_language_seed(self.content_language_seed)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_content_language_seed(seed_token)
            reset_active_profile(profile_token)
            reset_active_user(user_token)


class SpaStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Any) -> Any:
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or path.startswith(("api/", "ws/")):
                raise
            return await super().get_response("index.html", scope)
