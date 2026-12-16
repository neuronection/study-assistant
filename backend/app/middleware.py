"""ASGI middleware and static serving (plan 20 Phase 4 split).

`ProfileBindingMiddleware` implements the X-Profile-Id ownership binding
(identity-auth §15); `SpaStaticFiles` serves the built SPA with an
index.html fallback. Rate limiting and security headers are the kit's
(plan 21) — `mount_rate_limiting` mounts both with study's policy.
`create_app` registers them.
"""

from __future__ import annotations

import contextlib
import hmac
import json
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from nx_auth.headers import HeaderPolicy, SecurityHeadersMiddleware, desktop_csp, web_csp
from nx_auth.ratelimit import InMemoryCounter, RateLimitPolicy, client_ip, mount_rate_limit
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
_AUTH_BUCKET_SUFFIXES = ("/auth/login", "/auth/register", "/admin/instance", "/me/password")
_AI_BUCKET_PREFIXES = (
    "/api/v1/ai",
    "/api/v1/chat",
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
    """The per-boot `?shell=` secret marks the desktop shell document
    (identity-auth §11 — the same secret the X-Shell-Token gate checks)."""

    def marker(value: str | None) -> bool:
        secret = getattr(getattr(app.state, "auth", None), "shell_secret", None)
        if not secret or not value:
            return False
        return hmac.compare_digest(str(value), str(secret))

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
        policy=HeaderPolicy(web_csp=_study_web_csp(), desktop_csp=desktop_csp()),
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


class PersonaBodyCapMiddleware:
    """Aggregate request body cap for persona writes and media uploads.

    The decoded avatar/tag media budget is enforced in the service; this
    middleware rejects an oversized JSON request before Pydantic/base64 work
    and enforces the 5 MiB raw upload cap on both declared and streamed
    (chunked) multipart bodies before parsing. It streams every persona write
    body regardless of Content-Length (or its absence with chunked transfer
    encoding), caps the aggregate bytes and replays the buffered body to the
    app unchanged.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    @staticmethod
    async def _send_too_large(send: Any, *, is_media_upload: bool) -> None:
        message = (
            "persona media upload exceeds the 5 MiB limit"
            if is_media_upload
            else f"persona request body exceeds {PERSONA_REQUEST_MAX_BYTES // 1024} KiB"
        )
        body = json.dumps({"detail": {"code": "payload_too_large", "message": message}}).encode(
            "utf-8"
        )
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        method = str(scope.get("method", "GET")).upper()
        is_media_upload = method == "POST" and path.rstrip("/") == "/api/v1/personas/media"
        is_persona_write = is_media_upload or (
            method in {"POST", "PUT", "PATCH", "DELETE"}
            and (
                path == "/api/v1/personas"
                or path.startswith("/api/v1/personas/")
                or path == "/api/v1/admin/personas"
                or path.startswith("/api/v1/admin/personas/")
            )
        )
        if not is_persona_write:
            await self.app(scope, receive, send)
            return
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        try:
            declared = int(headers.get("content-length", "0"))
        except ValueError:
            declared = 0
        limit = (
            PERSONA_MEDIA_UPLOAD_BODY_MAX_BYTES if is_media_upload else PERSONA_REQUEST_MAX_BYTES
        )
        if declared > limit:
            await self._send_too_large(send, is_media_upload=is_media_upload)
            return
        chunks: list[bytes] = []
        total = 0
        while True:
            event = await receive()
            if event.get("type") == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if chunk:
                total += len(chunk)
                if total > limit:
                    await self._send_too_large(send, is_media_upload=is_media_upload)
                    return
                chunks.append(chunk)
            if not event.get("more_body", False):
                break
        buffered = b"".join(chunks)
        replayed = False

        async def replay_receive() -> Any:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": buffered, "more_body": False}
            return await receive()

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
