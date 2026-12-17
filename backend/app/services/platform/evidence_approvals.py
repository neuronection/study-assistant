"""Volatile in-memory evidence preview approval store (plan 115 S1 W2).

The store is process-local and deliberately never persisted: raw tokens are
returned once from the preview endpoint and only their SHA-256 hash is held
here. Pending entries expire after five minutes, clear their content and keep
a small tombstone until the tombstone TTL elapses. Capacity is enforced by
refusing new entries (429) rather than evicting unexpired ones.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import secrets
import threading
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

EVIDENCE_APPROVAL_TTL_SECONDS = 300
EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS = 300
EVIDENCE_APPROVAL_MAX_PENDING = 128
EVIDENCE_APPROVAL_MAX_PER_PROFILE = 16
EVIDENCE_APPROVAL_MAX_BYTES = 8 * 1024 * 1024
EVIDENCE_APPROVAL_MAX_ENTRIES = 256
EVIDENCE_APPROVAL_SWEEP_INTERVAL_SECONDS = 1.0
EVIDENCE_PREVIEW_MAX_PER_PROFILE = 20
EVIDENCE_PREVIEW_WINDOW_SECONDS = 60
EVIDENCE_PREVIEW_MAX_CONCURRENT_PER_PROFILE = 2
THEORY_MAX_PASSAGES = 6
THEORY_PREVIEW_EXCERPT_CHARS = 1200
THEORY_PASSAGE_MAX_BYTES = 16000
THEORY_MAX_QUERY_CHARS = 500


def _now() -> datetime:
    return datetime.now(UTC)


class ApprovalStoreError(Exception):
    status_code = 409
    code = "approval_invalid"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class ApprovalInvalid(ApprovalStoreError):
    status_code = 409
    code = "approval_invalid"


class ApprovalStale(ApprovalStoreError):
    status_code = 409
    code = "approval_stale"


class ApprovalConsumed(ApprovalStoreError):
    status_code = 409
    code = "approval_consumed"


class ApprovalExpired(ApprovalStoreError):
    status_code = 410
    code = "approval_expired"


class ApprovalCapacity(ApprovalStoreError):
    status_code = 429
    code = "approval_capacity"


class PreviewRateLimited(ApprovalStoreError):
    status_code = 429
    code = "preview_rate_limited"


@dataclass
class ApprovalRecord:
    token_hash: str
    profile_id: str
    user_id: str
    chat_session_id: str
    intent: str
    mode: str
    question_canonical: str
    retention: str
    input_snapshot: dict[str, Any]
    provider_config_digest: str
    history_digest: str | None
    theory_passages: list[dict[str, Any]] = field(default_factory=list)
    theory_set_digest: str | None = None
    created_at: datetime = field(default_factory=lambda: _now())
    expires_at: datetime = field(
        default_factory=lambda: _now() + timedelta(seconds=EVIDENCE_APPROVAL_TTL_SECONDS)
    )
    state: str = "pending"
    tombstone_until: datetime | None = None
    payload_bytes: int = 0

    def __repr__(self) -> str:
        return (
            f"ApprovalRecord(state={self.state!r}, intent={self.intent!r}, "
            f"mode={self.mode!r}, expires_at={self.expires_at!r}, "
            f"tombstone_until={self.tombstone_until!r})"
        )


def _payload_size(record: ApprovalRecord) -> int:
    payload = {
        "question_canonical": record.question_canonical,
        "input_snapshot": record.input_snapshot,
        "theory_passages": record.theory_passages,
        "theory_set_digest": record.theory_set_digest,
        "history_digest": record.history_digest,
        "provider_config_digest": record.provider_config_digest,
    }
    try:
        return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        return len(str(payload).encode("utf-8"))


def _clear_payload(record: ApprovalRecord) -> None:
    record.question_canonical = ""
    record.input_snapshot = {}
    record.theory_passages = []
    record.theory_set_digest = None
    record.history_digest = None
    record.payload_bytes = 0


class EvidenceApprovalStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._records: dict[str, ApprovalRecord] = {}
        self._preview_hits: dict[str, deque[float]] = {}
        self._preview_concurrent: dict[str, int] = {}
        self._sweeper_stop = threading.Event()
        self._sweeper_thread: threading.Thread | None = None
        self._sweeper_interval = EVIDENCE_APPROVAL_SWEEP_INTERVAL_SECONDS

    def _purge_locked(self, now: datetime) -> None:
        stale: list[str] = []
        for token_hash, record in self._records.items():
            if record.state == "pending" and now >= record.expires_at:
                _clear_payload(record)
                record.state = "expired"
                record.tombstone_until = record.expires_at + timedelta(
                    seconds=EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS
                )
            if (
                record.state in {"consumed", "expired"}
                and record.tombstone_until is not None
                and now >= record.tombstone_until
            ):
                stale.append(token_hash)
        for token_hash in stale:
            self._records.pop(token_hash, None)

    def purge_expired(self, now: datetime | None = None) -> int:
        moment = now or _now()
        with self._lock:
            before = {
                key: (record.state, record.payload_bytes, record.tombstone_until)
                for key, record in self._records.items()
            }
            self._purge_locked(moment)
            after = {
                key: (record.state, record.payload_bytes, record.tombstone_until)
                for key, record in self._records.items()
            }
            return sum(1 for key, value in before.items() if after.get(key) != value)

    def _sweep_loop(self) -> None:
        while not self._sweeper_stop.wait(self._sweeper_interval):
            try:
                self.purge_expired()
            except Exception:
                continue

    def start_sweeper(self, interval: float | None = None) -> None:
        with self._lock:
            if self._sweeper_thread is not None and self._sweeper_thread.is_alive():
                return
            if interval is not None:
                self._sweeper_interval = max(0.01, float(interval))
            self._sweeper_stop.clear()
            thread = threading.Thread(
                target=self._sweep_loop,
                name="evidence-approval-sweeper",
                daemon=True,
            )
            self._sweeper_thread = thread
            thread.start()

    def stop_sweeper(self, timeout: float = 2.0) -> None:
        with self._lock:
            thread = self._sweeper_thread
            self._sweeper_stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            if self._sweeper_thread is thread:
                self._sweeper_thread = None

    def _advance_locked(self, record: ApprovalRecord, now: datetime) -> bool:
        if record.state == "pending" and now >= record.expires_at:
            _clear_payload(record)
            record.state = "expired"
            record.tombstone_until = record.expires_at + timedelta(
                seconds=EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS
            )
        if (
            record.state in {"consumed", "expired"}
            and record.tombstone_until is not None
            and now >= record.tombstone_until
        ):
            self._records.pop(record.token_hash, None)
            return False
        return True

    def issue(
        self,
        *,
        profile_id: str,
        user_id: str,
        chat_session_id: str,
        intent: str,
        mode: str,
        question_canonical: str,
        retention: str,
        input_snapshot: dict[str, Any],
        provider_config_digest: str,
        history_digest: str | None,
        theory_passages: list[dict[str, Any]] | None = None,
        theory_set_digest: str | None = None,
    ) -> tuple[str, datetime]:
        now = _now()
        with self._lock:
            self._purge_locked(now)
            pending = [record for record in self._records.values() if record.state == "pending"]
            if len(pending) >= EVIDENCE_APPROVAL_MAX_PENDING:
                raise ApprovalCapacity("approval capacity is full")
            per_profile = sum(1 for record in pending if record.profile_id == profile_id)
            if per_profile >= EVIDENCE_APPROVAL_MAX_PER_PROFILE:
                raise ApprovalCapacity("approval capacity is full")
            if len(self._records) >= EVIDENCE_APPROVAL_MAX_ENTRIES:
                raise ApprovalCapacity("approval capacity is full")
            token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            record = ApprovalRecord(
                token_hash=token_hash,
                profile_id=profile_id,
                user_id=user_id,
                chat_session_id=chat_session_id,
                intent=intent,
                mode=mode,
                question_canonical=question_canonical,
                retention=retention,
                input_snapshot=copy.deepcopy(input_snapshot),
                provider_config_digest=provider_config_digest,
                history_digest=history_digest,
                theory_passages=copy.deepcopy(theory_passages or []),
                theory_set_digest=theory_set_digest,
                created_at=now,
                expires_at=now + timedelta(seconds=EVIDENCE_APPROVAL_TTL_SECONDS),
                state="pending",
            )
            size = _payload_size(record)
            pending_bytes = sum(record.payload_bytes for record in pending)
            if pending_bytes + size > EVIDENCE_APPROVAL_MAX_BYTES:
                raise ApprovalCapacity("approval capacity is full")
            record.payload_bytes = size
            self._records[token_hash] = record
            return token, record.expires_at

    def peek(self, token: str) -> ApprovalRecord:
        if not isinstance(token, str) or not token:
            raise ApprovalInvalid("approval token is invalid")
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = _now()
        with self._lock:
            self._purge_locked(now)
            record = self._records.get(token_hash)
            if record is None:
                raise ApprovalInvalid("approval token is invalid")
            if not self._advance_locked(record, now):
                raise ApprovalInvalid("approval token is invalid")
            if record.state == "consumed":
                raise ApprovalConsumed("approval token was already used")
            if record.state == "expired":
                raise ApprovalExpired("approval token has expired")
            return copy.deepcopy(record)

    def consume(self, token: str) -> None:
        if not isinstance(token, str) or not token:
            raise ApprovalInvalid("approval token is invalid")
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = _now()
        with self._lock:
            self._purge_locked(now)
            record = self._records.get(token_hash)
            if record is None:
                raise ApprovalInvalid("approval token is invalid")
            if not self._advance_locked(record, now):
                raise ApprovalInvalid("approval token is invalid")
            if record.state == "consumed":
                raise ApprovalConsumed("approval token was already used")
            if record.state == "expired":
                raise ApprovalExpired("approval token has expired")
            if record.state != "pending":
                raise ApprovalInvalid("approval token is invalid")
            _clear_payload(record)
            record.state = "consumed"
            record.tombstone_until = record.expires_at + timedelta(
                seconds=EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS
            )

    def clear_profile(self, profile_id: str) -> int:
        with self._lock:
            self._purge_locked(_now())
            keys = [key for key, record in self._records.items() if record.profile_id == profile_id]
            for key in keys:
                self._records.pop(key, None)
            self._preview_hits.pop(profile_id, None)
            self._preview_concurrent.pop(profile_id, None)
            return len(keys)

    def clear_user(self, user_id: str) -> int:
        with self._lock:
            self._purge_locked(_now())
            keys = [key for key, record in self._records.items() if record.user_id == user_id]
            for key in keys:
                self._records.pop(key, None)
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._preview_hits.clear()
            self._preview_concurrent.clear()

    reset = clear

    def pending_count(self) -> int:
        with self._lock:
            self._purge_locked(_now())
            return sum(1 for record in self._records.values() if record.state == "pending")

    def entry_count(self) -> int:
        with self._lock:
            self._purge_locked(_now())
            return len(self._records)

    @contextlib.contextmanager
    def preview_slot(self, profile_id: str) -> Iterator[None]:
        now_ts = _now().timestamp()
        now = _now()
        with self._lock:
            self._purge_locked(now)
            hits = self._preview_hits.setdefault(profile_id, deque())
            cutoff = now_ts - EVIDENCE_PREVIEW_WINDOW_SECONDS
            while hits and hits[0] <= cutoff:
                hits.popleft()
            concurrent = self._preview_concurrent.get(profile_id, 0)
            if len(hits) >= EVIDENCE_PREVIEW_MAX_PER_PROFILE:
                raise PreviewRateLimited("preview rate limit reached")
            if concurrent >= EVIDENCE_PREVIEW_MAX_CONCURRENT_PER_PROFILE:
                raise PreviewRateLimited("too many previews in progress")
            hits.append(now_ts)
            self._preview_concurrent[profile_id] = concurrent + 1
        try:
            yield
        finally:
            with self._lock:
                remaining = self._preview_concurrent.get(profile_id, 1) - 1
                if remaining > 0:
                    self._preview_concurrent[profile_id] = remaining
                else:
                    self._preview_concurrent.pop(profile_id, None)
