import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.limits import MAX_UPLOAD_BYTES
from app.domain.models import Blob, User, UserProfile
from app.storage.blob_refs import (
    OrphanBlob,
    blob_reference_columns,
    find_orphan_blobs,
    reclaim_blob,
)
from app.storage.blobs import BlobStore
from app.storage.object_storage import ObjectNotFound, StorageError


@pytest.fixture
def store(tmp_path: Path) -> BlobStore:
    return BlobStore(tmp_path / "blobs")


def test_put_returns_sha_and_writes_content_addressed_file(store: BlobStore) -> None:
    data = b"hello studyassistant"
    stored = store.put(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert stored.size == len(data)
    assert stored.created is True
    assert store.get(stored.sha256) == data


def test_put_dedupes_identical_content(store: BlobStore) -> None:
    first = store.put(b"same-bytes")
    second = store.put(b"same-bytes")
    assert first.sha256 == second.sha256
    assert second.created is False


def test_path_layout_uses_sha_prefixes(store: BlobStore) -> None:
    stored = store.put(b"layout-check")
    prefix = stored.sha256[:2]
    sub = stored.sha256[2:4]
    assert store.path(stored.sha256).relative_to(store.root).parts[:2] == (prefix, sub)


def test_legacy_path_constructor_uses_the_host_cap(store: BlobStore) -> None:
    assert store.store.config.max_object_bytes == MAX_UPLOAD_BYTES


def test_get_missing_returns_none(store: BlobStore) -> None:
    assert store.get("0" * 64) is None
    assert not store.has("0" * 64)


def test_put_registers_blob_row_in_session(store: BlobStore, db_session: Session) -> None:
    stored = store.put(b"with-session", mime="application/pdf", session=db_session)
    db_session.commit()
    row = db_session.get(Blob, stored.sha256)
    assert row is not None
    assert row.mime == "application/pdf"
    assert row.size == len(b"with-session")
    assert set(store.known_shas(db_session)) == {stored.sha256}


def test_put_with_session_is_idempotent(store: BlobStore, db_session: Session) -> None:
    store.put(b"idem", session=db_session)
    store.put(b"idem", session=db_session)
    db_session.commit()
    assert len(store.known_shas(db_session)) == 1


def test_put_survives_identical_bytes_from_a_second_session(
    store: BlobStore, db_session: Session
) -> None:
    """Two writers of the same content resolve to one row, never IntegrityError."""
    from sqlalchemy.orm import Session as OrmSession

    first = store.put(b"shared-content", session=db_session)
    db_session.commit()
    with OrmSession(bind=db_session.bind) as other:
        second = store.put(b"shared-content", session=other)
        other.commit()
        assert second.sha256 == first.sha256
        assert len(store.known_shas(other)) == 1


def test_blob_refs_are_derived_from_metadata() -> None:
    columns = blob_reference_columns()
    assert ("user_profiles", "avatar_sha") in columns
    for expected in (
        ("materials", "blob_sha"),
        ("material_images", "blob_sha"),
        ("material_drawings", "png_sha"),
        ("note_drawings", "png_sha"),
    ):
        assert expected in columns


def test_orphan_sweep_reports_then_deletes(store: BlobStore, db_session: Session) -> None:
    stored = store.put(b"unreferenced", session=db_session)
    db_session.commit()

    reported = find_orphan_blobs(db_session, store)
    assert reported == [OrphanBlob(sha256=stored.sha256, size=len(b"unreferenced"), mime=None)]
    assert store.has(stored.sha256)

    find_orphan_blobs(db_session, store, dry_run=False)
    assert db_session.get(Blob, stored.sha256) is None
    assert not store.has(stored.sha256)


def test_reclaim_blob_keeps_row_on_storage_failure_and_retries(
    store: BlobStore, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = store.put(b"retry-me", mime="image/png", session=db_session)
    db_session.commit()
    real_delete = store.delete

    def failing_delete(sha256: str) -> bool:
        raise StorageError("backend unavailable")

    monkeypatch.setattr(store, "delete", failing_delete)
    assert reclaim_blob(db_session, store, stored.sha256) is False
    assert db_session.get(Blob, stored.sha256) is not None
    assert store.has(stored.sha256)

    # The sweep still sees the kept row (discoverable for retry).
    orphans = find_orphan_blobs(db_session, store, dry_run=False)
    assert [orphan.sha256 for orphan in orphans] == [stored.sha256]
    assert db_session.get(Blob, stored.sha256) is not None
    assert store.has(stored.sha256)

    monkeypatch.setattr(store, "delete", real_delete)
    assert reclaim_blob(db_session, store, stored.sha256) is True
    assert db_session.get(Blob, stored.sha256) is None
    assert not store.has(stored.sha256)


def test_reclaim_blob_treats_missing_object_as_already_deleted(
    store: BlobStore, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = store.put(b"bytes-gone", session=db_session)
    db_session.commit()
    assert store.delete(stored.sha256) is True
    assert not store.has(stored.sha256)
    assert db_session.get(Blob, stored.sha256) is not None

    assert reclaim_blob(db_session, store, stored.sha256) is True
    assert db_session.get(Blob, stored.sha256) is None

    # A backend that reports a missing object via ObjectNotFound is equally
    # treated as already deleted, so the stale row is cleaned up.
    stored_raise = store.put(b"bytes-gone-object-not-found", session=db_session)
    db_session.commit()

    def missing_object(sha256: str) -> bool:
        raise ObjectNotFound(sha256)

    monkeypatch.setattr(store, "delete", missing_object)
    assert reclaim_blob(db_session, store, stored_raise.sha256) is True
    assert db_session.get(Blob, stored_raise.sha256) is None


def test_reclaim_blob_failed_db_commit_leaves_no_orphan_bytes(
    store: BlobStore, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = store.put(b"commit-fails", session=db_session)
    db_session.commit()
    real_commit = db_session.commit

    def failing_commit() -> None:
        raise RuntimeError("db commit failed")

    monkeypatch.setattr(db_session, "commit", failing_commit)
    assert reclaim_blob(db_session, store, stored.sha256) is False
    # Bytes were deleted before the commit failed; the row was rolled back and
    # remains for the sweep, with no undiscoverable orphan bytes left behind.
    assert not store.has(stored.sha256)
    monkeypatch.setattr(db_session, "commit", real_commit)
    assert db_session.get(Blob, stored.sha256) is not None
    assert reclaim_blob(db_session, store, stored.sha256) is True
    assert db_session.get(Blob, stored.sha256) is None


def test_reclaim_blob_keeps_shared_reference_until_last_owner_removed(
    store: BlobStore, db_session: Session
) -> None:
    stored = store.put(b"shared-avatar", mime="image/png", session=db_session)
    profiles: list[UserProfile] = []
    for index in range(2):
        user = User(id=str(uuid4()), email=f"shared-avatar-{index}@study.local")
        db_session.add(user)
        db_session.flush()
        profile = UserProfile(user_id=user.id, bio="", avatar_sha=stored.sha256)
        db_session.add(profile)
        profiles.append(profile)
    db_session.commit()

    assert reclaim_blob(db_session, store, stored.sha256) is False
    assert db_session.get(Blob, stored.sha256) is not None
    assert store.has(stored.sha256)

    db_session.delete(profiles[0])
    db_session.commit()
    assert reclaim_blob(db_session, store, stored.sha256) is False
    assert db_session.get(Blob, stored.sha256) is not None
    assert store.has(stored.sha256)

    db_session.delete(profiles[1])
    db_session.commit()
    assert reclaim_blob(db_session, store, stored.sha256) is True
    assert db_session.get(Blob, stored.sha256) is None
    assert not store.has(stored.sha256)
