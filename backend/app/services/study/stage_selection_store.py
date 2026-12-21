"""App-owned volatile store for staged selection payloads (plan 243 H1B).

The payload is held only in the long-lived Study app process's memory: never
persisted to SQLite/PostgreSQL, blobs, files under the data dir, backups or
logs. The store is bounded (global/per-profile live caps, total payload bytes
cap, per-binding sliding-window rate limit) and expires after the draft TTL.
``__repr__`` redacts selection content. Keyset methods return deep copies.
"""

from __future__ import annotations

import copy
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

STAGE_TTL_SECONDS = 600
STAGE_TOMBSTONE_SECONDS = 86_400
STAGE_APPROVAL_MAX_SECONDS = 300
STAGE_MAX_ARGUMENT_BYTES = 65_536
STAGE_MAX_GLOBAL_LIVE = 128
STAGE_MAX_PER_PROFILE = 20
STAGE_MAX_TOTAL_BYTES = 8 * 1024 * 1024
STAGE_BINDING_RATE_MAX = 10
STAGE_BINDING_RATE_WINDOW_SECONDS = 60.0
STAGE_SWEEP_INTERVAL_SECONDS = 1.0


def _now() -> datetime:
    return datetime.now(UTC)


class StageStoreError(Exception):
    code = "rate_limited"
    status = 429

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code


class StageStoreCapacity(StageStoreError):
    pass


class StageStoreRateLimited(StageStoreError):
    pass


class StageStoreUnavailable(StageStoreError):
    code = "stage_unavailable"
    status = 503


@dataclass
class StagePayload:
    receipt_id: str
    profile_id: str
    user_id: str
    binding_id: str
    binding_epoch: int
    client_id: str
    client_kind: str
    created_via: str
    intent: str
    question: str | None
    selection: dict[str, Any]
    suggested_course_id: str | None
    suggested_node_id: str | None
    byte_size: int
    claim_mac_version: str | None
    created_at: datetime
    expires_at: datetime
    claim_session_hash: str | None = None

    def __repr__(self) -> str:
        kind = self.selection.get("kind") if isinstance(self.selection, dict) else None
        redacted = self.selection.get("redacted") if isinstance(self.selection, dict) else None
        return (
            f"StagePayload(receipt_id={self.receipt_id!r}, intent={self.intent!r}, "
            f"selection_kind={kind!r}, redacted={redacted!r}, "
            f"byte_size={self.byte_size!r}, expires_at={self.expires_at!r})"
        )

    __str__ = __repr__

    def copy(self) -> StagePayload:
        return StagePayload(
            receipt_id=self.receipt_id,
            profile_id=self.profile_id,
            user_id=self.user_id,
            binding_id=self.binding_id,
            binding_epoch=self.binding_epoch,
            client_id=self.client_id,
            client_kind=self.client_kind,
            created_via=self.created_via,
            intent=self.intent,
            question=self.question,
            selection=copy.deepcopy(self.selection),
            suggested_course_id=self.suggested_course_id,
            suggested_node_id=self.suggested_node_id,
            byte_size=self.byte_size,
            claim_mac_version=self.claim_mac_version,
            created_at=self.created_at,
            expires_at=self.expires_at,
            claim_session_hash=self.claim_session_hash,
        )


@dataclass
class _Entry:
    payload: StagePayload
    state: str = "pending"  # pending | live
    session_version: str | None = None
    session_hash: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class StageSelectionStore:
    """Thread-safe, process-local staged selection payload store."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, _Entry] = {}
        self._by_user: dict[str, set[str]] = {}
        self._by_profile: dict[str, set[str]] = {}
        self._by_binding: dict[str, set[str]] = {}
        self._by_session: dict[tuple[str, str], set[str]] = {}
        self._binding_hits: dict[str, deque[float]] = {}
        self._sweeper_stop = threading.Event()
        self._sweeper_thread: threading.Thread | None = None
        self._sweeper_interval = STAGE_SWEEP_INTERVAL_SECONDS

    # -- reverse indices -------------------------------------------------
    def _index_add(self, entry: _Entry) -> None:
        payload = entry.payload
        self._by_user.setdefault(payload.user_id, set()).add(payload.receipt_id)
        self._by_profile.setdefault(payload.profile_id, set()).add(payload.receipt_id)
        self._by_binding.setdefault(payload.binding_id, set()).add(payload.receipt_id)
        if entry.session_version is not None and entry.session_hash is not None:
            self._by_session.setdefault((entry.session_version, entry.session_hash), set()).add(
                payload.receipt_id
            )

    def _index_remove(self, entry: _Entry) -> None:
        payload = entry.payload
        for table, user_key in (
            (self._by_user, payload.user_id),
            (self._by_profile, payload.profile_id),
            (self._by_binding, payload.binding_id),
        ):
            bucket = table.get(user_key)
            if bucket is not None:
                bucket.discard(payload.receipt_id)
                if not bucket:
                    table.pop(user_key, None)
        if entry.session_version is not None and entry.session_hash is not None:
            session_key = (entry.session_version, entry.session_hash)
            bucket = self._by_session.get(session_key)
            if bucket is not None:
                bucket.discard(payload.receipt_id)
                if not bucket:
                    self._by_session.pop(session_key, None)

    def _drop_locked(self, receipt_id: str) -> _Entry | None:
        entry = self._entries.pop(receipt_id, None)
        if entry is not None:
            self._index_remove(entry)
        return entry

    def _purge_locked(self, now: datetime) -> int:
        stale = [
            receipt_id
            for receipt_id, entry in self._entries.items()
            if entry.payload.expires_at <= now
        ]
        for receipt_id in stale:
            self._drop_locked(receipt_id)
        if stale:
            for binding_id, hits in list(self._binding_hits.items()):
                if not hits:
                    self._binding_hits.pop(binding_id, None)
        return len(stale)

    def purge_expired(self, now: datetime | None = None) -> int:
        moment = now or _now()
        with self._lock:
            return self._purge_locked(moment)

    # -- sweeper --------------------------------------------------------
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
                name="stage-selection-sweeper",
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

    # -- capacity/rate --------------------------------------------------
    def _check_rate_locked(self, binding_id: str, now: datetime) -> None:
        moment = now.timestamp()
        cutoff = moment - STAGE_BINDING_RATE_WINDOW_SECONDS
        hits = self._binding_hits.setdefault(binding_id, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= STAGE_BINDING_RATE_MAX:
            raise StageStoreRateLimited("stage rate limit reached")
        hits.append(moment)

    def _check_capacity_locked(self, payload: StagePayload) -> None:
        entries = list(self._entries.values())
        if len(entries) >= STAGE_MAX_GLOBAL_LIVE:
            raise StageStoreCapacity("stage selection capacity is full")
        per_profile = sum(1 for entry in entries if entry.payload.profile_id == payload.profile_id)
        if per_profile >= STAGE_MAX_PER_PROFILE:
            raise StageStoreCapacity("stage selection capacity is full")
        total_bytes = sum(entry.payload.byte_size for entry in entries)
        if total_bytes + payload.byte_size > STAGE_MAX_TOTAL_BYTES:
            raise StageStoreCapacity("stage selection capacity is full")

    def reserve(self, payload: StagePayload, *, now: datetime | None = None) -> str:
        moment = now or _now()
        with self._lock:
            self._purge_locked(moment)
            self._check_rate_locked(payload.binding_id, moment)
            self._check_capacity_locked(payload)
            if payload.receipt_id in self._entries:
                raise StageStoreCapacity("stage receipt already exists")
            entry = _Entry(payload=payload.copy(), state="pending")
            self._entries[payload.receipt_id] = entry
            return payload.receipt_id

    def commit(self, receipt_id: str) -> bool:
        with self._lock:
            entry = self._entries.get(receipt_id)
            if entry is None:
                return False
            if entry.state == "live":
                return True
            entry.state = "live"
            self._index_add(entry)
            return True

    def rollback(self, receipt_id: str) -> bool:
        with self._lock:
            entry = self._entries.get(receipt_id)
            if entry is None:
                return False
            if entry.state == "live":
                self._index_remove(entry)
            self._entries.pop(receipt_id, None)
            return True

    def put(self, payload: StagePayload, *, now: datetime | None = None) -> str:
        receipt_id = self.reserve(payload, now=now)
        self.commit(receipt_id)
        return receipt_id

    # -- read -----------------------------------------------------------
    def _live_entry_locked(self, receipt_id: str, now: datetime) -> _Entry | None:
        entry = self._entries.get(receipt_id)
        if entry is None:
            return None
        if entry.state != "live":
            return None
        if entry.payload.expires_at <= now:
            self._drop_locked(receipt_id)
            return None
        return entry

    def get(self, receipt_id: str, *, now: datetime | None = None) -> StagePayload | None:
        moment = now or _now()
        with self._lock:
            entry = self._live_entry_locked(receipt_id, moment)
            if entry is None:
                return None
            return entry.payload.copy()

    def peek(self, receipt_id: str, *, now: datetime | None = None) -> StagePayload | None:
        return self.get(receipt_id, now=now)

    def has_payload(self, receipt_id: str, *, now: datetime | None = None) -> bool:
        moment = now or _now()
        with self._lock:
            return self._live_entry_locked(receipt_id, moment) is not None

    def entry_ids(self, *, now: datetime | None = None) -> set[str]:
        moment = now or _now()
        with self._lock:
            self._purge_locked(moment)
            return {
                receipt_id for receipt_id, entry in self._entries.items() if entry.state == "live"
            }

    # -- claim index ----------------------------------------------------
    def claim(
        self,
        receipt_id: str,
        *,
        claim_mac_version: str,
        session_hash: str,
    ) -> bool:
        with self._lock:
            entry = self._entries.get(receipt_id)
            if entry is None or entry.state != "live":
                return False
            if entry.session_version is not None or entry.session_hash is not None:
                prior_key = (entry.session_version or "", entry.session_hash or "")
                bucket = self._by_session.get(prior_key)
                if bucket is not None:
                    bucket.discard(receipt_id)
                    if not bucket:
                        self._by_session.pop(prior_key, None)
            entry.session_version = claim_mac_version
            entry.session_hash = session_hash
            entry.payload.claim_mac_version = claim_mac_version
            entry.payload.claim_session_hash = session_hash
            self._by_session.setdefault((claim_mac_version, session_hash), set()).add(receipt_id)
            return True

    def release_claim(
        self,
        receipt_id: str,
        *,
        claim_mac_version: str | None = None,
        session_hash: str | None = None,
    ) -> bool:
        with self._lock:
            entry = self._entries.get(receipt_id)
            if entry is None:
                return False
            if (claim_mac_version is not None or session_hash is not None) and (
                entry.session_version != claim_mac_version or entry.session_hash != session_hash
            ):
                return False
            if entry.session_version is not None and entry.session_hash is not None:
                key = (entry.session_version, entry.session_hash)
                bucket = self._by_session.get(key)
                if bucket is not None:
                    bucket.discard(receipt_id)
                    if not bucket:
                        self._by_session.pop(key, None)
            entry.session_version = None
            entry.session_hash = None
            entry.payload.claim_mac_version = None
            entry.payload.claim_session_hash = None
            return True

    # -- clear ----------------------------------------------------------
    def clear(self, receipt_id: str) -> bool:
        with self._lock:
            return self._drop_locked(receipt_id) is not None

    def clear_many(self, receipt_ids: list[str] | set[str] | tuple[str, ...]) -> int:
        removed = 0
        with self._lock:
            for receipt_id in receipt_ids:
                if self._drop_locked(receipt_id) is not None:
                    removed += 1
        return removed

    def _clear_ids_locked(self, ids: set[str]) -> int:
        removed = 0
        for receipt_id in list(ids):
            if self._drop_locked(receipt_id) is not None:
                removed += 1
        return removed

    def clear_binding(self, binding_id: str) -> int:
        with self._lock:
            ids = set(self._by_binding.get(binding_id, set()))
            return self._clear_ids_locked(ids)

    def clear_profile(self, profile_id: str) -> int:
        with self._lock:
            ids = set(self._by_profile.get(profile_id, set()))
            return self._clear_ids_locked(ids)

    def clear_user(self, user_id: str) -> int:
        with self._lock:
            ids = set(self._by_user.get(user_id, set()))
            return self._clear_ids_locked(ids)

    @staticmethod
    def _family_hashes_for_versions(
        domain: str, value: str, versions: set[str]
    ) -> tuple[set[str], set[str]]:
        from ..platform.evidence import EvidenceUnavailable, stage_domain_mac_for_version

        hashes: set[str] = set()
        unreadable: set[str] = set()
        for version in sorted(versions):
            try:
                hashes.add(stage_domain_mac_for_version(domain, value, version))
            except EvidenceUnavailable:
                unreadable.add(version)
        return hashes, unreadable

    def clear_session_family(self, family_id: str) -> int:
        from ..platform.evidence import STAGE_SESSION_FAMILY_DOMAIN

        with self._lock:
            versions = {version for version, _session_hash in self._by_session}
            if not versions:
                return 0
            hashes, unreadable = self._family_hashes_for_versions(
                STAGE_SESSION_FAMILY_DOMAIN, family_id, versions
            )
            ids: set[str] = set()
            for (version, session_hash), bucket in list(self._by_session.items()):
                if version in unreadable or session_hash in hashes:
                    ids.update(bucket)
            return self._clear_ids_locked(ids)

    def clear_session_hash(self, session_hash: str) -> int:
        with self._lock:
            ids: set[str] = set()
            for (_version, candidate), bucket in self._by_session.items():
                if candidate == session_hash:
                    ids.update(bucket)
            return self._clear_ids_locked(ids)

    def clear_user_except_family(self, user_id: str, family_id: str | None) -> int:
        from ..platform.evidence import STAGE_SESSION_FAMILY_DOMAIN

        with self._lock:
            user_ids = list(self._by_user.get(user_id, set()))
            if not user_ids:
                return 0
            versions = {
                entry.session_version
                for receipt_id in user_ids
                if (entry := self._entries.get(receipt_id)) is not None
                and entry.session_version is not None
            }
            keep_hashes: set[str] = set()
            unreadable: set[str] = set()
            if family_id and versions:
                keep_hashes, unreadable = self._family_hashes_for_versions(
                    STAGE_SESSION_FAMILY_DOMAIN, family_id, versions
                )
            removed = 0
            for receipt_id in user_ids:
                entry = self._entries.get(receipt_id)
                if entry is None:
                    continue
                if (
                    entry.session_version is not None
                    and entry.session_version not in unreadable
                    and entry.session_hash is not None
                    and entry.session_hash in keep_hashes
                ):
                    continue
                if self._drop_locked(receipt_id) is not None:
                    removed += 1
            return removed

    def clear_all(self) -> int:
        with self._lock:
            count = len(self._entries)
            self._entries.clear()
            self._by_user.clear()
            self._by_profile.clear()
            self._by_binding.clear()
            self._by_session.clear()
            self._binding_hits.clear()
            return count

    reset = clear_all

    # -- counters -------------------------------------------------------
    def live_count(self, *, now: datetime | None = None) -> int:
        moment = now or _now()
        with self._lock:
            self._purge_locked(moment)
            return sum(1 for entry in self._entries.values() if entry.state == "live")

    def pending_count(self, *, now: datetime | None = None) -> int:
        moment = now or _now()
        with self._lock:
            self._purge_locked(moment)
            return sum(1 for entry in self._entries.values() if entry.state == "pending")

    def entry_count(self, *, now: datetime | None = None) -> int:
        moment = now or _now()
        with self._lock:
            self._purge_locked(moment)
            return len(self._entries)

    def raw_entry_count(self) -> int:
        """Non-mutating pre-purge entry count for audit pre-state capture."""
        with self._lock:
            return len(self._entries)

    def __repr__(self) -> str:
        with self._lock:
            live = sum(1 for e in self._entries.values() if e.state == "live")
            pending = sum(1 for e in self._entries.values() if e.state == "pending")
            return f"StageSelectionStore(live={live}, pending={pending})"


__all__ = [
    "STAGE_APPROVAL_MAX_SECONDS",
    "STAGE_BINDING_RATE_MAX",
    "STAGE_BINDING_RATE_WINDOW_SECONDS",
    "STAGE_MAX_ARGUMENT_BYTES",
    "STAGE_MAX_GLOBAL_LIVE",
    "STAGE_MAX_PER_PROFILE",
    "STAGE_MAX_TOTAL_BYTES",
    "STAGE_SWEEP_INTERVAL_SECONDS",
    "STAGE_TOMBSTONE_SECONDS",
    "STAGE_TTL_SECONDS",
    "StagePayload",
    "StageSelectionStore",
    "StageStoreCapacity",
    "StageStoreError",
    "StageStoreRateLimited",
    "StageStoreUnavailable",
]
