from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.services.platform import evidence_approvals
from app.services.platform.evidence_approvals import (
    EVIDENCE_APPROVAL_MAX_BYTES,
    EVIDENCE_APPROVAL_MAX_ENTRIES,
    EVIDENCE_APPROVAL_MAX_PENDING,
    EVIDENCE_APPROVAL_MAX_PER_PROFILE,
    EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS,
    EVIDENCE_APPROVAL_TTL_SECONDS,
    EVIDENCE_PREVIEW_MAX_CONCURRENT_PER_PROFILE,
    EVIDENCE_PREVIEW_MAX_PER_PROFILE,
    ApprovalCapacity,
    ApprovalConsumed,
    ApprovalExpired,
    ApprovalInvalid,
    ApprovalStale,
    EvidenceApprovalStore,
    PreviewRateLimited,
)


def _issue(
    store: EvidenceApprovalStore,
    *,
    profile_id: str = "p1",
    user_id: str = "u1",
    text: str = "hello",
    question: str = "why",
    theory_passages: list[dict[str, object]] | None = None,
) -> tuple[str, datetime]:
    return store.issue(
        profile_id=profile_id,
        user_id=user_id,
        chat_session_id="s1",
        intent="ask",
        mode="fresh",
        question_canonical=question,
        retention="excerpt",
        input_snapshot={"kind": "text", "text": text, "label": "Label"},
        provider_config_digest="a" * 64,
        history_digest=None,
        theory_passages=theory_passages or [],
        theory_set_digest=None,
    )


def test_store_lifecycle_and_tombstones(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]

    def now() -> datetime:
        return clock[0]

    monkeypatch.setattr(evidence_approvals, "_now", now)
    store = EvidenceApprovalStore()
    token, expires = _issue(store)
    assert expires == clock[0] + timedelta(seconds=EVIDENCE_APPROVAL_TTL_SECONDS)
    record = store.peek(token)
    assert record.state == "pending"
    assert record.question_canonical == "why"
    assert token not in repr(record)
    assert len(token) >= 32

    store.consume(token)
    with pytest.raises(ApprovalConsumed):
        store.peek(token)
    with pytest.raises(ApprovalConsumed):
        store.consume(token)

    clock[0] = expires + timedelta(seconds=EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS + 1)
    with pytest.raises(ApprovalInvalid):
        store.peek(token)

    token2, expires2 = _issue(store)
    clock[0] = expires2 + timedelta(seconds=1)
    with pytest.raises(ApprovalExpired):
        store.peek(token2)
    clock[0] = expires2 + timedelta(seconds=EVIDENCE_APPROVAL_TOMBSTONE_TTL_SECONDS + 1)
    with pytest.raises(ApprovalInvalid):
        store.peek(token2)


def test_store_expiry_clears_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    token, expires = _issue(store, text="secret selection text")
    clock[0] = expires + timedelta(seconds=1)
    with pytest.raises(ApprovalExpired):
        store.peek(token)
    records = list(store._records.values())
    assert records and records[0].state == "expired"
    assert records[0].input_snapshot == {}
    assert records[0].question_canonical == ""
    assert records[0].theory_passages == []
    assert store.pending_count() == 0
    assert store.entry_count() == 1


def test_store_expiry_purges_without_peek_and_clears_all_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    first_token, first_expires = _issue(
        store, text="SECRET-SELECTION-ONE", question="SECRET-QUESTION-ONE"
    )
    second_token, second_expires = _issue(
        store,
        profile_id="p2",
        user_id="u2",
        text="SECRET-SELECTION-TWO",
        question="SECRET-QUESTION-TWO",
        theory_passages=[{"handle": "p1", "text": "SECRET-PASSAGE-TWO"}],
    )
    assert first_token != second_token
    clock[0] = max(first_expires, second_expires) + timedelta(seconds=1)
    # No peek(token): an ordinary store operation purges every expired record.
    assert store.pending_count() == 0
    records = list(store._records.values())
    assert len(records) == 2
    for record in records:
        assert record.state == "expired"
        assert record.input_snapshot == {}
        assert record.question_canonical == ""
        assert record.theory_passages == []
        assert record.payload_bytes == 0
    assert store.entry_count() == 2


def test_store_sweeper_purges_payloads_without_any_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    _token, expires = _issue(store, text="SWEEPER-SECRET-SELECTION")
    clock[0] = expires + timedelta(seconds=1)
    store.start_sweeper(interval=0.01)
    try:
        deadline = time.monotonic() + 2.0
        cleared = False
        while time.monotonic() < deadline:
            records = list(store._records.values())
            if records and records[0].state == "expired" and records[0].input_snapshot == {}:
                cleared = True
                break
            time.sleep(0.01)
        assert cleared is True
        assert records[0].question_canonical == ""
        assert records[0].payload_bytes == 0
    finally:
        store.stop_sweeper()


def test_store_repr_redacts_selection_question_and_passage_payloads() -> None:
    store = EvidenceApprovalStore()
    token, _ = _issue(
        store,
        text="REPR-SELECTION-SECRET",
        question="REPR-QUESTION-SECRET",
        theory_passages=[{"handle": "p1", "text": "REPR-PASSAGE-SECRET"}],
    )
    record = store.peek(token)
    rendered = repr(record)
    assert token not in rendered
    assert "REPR-SELECTION-SECRET" not in rendered
    assert "REPR-QUESTION-SECRET" not in rendered
    assert "REPR-PASSAGE-SECRET" not in rendered
    assert record.state == "pending"


def test_store_unknown_malformed_tokens() -> None:
    store = EvidenceApprovalStore()
    for token in ("", "not-a-real-token", "x" * 200):
        with pytest.raises(ApprovalInvalid):
            store.peek(token)
        with pytest.raises(ApprovalInvalid):
            store.consume(token)


def test_store_per_profile_capacity_without_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    tokens = [_issue(store, profile_id="p1")[0] for _ in range(EVIDENCE_APPROVAL_MAX_PER_PROFILE)]
    with pytest.raises(ApprovalCapacity):
        _issue(store, profile_id="p1")
    store.consume(tokens[0])
    with pytest.raises(ApprovalConsumed):
        store.peek(tokens[0])
    for token in tokens[1:]:
        assert store.peek(token).state == "pending"
    assert store.pending_count() == EVIDENCE_APPROVAL_MAX_PER_PROFILE - 1
    other = _issue(store, profile_id="p2")[0]
    assert store.peek(other).profile_id == "p2"


def test_store_global_pending_and_entry_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    per_profile = EVIDENCE_APPROVAL_MAX_PER_PROFILE
    for index in range(EVIDENCE_APPROVAL_MAX_PENDING // per_profile):
        for _ in range(per_profile):
            _issue(store, profile_id=f"p{index}")
    assert store.pending_count() == EVIDENCE_APPROVAL_MAX_PENDING
    with pytest.raises(ApprovalCapacity):
        _issue(store, profile_id="overflow")
    assert store.pending_count() == EVIDENCE_APPROVAL_MAX_PENDING

    store2 = EvidenceApprovalStore()
    for batch in range(EVIDENCE_APPROVAL_MAX_ENTRIES // 64):
        batch_tokens = [
            _issue(store2, profile_id=f"q{batch}-{index // per_profile}")[0] for index in range(64)
        ]
        for token in batch_tokens:
            store2.consume(token)
    assert store2.entry_count() == EVIDENCE_APPROVAL_MAX_ENTRIES
    with pytest.raises(ApprovalCapacity):
        _issue(store2, profile_id="overflow2")
    assert store2.entry_count() == EVIDENCE_APPROVAL_MAX_ENTRIES


def test_store_byte_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    big = "x" * EVIDENCE_APPROVAL_MAX_BYTES
    with pytest.raises(ApprovalCapacity):
        _issue(store, text=big)
    assert store.entry_count() == 0


def test_store_clear_profile_and_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    first, _ = _issue(store, profile_id="p1")
    second, _ = _issue(store, profile_id="p2")
    assert store.clear_profile("p1") == 1
    with pytest.raises(ApprovalInvalid):
        store.peek(first)
    assert store.peek(second).profile_id == "p2"
    store.clear()
    with pytest.raises(ApprovalInvalid):
        store.peek(second)
    assert store.entry_count() == 0


def test_store_clear_user_removes_all_user_profiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    first, _ = _issue(store, profile_id="p1", user_id="u1")
    second, _ = _issue(store, profile_id="p2", user_id="u1")
    other, _ = _issue(store, profile_id="p3", user_id="u2")
    assert store.clear_user("u1") == 2
    with pytest.raises(ApprovalInvalid):
        store.peek(first)
    with pytest.raises(ApprovalInvalid):
        store.peek(second)
    assert store.peek(other).user_id == "u2"


def test_store_consume_is_atomic_under_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    token, _ = _issue(store)
    outcomes: list[str] = []
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        try:
            store.consume(token)
            outcomes.append("ok")
        except ApprovalConsumed:
            outcomes.append("consumed")

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(outcomes) == ["consumed"] * 7 + ["ok"]


def test_preview_limiter_and_concurrency(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(evidence_approvals, "_now", lambda: clock[0])
    store = EvidenceApprovalStore()
    for _ in range(EVIDENCE_PREVIEW_MAX_PER_PROFILE):
        with store.preview_slot("p1"):
            pass
    with pytest.raises(PreviewRateLimited) as error, store.preview_slot("p1"):
        pass
    assert error.value.status_code == 429
    assert error.value.code == "preview_rate_limited"

    store2 = EvidenceApprovalStore()
    with (
        store2.preview_slot("p1"),
        store2.preview_slot("p1"),
        pytest.raises(PreviewRateLimited),
        store2.preview_slot("p1"),
    ):
        pass
    with store2.preview_slot("p1"):
        pass
    assert EVIDENCE_PREVIEW_MAX_CONCURRENT_PER_PROFILE == 2


def test_stale_error_code_is_stable() -> None:
    error = ApprovalStale("changed")
    assert error.status_code == 409
    assert error.code == "approval_stale"
