"""Account-scoped AI ownership helpers (plan 243 user override scope).

Study has no tenant layer. A personal AI configuration is keyed by
``users.id`` (the account, shared across every profile of that account);
the instance configuration is the ``system`` scope. This module owns the
single deterministic keyring-reference format and the validation every
secret read/write goes through.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from ..core import secrets
from ..core.vocab import ProviderScope

logger = structlog.get_logger(__name__)

_PENDING_KEY = "ai_pending_secret_cleanups"


@event.listens_for(Session, "after_commit")
def _cleanup_ai_provider_secrets_after_commit(session: Session) -> None:
    pending = session.info.pop(_PENDING_KEY, None)
    if not pending:
        return
    for provider_id, scope, owner_id in pending:
        delete_provider_secret_after_commit(provider_id, scope=scope, user_id=owner_id)


@event.listens_for(Session, "after_rollback")
def _discard_pending_ai_provider_secrets(session: Session) -> None:
    session.info.pop(_PENDING_KEY, None)


class InvalidProviderScope(RuntimeError):
    """A provider row's scope/owner/keyring reference is malformed or forged."""


def scope_value(scope: Any) -> str:
    value = getattr(scope, "value", scope)
    if value not in (ProviderScope.SYSTEM.value, ProviderScope.USER.value):
        raise InvalidProviderScope("provider scope is invalid")
    return str(value)


def expected_keyring_ref(scope: Any, provider_id: str, user_id: str | None = None) -> str:
    value = scope_value(scope)
    if value == ProviderScope.SYSTEM.value:
        if user_id is not None:
            raise InvalidProviderScope("system provider cannot carry an owner")
        return f"provider:{provider_id}"
    if not isinstance(user_id, str) or not user_id:
        raise InvalidProviderScope("user provider requires an owner")
    return f"user:{user_id}:provider:{provider_id}"


def _id_forms(value: str) -> set[str]:
    raw = str(value)
    try:
        normalized = str(UUID(raw))
    except (ValueError, AttributeError):
        return {raw}
    return {normalized, UUID(raw).hex, raw}


def valid_keyring_refs(scope: Any, provider_id: str, user_id: str | None = None) -> set[str]:
    value = scope_value(scope)
    pids = _id_forms(provider_id)
    if value == ProviderScope.SYSTEM.value:
        if user_id is not None:
            raise InvalidProviderScope("system provider cannot carry an owner")
        return {f"provider:{pid}" for pid in pids}
    if not isinstance(user_id, str) or not user_id:
        raise InvalidProviderScope("user provider requires an owner")
    uids = _id_forms(user_id)
    return {f"user:{uid}:provider:{pid}" for uid in uids for pid in pids}


def validate_provider_scope(session: Session, provider: Any) -> str:
    """Validate scope/owner consistency and the deterministic keyring ref.

    Runs before any ``secrets`` call so a forged ``keyring_ref`` can never
    address another provider's or another user's credential.
    """
    scope = scope_value(getattr(provider, "scope", None))
    provider_id = str(getattr(provider, "id", "") or "")
    user_id = getattr(provider, "user_id", None)
    if not provider_id:
        raise InvalidProviderScope("provider id is missing")
    if scope == ProviderScope.SYSTEM.value:
        if user_id is not None:
            raise InvalidProviderScope("system provider cannot carry an owner")
    else:
        if not isinstance(user_id, str) or not user_id:
            raise InvalidProviderScope("user provider requires an owner")
        from ..domain.models import User

        if session.get(User, user_id) is None:
            raise InvalidProviderScope("user provider owner does not exist")
    if getattr(provider, "keyring_ref", None) not in valid_keyring_refs(
        scope, provider_id, user_id
    ):
        raise InvalidProviderScope("provider credential reference is invalid")
    return scope


def read_provider_secret(session: Session, provider: Any) -> str | None:
    validate_provider_scope(session, provider)
    return secrets.get_secret(str(provider.keyring_ref))


def write_provider_secret(session: Session, provider: Any, value: str) -> None:
    validate_provider_scope(session, provider)
    secrets.set_secret(str(provider.keyring_ref), value)


def owner_user_id_for_course(session: Session, course_id: str | None) -> str | None:
    if not course_id:
        return None
    from ..domain.models import Course, Profile

    course = session.get(Course, course_id)
    if course is None:
        return None
    profile = session.get(Profile, course.profile_id)
    return str(profile.user_id) if profile is not None and profile.user_id else None


def owner_user_id_for_profile(session: Session, profile_id: str | None) -> str | None:
    if not profile_id:
        return None
    from ..domain.models import Profile

    profile = session.get(Profile, profile_id)
    return str(profile.user_id) if profile is not None and profile.user_id else None


def provider_for_model(session: Session, model: Any) -> Any | None:
    from ..domain.models import Provider

    return session.get(Provider, model.provider_id)


def model_visibility(
    session: Session,
    model: Any,
    *,
    owner_user_id: str | None = None,
    allow_personal: bool = True,
) -> bool:
    """True when a model may be assigned for ``owner_user_id``.

    System models are always eligible. A personal model is eligible only for
    its own account (and only when the caller allows personal models).
    """
    provider = provider_for_model(session, model)
    if provider is None:
        return False
    scope = getattr(provider, "scope", ProviderScope.SYSTEM.value)
    if scope == ProviderScope.SYSTEM.value:
        return True
    if not allow_personal or not owner_user_id:
        return False
    return scope == ProviderScope.USER.value and str(provider.user_id) == str(owner_user_id)


def user_provider_keyring_refs(session: Session, user_id: str) -> list[str]:
    """Deterministic refs for a user's providers (never trust stored refs)."""
    from ..domain.models import Provider

    provider_ids = session.scalars(
        select(Provider.id).where(
            Provider.scope == ProviderScope.USER.value,
            Provider.user_id == user_id,
        )
    ).all()
    return [expected_keyring_ref(ProviderScope.USER, str(pid), user_id) for pid in provider_ids]


def schedule_provider_secret_cleanup(
    session: Session, provider_id: str, *, scope: str, user_id: str | None = None
) -> None:
    session.info.setdefault(_PENDING_KEY, []).append((provider_id, scope, user_id))


def delete_provider_secret_after_commit(
    provider_id: str, *, scope: str, user_id: str | None = None
) -> None:
    """Delete a deterministic provider secret; failures log only the UUID."""
    try:
        refs = valid_keyring_refs(scope, provider_id, user_id)
    except InvalidProviderScope:
        logger.warning("ai_provider_secret_delete_skipped", provider_id=provider_id)
        return
    for ref in refs:
        try:
            secrets.delete_secret(ref)
        except Exception:
            logger.warning(
                "ai_provider_secret_delete_failed",
                provider_id=provider_id,
                user_id=user_id,
            )


def delete_user_provider_secrets_after_commit(user_id: str, provider_ids: list[str]) -> None:
    for provider_id in provider_ids:
        delete_provider_secret_after_commit(
            str(provider_id), scope=ProviderScope.USER, user_id=user_id
        )
