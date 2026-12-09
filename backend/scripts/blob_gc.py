"""Report (and optionally delete) blobs no row references.

Content-addressed bytes are shared, so deletion is reference-aware: a blob is
reported only when every mapped FK that targets ``blobs.sha256`` is NULL or
points elsewhere (see ``app.storage.blob_refs``). The sweep seeds from
``BlobStore.known_shas(session)`` and covers the two things the inline
replace/delete helper cannot: a ``put()`` that was rolled back, and a crashed
upload that wrote bytes before the row committed.

Usage (run from ``backend/`` with the project environment active):

    python scripts/blob_gc.py            # dry run: report only
    python scripts/blob_gc.py --delete   # reclaim unreferenced rows + bytes
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.storage.blob_refs import find_orphan_blobs
from app.storage.blobs import BlobStore
from app.storage.bootstrap import resolve_storage_config
from app.storage.db import make_engine, make_session_factory
from app.storage.object_storage import build_store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Report or delete content-addressed blobs no row references."
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="delete unreferenced Blob rows and bytes (default: dry run)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    store = BlobStore(build_store(resolve_storage_config(settings)))
    engine = make_engine(settings.db_url)
    factory = make_session_factory(engine)
    try:
        with factory() as session:
            orphans = find_orphan_blobs(session, store, dry_run=not args.delete)
        for orphan in orphans:
            print(f"{orphan.sha256}  {orphan.size:>9}  {orphan.mime or '-'}")
        action = "deleted" if args.delete else "dry run — pass --delete to reclaim"
        print(f"{len(orphans)} unreferenced blob(s); {action}")
        return 0
    finally:
        store.store.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
