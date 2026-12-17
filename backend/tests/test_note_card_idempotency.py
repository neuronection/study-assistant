from __future__ import annotations

import hashlib
import logging
import threading
import uuid
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.domain.models import (
    CardEvidence,
    Exercise,
    ExerciseStep,
    Note,
    NoteEvidence,
    NoteVersion,
    OperationLedger,
)
from app.services.platform import evidence as evidence_service


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _course(
    client: TestClient, title: str = "Idempotency", headers: dict[str, str] | None = None
) -> str:
    response = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _evidence(
    client: TestClient,
    text: str,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post("/api/v1/evidence", json={"text": text}, headers=headers)
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _note_payload(
    course_id: str,
    evidence_ids: list[str] | None = None,
    *,
    operation_id: str | None = None,
    title: str = "Idempotent note",
    body_md: str = "Idempotent note body",
    tags: list[str] | None = None,
    node_id: str | None = None,
    owner_type: str = "standalone",
    owner_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "body_md": body_md,
        "course_id": course_id,
        "owner_type": owner_type,
        "tags": list(tags or []),
    }
    if node_id is not None:
        payload["node_id"] = node_id
    if owner_id is not None:
        payload["owner_id"] = owner_id
    if evidence_ids is not None:
        payload["evidence_ids"] = evidence_ids
    if operation_id is not None:
        payload["client_operation_id"] = operation_id
    return payload


def _card_payload(
    course_id: str,
    evidence_ids: list[str] | None = None,
    *,
    operation_id: str | None = None,
    kind: str = "card_basic",
    front_md: str = "Idempotent card front",
    back_md: str = "Idempotent card back",
    node_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": kind,
        "front_md": front_md,
        "back_md": back_md,
        "course_id": course_id,
    }
    if node_id is not None:
        payload["node_id"] = node_id
    if evidence_ids is not None:
        payload["evidence_ids"] = evidence_ids
    if operation_id is not None:
        payload["client_operation_id"] = operation_id
    return payload


def _create_note(
    client: TestClient, payload: dict[str, Any], *, headers: dict[str, str] | None = None
) -> Any:
    return client.post("/api/v1/notes", json=payload, headers=headers)


def _create_card(
    client: TestClient, payload: dict[str, Any], *, headers: dict[str, str] | None = None
) -> Any:
    return client.post("/api/v1/flashcards", json=payload, headers=headers)


def _counts(client: TestClient) -> dict[str, int]:
    with _factory(client)() as session:
        return {
            "notes": len(list(session.scalars(select(Note)))),
            "note_versions": len(list(session.scalars(select(NoteVersion)))),
            "note_evidence": len(list(session.scalars(select(NoteEvidence)))),
            "cards": len(list(session.scalars(select(Exercise)))),
            "card_steps": len(list(session.scalars(select(ExerciseStep)))),
            "card_evidence": len(list(session.scalars(select(CardEvidence)))),
            "ledger": len(list(session.scalars(select(OperationLedger)))),
        }


def test_note_create_idempotency_replay_conflict_and_link_rollback(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    course_id = _course(client)
    first = _evidence(client, "First note link evidence")
    second = _evidence(client, "Second note link evidence")
    sentinel = "NOTE-IDEMPOTENCY-CONTENT-SENTINEL"
    payload = _note_payload(
        course_id,
        [second["id"], first["id"]],
        operation_id="note-op-1",
        title=f"{sentinel} title",
        body_md=f"{sentinel} body",
        tags=["Beta", "alpha"],
    )
    with caplog.at_level(logging.DEBUG):
        created = _create_note(client, payload, headers={"X-Request-ID": "req-note-create"})
        assert created.status_code == 201, created.text
        assert created.headers["x-request-id"] == "req-note-create"
        note_id = created.json()["id"]
        assert sentinel in created.text
        counts_after_create = _counts(client)
        assert counts_after_create == {
            "notes": 1,
            "note_versions": 0,
            "note_evidence": 2,
            "cards": 0,
            "card_steps": 0,
            "card_evidence": 0,
            "ledger": 1,
        }
        with _factory(client)() as session:
            ledger = session.scalar(
                select(OperationLedger).where(OperationLedger.client_operation_id == "note-op-1")
            )
            assert ledger is not None
            assert ledger.action == evidence_service.NOTE_CREATE_ACTION
            assert ledger.result_kind == "note"
            assert ledger.result_id == note_id
            assert ledger.request_mac_version == "v1"
            canonical = evidence_service.canonical_note_create_bytes(
                title=payload["title"],
                body_md=payload["body_md"],
                course_id=payload["course_id"],
                node_id=payload.get("node_id"),
                owner_type=payload["owner_type"],
                owner_id=payload.get("owner_id"),
                tags=payload["tags"],
                evidence_ids=payload["evidence_ids"],
            )
            assert ledger.request_digest != hashlib.sha256(canonical).hexdigest()
            assert sentinel not in ledger.request_digest
            links = list(
                session.scalars(
                    select(NoteEvidence)
                    .where(NoteEvidence.note_id == note_id)
                    .order_by(NoteEvidence.ordinal)
                )
            )
            assert [(link.evidence_id, link.handle, link.ordinal) for link in links] == [
                (second["id"], "e0", 0),
                (first["id"], "e1", 1),
            ]

        replay = _create_note(client, payload, headers={"X-Request-ID": "req-note-replay"})
        assert replay.status_code == 201, replay.text
        assert replay.headers["x-request-id"] == "req-note-replay"
        assert replay.json()["id"] == note_id
        assert replay.json()["title"] == f"{sentinel} title"
        assert _counts(client) == counts_after_create

    conflict_payload = dict(payload)
    conflict_payload["title"] = f"{sentinel} changed title"
    conflict = _create_note(
        client,
        conflict_payload,
        headers={"X-Request-ID": "req-note-conflict"},
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.headers["cache-control"] == "no-store"
    assert conflict.headers["x-request-id"] == "req-note-conflict"
    assert conflict.json()["detail"]["code"] == "operation_conflict"
    assert conflict.json()["detail"]["request_id"] == "req-note-conflict"
    assert sentinel not in conflict.text
    assert _counts(client) == counts_after_create

    failed_payload = _note_payload(
        course_id,
        [str(uuid.uuid4())],
        operation_id="note-op-fail",
        title="Rollback note",
    )
    failed = _create_note(client, failed_payload)
    assert failed.status_code == 404, failed.text
    assert _counts(client) == counts_after_create
    retry = _create_note(client, failed_payload)
    assert retry.status_code == 404, retry.text
    assert _counts(client) == counts_after_create
    assert sentinel not in caplog.text


def test_card_create_idempotency_replay_conflict_and_link_rollback(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    course_id = _course(client)
    first = _evidence(client, "First card link evidence")
    second = _evidence(client, "Second card link evidence")
    sentinel = "CARD-IDEMPOTENCY-CONTENT-SENTINEL"
    payload = _card_payload(
        course_id,
        [first["id"], second["id"]],
        operation_id="card-op-1",
        front_md=f"{sentinel} front",
        back_md=f"{sentinel} back",
    )
    with caplog.at_level(logging.DEBUG):
        created = _create_card(client, payload)
        assert created.status_code == 201, created.text
        card_id = created.json()["id"]
        counts_after_create = _counts(client)
        assert counts_after_create == {
            "notes": 0,
            "note_versions": 0,
            "note_evidence": 0,
            "cards": 1,
            "card_steps": 1,
            "card_evidence": 2,
            "ledger": 1,
        }
        with _factory(client)() as session:
            ledger = session.scalar(
                select(OperationLedger).where(OperationLedger.client_operation_id == "card-op-1")
            )
            assert ledger is not None
            assert ledger.action == evidence_service.CARD_CREATE_ACTION
            assert ledger.result_kind == "card"
            assert ledger.result_id == card_id
            assert ledger.request_mac_version == "v1"
            canonical = evidence_service.canonical_card_create_bytes(
                kind=payload["kind"],
                front_md=payload["front_md"],
                back_md=payload["back_md"],
                course_id=payload["course_id"],
                node_id=payload.get("node_id"),
                evidence_ids=payload["evidence_ids"],
            )
            assert ledger.request_digest != hashlib.sha256(canonical).hexdigest()
            links = list(
                session.scalars(
                    select(CardEvidence)
                    .where(CardEvidence.card_id == card_id)
                    .order_by(CardEvidence.ordinal)
                )
            )
            assert [(link.evidence_id, link.handle, link.ordinal) for link in links] == [
                (first["id"], "e0", 0),
                (second["id"], "e1", 1),
            ]

        replay = _create_card(client, payload)
        assert replay.status_code == 201, replay.text
        assert replay.json()["id"] == card_id
        assert replay.json()["front"][0]["md"] == f"{sentinel} front"
        assert _counts(client) == counts_after_create

    conflict_payload = dict(payload)
    conflict_payload["back_md"] = f"{sentinel} changed back"
    conflict = _create_card(client, conflict_payload)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["detail"]["code"] == "operation_conflict"
    assert conflict.headers["cache-control"] == "no-store"
    assert sentinel not in conflict.text
    assert _counts(client) == counts_after_create

    failed_payload = _card_payload(
        course_id,
        [str(uuid.uuid4())],
        operation_id="card-op-fail",
        front_md="Rollback card",
    )
    failed = _create_card(client, failed_payload)
    assert failed.status_code == 404, failed.text
    assert _counts(client) == counts_after_create
    retry = _create_card(client, failed_payload)
    assert retry.status_code == 404, retry.text
    assert _counts(client) == counts_after_create
    assert sentinel not in caplog.text


def test_note_card_idempotency_ordering_actions_and_profiles(client: TestClient) -> None:
    course_id = _course(client)
    first = _evidence(client, "Ordering evidence one")
    second = _evidence(client, "Ordering evidence two")

    ordered_payload = _note_payload(
        course_id,
        [first["id"], second["id"]],
        operation_id="note-order-op",
    )
    ordered = _create_note(client, ordered_payload)
    assert ordered.status_code == 201, ordered.text
    reordered_payload = _note_payload(
        course_id,
        [second["id"], first["id"]],
        operation_id="note-order-op",
    )
    reordered = _create_note(client, reordered_payload)
    assert reordered.status_code == 409, reordered.text
    assert reordered.json()["detail"]["code"] == "operation_conflict"
    with _factory(client)() as session:
        links = list(
            session.scalars(
                select(NoteEvidence)
                .where(NoteEvidence.note_id == ordered.json()["id"])
                .order_by(NoteEvidence.ordinal)
            )
        )
        assert [link.evidence_id for link in links] == [first["id"], second["id"]]

    fields_payload = _note_payload(
        course_id,
        [first["id"]],
        operation_id="note-fields-op",
        tags=["One", "two"],
        owner_type="standalone",
    )
    assert _create_note(client, fields_payload).status_code == 201
    for changed in (
        {"tags": ["two", "One"]},
        {"body_md": "changed body"},
        {"title": "  Idempotent note"},
        {"course_id": str(uuid.uuid4())},
        {"owner_type": "material"},
        {"node_id": str(uuid.uuid4())},
    ):
        attempt = dict(fields_payload)
        attempt.update(changed)
        rejected = _create_note(client, attempt)
        assert rejected.status_code == 409, (changed, rejected.text)
        assert rejected.json()["detail"]["code"] == "operation_conflict"

    card_payload = _card_payload(
        course_id,
        [first["id"], second["id"]],
        operation_id="card-order-op",
    )
    assert _create_card(client, card_payload).status_code == 201
    for changed in (
        {"evidence_ids": [second["id"], first["id"]]},
        {"front_md": "changed front"},
        {"front_md": "Idempotent card front "},
        {"kind": "card_reverse"},
        {"node_id": str(uuid.uuid4())},
    ):
        attempt = dict(card_payload)
        attempt.update(changed)
        rejected = _create_card(client, attempt)
        assert rejected.status_code == 409, (changed, rejected.text)
        assert rejected.json()["detail"]["code"] == "operation_conflict"

    shared_op_note = _note_payload(course_id, [first["id"]], operation_id="shared-action-op")
    shared_op_card = _card_payload(course_id, [first["id"]], operation_id="shared-action-op")
    note_response = _create_note(client, shared_op_note)
    card_response = _create_card(client, shared_op_card)
    assert note_response.status_code == 201, note_response.text
    assert card_response.status_code == 201, card_response.text
    assert note_response.json()["id"] != card_response.json()["id"]
    with _factory(client)() as session:
        shared_ledgers = list(
            session.scalars(
                select(OperationLedger).where(
                    OperationLedger.client_operation_id == "shared-action-op"
                )
            )
        )
        assert sorted(ledger.action for ledger in shared_ledgers) == [
            evidence_service.CARD_CREATE_ACTION,
            evidence_service.NOTE_CREATE_ACTION,
        ]

    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    second_headers = {"X-Profile-Id": second_profile}
    second_course = _course(client, "Second profile course", headers=second_headers)
    second_note = _create_note(
        client,
        _note_payload(second_course, operation_id="note-fields-op"),
        headers=second_headers,
    )
    assert second_note.status_code == 201, second_note.text


def test_note_card_idempotency_missing_result_version_and_validation(
    client: TestClient,
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Result evidence")
    note_payload = _note_payload(course_id, [evidence["id"]], operation_id="note-delete-op")
    created_note = _create_note(client, note_payload)
    assert created_note.status_code == 201, created_note.text
    note_id = created_note.json()["id"]
    deleted_note = client.delete(f"/api/v1/notes/{note_id}")
    assert deleted_note.status_code == 200, deleted_note.text
    replay_note = _create_note(client, note_payload)
    assert replay_note.status_code == 409, replay_note.text
    assert replay_note.json()["detail"]["code"] == "operation_unavailable"
    assert "different request bytes" not in replay_note.json()["detail"]["message"]

    card_payload = _card_payload(course_id, [evidence["id"]], operation_id="card-delete-op")
    created_card = _create_card(client, card_payload)
    assert created_card.status_code == 201, created_card.text
    card_id = created_card.json()["id"]
    assert client.delete(f"/api/v1/flashcards/{card_id}").status_code == 204
    replay_card = _create_card(client, card_payload)
    assert replay_card.status_code == 409, replay_card.text
    assert replay_card.json()["detail"]["code"] == "operation_unavailable"

    cross_payload = _note_payload(course_id, operation_id="note-cross-profile-op")
    cross_note = _create_note(client, cross_payload)
    assert cross_note.status_code == 201, cross_note.text
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    second_headers = {"X-Profile-Id": second_profile}
    foreign_course = _course(client, "Foreign", headers=second_headers)
    foreign_note = _create_note(
        client,
        _note_payload(foreign_course, operation_id="foreign-note-op"),
        headers=second_headers,
    )
    assert foreign_note.status_code == 201, foreign_note.text
    with _factory(client)() as session:
        ledger = session.scalar(
            select(OperationLedger).where(
                OperationLedger.client_operation_id == "note-cross-profile-op"
            )
        )
        assert ledger is not None
        ledger.result_id = foreign_note.json()["id"]
        session.commit()
    cross_replay = _create_note(client, cross_payload)
    assert cross_replay.status_code == 409, cross_replay.text
    assert cross_replay.json()["detail"]["code"] == "operation_unavailable"

    version_payload = _card_payload(course_id, operation_id="card-v0-op")
    assert _create_card(client, version_payload).status_code == 201
    with _factory(client)() as session:
        ledger = session.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "card-v0-op")
        )
        assert ledger is not None
        ledger.request_mac_version = "v0"
        session.commit()
    old_version_replay = _create_card(client, version_payload)
    assert old_version_replay.status_code == 503, old_version_replay.text
    assert old_version_replay.json()["detail"]["code"] == "evidence_unavailable"

    validation_sentinel = "IDEMPOTENCY-VALIDATION-ECHO-SENTINEL"
    for endpoint, base_payload in (
        ("/api/v1/notes", _note_payload(course_id)),
        ("/api/v1/flashcards", _card_payload(course_id)),
    ):
        for bad_id in ("", "x" * 121, validation_sentinel + "x" * 200):
            payload = dict(base_payload)
            payload["client_operation_id"] = bad_id
            response = client.post(
                endpoint,
                json=payload,
                headers={"X-Request-ID": "req-idempotency-validation"},
            )
            assert response.status_code == 422, (endpoint, bad_id, response.text)
            assert response.headers["x-request-id"] == "req-idempotency-validation"
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["request_id"] == "req-idempotency-validation"
            assert validation_sentinel not in response.text
            assert isinstance(response.json()["detail"], list)


def test_note_card_idempotency_key_fail_closed_and_legacy_unchanged(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Key evidence")

    def unavailable_key(ref: str, *, label: str) -> bytes:
        raise evidence_service.EvidenceUnavailable(f"evidence {label} key is unavailable")

    evidence_service.reset_request_mac_key_cache()
    monkeypatch.setattr(evidence_service, "_load_mac_key", unavailable_key)

    failed_note = _create_note(
        client,
        _note_payload(course_id, [evidence["id"]], operation_id="key-note-op"),
        headers={"X-Request-ID": "req-key-note"},
    )
    assert failed_note.status_code == 503, failed_note.text
    assert failed_note.headers["cache-control"] == "no-store"
    assert failed_note.json()["detail"]["code"] == "evidence_unavailable"
    assert failed_note.json()["detail"]["request_id"] == "req-key-note"

    failed_card = _create_card(
        client,
        _card_payload(course_id, [evidence["id"]], operation_id="key-card-op"),
        headers={"X-Request-ID": "req-key-card"},
    )
    assert failed_card.status_code == 503, failed_card.text
    assert failed_card.json()["detail"]["code"] == "evidence_unavailable"
    assert failed_card.json()["detail"]["request_id"] == "req-key-card"
    assert _counts(client) == {
        "notes": 0,
        "note_versions": 0,
        "note_evidence": 0,
        "cards": 0,
        "card_steps": 0,
        "card_evidence": 0,
        "ledger": 0,
    }

    legacy_note = _create_note(client, _note_payload(course_id, [evidence["id"]]))
    assert legacy_note.status_code == 201, legacy_note.text
    legacy_card = _create_card(client, _card_payload(course_id, [evidence["id"]]))
    assert legacy_card.status_code == 201, legacy_card.text
    with _factory(client)() as session:
        assert list(session.scalars(select(OperationLedger))) == []


def test_note_card_idempotency_unique_race_replay_and_conflict(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Race evidence")
    note_payload = _note_payload(course_id, [evidence["id"]], operation_id="note-race-op")
    created_note = _create_note(client, note_payload)
    assert created_note.status_code == 201, created_note.text
    note_id = created_note.json()["id"]

    original = evidence_service.find_operation_ledger
    calls = {"lookup": 0}

    def miss_note_once(
        session: Any,
        *,
        profile_id: str,
        action: str,
        client_operation_id: str,
    ) -> Any:
        if (
            action == evidence_service.NOTE_CREATE_ACTION
            and client_operation_id == "note-race-op"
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

    monkeypatch.setattr(evidence_service, "find_operation_ledger", miss_note_once)
    race_replay = _create_note(client, note_payload)
    assert race_replay.status_code == 201, race_replay.text
    assert race_replay.json()["id"] == note_id
    assert calls["lookup"] == 1
    counts = _counts(client)
    assert counts["notes"] == 1 and counts["note_evidence"] == 1 and counts["ledger"] == 1

    calls["lookup"] = 0
    conflict_payload = dict(note_payload)
    conflict_payload["body_md"] = "race changed body"
    race_conflict = _create_note(client, conflict_payload)
    assert race_conflict.status_code == 409, race_conflict.text
    assert race_conflict.json()["detail"]["code"] == "operation_conflict"
    assert calls["lookup"] == 1
    assert _counts(client) == counts

    card_payload = _card_payload(course_id, [evidence["id"]], operation_id="card-race-op")
    created_card = _create_card(client, card_payload)
    assert created_card.status_code == 201, created_card.text
    card_id = created_card.json()["id"]
    calls["lookup"] = 0

    def miss_card_once(
        session: Any,
        *,
        profile_id: str,
        action: str,
        client_operation_id: str,
    ) -> Any:
        if (
            action == evidence_service.CARD_CREATE_ACTION
            and client_operation_id == "card-race-op"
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

    monkeypatch.setattr(evidence_service, "find_operation_ledger", miss_card_once)
    card_replay = _create_card(client, card_payload)
    assert card_replay.status_code == 201, card_replay.text
    assert card_replay.json()["id"] == card_id
    assert calls["lookup"] == 1
    card_counts = _counts(client)
    assert card_counts["cards"] == 1 and card_counts["card_steps"] == 1
    assert card_counts["card_evidence"] == 1 and card_counts["ledger"] == 2

    calls["lookup"] = 0
    card_conflict_payload = dict(card_payload)
    card_conflict_payload["front_md"] = "race changed front"
    card_conflict = _create_card(client, card_conflict_payload)
    assert card_conflict.status_code == 409, card_conflict.text
    assert card_conflict.json()["detail"]["code"] == "operation_conflict"
    assert calls["lookup"] == 1
    assert _counts(client) == card_counts


def test_note_card_idempotency_concurrent_same_operation(client: TestClient) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Concurrent note evidence")
    note_payload = _note_payload(course_id, [evidence["id"]], operation_id="note-concurrent-op")
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    responses: list[Any] = []

    def worker(payload: dict[str, Any], endpoint: str) -> None:
        barrier.wait()
        response = client.post(endpoint, json=payload)
        with lock:
            responses.append(response)

    threads = [
        threading.Thread(target=worker, args=(note_payload, "/api/v1/notes")) for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text) for response in responses
    ]
    ids = {response.json()["id"] for response in responses}
    assert len(ids) == 1
    counts = _counts(client)
    assert counts == {
        "notes": 1,
        "note_versions": 0,
        "note_evidence": 1,
        "cards": 0,
        "card_steps": 0,
        "card_evidence": 0,
        "ledger": 1,
    }

    card_payload = _card_payload(course_id, [evidence["id"]], operation_id="card-concurrent-op")
    barrier = threading.Barrier(2)
    responses = []
    threads = [
        threading.Thread(target=worker, args=(card_payload, "/api/v1/flashcards")) for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert [response.status_code for response in responses] == [201, 201], [
        (response.status_code, response.text) for response in responses
    ]
    card_ids = {response.json()["id"] for response in responses}
    assert len(card_ids) == 1
    counts = _counts(client)
    assert counts["cards"] == 1 and counts["card_steps"] == 1
    assert counts["card_evidence"] == 1 and counts["ledger"] == 2


def test_raw_byte_canonical_strictness_uuid_case_nfc_and_omitted_null(
    client: TestClient,
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Canonical raw byte evidence")

    minimal = {
        "title": "Canonical omitted optional",
        "body_md": "Raw body bytes",
        "course_id": course_id,
        "client_operation_id": "canonical-omitted-op",
    }
    first = _create_note(client, minimal)
    assert first.status_code == 201, first.text
    explicit_nulls: dict[str, Any] = {
        **minimal,
        "node_id": None,
        "owner_id": None,
        "owner_type": "standalone",
        "tags": [],
        "evidence_ids": [],
    }
    replay = _create_note(client, explicit_nulls)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert _counts(client)["ledger"] == 1

    uuid_payload = _note_payload(course_id, operation_id="canonical-uuid-case-op")
    uuid_created = _create_note(client, uuid_payload)
    assert uuid_created.status_code == 201, uuid_created.text
    uuid_variant = dict(uuid_payload)
    uuid_variant["course_id"] = course_id.upper()
    uuid_conflict = _create_note(client, uuid_variant)
    assert uuid_conflict.status_code == 409, uuid_conflict.text
    assert uuid_conflict.json()["detail"]["code"] == "operation_conflict"

    evidence_payload = _note_payload(
        course_id, [evidence["id"]], operation_id="canonical-evidence-uuid-op"
    )
    evidence_created = _create_note(client, evidence_payload)
    assert evidence_created.status_code == 201, evidence_created.text
    for variant_id in (
        evidence["id"].upper(),
        evidence["id"].replace("-", ""),
    ):
        variant = dict(evidence_payload)
        variant["evidence_ids"] = [variant_id]
        conflict = _create_note(client, variant)
        assert conflict.status_code == 409, (variant_id, conflict.text)
        assert conflict.json()["detail"]["code"] == "operation_conflict"

    nfc_payload = _note_payload(
        course_id,
        operation_id="canonical-nfc-op",
        title="Caf\u00e9 notes",
        body_md="na\u00efve body",
    )
    nfc_created = _create_note(client, nfc_payload)
    assert nfc_created.status_code == 201, nfc_created.text
    nfd_payload = dict(nfc_payload)
    nfd_payload["title"] = "Cafe\u0301 notes"
    nfd_payload["body_md"] = "nai\u0308ve body"
    nfc_conflict = _create_note(client, nfd_payload)
    assert nfc_conflict.status_code == 409, nfc_conflict.text
    assert nfc_conflict.json()["detail"]["code"] == "operation_conflict"

    card_payload = _card_payload(
        course_id, operation_id="canonical-card-nfc-op", front_md="Caf\u00e9 front"
    )
    card_created = _create_card(client, card_payload)
    assert card_created.status_code == 201, card_created.text
    card_variant = dict(card_payload)
    card_variant["front_md"] = "Cafe\u0301 front"
    card_conflict = _create_card(client, card_variant)
    assert card_conflict.status_code == 409, card_conflict.text
    assert card_conflict.json()["detail"]["code"] == "operation_conflict"
