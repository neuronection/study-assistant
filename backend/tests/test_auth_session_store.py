"""`StudySessionStore` device-fact behaviour (plan 86d.1).

The kit's `authenticate_session` calls `touch` on every verified request and
swallows its errors (activity is advisory), so an API test alone cannot prove
the store writes correctly. These direct cases pin the contract: `create`
seeds the first activity stamp and stores IP/UA, `touch` is throttled and
never fires on a revoked family, and both revoke paths drop the device facts.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from nx_auth.protocols import AtomicRotateStore

from app.auth.stores import StudySessionStore, StudyUserStore


def _store(client: TestClient) -> tuple[StudySessionStore, StudyUserStore]:
    factory = client.app.state.session_factory  # type: ignore[attr-defined]
    return StudySessionStore(factory), StudyUserStore(factory)


def test_create_seeds_device_facts(client: TestClient) -> None:
    store, users = _store(client)
    user = users.create(email="store-create@study.local", password_hash=None)
    now = datetime.now(UTC)
    family = store.create(
        user_id=user.id,
        refresh_jti_hash="a" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(days=1),
        client_label="login",
        ip="203.0.113.9",
        user_agent="StudyBrowser/1.0",
    )
    record = store.get(family)
    assert record is not None
    assert record.ip == "203.0.113.9"
    assert record.user_agent == "StudyBrowser/1.0"
    assert record.last_seen_at is not None


def test_touch_is_throttled_and_skips_revoked(client: TestClient) -> None:
    store, users = _store(client)
    user = users.create(email="store-touch@study.local", password_hash=None)
    now = datetime.now(UTC)
    family = store.create(
        user_id=user.id,
        refresh_jti_hash="b" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(days=1),
    )
    seeded = store.get(family)
    assert seeded is not None and seeded.last_seen_at is not None

    # inside the interval: the stored stamp does not move
    store.touch(family, last_seen_at=now + timedelta(seconds=10), min_interval_seconds=300)
    assert store.get(family).last_seen_at == seeded.last_seen_at  # type: ignore[union-attr]

    # past the interval: the stamp advances
    later = now + timedelta(seconds=400)
    store.touch(family, last_seen_at=later, min_interval_seconds=300)
    advanced = store.get(family)
    assert advanced is not None and advanced.last_seen_at is not None
    assert advanced.last_seen_at > seeded.last_seen_at

    store.revoke(family)
    revoked = store.get(family)
    assert revoked is not None
    assert revoked.revoked_at is not None
    assert revoked.ip is None
    assert revoked.user_agent is None

    # revoked families are never touched again
    store.touch(family, last_seen_at=later + timedelta(seconds=400))
    assert store.get(family).last_seen_at == advanced.last_seen_at  # type: ignore[union-attr]


def test_rotate_if_current_cas_rejects_stale_and_revoked(client: TestClient) -> None:
    store, users = _store(client)
    assert isinstance(store, AtomicRotateStore)
    user = users.create(email="store-cas@study.local", password_hash=None)
    now = datetime.now(UTC)
    expires = now + timedelta(hours=2)
    family = store.create(
        user_id=user.id,
        refresh_jti_hash="a" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(days=1),
    )
    assert (
        store.rotate_if_current(
            family,
            expected_refresh_jti_hash="wrong",
            new_refresh_jti_hash="b" * 64,
            expires_at=expires,
        )
        is False
    )
    assert (
        store.rotate_if_current(
            family,
            expected_refresh_jti_hash="a" * 64,
            new_refresh_jti_hash="b" * 64,
            expires_at=expires,
        )
        is True
    )
    assert (
        store.rotate_if_current(
            family,
            expected_refresh_jti_hash="a" * 64,
            new_refresh_jti_hash="c" * 64,
            expires_at=expires,
        )
        is False
    )
    store.revoke(family)
    assert (
        store.rotate_if_current(
            family,
            expected_refresh_jti_hash="b" * 64,
            new_refresh_jti_hash="d" * 64,
            expires_at=expires,
        )
        is False
    )


def test_rotate_if_current_is_atomic_under_concurrency(client: TestClient) -> None:
    store, users = _store(client)
    user = users.create(email="store-cas-race@study.local", password_hash=None)
    now = datetime.now(UTC)
    expires = now + timedelta(hours=2)
    family = store.create(
        user_id=user.id,
        refresh_jti_hash="a" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(days=1),
    )
    barrier = threading.Barrier(2)
    results: list[bool] = []
    lock = threading.Lock()

    def rotate(new_hash: str) -> None:
        barrier.wait()
        rotated = store.rotate_if_current(
            family,
            expected_refresh_jti_hash="a" * 64,
            new_refresh_jti_hash=new_hash,
            expires_at=expires,
        )
        with lock:
            results.append(rotated)

    threads = [threading.Thread(target=rotate, args=(f"{i}" * 64,)) for i in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert sorted(results) == [False, True]


def test_revoke_all_clears_device_facts(client: TestClient) -> None:
    store, users = _store(client)
    user = users.create(email="store-revoke-all@study.local", password_hash=None)
    now = datetime.now(UTC)
    for index in range(2):
        store.create(
            user_id=user.id,
            refresh_jti_hash=f"{index}" * 64,
            expires_at=now + timedelta(hours=1),
            absolute_expires_at=now + timedelta(days=1),
            ip="203.0.113.10",
            user_agent="StudyBrowser/2.0",
        )
    assert store.revoke_all_for_user(user.id) == 2
    rows = store.list_for_user(user.id)
    assert len(rows) == 2
    assert all(row.revoked_at is not None for row in rows)
    assert all(row.ip is None and row.user_agent is None for row in rows)


def test_list_for_user_clears_expired_unrevoked_device_facts(client: TestClient) -> None:
    store, users = _store(client)
    user = users.create(email="store-expiry-clear@study.local", password_hash=None)
    now = datetime.now(UTC)
    expired_relative = store.create(
        user_id=user.id,
        refresh_jti_hash="e" * 64,
        expires_at=now - timedelta(minutes=1),
        absolute_expires_at=now + timedelta(days=1),
        ip="203.0.113.20",
        user_agent="ExpiredRelative/1.0",
    )
    expired_absolute = store.create(
        user_id=user.id,
        refresh_jti_hash="f" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now - timedelta(minutes=1),
        ip="203.0.113.21",
        user_agent="ExpiredAbsolute/1.0",
    )
    active = store.create(
        user_id=user.id,
        refresh_jti_hash="a" * 64,
        expires_at=now + timedelta(hours=1),
        absolute_expires_at=now + timedelta(days=1),
        ip="203.0.113.22",
        user_agent="Active/1.0",
    )
    active_before = store.get(active)
    assert active_before is not None and active_before.last_seen_at is not None
    revoked = store.create(
        user_id=user.id,
        refresh_jti_hash="b" * 64,
        expires_at=now - timedelta(minutes=1),
        absolute_expires_at=now + timedelta(days=1),
        ip="203.0.113.23",
        user_agent="Revoked/1.0",
    )
    store.revoke(revoked)
    revoked_before = store.get(revoked)
    assert revoked_before is not None
    assert revoked_before.ip is None and revoked_before.user_agent is None
    assert revoked_before.last_seen_at is not None

    rows = {row.id: row for row in store.list_for_user(user.id)}
    for expired in (expired_relative, expired_absolute):
        record = rows[expired]
        assert record.ip is None
        assert record.user_agent is None
        assert record.last_seen_at is None
        persisted = store.get(expired)
        assert persisted is not None
        assert persisted.ip is None
        assert persisted.user_agent is None
        assert persisted.last_seen_at is None
    assert rows[active].ip == "203.0.113.22"
    assert rows[active].user_agent == "Active/1.0"
    assert rows[active].last_seen_at == active_before.last_seen_at
    assert rows[revoked].ip is None
    assert rows[revoked].user_agent is None
    assert rows[revoked].last_seen_at == revoked_before.last_seen_at
