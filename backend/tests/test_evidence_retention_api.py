from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from typing import Any, cast

import pytest
from conftest import AnonymousTestClient
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.domain.models import (
    CardEvidence,
    ChatMessage,
    ChatMessageEvidence,
    NoteEvidence,
    OperationLedger,
    StudyEvidence,
)
from app.services.platform import evidence as evidence_service


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _create_evidence(
    client: TestClient,
    text: str = "Retention excerpt text",
    *,
    label: str | None = None,
    retention: str | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"text": text}
    if label is not None:
        payload["label"] = label
    if retention is not None:
        payload["retention"] = retention
    response = client.post("/api/v1/evidence", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _update_retention(
    client: TestClient,
    evidence_id: str,
    retention: str,
    *,
    client_operation_id: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    payload: dict[str, Any] = {"retention": retention}
    if client_operation_id is not None:
        payload["client_operation_id"] = client_operation_id
    return client.patch(f"/api/v1/evidence/{evidence_id}/retention", json=payload, headers=headers)


def _seed_locator_and_target(client: TestClient, evidence_id: str, note_id: str) -> None:
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence_id)
        assert row is not None
        row.evidence_kind = "note"
        row.note_id = note_id
        row.locator = {
            "coordinate_space": "chunk",
            "chunk_id": str(uuid.uuid4()),
            "char_start": 1,
            "char_end": 8,
        }
        row.verification_state = "normalized"
        session.commit()


def test_retention_downgrade_transitions_clearing_and_masking(client: TestClient) -> None:
    sentinel = "RETENTION-QUOTE-SENTINEL-ONE"
    evidence = _create_evidence(
        client,
        sentinel,
        label="Keep my label",
        retention="reference_only",
    )
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        row.retention = "excerpt"
        row.quote = sentinel
        row.quote_mac = "a" * 64
        row.mac_key_version = "v1"
        row.locator = {
            "coordinate_space": "chunk",
            "chunk_id": str(uuid.uuid4()),
        }
        row.verification_state = "exact"
        session.commit()
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Target note",
            "body_md": "Body",
            "course_id": client.post("/api/v1/courses", json={"title": "Retention"}).json()["id"],
        },
    )
    assert note.status_code == 201, note.text
    _seed_locator_and_target(client, evidence["id"], note.json()["id"])

    to_reference = _update_retention(
        client,
        evidence["id"],
        "reference_only",
        headers={"X-Request-ID": "req-retention-reference"},
    )
    assert to_reference.status_code == 200, to_reference.text
    assert to_reference.headers["cache-control"] == "no-store"
    assert to_reference.headers["pragma"] == "no-cache"
    assert to_reference.headers["x-request-id"] == "req-retention-reference"
    body = to_reference.json()
    assert body["id"] == evidence["id"]
    assert body["retention"] == "reference_only"
    assert body["quote"] is None
    assert body["quote_truncated"] is False
    assert body["quote_bytes"] == 0
    assert body["safe_label"] == "Keep my label"
    assert body["verification_state"] is None
    assert body["locator"] is not None
    assert body["note_id"] == note.json()["id"]
    assert "quote_mac" not in body
    assert "mac_key_version" not in body
    assert sentinel not in to_reference.text

    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert row.retention == "reference_only"
        assert row.quote is None
        assert row.quote_mac is None
        assert row.mac_key_version is None
        assert row.verification_state is None
        assert row.locator is not None
        assert row.note_id == note.json()["id"]
        assert row.safe_label == "Keep my label"

    to_redacted = _update_retention(client, evidence["id"], "redacted")
    assert to_redacted.status_code == 200, to_redacted.text
    assert to_redacted.json()["retention"] == "redacted"
    assert to_redacted.json()["locator"] is None
    assert to_redacted.json()["quote"] is None
    assert to_redacted.json()["verification_state"] is None
    assert to_redacted.json()["safe_label"] == "Keep my label"
    assert "quote_mac" not in to_redacted.json()
    assert "mac_key_version" not in to_redacted.json()
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert row.retention == "redacted"
        assert row.locator is None
        assert row.quote is None
        assert row.quote_mac is None
        assert row.mac_key_version is None
        assert row.verification_state is None

    # Direct excerpt -> redacted also clears the locator.
    direct_quote = "RETENTION-QUOTE-SENTINEL-TWO"
    direct = _create_evidence(client, direct_quote, label="Direct")
    with _factory(client)() as session:
        row = session.get(StudyEvidence, direct["id"])
        assert row is not None
        row.locator = {"coordinate_space": "chunk", "chunk_id": str(uuid.uuid4())}
        row.verification_state = "exact"
        session.commit()
    direct_redacted = _update_retention(client, direct["id"], "redacted")
    assert direct_redacted.status_code == 200, direct_redacted.text
    assert direct_redacted.json()["locator"] is None
    assert direct_redacted.json()["quote"] is None
    assert direct_redacted.json()["verification_state"] is None
    assert direct_quote not in direct_redacted.text

    # Same-retention PATCH is an unchanged 200 and keeps the allowed quote.
    same = _create_evidence(client, "Same retention quote", label="Same")
    same_response = _update_retention(client, same["id"], "excerpt")
    assert same_response.status_code == 200, same_response.text
    assert same_response.json()["retention"] == "excerpt"
    assert same_response.json()["quote"] == "Same retention quote"
    assert same_response.headers["cache-control"] == "no-store"

    # DB CHECK constraints still reject inconsistent retained fields.
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        row.quote = "must not persist"
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()
    with _factory(client)() as session:
        row = session.get(StudyEvidence, direct["id"])
        assert row is not None
        row.locator = {"coordinate_space": "chunk"}
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_retention_upgrade_forbidden_and_idempotent_same(client: TestClient) -> None:
    evidence = _create_evidence(client, "Upgrade guard sentinel", label="Guard")
    reference = _update_retention(client, evidence["id"], "reference_only")
    assert reference.status_code == 200, reference.text
    for target in ("excerpt",):
        rejected = _update_retention(
            client,
            evidence["id"],
            target,
            headers={"X-Request-ID": "req-retention-upgrade"},
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.headers["cache-control"] == "no-store"
        assert rejected.headers["x-request-id"] == "req-retention-upgrade"
        detail = rejected.json()["detail"]
        assert detail["code"] == "retention_upgrade_forbidden"
        assert detail["request_id"] == "req-retention-upgrade"
        assert "Upgrade guard sentinel" not in rejected.text

    same_reference = _update_retention(client, evidence["id"], "reference_only")
    assert same_reference.status_code == 200
    assert same_reference.json()["retention"] == "reference_only"
    assert same_reference.json()["quote"] is None

    redacted = _update_retention(client, evidence["id"], "redacted")
    assert redacted.status_code == 200
    for target in ("reference_only", "excerpt"):
        rejected = _update_retention(client, evidence["id"], target)
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["code"] == "retention_upgrade_forbidden"
    assert _update_retention(client, evidence["id"], "redacted").status_code == 200
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert row.retention == "redacted"
        assert row.locator is None


def test_retention_hidden_not_found_ownership_validation_and_auth(
    client: TestClient,
) -> None:
    own = _create_evidence(client, "Owned retention target", label="Owned")
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    second_headers = {"X-Profile-Id": second_profile}
    foreign = _create_evidence(client, "Foreign retention", headers=second_headers)

    sentinel = "RETENTION-HIDDEN-SENTINEL"
    for target in (sentinel, "x" * 200, "not-a-uuid", str(uuid.uuid4()), foreign["id"]):
        response = _update_retention(
            client,
            target,
            "reference_only",
            headers={"X-Request-ID": "req-retention-hidden"},
        )
        assert response.status_code == 404, (target, response.text)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-request-id"] == "req-retention-hidden"
        detail = response.json()["detail"]
        assert detail["code"] == "evidence_not_found"
        assert detail["request_id"] == "req-retention-hidden"
        assert sentinel not in response.text
    assert (
        _update_retention(
            client,
            foreign["id"],
            "reference_only",
            headers={"token": "no"},
        ).status_code
        == 404
    )
    with _factory(client)() as session:
        own_row = session.get(StudyEvidence, own["id"])
        foreign_row = session.get(StudyEvidence, foreign["id"])
        assert own_row is not None and own_row.retention == "excerpt"
        assert foreign_row is not None and foreign_row.retention == "excerpt"
        assert list(session.scalars(select(OperationLedger))) == []

    validation_sentinel = "RETENTION-VALIDATION-ECHO-SENTINEL"
    cases: list[dict[str, Any]] = [
        {},
        {"retention": "bogus"},
        {"retention": "excerpts"},
        {"retention": "reference_only", "extra": validation_sentinel},
        {"retention": "reference_only", "client_operation_id": ""},
        {"retention": "reference_only", "client_operation_id": "x" * 121},
        {"retention": "reference_only", "client_operation_id": 123},
    ]
    for payload in cases:
        response = client.patch(
            f"/api/v1/evidence/{own['id']}/retention",
            json=payload,
            headers={"X-Request-ID": "req-retention-validation"},
        )
        assert response.status_code == 422, (payload, response.text)
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-request-id"] == "req-retention-validation"
        assert validation_sentinel not in response.text
        body = response.json()
        assert body["request_id"] == "req-retention-validation"
        detail = body["detail"]
        assert detail["code"] == "validation_error"
        assert detail["message"] == "request validation failed"
        assert detail["request_id"] == "req-retention-validation"
        assert "retention_requires_excerpt" not in response.text
    with _factory(client)() as session:
        row = session.get(StudyEvidence, own["id"])
        assert row is not None and row.retention == "excerpt"

    # Session/profile/CSRF protections and hidden auth responses.
    saved_csrf = client.headers.pop("X-CSRF-Token")
    try:
        missing_csrf = _update_retention(client, own["id"], "reference_only")
    finally:
        client.headers["X-CSRF-Token"] = saved_csrf
    assert missing_csrf.status_code == 403
    assert missing_csrf.headers["x-request-id"]
    wrong_csrf = client.patch(
        f"/api/v1/evidence/{own['id']}/retention",
        json={"retention": "reference_only"},
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert wrong_csrf.status_code == 403

    saved_profile = client.headers.pop("X-Profile-Id")
    try:
        missing_profile = _update_retention(client, own["id"], "reference_only")
    finally:
        client.headers["X-Profile-Id"] = saved_profile
    assert missing_profile.status_code == 400
    wrong_profile = client.patch(
        f"/api/v1/evidence/{own['id']}/retention",
        json={"retention": "reference_only"},
        headers={"X-Profile-Id": str(uuid.uuid4())},
    )
    assert wrong_profile.status_code == 403

    anonymous = AnonymousTestClient(cast(Any, client.app))
    unauthenticated = anonymous.patch(
        f"/api/v1/evidence/{own['id']}/retention",
        json={"retention": "reference_only"},
    )
    assert unauthenticated.status_code == 401
    with _factory(client)() as session:
        row = session.get(StudyEvidence, own["id"])
        assert row is not None and row.retention == "excerpt"


def test_retention_body_cap_declared_and_chunked(client: TestClient) -> None:
    evidence = _create_evidence(client, "Capped retention target", label="Capped")
    sentinel = "RETENTION-CAP-ECHO-SENTINEL"
    oversized = client.patch(
        f"/api/v1/evidence/{evidence['id']}/retention",
        json={"retention": "reference_only", "padding": sentinel + "x" * 600_000},
        headers={"X-Request-ID": "req-retention-cap"},
    )
    assert oversized.status_code == 413, oversized.text
    assert oversized.headers["cache-control"] == "no-store"
    assert oversized.headers["x-request-id"] == "req-retention-cap"
    assert oversized.json()["detail"]["code"] == "payload_too_large"
    assert oversized.json()["detail"]["request_id"] == "req-retention-cap"
    assert sentinel not in oversized.text

    def chunked_body() -> Any:
        yield b'{"retention":"reference_only","padding":"'
        for _ in range(10):
            yield b"a" * 65536
        yield b'"}'

    chunked = client.patch(
        f"/api/v1/evidence/{evidence['id']}/retention",
        content=chunked_body(),
        headers={
            "Content-Type": "application/json",
            "X-Request-ID": "req-retention-chunked-cap",
        },
    )
    assert chunked.status_code == 413, chunked.text
    assert chunked.headers["cache-control"] == "no-store"
    assert chunked.headers["x-request-id"] == "req-retention-chunked-cap"
    assert chunked.json()["detail"]["code"] == "payload_too_large"
    assert chunked.json()["detail"]["request_id"] == "req-retention-chunked-cap"
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None and row.retention == "excerpt"
        assert list(session.scalars(select(OperationLedger))) == []


def test_retention_idempotency_replay_conflict_and_later_downgrade(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    quote = "RETENTION-IDEMPOTENCY-SENTINEL"
    evidence = _create_evidence(client, quote, label="Idempotent")
    with caplog.at_level(logging.DEBUG):
        first = _update_retention(
            client,
            evidence["id"],
            "reference_only",
            client_operation_id="ret-op-1",
        )
        assert first.status_code == 200, first.text
        assert first.json()["retention"] == "reference_only"
        assert first.json()["quote"] is None
        with _factory(client)() as session:
            ledger = session.scalar(
                select(OperationLedger).where(OperationLedger.client_operation_id == "ret-op-1")
            )
            assert ledger is not None
            assert ledger.action == evidence_service.EVIDENCE_RETENTION_UPDATE_ACTION
            assert ledger.result_kind == "evidence"
            assert ledger.result_id == evidence["id"]
            assert ledger.request_mac_version == "v1"
            canonical = json.dumps(
                {"evidence_id": evidence["id"], "target_retention": "reference_only"},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            assert ledger.request_digest != hashlib.sha256(canonical.encode()).hexdigest()
            assert len(list(session.scalars(select(OperationLedger)))) == 1

        replay = _update_retention(
            client,
            evidence["id"],
            "reference_only",
            client_operation_id="ret-op-1",
            headers={"X-Request-ID": "req-retention-replay"},
        )
        assert replay.status_code == 200, replay.text
        assert replay.headers["cache-control"] == "no-store"
        assert replay.headers["x-request-id"] == "req-retention-replay"
        assert replay.json()["id"] == evidence["id"]
        assert replay.json()["retention"] == "reference_only"
        with _factory(client)() as session:
            assert len(list(session.scalars(select(OperationLedger)))) == 1

        later = _update_retention(
            client,
            evidence["id"],
            "redacted",
            client_operation_id="ret-op-2",
        )
        assert later.status_code == 200, later.text
        assert later.json()["retention"] == "redacted"
        assert later.json()["locator"] is None
        replay_after_later = _update_retention(
            client,
            evidence["id"],
            "reference_only",
            client_operation_id="ret-op-1",
        )
        assert replay_after_later.status_code == 200, replay_after_later.text
        assert replay_after_later.json()["retention"] == "redacted"
        assert replay_after_later.json()["locator"] is None
        with _factory(client)() as session:
            assert len(list(session.scalars(select(OperationLedger)))) == 2

        conflict = _update_retention(
            client,
            evidence["id"],
            "excerpt",
            client_operation_id="ret-op-1",
            headers={"X-Request-ID": "req-retention-conflict"},
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.headers["cache-control"] == "no-store"
        assert conflict.json()["detail"]["code"] == "operation_conflict"
        assert "different request bytes" in conflict.json()["detail"]["message"]
        assert conflict.headers["x-request-id"] == "req-retention-conflict"
        assert quote not in conflict.text

    other = _create_evidence(client, "Other evidence for op collision")
    cross_evidence = _update_retention(
        client,
        other["id"],
        "reference_only",
        client_operation_id="ret-op-1",
    )
    assert cross_evidence.status_code == 409, cross_evidence.text
    assert cross_evidence.json()["detail"]["code"] == "operation_conflict"
    with _factory(client)() as session:
        other_row = session.get(StudyEvidence, other["id"])
        assert other_row is not None and other_row.retention == "excerpt"

    assert quote not in caplog.text


def test_retention_ledger_missing_result_and_key_fail_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _create_evidence(client, "Missing result target")
    op = _update_retention(
        client, target["id"], "reference_only", client_operation_id="ret-missing-op"
    )
    assert op.status_code == 200, op.text
    with _factory(client)() as session:
        ledger = session.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "ret-missing-op")
        )
        assert ledger is not None
        ledger.result_id = str(uuid.uuid4())
        session.commit()
    missing = _update_retention(
        client, target["id"], "reference_only", client_operation_id="ret-missing-op"
    )
    assert missing.status_code == 409, missing.text
    detail = missing.json()["detail"]
    assert detail["code"] == "operation_unavailable"
    assert "different request bytes" not in detail["message"]
    assert missing.headers["cache-control"] == "no-store"

    with _factory(client)() as session:
        ledger = session.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "ret-missing-op")
        )
        assert ledger is not None
        ledger.request_mac_version = "v0"
        session.commit()
    unknown_version = _update_retention(
        client, target["id"], "reference_only", client_operation_id="ret-missing-op"
    )
    assert unknown_version.status_code == 503, unknown_version.text
    assert unknown_version.json()["detail"]["code"] == "evidence_unavailable"

    key_target = _create_evidence(client, "Key failure target")

    def unavailable_key(ref: str, *, label: str) -> bytes:
        raise evidence_service.EvidenceUnavailable(f"evidence {label} key is unavailable")

    evidence_service.reset_request_mac_key_cache()
    monkeypatch.setattr(evidence_service, "_load_mac_key", unavailable_key)
    failed = _update_retention(
        client,
        key_target["id"],
        "reference_only",
        client_operation_id="ret-key-op",
        headers={"X-Request-ID": "req-retention-key"},
    )
    assert failed.status_code == 503, failed.text
    assert failed.headers["cache-control"] == "no-store"
    assert failed.json()["detail"]["code"] == "evidence_unavailable"
    assert failed.json()["detail"]["request_id"] == "req-retention-key"
    with _factory(client)() as session:
        row = session.get(StudyEvidence, key_target["id"])
        assert row is not None and row.retention == "excerpt"
        assert (
            session.scalar(
                select(OperationLedger).where(OperationLedger.client_operation_id == "ret-key-op")
            )
            is None
        )


def test_retention_unique_race_savepoint_replay_and_conflict(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = _create_evidence(client, "Race retention target")
    initial = _update_retention(
        client, evidence["id"], "reference_only", client_operation_id="ret-race-op"
    )
    assert initial.status_code == 200, initial.text

    original = evidence_service.find_operation_ledger
    calls = {"lookup": 0}

    def miss_once(
        session: Any,
        *,
        profile_id: str,
        action: str,
        client_operation_id: str,
    ) -> Any:
        if (
            action == evidence_service.EVIDENCE_RETENTION_UPDATE_ACTION
            and client_operation_id == "ret-race-op"
            and calls["lookup"] == 0
        ):
            calls["lookup"] += 1
            return None
        return original(
            session,
            profile_id=profile_id,
            action=action,
            client_operation_id=client_operation_id,
        )

    monkeypatch.setattr(evidence_service, "find_operation_ledger", miss_once)
    race_replay = _update_retention(
        client, evidence["id"], "reference_only", client_operation_id="ret-race-op"
    )
    assert race_replay.status_code == 200, race_replay.text
    assert race_replay.json()["retention"] == "reference_only"
    assert calls["lookup"] == 1
    with _factory(client)() as session:
        assert len(list(session.scalars(select(OperationLedger)))) == 1

    calls["lookup"] = 0
    race_conflict = _update_retention(
        client, evidence["id"], "redacted", client_operation_id="ret-race-op"
    )
    assert race_conflict.status_code == 409, race_conflict.text
    assert race_conflict.json()["detail"]["code"] == "operation_conflict"
    assert calls["lookup"] == 1
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert row.retention == "reference_only"
        assert len(list(session.scalars(select(OperationLedger)))) == 1


def test_retention_downgrade_preserves_typed_links(client: TestClient) -> None:
    course_id = client.post("/api/v1/courses", json={"title": "Links survive"}).json()["id"]
    evidence = _create_evidence(client, "Linked retention evidence", label="Linked")
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Linked note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert note.status_code == 201, note.text
    card = client.post(
        "/api/v1/flashcards",
        json={
            "kind": "card_basic",
            "front_md": "Linked front",
            "back_md": "Linked back",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert card.status_code == 201, card.text
    chat_session = client.post("/api/v1/chat/sessions", json={"title": "Linked chat"}).json()
    with _factory(client)() as session:
        message = ChatMessage(
            session_id=chat_session["id"],
            profile_id=profile_id,
            role="user",
            blocks=[{"type": "text", "md": "Linked message"}],
        )
        session.add(message)
        session.flush()
        session.add(
            ChatMessageEvidence(
                profile_id=profile_id,
                message_id=message.id,
                evidence_id=evidence["id"],
                ordinal=0,
                handle="e0",
            )
        )
        session.commit()
        message_id = message.id
    redacted = _update_retention(client, evidence["id"], "redacted")
    assert redacted.status_code == 200, redacted.text
    with _factory(client)() as session:
        notes = list(
            session.scalars(select(NoteEvidence).where(NoteEvidence.evidence_id == evidence["id"]))
        )
        cards = list(
            session.scalars(select(CardEvidence).where(CardEvidence.evidence_id == evidence["id"]))
        )
        chats = list(
            session.scalars(
                select(ChatMessageEvidence).where(ChatMessageEvidence.evidence_id == evidence["id"])
            )
        )
        assert [(row.note_id, row.handle, row.ordinal) for row in notes] == [
            (note.json()["id"], "e0", 0)
        ]
        assert [(row.card_id, row.handle, row.ordinal) for row in cards] == [
            (card.json()["id"], "e0", 0)
        ]
        assert [(row.message_id, row.handle, row.ordinal) for row in chats] == [
            (message_id, "e0", 0)
        ]
        assert all(row.profile_id == profile_id for row in [*notes, *cards, *chats])


def test_retention_legacy_json_null_locator_redaction(client: TestClient) -> None:
    def seed_json_null(evidence_id: str) -> None:
        raw_id = uuid.UUID(evidence_id).hex
        with _factory(client)() as session:
            result = session.execute(
                text("UPDATE study_evidence SET locator = 'null' WHERE id = :id"),
                {"id": raw_id},
            )
            assert result.rowcount == 1
            session.commit()
            assert (
                session.execute(
                    text("SELECT json_type(locator) FROM study_evidence WHERE id = :id"),
                    {"id": raw_id},
                ).scalar()
                == "null"
            )

    def assert_sql_null(evidence_id: str) -> None:
        raw_id = uuid.UUID(evidence_id).hex
        with _factory(client)() as session:
            assert (
                session.execute(
                    text("SELECT locator IS NULL FROM study_evidence WHERE id = :id"),
                    {"id": raw_id},
                ).scalar()
                == 1
            )

    to_reference = _create_evidence(client, "Legacy JSON null to reference", label="Legacy ref")
    to_redacted = _create_evidence(client, "Legacy JSON null to redacted", label="Legacy red")
    with_operation = _create_evidence(client, "Legacy JSON null with op", label="Legacy op")
    for row in (to_reference, to_redacted, with_operation):
        seed_json_null(row["id"])

    reference_response = _update_retention(client, to_reference["id"], "reference_only")
    assert reference_response.status_code == 200, reference_response.text
    assert reference_response.json()["locator"] is None
    assert_sql_null(to_reference["id"])

    redacted_response = _update_retention(client, to_redacted["id"], "redacted")
    assert redacted_response.status_code == 200, redacted_response.text
    assert redacted_response.json()["locator"] is None
    assert_sql_null(to_redacted["id"])
    with _factory(client)() as session:
        row = session.get(StudyEvidence, to_redacted["id"])
        assert row is not None
        assert row.retention == "redacted"
        assert row.quote is None
        assert row.quote_mac is None

    operation_response = _update_retention(
        client,
        with_operation["id"],
        "redacted",
        client_operation_id="legacy-json-null-op",
    )
    assert operation_response.status_code == 200, operation_response.text
    assert operation_response.json()["locator"] is None
    assert_sql_null(with_operation["id"])
    with _factory(client)() as session:
        ledger = session.scalar(
            select(OperationLedger).where(
                OperationLedger.client_operation_id == "legacy-json-null-op"
            )
        )
        assert ledger is not None
        assert ledger.result_id == with_operation["id"]


def test_retention_replay_refreshes_stale_loaded_row(client: TestClient) -> None:
    """A replay must not return the caller's earlier identity-map row."""
    evidence = _create_evidence(client, "Stale replay target")
    factory = _factory(client)
    with factory() as stale_session:
        stale = stale_session.get(StudyEvidence, evidence["id"])
        assert stale is not None
        assert stale.retention == "excerpt"
        profile_id = stale.profile_id
        with factory() as winner:
            evidence_service.update_evidence_retention(
                winner,
                profile_id=profile_id,
                evidence_id=evidence["id"],
                retention="reference_only",
                client_operation_id="stale-replay-op",
            )
            winner.commit()
        replayed = evidence_service.update_evidence_retention(
            stale_session,
            profile_id=profile_id,
            evidence_id=evidence["id"],
            retention="reference_only",
            client_operation_id="stale-replay-op",
        )
        assert replayed.retention == "reference_only"


def test_retention_concurrent_same_operation(client: TestClient) -> None:
    evidence = _create_evidence(client, "Concurrent retention target")
    statuses: list[int] = []
    bodies: list[dict[str, Any]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def worker() -> None:
        barrier.wait()
        response = _update_retention(
            client,
            evidence["id"],
            "reference_only",
            client_operation_id="ret-concurrent-op",
        )
        with lock:
            statuses.append(response.status_code)
            if response.status_code == 200:
                bodies.append(cast(dict[str, Any], response.json()))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert statuses == [200, 200], statuses
    assert all(body["retention"] == "reference_only" for body in bodies)
    assert len(bodies) == 2
    with _factory(client)() as session:
        row = session.get(StudyEvidence, evidence["id"])
        assert row is not None and row.retention == "reference_only"
        ledgers = list(session.scalars(select(OperationLedger)))
        assert len(ledgers) == 1
