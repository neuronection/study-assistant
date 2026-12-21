import contextlib
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ...core.config import Settings
from ...core.vocab import WsTopic
from ...domain.models import Material, MaterialSource
from ...jobs.runner import JobRunner
from ...storage.blobs import BlobStore
from ..content.sources import SourcesError, SourcesService

_logger = logging.getLogger(__name__)


class ScanScheduler:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        blobs: BlobStore,
        jobs: JobRunner,
        publish: Callable[[str, dict[str, Any]], None],
        interval_sec: int = 300,
        startup_delay_sec: float = 5.0,
        inbox_dir: Path | None = None,
        retrieval_alerts: Callable[[], dict[str, Any]] | None = None,
        daily_briefs: Callable[[], int] | None = None,
        evidence_sweep: Callable[[], int] | None = None,
        ledger_sweep: Callable[[], int] | None = None,
        stage_receipt_sweep: Callable[[], int] | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._blobs = blobs
        self._jobs = jobs
        self._settings = settings
        self._publish = publish
        self._interval = interval_sec
        self._startup_delay = startup_delay_sec
        self._inbox_dir = Path(inbox_dir) if inbox_dir is not None else None
        self._retrieval_alerts = retrieval_alerts
        self._daily_briefs = daily_briefs
        self._evidence_sweep = evidence_sweep
        self._ledger_sweep = ledger_sweep
        self._stage_receipt_sweep = stage_receipt_sweep
        self._inbox_last_scan: datetime | None = None
        self._inbox_signature: tuple[tuple[str, int], ...] = ()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cycle = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="source-scanner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cycle.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self) -> None:
        self._stop.wait(self._startup_delay)
        while not self._stop.is_set():
            with contextlib.suppress(Exception):
                self.scan_all()
            self._cycle.wait(self._interval)

    def wake(self) -> None:
        self._cycle.set()

    def scan_all(self, *, force: bool = False) -> dict[str, dict[str, int]]:
        results: dict[str, dict[str, int]] = {}
        now = datetime.now(UTC)
        with self._session_factory() as session:
            sources = list(
                session.scalars(select(MaterialSource).where(MaterialSource.enabled.is_(True)))
            )
            due: list[tuple[str, str]] = []
            for source in sources:
                if force or source.last_scanned_at is None:
                    due.append((source.profile_id, source.id))
                    continue
                interval = source.scan_interval_sec or self._interval
                if source.last_scanned_at + timedelta(seconds=interval) <= now:
                    due.append((source.profile_id, source.id))
        for profile_id, source_id in due:
            stats = self._scan_one(profile_id, source_id)
            if stats is not None:
                results[source_id] = stats
        self.scan_inbox(force=force)
        self.scan_retrieval_alerts()
        self.scan_daily_briefs()
        self.scan_evidence_sweep()
        self.scan_ledger_sweep()
        self.scan_stage_receipt_sweep()
        return results

    def scan_retrieval_alerts(self) -> dict[str, Any] | None:
        """Evaluate the bounded retrieval alerts on the existing periodic seam."""
        if self._retrieval_alerts is None:
            return None
        try:
            return self._retrieval_alerts()
        except Exception:
            return None

    def scan_daily_briefs(self) -> int:
        if self._daily_briefs is None:
            return 0
        try:
            return self._daily_briefs()
        except Exception:
            return 0

    def scan_evidence_sweep(self) -> int:
        """Run the bounded orphan-evidence sweep on the periodic maintenance seam."""
        if self._evidence_sweep is None:
            return 0
        try:
            return self._evidence_sweep()
        except Exception as error:
            # Fixed, content-free signal: only the exception class, never ids,
            # payload text or raw database messages.
            _logger.warning("evidence_sweep_failed error_type=%s", type(error).__name__)
            return 0

    def scan_ledger_sweep(self) -> int:
        """Run the bounded expired-ledger purge on the periodic maintenance seam."""
        if self._ledger_sweep is None:
            return 0
        try:
            return self._ledger_sweep()
        except Exception as error:
            # Fixed, content-free signal: only the exception class, never ids,
            # payload text or raw database messages.
            _logger.warning("ledger_sweep_failed error_type=%s", type(error).__name__)
            return 0

    def scan_stage_receipt_sweep(self) -> int:
        """Run the bounded staged-receipt expiry/tombstone sweep."""
        if self._stage_receipt_sweep is None:
            return 0
        try:
            return self._stage_receipt_sweep()
        except Exception as error:
            # Fixed, content-free signal: never ids, payload text or raw DB text.
            _logger.warning("stage_receipt_sweep_failed error_type=%s", type(error).__name__)
            return 0

    def scan_inbox(self, *, force: bool = False) -> list[dict[str, Any]]:
        if self._inbox_dir is None:
            return []
        now = datetime.now(UTC)
        if (
            not force
            and self._inbox_last_scan is not None
            and self._inbox_last_scan + timedelta(seconds=self._interval) > now
        ):
            return []
        self._inbox_last_scan = now
        try:
            from ..study.inbox import InboxService

            entries = InboxService(self._inbox_dir).scan()
        except (OSError, ValueError):
            return []
        signature = tuple((entry.filename, entry.modified_at) for entry in entries)
        if signature != self._inbox_signature:
            self._inbox_signature = signature
            self._publish(
                WsTopic.inbox(),
                {
                    "event": "staged",
                    "count": len(entries),
                    "entries": [
                        {
                            "filename": entry.filename,
                            "kind": entry.kind,
                            "title": entry.title,
                            "ok": entry.ok,
                            "question_count": entry.question_count,
                        }
                        for entry in entries
                    ],
                },
            )
        return [
            {
                "filename": entry.filename,
                "kind": entry.kind,
                "title": entry.title,
                "ok": entry.ok,
                "question_count": entry.question_count,
                "problems": entry.problems,
            }
            for entry in entries
        ]

    def _scan_one(self, profile_id: str, source_id: str) -> dict[str, int] | None:
        try:
            with self._session_factory() as session:
                service = SourcesService(session, self._blobs, settings=self._settings)
                stats = service.scan(profile_id, source_id).stats
                pending = list(
                    session.scalars(
                        select(Material.id).where(
                            Material.source_id == source_id,
                            Material.status == "pending",
                        )
                    )
                )
                for material_id in pending:
                    JobRunner.enqueue(session, "ingest", {"material_id": material_id})
                session.commit()
        except (SourcesError, OSError, ValueError):
            with (
                contextlib.suppress(Exception),
                self._session_factory() as session,
            ):
                session.rollback()
                source = session.get(MaterialSource, source_id)
                if source is not None and source.last_scan_error is None:
                    source.last_scan_error = "scan failed"
                    session.commit()
            return None
        self._jobs.wake()
        self._publish(WsTopic.source(source_id), {"event": "scanned", **stats})
        return stats
