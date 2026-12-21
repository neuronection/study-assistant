"""Study's adapters for the family auth-kit protocols (plan 16 S4/S2b).

Study owns its identity models (`app.domain/models/identity.py`) so its
single metadata/registry stays self-contained — the kit's *stores* are
the reference implementation, these adapters are the contract-correct
port. Profile provisioning is wired (S2b): user creation provisions the
Default profile in the same transaction (identity-auth §6).
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from nx_auth.audit import AuditEvent, AuditSink, bounded_details
from nx_auth.lockout import ensure_aware
from nx_auth.protocols import (
    EmailAlreadyExists,
    LastAdminError,
    SessionRecord,
    TransactionalAuditSink,
    UserRecord,
)
from nx_auth.stepup import StepUpAction
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from app.domain.models import AiPersonaMediaAsset as AiPersonaMediaAssetRow
from app.domain.models import AuditEvent as AuditEventRow
from app.domain.models import AuthSession as AuthSessionRow
from app.domain.models import Course as CourseRow
from app.domain.models import InstanceSetting as InstanceSettingRow
from app.domain.models import Material as MaterialRow
from app.domain.models import Note as NoteRow
from app.domain.models import Profile as ProfileRow
from app.domain.models import StepUpProof as StepUpProofRow
from app.domain.models import User as UserRow
from app.domain.models import UserProfile as UserProfileRow
from app.domain.models.user_profile import default_profile_details
from app.services.platform.user_profiles import is_missing_table_error

logger = logging.getLogger(__name__)

_EPOCH: datetime = datetime(1970, 1, 1, tzinfo=UTC)
# One row claimed atomically by the first bootstrap create. The unique PK
# on `instance_settings.key` is the cross-process mutex: the loser inserts
# nothing and becomes a non-admin. The marker lives in the same transaction
# as the user row, so a failed create rolls both back.
BOOTSTRAP_CLAIM_KEY = "bootstrap.first_admin_claim"

# Identity events write ids only: never the old/new name, avatar bytes or any
# other profile value (plan 86 Phase 1/2 audit rule).
PROFILE_AUDIT_ACTIONS = frozenset(
    {
        "user.profile_name_change",
        "user.profile_avatar_change",
    }
)


def record_profile_audit(
    sink: AuditSink, *, user_id: str, action: str, outcome: str = "ok"
) -> None:
    """Record one profile identity event through the installed audit sink."""
    if action not in PROFILE_AUDIT_ACTIONS:
        raise ValueError(f"{action!r} is not a profile audit event")
    sink.record(
        AuditEvent(
            actor=user_id[:200],
            action=action,
            resource=user_id[:500],
            outcome=outcome[:50],
        )
    )


def _record(row: UserRow) -> UserRecord:
    return UserRecord(
        id=str(row.id),
        email=str(row.email),
        password_hash=row.password_hash,
        full_name=row.full_name,
        is_active=bool(row.is_active),
        is_admin=bool(row.is_admin),
        failed_login_attempts=int(row.failed_login_attempts),
        locked_until=ensure_aware(row.locked_until),
        token_version=int(row.token_version),
        created_at=ensure_aware(row.created_at),
    )


def _session(row: AuthSessionRow) -> SessionRecord:
    return SessionRecord(
        id=str(row.id),
        user_id=str(row.user_id),
        refresh_jti_hash=str(row.refresh_jti_hash),
        expires_at=ensure_aware(row.expires_at) or _EPOCH,
        absolute_expires_at=ensure_aware(row.absolute_expires_at) or _EPOCH,
        revoked_at=ensure_aware(row.revoked_at),
        client_label=row.client_label,
        ip=row.ip,
        user_agent=row.user_agent,
        last_seen_at=ensure_aware(row.last_seen_at),
        created_at=ensure_aware(row.created_at),
    )


class StudyUserStore:
    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        language_seed: str | None = None,
        on_media_erased: Callable[[set[str], set[str], str], None] | None = None,
        on_user_invalidated: Any | None = None,
    ) -> None:
        self._factory = factory
        self._create_lock = threading.Lock()
        # Serializes the last-admin read-count-write for the SQLite
        # reference shape; PostgreSQL additionally takes row locks.
        self._admin_lock = threading.Lock()
        self._language_seed = language_seed
        self._on_media_erased = on_media_erased
        self._on_user_invalidated = on_user_invalidated

    def _notify_invalidated(self, user_id: str) -> None:
        callback = self._on_user_invalidated
        if callback is None:
            return
        try:
            callback(user_id)
        except Exception:
            return

    def get(self, user_id: str) -> UserRecord | None:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            return _record(row) if row is not None else None

    def get_by_email(self, email: str) -> UserRecord | None:
        with self._factory() as session:
            row = session.scalar(select(UserRow).where(UserRow.email == email.lower()))
            return _record(row) if row is not None else None

    def count(self) -> int:
        with self._factory() as session:
            return int(session.scalar(select(func.count()).select_from(UserRow)) or 0)

    def create(
        self,
        *,
        email: str,
        password_hash: str | None,
        full_name: str = "",
        is_admin: bool | None = None,
        user_id: str | None = None,
    ) -> UserRecord:
        normalized = email.lower().strip()
        with self._create_lock, self._factory() as session:
            if session.scalar(select(UserRow.id).where(UserRow.email == normalized)):
                raise EmailAlreadyExists(normalized)
            candidate_id = user_id if user_id is not None else str(uuid.uuid4())
            first = int(session.scalar(select(func.count()).select_from(UserRow)) or 0) == 0
            # is_admin: None lets §12's first-user-admin bootstrap apply; an
            # explicit False (demo principal, §13) is honored even as user #1.
            if is_admin is None:
                admin = first and self._claim_first_admin(session, candidate_id)
            else:
                admin = is_admin
            row = UserRow(
                id=candidate_id,
                email=normalized,
                password_hash=password_hash,
                full_name=full_name,
                is_admin=admin,
            )
            session.add(row)
            session.flush()  # the profile FK needs the user row visible
            # identity-auth §6: Default profile in the same transaction —
            # a user is never without a profile.
            seed = self._language_seed if self._language_seed != "auto" else None
            session.add(
                ProfileRow(
                    id=str(uuid.uuid4()),
                    user_id=row.id,
                    name="Default",
                    is_default=True,
                    preferences={"ai_language": seed} if seed else None,
                )
            )
            # Plan 85: the account profile ships with its user. Missing-table
            # safe so an app-first deploy still registers until migration
            # 0037 runs (the deploy order is migrate-then-code).
            try:
                with session.begin_nested():
                    session.add(
                        UserProfileRow(
                            user_id=row.id,
                            bio="",
                            details=default_profile_details(),
                        )
                    )
            except (OperationalError, ProgrammingError) as error:
                if not is_missing_table_error(error):
                    raise
            session.commit()
            session.refresh(row)
            return _record(row)

    def _claim_first_admin(self, session: Session, candidate_id: str) -> bool:
        """Atomically claim the one bootstrap admin slot (M3).

        `instance_settings.key` is a primary key, so `ON CONFLICT DO NOTHING`
        gives cross-process mutual exclusion on both SQLite and PostgreSQL.
        The insert and the user row commit together; a failed create rolls
        the claim back.
        """
        session.execute(
            text(
                "INSERT INTO instance_settings (key, value, updated_at) "
                "VALUES (:key, :value, :updated_at) ON CONFLICT (key) DO NOTHING"
            ),
            {
                "key": BOOTSTRAP_CLAIM_KEY,
                "value": candidate_id,
                "updated_at": datetime.now(UTC),
            },
        )
        owner = session.scalar(
            select(InstanceSettingRow.value).where(InstanceSettingRow.key == BOOTSTRAP_CLAIM_KEY)
        )
        return str(owner) == candidate_id

    def set_login_failures(self, user_id: str, failed: int, locked_until: datetime | None) -> None:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is not None:
                row.failed_login_attempts = failed
                row.locked_until = locked_until
                row.updated_at = datetime.now(UTC)
                session.commit()

    def reset_login_failures(self, user_id: str) -> None:
        self.set_login_failures(user_id, 0, None)

    def bump_token_version(self, user_id: str) -> int:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is None:
                return 0
            updated = int(row.token_version) + 1
            row.token_version = updated
            row.updated_at = datetime.now(UTC)
            session.commit()
        self._notify_invalidated(user_id)
        return updated

    def set_password(self, user_id: str, password_hash: str) -> None:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is None:
                return
            row.password_hash = password_hash
            row.updated_at = datetime.now(UTC)
            session.commit()
        self._notify_invalidated(user_id)

    def list(self) -> list[UserRecord]:
        with self._factory() as session:
            rows = session.scalars(
                select(UserRow).order_by(UserRow.created_at.asc(), UserRow.id.asc())
            ).all()
            return [_record(row) for row in rows]

    def set_active(self, user_id: str, is_active: bool) -> None:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is None:
                return
            row.is_active = is_active
            row.updated_at = datetime.now(UTC)
            session.commit()
        self._notify_invalidated(user_id)

    def set_admin(self, user_id: str, is_admin: bool) -> None:
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is not None:
                row.is_admin = is_admin
                row.updated_at = datetime.now(UTC)
                session.commit()

    def count_admins(self) -> int:
        with self._factory() as session:
            return int(
                session.scalar(
                    select(func.count()).select_from(UserRow).where(UserRow.is_admin.is_(True))
                )
                or 0
            )

    def apply_user_mutation(
        self,
        user_id: str,
        *,
        is_active: bool | None = None,
        is_admin: bool | None = None,
        password_hash: str | None = None,
        clear_lockout: bool = False,
        bump_token_version: bool = False,
        guard_last_admin: bool = False,
        audit: TransactionalAuditSink | None = None,
        audit_event: AuditEvent | None = None,
    ) -> UserRecord | None:
        """Apply a user-state change and its required audit atomically.

        Mirrors the auth-kit reference contract: one session/transaction
        covers the mutation, the `ver` bump, the last-active-admin guard
        and the audit row. SQLite takes the write lock before the
        read-count-write (separate processes); PostgreSQL locks the admin
        rows in id order.
        """
        with self._admin_lock, self._factory() as session:
            try:
                if guard_last_admin and session.get_bind().dialect.name == "sqlite":
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                admin_rows: list[UserRow] = []
                if guard_last_admin:
                    admin_rows = list(
                        session.scalars(
                            select(UserRow)
                            .where(UserRow.is_admin.is_(True))
                            .order_by(UserRow.id)
                            .with_for_update()
                        ).all()
                    )
                row = session.scalar(select(UserRow).where(UserRow.id == user_id).with_for_update())
                if row is None:
                    return None
                was_active_admin = bool(row.is_admin and row.is_active)

                changed = False
                if is_active is not None and is_active != row.is_active:
                    row.is_active = is_active
                    changed = True
                if is_admin is not None and is_admin != row.is_admin:
                    row.is_admin = is_admin
                    changed = True
                if password_hash is not None:
                    row.password_hash = password_hash
                    changed = True
                if clear_lockout:
                    row.failed_login_attempts = 0
                    row.locked_until = None
                if bump_token_version or changed:
                    row.token_version = int(row.token_version) + 1
                if changed:
                    row.updated_at = datetime.now(UTC)

                if guard_last_admin and was_active_admin:
                    active_admins = sum(
                        1 for admin in admin_rows if admin.is_admin and admin.is_active
                    )
                    if active_admins == 0:
                        raise LastAdminError("Cannot remove the last active admin")

                if audit is not None:
                    if audit_event is None:
                        raise ValueError("audit_event is required when audit is provided")
                    audit.record_in_session(session, audit_event)
                session.commit()
                session.refresh(row)
                invalidated = bool(
                    bump_token_version or changed or is_active is False or row.is_active is False
                )
                result = _record(row)
            except Exception:
                session.rollback()
                raise
        if invalidated:
            self._notify_invalidated(user_id)
        return result

    def delete(self, user_id: str) -> None:
        # identity-auth §12 "cascade delete (DB-level ON DELETE)" — the
        # engine runs with `PRAGMA foreign_keys=ON` (storage/db.py), so
        # profiles, auth_sessions, and profile-scoped content follow the
        # user row through the FK cascades.
        asset_ids: set[str] = set()
        blob_shas: set[str] = set()
        provider_ids: list[str] = []
        with self._factory() as session:
            row = session.get(UserRow, user_id)
            if row is not None:
                from ..core.vocab import ProviderScope
                from ..domain.models import Provider as ProviderRow

                for asset in session.scalars(
                    select(AiPersonaMediaAssetRow).where(
                        AiPersonaMediaAssetRow.owner_user_id == user_id
                    )
                ):
                    asset_ids.add(asset.asset_id)
                    blob_shas.add(asset.blob_sha)
                    blob_shas.add(asset.thumb_blob_sha)
                # The account profile (and its avatar reference) cascades with
                # the user row; reclaim the avatar's bytes too when no other
                # profile/document still references the shared blob. Keep this
                # lookup missing-table safe for an app-first deploy.
                profile: UserProfileRow | None = None
                try:
                    with session.begin_nested():
                        profile = session.get(UserProfileRow, user_id)
                except (OperationalError, ProgrammingError) as error:
                    if not is_missing_table_error(error):
                        raise
                if profile is not None and profile.avatar_sha:
                    blob_shas.add(profile.avatar_sha)
                provider_ids = [
                    str(pid)
                    for pid in session.scalars(
                        select(ProviderRow.id).where(
                            ProviderRow.scope == ProviderScope.USER.value,
                            ProviderRow.user_id == user_id,
                        )
                    )
                ]
                session.delete(row)
                session.commit()
        # Delete personal-provider credentials only after the DB commit so
        # a failed erase never strands a live key; failures log only the UUID.
        from ..ai.scope import delete_user_provider_secrets_after_commit

        delete_user_provider_secrets_after_commit(user_id, provider_ids)
        if self._on_media_erased is not None and (asset_ids or blob_shas):
            try:
                self._on_media_erased(asset_ids, blob_shas, user_id)
            except Exception:
                # Account deletion has already committed. A failed reclaim
                # leaves the Blob row discoverable for the sweep/retry.
                logger.warning("account_media_reclaim_failed")
        self._notify_invalidated(user_id)

    def activity_counts(self) -> dict[str, int]:
        """Product-defined activity (identity-auth §12): profile-scoped
        content rows (courses + materials + notes) per user — three
        grouped index scans joined through `profiles.user_id`."""
        counts: dict[str, int] = {}
        with self._factory() as session:
            for model in (CourseRow, MaterialRow, NoteRow):
                rows = session.execute(
                    select(ProfileRow.user_id, func.count())
                    .select_from(ProfileRow)
                    .join(model, model.profile_id == ProfileRow.id)
                    .group_by(ProfileRow.user_id)
                ).all()
                for user_id, count in rows:
                    key = str(user_id)
                    counts[key] = counts.get(key, 0) + int(count)
        return counts


class StudyProfileStore:
    """`nx_auth.protocols.ProfileStore` adapter (kit-side provisioning)."""

    def __init__(self, factory: sessionmaker[Session], *, language_seed: str | None = None) -> None:
        self._factory = factory
        self._language_seed = language_seed

    def create(
        self,
        *,
        user_id: str,
        name: str,
        is_default: bool,
        preferences: dict[str, object] | None = None,
    ) -> str:
        with self._factory() as session:
            seeded = dict(preferences) if preferences else {}
            if self._language_seed and "ai_language" not in seeded:
                seeded["ai_language"] = self._language_seed
            row = ProfileRow(
                user_id=user_id,
                name=name,
                is_default=is_default,
                preferences=seeded or None,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return str(row.id)

    def count_for(self, user_id: str) -> int:
        with self._factory() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(ProfileRow)
                    .where(ProfileRow.user_id == user_id)
                )
                or 0
            )


class StudySessionStore:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def create(
        self,
        *,
        user_id: str,
        refresh_jti_hash: str,
        expires_at: datetime,
        absolute_expires_at: datetime,
        client_label: str = "",
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> str:
        # The kit always passes `ip`/`user_agent` now (plan 86d.1) — a missing
        # kwarg here would break every login. The issuance request is the
        # family's first activity, so seed `last_seen_at` (aware UTC; the
        # model column is timezone-aware, `_session` normalizes on read).
        row = AuthSessionRow(
            id=str(uuid.uuid4()),
            user_id=user_id,
            refresh_jti_hash=refresh_jti_hash,
            expires_at=expires_at,
            absolute_expires_at=absolute_expires_at,
            client_label=client_label,
            ip=ip[:45] if ip else None,
            user_agent=user_agent[:512] if user_agent else None,
            last_seen_at=datetime.now(UTC),
        )
        with self._factory() as session:
            session.add(row)
            session.commit()
            session.refresh(row)
            return str(row.id)

    def get(self, family_id: str) -> SessionRecord | None:
        with self._factory() as session:
            row = session.get(AuthSessionRow, family_id)
            return _session(row) if row is not None else None

    def rotate(self, family_id: str, refresh_jti_hash: str, expires_at: datetime) -> None:
        with self._factory() as session:
            row = session.get(AuthSessionRow, family_id)
            if row is not None and row.revoked_at is None:
                row.refresh_jti_hash = refresh_jti_hash
                row.expires_at = expires_at
                # Rotation is activity too (kit 86d.1 semantics) — no
                # throttle needed because refreshes are infrequent.
                row.last_seen_at = datetime.now(UTC)
                session.commit()

    def rotate_if_current(
        self,
        family_id: str,
        *,
        expected_refresh_jti_hash: str,
        new_refresh_jti_hash: str,
        expires_at: datetime,
    ) -> bool:
        """Compare-and-swap rotation (`AtomicRotateStore`): one conditional
        UPDATE wins only while the stored hash still equals the presented
        token and the family is not revoked, so concurrent refreshes with
        the same token cannot both rotate."""
        with self._factory() as session:
            result = cast(
                CursorResult[Any],
                session.execute(
                    update(AuthSessionRow)
                    .where(
                        AuthSessionRow.id == family_id,
                        AuthSessionRow.revoked_at.is_(None),
                        AuthSessionRow.refresh_jti_hash == expected_refresh_jti_hash,
                    )
                    .values(
                        refresh_jti_hash=new_refresh_jti_hash,
                        expires_at=expires_at,
                        last_seen_at=datetime.now(UTC),
                    )
                ),
            )
            session.commit()
            return result.rowcount == 1

    def touch(
        self,
        family_id: str,
        *,
        last_seen_at: datetime,
        min_interval_seconds: int = 300,
    ) -> None:
        """Throttled activity stamp (kit 86d.1) — one conditional UPDATE.

        Writes only when the stored stamp is NULL or older than the
        interval, so a busy caller does not write on every request.
        Revoked families are never touched; `ip`/`user_agent` stay as
        first observed.
        """
        stamp = ensure_aware(last_seen_at) or last_seen_at
        cutoff = stamp - timedelta(seconds=min_interval_seconds)
        with self._factory() as session:
            session.execute(
                update(AuthSessionRow)
                .where(
                    AuthSessionRow.id == family_id,
                    AuthSessionRow.revoked_at.is_(None),
                    or_(
                        AuthSessionRow.last_seen_at.is_(None),
                        AuthSessionRow.last_seen_at < cutoff,
                    ),
                )
                .values(last_seen_at=stamp)
            )
            session.commit()

    def revoke(self, family_id: str) -> None:
        with self._factory() as session:
            row = session.get(AuthSessionRow, family_id)
            if row is not None and row.revoked_at is None:
                row.revoked_at = datetime.now(UTC)
                # Retention (§5): device facts live for the session's
                # lifetime only. Revoke drops IP/UA; time stamps stay on the
                # revoked-family record.
                row.ip = None
                row.user_agent = None
                session.commit()

    def revoke_all_for_user(self, user_id: str) -> int:
        with self._factory() as session:
            rows = session.scalars(
                select(AuthSessionRow).where(
                    AuthSessionRow.user_id == user_id, AuthSessionRow.revoked_at.is_(None)
                )
            ).all()
            now = datetime.now(UTC)
            for row in rows:
                row.revoked_at = now
                row.ip = None
                row.user_agent = None
            session.commit()
            return len(rows)

    def list_for_user(self, user_id: str) -> list[SessionRecord]:
        with self._factory() as session:
            rows = session.scalars(
                select(AuthSessionRow)
                .where(AuthSessionRow.user_id == user_id)
                .order_by(AuthSessionRow.created_at.desc(), AuthSessionRow.id.desc())
            ).all()
            # Natural expiry drops the session's device facts lazily on
            # read: an expired, unrevoked family is no longer usable, so
            # IP/UA/last_seen retention ends with its lifetime. Revoked
            # records keep last_seen_at (and already cleared IP/UA) until
            # purge/account deletion.
            now = datetime.now(UTC)
            changed = False
            for row in rows:
                if row.revoked_at is not None:
                    continue
                expires_at = ensure_aware(row.expires_at)
                absolute_expires_at = ensure_aware(row.absolute_expires_at)
                expired = (expires_at is not None and expires_at <= now) or (
                    absolute_expires_at is not None and absolute_expires_at <= now
                )
                if not expired:
                    continue
                if row.ip is not None or row.user_agent is not None or row.last_seen_at is not None:
                    row.ip = None
                    row.user_agent = None
                    row.last_seen_at = None
                    changed = True
            if changed:
                session.commit()
            return [_session(row) for row in rows]


class StudyStepUpStore:
    """`nx_auth.stepup.StepUpProofStore` adapter over `step_up_proofs`.

    A proof is bound to the session family and one action; `register`
    replaces any earlier proof for the same pair (a fresh re-auth extends
    the window), and `valid` only answers while `expires_at` is in the
    future. The kit's `PasswordStepUpVerifier` calls both synchronously, so
    this adapter uses the same sync identity-bridge session factory as the
    other kit stores.
    """

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def register(
        self,
        *,
        family_id: str,
        action: StepUpAction,
        methods: Sequence[str],
        issued_at: datetime,
        expires_at: datetime,
    ) -> None:
        values: dict[str, Any] = {
            "family_id": str(uuid.UUID(str(family_id))),
            "action": action.value,
            "methods": list(methods),
            "issued_at": issued_at,
            "expires_at": expires_at,
        }
        with self._factory() as session:
            statement: Any
            if session.get_bind().dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert as pg_insert

                statement = pg_insert(StepUpProofRow).values(**values)
            else:
                from sqlalchemy.dialects.sqlite import insert as sqlite_insert

                statement = sqlite_insert(StepUpProofRow).values(**values)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=[
                        StepUpProofRow.family_id,
                        StepUpProofRow.action,
                    ],
                    set_={
                        "methods": values["methods"],
                        "issued_at": values["issued_at"],
                        "expires_at": values["expires_at"],
                    },
                )
            )
            session.commit()

    def valid(self, *, family_id: str, action: StepUpAction, now: datetime) -> bool:
        boundary = ensure_aware(now) or now
        with self._factory() as session:
            proof = session.scalar(
                select(StepUpProofRow.id).where(
                    StepUpProofRow.family_id == str(uuid.UUID(str(family_id))),
                    StepUpProofRow.action == action.value,
                    StepUpProofRow.expires_at > boundary,
                )
            )
            return proof is not None


class StudyInstanceStore:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def get(self, key: str) -> str | None:
        with self._factory() as session:
            row = session.get(InstanceSettingRow, key)
            return str(row.value) if row is not None else None

    def set(self, key: str, value: str) -> None:
        with self._factory() as session:
            row = session.get(InstanceSettingRow, key)
            if row is None:
                session.add(InstanceSettingRow(key=key, value=value))
            else:
                row.value = value
                row.updated_at = datetime.now(UTC)
            session.commit()


def _audit_row(event: AuditEvent) -> AuditEventRow:
    return AuditEventRow(
        actor=event.actor,
        action=event.action,
        resource=event.resource,
        tenant_id=event.tenant_id,
        outcome=event.outcome,
        details=bounded_details(event.details),
        created_at=event.timestamp(),
    )


class StudyAuditSink(AuditSink):
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def record(self, event: AuditEvent) -> None:
        # Best-effort auth/step-up events keep their own short commit.
        with self._factory() as session:
            session.add(_audit_row(event))
            session.commit()

    def record_in_session(self, session: Session, event: AuditEvent) -> None:
        """Insert the required admin audit on the caller's transaction.

        No commit here: the mutation, the `ver` bump and this row commit or
        roll back together (plan 88b / auth-kit protocol).
        """
        session.add(_audit_row(event))
