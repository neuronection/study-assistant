"""Reference-aware blob deletion and orphan detection.

Blob bytes are content-addressed and shared: two users can point their avatar
at the same sha256, and one PDF can back many material rows. Deleting a
``Blob`` row (or its bytes) is therefore safe only when no row references the
sha256 any more. The referencing columns are derived from the SQLAlchemy
metadata — every foreign key that targets ``blobs.sha256`` — so a future blob
column cannot be missed by a hardcoded list.

The inline helper reclaims after a replace/delete; it is not a garbage
collector. A crashed upload or a ``put()``-then-rollback leaves unreferenced
rows behind, which the dry-run-capable sweep (``scripts/blob_gc.py``) reports
and optionally deletes.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..domain.models import Blob
from ..storage.db import Base
from .blobs import BlobStore
from .object_storage import ObjectNotFound, StorageError

__all__ = [
    "OrphanBlob",
    "blob_is_referenced",
    "blob_reference_columns",
    "find_orphan_blobs",
    "reclaim_blob",
]

# One reclaim at a time per process. PostgreSQL additionally relies on the FK
# row locks; SQLite has no advisory lock, so the in-process lock closes the
# same-process window.
_reclaim_lock = threading.Lock()


def blob_reference_columns() -> list[tuple[str, str]]:
    """Every ``(table, column)`` foreign key that references ``blobs.sha256``."""
    columns: list[tuple[str, str]] = []
    for table in Base.metadata.tables.values():
        for constraint in table.foreign_key_constraints:
            for element in constraint.elements:
                target = element.column
                if target.table.name == "blobs" and target.name == "sha256":
                    columns.append((table.name, element.parent.name))
    return sorted(set(columns))


def blob_is_referenced(session: Session, sha256: str) -> bool:
    """True when any mapped FK column still points at ``sha256``."""
    for table_name, column_name in blob_reference_columns():
        column = Base.metadata.tables[table_name].columns[column_name]
        if session.scalar(select(column).where(column == sha256).limit(1)) is not None:
            return True
    return False


def _delete_blob_bytes(store: BlobStore, sha256: str) -> bool:
    """Delete object bytes; missing object counts as already deleted.

    Returns False only on a storage failure, so the caller keeps the ``Blob``
    row discoverable for a retry or the orphan sweep.
    """
    try:
        store.delete(sha256)
    except ObjectNotFound:
        return True
    except (StorageError, OSError):
        return False
    return True


def reclaim_blob(session: Session, store: BlobStore, sha256: str | None) -> bool:
    """Delete ``sha256``'s row and bytes when nothing references it.

    Returns True when the bytes were reclaimed (or were already absent with the
    row cleaned up). A still-referenced blob (a second user's identical avatar,
    a material preview) is left untouched.

    Ordering: the row deletion is staged uncommitted (so an FK RESTRICT
    reference race is rejected before bytes are touched), then the object bytes
    are deleted, and only then is the row deletion committed. A storage failure
    rolls the row back, leaving it for retry/sweep; a failed DB commit after
    bytes are deleted rolls the row back but never leaves undiscoverable orphan
    bytes.
    """
    if not sha256:
        return False
    with _reclaim_lock:
        for _ in range(3):
            if blob_is_referenced(session, sha256):
                return False
            row = session.get(Blob, sha256)
            if row is None:
                # No DB row: bytes are unreachable from the DB-seeded sweep.
                return _delete_blob_bytes(store, sha256)
            # Stage the row deletion uncommitted so an FK RESTRICT reference
            # race is rejected before bytes are touched. The bytes are removed
            # before the row deletion commits; a storage failure rolls the row
            # back so it stays discoverable for retry/the sweep. The caller's
            # prior work is committed before reclaim is invoked.
            try:
                session.delete(row)
                session.flush()
            except IntegrityError:
                session.rollback()
                session.expire_all()
                continue
            except Exception:
                session.rollback()
                return False
            if not _delete_blob_bytes(store, sha256):
                session.rollback()
                session.expire_all()
                return False
            try:
                session.commit()
            except Exception:
                session.rollback()
                return False
            return True
    return False


@dataclass(frozen=True)
class OrphanBlob:
    sha256: str
    size: int
    mime: str | None


def find_orphan_blobs(
    session: Session, store: BlobStore, *, dry_run: bool = True
) -> list[OrphanBlob]:
    """Blobs the database knows but no row references.

    Seeded from ``BlobStore.known_shas(session)``; with ``dry_run=False`` the
    row and bytes are reclaimed through :func:`reclaim_blob`. A storage failure
    during reclaim keeps the row in place, so the next sweep reports and
    retries it instead of losing track of the bytes.
    """
    orphans: list[OrphanBlob] = []
    for sha256 in sorted(store.known_shas(session)):
        if blob_is_referenced(session, sha256):
            continue
        row = session.get(Blob, sha256)
        if row is None:
            continue
        orphans.append(OrphanBlob(sha256=sha256, size=row.size, mime=row.mime))
        if not dry_run:
            reclaim_blob(session, store, sha256)
    return orphans
