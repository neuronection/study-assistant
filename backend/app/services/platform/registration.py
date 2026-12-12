"""Anonymous registration window (plan 88a §4.3; security fix B1/M1/m4).

The window is derived from instance state, never from a client-supplied
flag:

- explicit ``SA_REGISTRATION_ENABLED=false`` closes it;
- after the first user exists it is closed by default
  (``SA_REGISTRATION_CLOSED_AFTER_SETUP``);
- for a fresh server instance the first claim needs either a configured,
  unexpired ``SA_SETUP_TOKEN`` (presented out of band) or a loopback
  caller. A tokenless remote registration is refused.

The public instance config exposes the same state as ``registration_open``
plus a typed ``registration_closed`` reason so the SPA can hide the sign-up
link instead of offering a dead end.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.config import Settings
from ...domain.models import User

REGISTRATION_DISABLED = "disabled"
REGISTRATION_SETUP_COMPLETED = "setup_completed"
REGISTRATION_SETUP_TOKEN_REQUIRED = "setup_token_required"
REGISTRATION_SETUP_TOKEN_EXPIRED = "setup_token_expired"
REGISTRATION_SETUP_TOKEN_EXPIRY_MISSING = "setup_token_expiry_missing"

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def is_loopback(host: str | None) -> bool:
    """Loopback-only setup path (also testclient for the hermetic suite)."""
    if not host:
        return False
    normalized = host.strip().lower()
    if normalized in LOOPBACK_HOSTS:
        return True
    return normalized.startswith("127.")


def user_count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(User)) or 0)


def setup_token_state(settings: Settings) -> tuple[bool, str | None]:
    """Whether a configured setup token is usable, and why not.

    A token without an expiry is never usable (M1): an operator must set
    ``SA_SETUP_TOKEN_EXPIRES_AT`` so a leaked token cannot claim later.
    """
    if not settings.setup_token:
        return False, None
    expires_at = settings.setup_token_expires_at
    if expires_at is None:
        return False, REGISTRATION_SETUP_TOKEN_EXPIRY_MISSING
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if datetime.now(UTC) >= expires_at:
        return False, REGISTRATION_SETUP_TOKEN_EXPIRED
    return True, None


def setup_token_matches(settings: Settings, supplied: str | None) -> bool:
    import hmac

    usable, _reason = setup_token_state(settings)
    return bool(
        usable
        and supplied
        and settings.setup_token
        and hmac.compare_digest(supplied, settings.setup_token)
    )


def registration_window_open(
    settings: Settings,
    *,
    count: int,
    client_host: str | None,
    token_valid: bool = False,
    proxied: bool = False,
) -> tuple[bool, str | None]:
    """Return ``(open, reason)`` for an anonymous registration attempt.

    ``proxied`` disables the loopback setup path: a reverse proxy on the
    same host makes every remote request *look* loopback, so a proxied
    deployment must use the setup token.
    """
    if not settings.registration_enabled:
        return False, REGISTRATION_DISABLED
    if str(settings.identity_mode) == "desktop":
        # Desktop keeps the kit's mode semantics (open ⇒ 404, authenticated
        # ⇒ allowed); the server bootstrap policy does not apply.
        return True, None
    if count > 0:
        if settings.registration_closed_after_setup:
            return False, REGISTRATION_SETUP_COMPLETED
        return True, None
    if settings.setup_token:
        usable, reason = setup_token_state(settings)
        if not usable:
            return False, reason or REGISTRATION_SETUP_TOKEN_REQUIRED
        if token_valid:
            return True, None
        return False, REGISTRATION_SETUP_TOKEN_REQUIRED
    if not proxied and is_loopback(client_host):
        return True, None
    return False, REGISTRATION_SETUP_TOKEN_REQUIRED
