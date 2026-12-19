import threading
from collections.abc import Callable
from typing import Any, cast

import structlog
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import sanitize_error_detail

from ..core.events import EventBus
from ..core.vocab import JobStatus, JobType, WsTopic
from ..domain.models import Job, utcnow
from ..services.progress import bound_progress_detail
from .cancellation import (
    CANCELLED_ERROR,
    JobCancelled,
    clear_cancel,
    is_cancel_requested,
)
from .payloads import (
    ArtifactRenderPayload,
    ChatTurnPayload,
    ComposePayload,
    DrawingOcrPayload,
    GenesisPayload,
    ImageOcrPayload,
    IngestPayload,
    LectureTranscribePayload,
    PostprocessPayload,
    UrlImportPayload,
)

logger = structlog.get_logger(__name__)

ProgressReporter = Callable[..., None]
JobHandler = Callable[[Session, Job, ProgressReporter], None]
GroupKey = Callable[[Job], str | None]

INTERRUPTED_ERROR = "interrupted: the backend restarted before this job finished — please retry"

VECTOR_JOB_TYPES = frozenset(
    {
        JobType.VECTOR_REINDEX.value,
        JobType.VECTOR_MAINTENANCE.value,
        JobType.VECTOR_CUTOVER.value,
    }
)


class JobError(Exception):
    pass


class JobRunner:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        bus: EventBus,
        handlers: dict[str, JobHandler],
        poll_interval: float = 0.2,
        workers: int = 4,
        job_timeout_sec: float | None = None,
        group_key: GroupKey | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._bus = bus
        self._handlers = handlers
        self._poll_interval = poll_interval
        self._workers = max(1, workers)
        self._job_timeout_sec = job_timeout_sec
        self._group_key = group_key
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        if self._threads:
            return
        reclaimed = self._reclaim_interrupted()
        if reclaimed:
            logger.warning(
                "reclaimed_interrupted_jobs",
                count=reclaimed,
            )
        for index in range(self._workers):
            thread = threading.Thread(target=self._run, name=f"job-worker-{index}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        for thread in self._threads:
            thread.join(timeout=timeout)
        self._threads = []

    def wake(self) -> None:
        self._wake.set()

    def has_handler(self, job_type: str) -> bool:
        return job_type in self._handlers

    @property
    def handler_types(self) -> frozenset[str]:
        return frozenset(self._handlers)

    def retriable_handlers(self) -> frozenset[str]:
        return frozenset(self._handlers) - {JobType.CHAT_TURN}

    def publish_progress(self, job_id: str, progress: int, stage: str, status: str) -> None:
        self._bus.publish_threadsafe(
            WsTopic.jobs(job_id), {"progress": progress, "stage": stage, "status": status}
        )

    def _reclaim_interrupted(self) -> int:
        with self._session_factory() as session:
            result = session.execute(
                update(Job)
                .where(Job.status == "running")
                .values(status=JobStatus.FAILED, error=INTERRUPTED_ERROR, finished_at=utcnow())
            )
            session.commit()
            return int(cast(Any, result).rowcount or 0)

    def _group_of(self, job: Job) -> str | None:
        if self._group_key is None:
            return None
        try:
            return self._group_key(job)
        except Exception:
            return None

    def _blocked_by_group(self, session: Session, job: Job) -> bool:
        group = self._group_of(job)
        if group is None:
            return False
        earlier = session.scalars(
            select(Job)
            .where(
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                or_(
                    Job.created_at < job.created_at,
                    and_(Job.created_at == job.created_at, Job.id < job.id),
                ),
                Job.type == job.type,
            )
            .order_by(Job.created_at, Job.id)
            .limit(100)
        ).all()
        return any(self._group_of(other) == group for other in earlier)

    def _claim_next(self) -> Job | None:
        with self._session_factory() as session:
            candidates = session.scalars(
                select(Job)
                .where(Job.status == JobStatus.QUEUED)
                .order_by(Job.created_at, Job.id)
                .limit(25)
            ).all()
            for job in candidates:
                if self._blocked_by_group(session, job):
                    continue
                values: dict[str, Any] = {
                    "status": "running",
                    "started_at": utcnow(),
                }
                if job.type in VECTOR_JOB_TYPES:
                    values["heartbeat_at"] = utcnow()
                claimed = session.execute(
                    update(Job)
                    .where(Job.id == job.id, Job.status == JobStatus.QUEUED)
                    .values(**values)
                )
                session.commit()
                if not bool(cast(Any, claimed).rowcount):
                    continue
                clear_cancel(job.id)
                session.refresh(job)
                session.expunge(job)
                return job
            return None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._claim_next()
            except Exception as error:
                sanitized = sanitize_error_detail(str(error))
                logger.exception("job_claim_failed", error=sanitized)
                self._wake.wait(self._poll_interval)
                self._wake.clear()
                continue
            if job is None:
                self._wake.wait(self._poll_interval)
                self._wake.clear()
                continue
            self._execute(job)

    def _execute(self, job: Job) -> None:
        self.publish_progress(job.id, job.progress or 0, job.stage or "", "running")
        handler_thread = threading.Thread(
            target=self._run_handler,
            args=(job.id, job.type),
            name=f"job-{job.id}",
            daemon=True,
        )
        handler_thread.start()
        if self._job_timeout_sec is None:
            handler_thread.join()
            return
        handler_thread.join(timeout=self._job_timeout_sec)
        if handler_thread.is_alive():
            logger.error(
                "job_timed_out",
                job_id=job.id,
                job_type=job.type,
                timeout_sec=self._job_timeout_sec,
            )
            self._mark_failed(job.id, f"timed out after {int(self._job_timeout_sec)}s")

    def _run_handler(self, job_id: str, job_type: str) -> None:
        handler = self._handlers.get(job_type)
        try:
            if is_cancel_requested(job_id):
                self._mark_cancelled(job_id, CANCELLED_ERROR)
                return
            with self._session_factory() as session:
                job_row = session.get(Job, job_id)
                if job_row is None:
                    return
                if job_row.status != JobStatus.RUNNING:
                    return

                def report(
                    progress: int,
                    stage: str,
                    detail: dict[str, Any] | None = None,
                ) -> None:
                    if is_cancel_requested(job_id):
                        raise JobCancelled(CANCELLED_ERROR)
                    job_row.progress = max(0, min(100, progress))
                    job_row.stage = stage
                    bounded = bound_progress_detail(detail)
                    if bounded is not None:
                        job_row.progress_detail = cast(Any, bounded)
                    if job_row.type in VECTOR_JOB_TYPES:
                        job_row.heartbeat_at = utcnow()
                    session.commit()
                    self.publish_progress(job_id, progress, stage, "running")

                try:
                    if handler is None:
                        raise JobError(f"no handler registered for job type '{job_type}'")
                    handler(session, job_row, report)
                    session.expire(job_row, ["status", "progress", "stage", "finished_at"])
                    if job_row.status == JobStatus.RUNNING:
                        job_row.status = JobStatus.DONE
                        job_row.progress = 100
                        job_row.finished_at = utcnow()
                        if job_row.type in VECTOR_JOB_TYPES:
                            job_row.heartbeat_at = job_row.finished_at
                            job_row.lock_key = None
                            job_row.cancel_requested = False
                        job_row.progress_detail = None
                        session.commit()
                        self.publish_progress(job_id, 100, job_row.stage or "", "done")
                        logger.info("job_done", job_id=job_id, job_type=job_type)
                except JobCancelled:
                    session.rollback()
                    self._mark_cancelled(job_id, CANCELLED_ERROR)
                except Exception as error:
                    session.rollback()
                    sanitized = sanitize_error_detail(str(error))
                    logger.exception(
                        "job_failed", job_id=job_id, job_type=job_type, error=sanitized
                    )
                    self._mark_failed(job_id, str(error))
        except Exception as error:
            sanitized = sanitize_error_detail(str(error))
            logger.exception("job_handler_setup_failed", job_id=job_id, error=sanitized)
            self._mark_failed(job_id, str(error))
        finally:
            clear_cancel(job_id)

    def _mark_cancelled(self, job_id: str, error: str) -> None:
        with self._session_factory() as session:
            cancelled = session.get(Job, job_id)
            if cancelled is None:
                return
            if cancelled.status not in (JobStatus.QUEUED, JobStatus.RUNNING):
                return
            cancelled.status = JobStatus.CANCELLED
            cancelled.error = sanitize_error_detail(str(error), 4000)
            cancelled.finished_at = utcnow()
            if cancelled.type in VECTOR_JOB_TYPES:
                cancelled.heartbeat_at = cancelled.finished_at
                cancelled.lock_key = None
                cancelled.cancel_requested = False
            session.commit()
            self._bus.publish_threadsafe(
                WsTopic.jobs(job_id),
                {
                    "progress": cancelled.progress or 0,
                    "stage": "cancelled",
                    "status": JobStatus.CANCELLED,
                },
            )
            logger.info("job_cancelled", job_id=job_id)

    def _mark_failed(self, job_id: str, error: str) -> None:
        with self._session_factory() as session:
            failed = session.get(Job, job_id)
            if failed is None:
                return
            failed.status = JobStatus.FAILED
            failed.error = sanitize_error_detail(str(error), 4000)
            failed.finished_at = utcnow()
            if failed.type in VECTOR_JOB_TYPES:
                failed.heartbeat_at = failed.finished_at
                failed.lock_key = None
                failed.cancel_requested = False
            session.commit()
            self._bus.publish_threadsafe(
                WsTopic.jobs(job_id),
                {
                    "progress": failed.progress or 0,
                    "stage": "failed",
                    "status": JobStatus.FAILED,
                    "error": sanitize_error_detail(str(error), 500),
                },
            )

    @staticmethod
    def enqueue(
        session: Session,
        job_type: str,
        payload: IngestPayload
        | PostprocessPayload
        | ChatTurnPayload
        | DrawingOcrPayload
        | ImageOcrPayload
        | GenesisPayload
        | ComposePayload
        | ArtifactRenderPayload
        | LectureTranscribePayload
        | UrlImportPayload,
    ) -> Job:
        job = Job(type=job_type, payload=dict(payload), status=JobStatus.QUEUED, progress=0)
        session.add(job)
        session.flush()
        return job
