from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from conftest import AnonymousTestClient
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import (
    Column,
    ForeignKey,
    MetaData,
    Table,
    Uuid,
    delete,
    select,
)
from sqlalchemy.orm import Session

from app.domain.models import (
    CardEvidence,
    ChatMessage,
    ChatMessageEvidence,
    DeletedItem,
    Note,
    NoteEvidence,
    OperationLedger,
    StudyEvidence,
)
from app.services.platform import evidence as evidence_service
from app.services.platform.scan_scheduler import ScanScheduler


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _course(
    client: TestClient, title: str = "Lifecycle", headers: dict[str, str] | None = None
) -> str:
    response = client.post("/api/v1/courses", json={"title": title}, headers=headers)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _evidence(
    client: TestClient,
    text: str = "Lifecycle excerpt",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    response = client.post("/api/v1/evidence", json={"text": text}, headers=headers)
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _orphan_evidence(session: Session, profile_id: str, label: str = "Orphan") -> StudyEvidence:
    row = StudyEvidence(
        profile_id=profile_id,
        evidence_kind="paste",
        safe_label=label,
        retention="excerpt",
        quote=f"{label} quote",
        locator_schema_version=1,
        created_via="study_ui",
    )
    session.add(row)
    session.flush()
    row_id = row.id
    session.commit()
    assert row_id
    return row


def test_delete_evidence_removes_row_and_all_typed_links(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Delete route excerpt")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Delete note",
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
            "front_md": "Front",
            "back_md": "Back",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert card.status_code == 201, card.text
    chat_session = client.post("/api/v1/chat/sessions", json={"title": "Delete chat"}).json()
    with _factory(client)() as db:
        message = ChatMessage(
            session_id=chat_session["id"],
            profile_id=profile_id,
            role="user",
            blocks=[{"type": "text", "md": "Hello"}],
        )
        db.add(message)
        db.flush()
        db.add(
            ChatMessageEvidence(
                profile_id=profile_id,
                message_id=message.id,
                evidence_id=evidence["id"],
                ordinal=0,
                handle="e0",
            )
        )
        db.commit()
        message_id = message.id

    response = client.delete(
        f"/api/v1/evidence/{evidence['id']}",
        headers={"X-Request-ID": "req-evidence-delete"},
    )
    assert response.status_code == 204
    assert response.content == b""
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-request-id"] == "req-evidence-delete"

    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is None
        assert db.get(Note, note.json()["id"]) is not None
        assert (
            list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note.json()["id"])))
            == []
        )
        assert (
            list(db.scalars(select(CardEvidence).where(CardEvidence.card_id == card.json()["id"])))
            == []
        )
        assert db.get(ChatMessage, message_id) is not None
        assert (
            list(
                db.scalars(
                    select(ChatMessageEvidence).where(ChatMessageEvidence.message_id == message_id)
                )
            )
            == []
        )

    second = client.delete(
        f"/api/v1/evidence/{evidence['id']}",
        headers={"X-Request-ID": "req-evidence-delete-missing"},
    )
    assert second.status_code == 404
    assert second.headers["cache-control"] == "no-store"
    assert second.headers["x-request-id"] == "req-evidence-delete-missing"
    body = second.json()
    assert body["detail"]["code"] == "evidence_not_found"
    assert body["detail"]["request_id"] == "req-evidence-delete-missing"


def test_delete_evidence_hidden_not_found_and_auth_csrf_profile_negatives(
    client: TestClient,
) -> None:
    own = _evidence(client, "Owned delete target")
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    second_headers = {"X-Profile-Id": second_profile}
    foreign = _evidence(client, "Foreign delete target", headers=second_headers)

    sentinel = "HIDDEN-DELETE-SENTINEL-NOT-ECHOED"
    for target in (sentinel, "x" * 200, "not-a-uuid", str(uuid.uuid4()), foreign["id"]):
        response = client.delete(
            f"/api/v1/evidence/{target}",
            headers={"X-Request-ID": f"req-{target[:8]}"},
        )
        assert response.status_code == 404, (target, response.text)
        assert response.headers["cache-control"] == "no-store"
        if target == sentinel:
            assert sentinel not in response.text
        body = response.json()
        assert body["detail"]["code"] == "evidence_not_found"
        assert body["detail"]["request_id"] == f"req-{target[:8]}"

    assert client.delete(f"/api/v1/evidence/{own['id']}", headers=second_headers).status_code == 404
    assert (
        client.get(f"/api/v1/evidence/{foreign['id']}", headers=second_headers).status_code == 200
    )
    assert (
        client.delete(f"/api/v1/evidence/{foreign['id']}", headers=second_headers).status_code
        == 204
    )
    assert client.delete(f"/api/v1/evidence/{own['id']}").status_code == 204

    forbidden = _evidence(client, "CSRF protected target")
    bad_csrf = client.delete(
        f"/api/v1/evidence/{forbidden['id']}",
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert bad_csrf.status_code == 403
    saved_csrf = client.headers.pop("X-CSRF-Token")
    try:
        missing_csrf = client.delete(f"/api/v1/evidence/{forbidden['id']}")
    finally:
        client.headers["X-CSRF-Token"] = saved_csrf
    assert missing_csrf.status_code == 403

    saved_profile = client.headers.pop("X-Profile-Id")
    try:
        missing_profile = client.delete(f"/api/v1/evidence/{forbidden['id']}")
    finally:
        client.headers["X-Profile-Id"] = saved_profile
    assert missing_profile.status_code == 400
    unknown_profile = client.delete(
        f"/api/v1/evidence/{forbidden['id']}",
        headers={"X-Profile-Id": str(uuid.uuid4())},
    )
    assert unknown_profile.status_code == 403

    anonymous = AnonymousTestClient(_app(client))
    unauthenticated = anonymous.delete(f"/api/v1/evidence/{forbidden['id']}")
    assert unauthenticated.status_code == 401
    assert client.get(f"/api/v1/evidence/{forbidden['id']}").status_code == 200


def test_delete_evidence_leaves_independent_copies_intact(client: TestClient) -> None:
    course_id = _course(client)
    quote = "Independent-copy sentinel text stays in note and chat."
    evidence = _evidence(client, quote)
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Copy note",
            "body_md": f"Note copied: {quote}",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert note.status_code == 201, note.text
    card = client.post(
        "/api/v1/flashcards",
        json={
            "kind": "card_basic",
            "front_md": quote,
            "back_md": quote,
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert card.status_code == 201, card.text
    chat_session = client.post("/api/v1/chat/sessions", json={"title": "Copy chat"}).json()
    with _factory(client)() as db:
        message = ChatMessage(
            session_id=chat_session["id"],
            role="user",
            blocks=[{"type": "text", "md": f"Chat copied: {quote}"}],
        )
        db.add(message)
        db.commit()
        message_id = message.id

    assert client.delete(f"/api/v1/evidence/{evidence['id']}").status_code == 204
    note_detail = client.get(f"/api/v1/notes/{note.json()['id']}")
    assert note_detail.status_code == 200
    assert quote in str(note_detail.json()["body"])
    cards = client.get("/api/v1/flashcards").json()
    card_row = next(row for row in cards if row["id"] == card.json()["id"])
    assert card_row["front"][0]["md"] == quote
    assert card_row["back"][0]["md"] == quote
    with _factory(client)() as db:
        restored_message = db.get(ChatMessage, message_id)
        assert restored_message is not None
        assert quote in str(restored_message.blocks)


def test_purge_orphan_evidence_keeps_referenced_note_card_chat(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    note_evidence = _evidence(client, "Note referenced evidence")
    card_evidence = _evidence(client, "Card referenced evidence")
    chat_evidence = _evidence(client, "Chat referenced evidence")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Referenced note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [note_evidence["id"]],
        },
    )
    assert note.status_code == 201, note.text
    card = client.post(
        "/api/v1/flashcards",
        json={
            "kind": "card_basic",
            "front_md": "Front",
            "back_md": "Back",
            "course_id": course_id,
            "evidence_ids": [card_evidence["id"]],
        },
    )
    assert card.status_code == 201, card.text
    chat_session = client.post("/api/v1/chat/sessions", json={"title": "Referenced chat"}).json()
    with _factory(client)() as db:
        message = ChatMessage(
            session_id=chat_session["id"],
            profile_id=profile_id,
            role="user",
            blocks=[{"type": "text", "md": "Hello"}],
        )
        db.add(message)
        db.flush()
        db.add(
            ChatMessageEvidence(
                profile_id=profile_id,
                message_id=message.id,
                evidence_id=chat_evidence["id"],
                ordinal=0,
                handle="e0",
            )
        )
        db.commit()
        orphan_one = _orphan_evidence(db, profile_id, "Orphan one")
        orphan_two = _orphan_evidence(db, profile_id, "Orphan two")
        orphan_ids = {orphan_one.id, orphan_two.id}

    with _factory(client)() as db:
        deleted = evidence_service.purge_orphan_evidence(db, profile_id=profile_id)
        db.commit()
        assert deleted == 2
        assert db.get(StudyEvidence, orphan_one.id) is None
        assert db.get(StudyEvidence, orphan_two.id) is None
        for evidence in (note_evidence, card_evidence, chat_evidence):
            assert db.get(StudyEvidence, evidence["id"]) is not None
            assert evidence_service.is_evidence_referenced(db, evidence["id"]) is True
        assert evidence_service.is_evidence_referenced(db, next(iter(orphan_ids))) is False
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 0
        db.commit()


def test_purge_orphan_evidence_is_profile_scoped_and_batched_idempotent(
    client: TestClient, profile_id: str
) -> None:
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    course_id = _course(client)
    linked = _evidence(client, "Batched survivor")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Batched note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [linked["id"]],
        },
    )
    assert note.status_code == 201, note.text
    with _factory(client)() as db:
        own_orphan = _orphan_evidence(db, profile_id, "Own orphan")
        other_orphan = _orphan_evidence(db, second_profile, "Other orphan")
        own_ids = [_orphan_evidence(db, profile_id, f"Batched {index}").id for index in range(5)]

    with _factory(client)() as db:
        deleted = evidence_service.purge_orphan_evidence(db, profile_id=profile_id, batch_size=2)
        db.commit()
        assert deleted == 6
        assert db.get(StudyEvidence, own_orphan.id) is None
        assert all(db.get(StudyEvidence, evidence_id) is None for evidence_id in own_ids)
        assert db.get(StudyEvidence, linked["id"]) is not None
        assert db.get(StudyEvidence, other_orphan.id) is not None
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 0
        db.commit()

    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=second_profile) == 1
        db.commit()
        assert db.get(StudyEvidence, other_orphan.id) is None


def test_future_link_table_registry_entry_is_honored_and_cascades(
    client: TestClient, profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _app(client).state.engine
    metadata = MetaData()
    study_table: Any = StudyEvidence.__table__
    study_table.to_metadata(metadata)
    view = Uuid(as_uuid=False)
    future_table = Table(
        "future_question_evidence",
        metadata,
        Column("id", view, primary_key=True),
        Column("profile_id", view, nullable=False),
        Column(
            "evidence_id",
            view,
            ForeignKey("study_evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    future_table.create(bind=engine, checkfirst=True)

    class _FutureQuestionEvidence:
        __table__ = future_table

    entry = evidence_service.EvidenceLinkTable(model=_FutureQuestionEvidence)
    monkeypatch.setattr(
        evidence_service,
        "EVIDENCE_LINK_TABLES",
        (*evidence_service.EVIDENCE_LINK_TABLES, entry),
    )

    kept = _evidence(client, "Future link kept")
    swept = _evidence(client, "Future link swept")
    with _factory(client)() as db:
        for evidence in (kept, swept):
            db.execute(
                future_table.insert().values(
                    id=str(uuid.uuid4()),
                    profile_id=profile_id,
                    evidence_id=evidence["id"],
                )
            )
        db.commit()
        assert evidence_service.is_evidence_referenced(db, kept["id"]) is True
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 0
        db.commit()

    deleted = client.delete(f"/api/v1/evidence/{kept['id']}")
    assert deleted.status_code == 204
    with _factory(client)() as db:
        assert db.get(StudyEvidence, kept["id"]) is None
        remaining_links = list(
            db.scalars(select(future_table.c.id).where(future_table.c.evidence_id == kept["id"]))
        )
        assert remaining_links == []
        db.execute(delete(future_table).where(future_table.c.evidence_id == swept["id"]))
        db.commit()
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 1
        db.commit()
        assert db.get(StudyEvidence, swept["id"]) is None


def test_scan_scheduler_runs_evidence_sweep_callback(client: TestClient, profile_id: str) -> None:
    scheduler = _app(client).state.scans
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Scheduler orphan")
        orphan_id = orphan.id
    count = scheduler.scan_evidence_sweep()
    assert count == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is None

    with _factory(client)() as db:
        second = _orphan_evidence(db, profile_id, "Scheduler scan_all orphan")
        second_id = second.id
    assert scheduler.scan_all(force=True) == {}
    with _factory(client)() as db:
        assert db.get(StudyEvidence, second_id) is None

    with _factory(client)() as db:
        third = _orphan_evidence(db, profile_id, "Service sweep orphan")
        third_id = third.id
    assert evidence_service.run_orphan_evidence_sweep(_app(client).state.session_factory) == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, third_id) is None


def test_concurrent_restores_of_shared_evidence_reuse_one_row(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Shared concurrent restore quote")
    note_ids: list[str] = []
    item_ids: list[str] = []
    for index in range(2):
        created = client.post(
            "/api/v1/notes",
            json={
                "title": f"Shared evidence note {index}",
                "body_md": "Body",
                "course_id": course_id,
                "evidence_ids": [evidence["id"]],
            },
        )
        assert created.status_code == 201, created.text
        note_id = created.json()["id"]
        note_ids.append(note_id)
        deleted = client.delete(f"/api/v1/notes/{note_id}")
        assert deleted.status_code == 200, deleted.text
        item_ids.append(deleted.json()["deleted_item_id"])

    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 0
        db.commit()
        # Force the missing-evidence path to exercise concurrent restore insertion.
        db.execute(delete(StudyEvidence).where(StudyEvidence.id == evidence["id"]))
        db.commit()
        assert db.get(StudyEvidence, evidence["id"]) is None

    statuses: list[int] = []
    errors: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def restore_item(item_id: str) -> None:
        barrier.wait()
        response = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        with lock:
            statuses.append(response.status_code)
            if response.status_code != 200:
                errors.append(response.text)

    threads = [threading.Thread(target=restore_item, args=(item_id,)) for item_id in item_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
        assert not thread.is_alive()
    assert statuses == [200, 200], errors

    with _factory(client)() as db:
        rows = list(db.scalars(select(StudyEvidence).where(StudyEvidence.id == evidence["id"])))
        assert len(rows) == 1
        assert rows[0].profile_id == profile_id
        assert rows[0].quote == "Shared concurrent restore quote"
        for note_id in note_ids:
            links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
            assert [link.evidence_id for link in links] == [evidence["id"]]


def test_profile_deletion_cascades_evidence_links_and_trash(client: TestClient) -> None:
    second_profile = client.post("/api/v1/profiles", json={"name": "Delete me"}).json()["id"]
    headers = {"X-Profile-Id": second_profile}
    course_id = _course(client, title="Second course", headers=headers)
    evidence = _evidence(client, "Profile cascade evidence", headers=headers)
    kept_note = client.post(
        "/api/v1/notes",
        json={
            "title": "Kept note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
        headers=headers,
    )
    assert kept_note.status_code == 201, kept_note.text
    trashed_note = client.post(
        "/api/v1/notes",
        json={
            "title": "Trashed note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
        headers=headers,
    )
    assert trashed_note.status_code == 201, trashed_note.text
    deleted = client.delete(f"/api/v1/notes/{trashed_note.json()['id']}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    assert client.delete(f"/api/v1/profiles/{second_profile}").status_code == 204
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is None
        assert db.get(DeletedItem, item_id) is None
        assert (
            list(
                db.scalars(
                    select(NoteEvidence).where(NoteEvidence.note_id == kept_note.json()["id"])
                )
            )
            == []
        )


def test_trash_snapshot_embeds_evidence_rows_in_payload(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Embedded snapshot quote")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Embedded note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    )
    assert note.status_code == 201, note.text
    deleted = client.delete(f"/api/v1/notes/{note.json()['id']}")
    assert deleted.status_code == 200, deleted.text

    with _factory(client)() as db:
        item = db.get(DeletedItem, deleted.json()["deleted_item_id"])
        assert item is not None
        rows = item.payload["evidence_rows"]
        assert len(rows) == 1
        assert rows[0]["id"] == evidence["id"]
        assert rows[0]["profile_id"] == profile_id
        assert rows[0]["quote"] == "Embedded snapshot quote"
        assert rows[0]["quote_mac"] is not None
        assert "mac_key_version" in rows[0]


def test_global_sweep_respects_second_profile_legacy_snapshot(client: TestClient) -> None:
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    headers = {"X-Profile-Id": second_profile}
    course_id = _course(client, title="Second", headers=headers)
    evidence = _evidence(client, "Second legacy proof", headers=headers)
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Second legacy note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
        headers=headers,
    )
    assert note.status_code == 201, note.text
    deleted = client.delete(f"/api/v1/notes/{note.json()['id']}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    with _factory(client)() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload.pop("evidence_rows", None)
        item.payload = payload
        db.commit()

    assert evidence_service.run_orphan_evidence_sweep(_app(client).state.session_factory) == 0
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is not None

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    with _factory(client)() as db:
        links = list(
            db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note.json()["id"]))
        )
        assert [link.evidence_id for link in links] == [evidence["id"]]


def test_trash_purge_and_expiry_release_sweep_protection(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Purge releases proof")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Purge releases note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()
    deleted = client.delete(f"/api/v1/notes/{note['id']}")
    item_id = deleted.json()["deleted_item_id"]
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 0
        db.commit()
    assert client.delete(f"/api/v1/deleted-items/{item_id}").status_code == 204
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) >= 1
        db.commit()
        assert db.get(StudyEvidence, evidence["id"]) is None

    second = _evidence(client, "Expired releases proof")
    second_note = client.post(
        "/api/v1/notes",
        json={
            "title": "Expired releases note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [second["id"]],
        },
    ).json()
    second_item = client.delete(f"/api/v1/notes/{second_note['id']}").json()["deleted_item_id"]
    with _factory(client)() as db:
        item = db.get(DeletedItem, second_item)
        assert item is not None
        item.purge_after = datetime.now(UTC) - timedelta(days=1)
        db.commit()
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) >= 1
        db.commit()
        assert db.get(StudyEvidence, second["id"]) is None


def test_malformed_trash_payloads_do_not_crash_or_overprotect(
    client: TestClient, profile_id: str
) -> None:
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Malformed payload orphan")
        orphan_id = orphan.id
        db.add(
            DeletedItem(
                profile_id=profile_id,
                entity_type="note",
                title="Malformed payload",
                payload=cast(
                    Any,
                    {
                        "tables": {
                            "note_evidence": [
                                None,
                                {"evidence_id": orphan_id, "profile_id": "other-profile"},
                                {"evidence_id": orphan_id, "profile_id": None},
                                {"evidence_id": 123},
                                {"evidence_id": "not-a-uuid"},
                            ],
                            "card_evidence": "not-a-list",
                        },
                        "evidence_rows": "bad",
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.add(
            DeletedItem(
                profile_id=profile_id,
                entity_type="note",
                title="Malformed shape",
                payload=cast(
                    Any,
                    {
                        "tables": "bad",
                        "evidence_rows": [None, {"id": "x" * 100}, {"id": 123}],
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 1
        db.commit()
        assert db.get(StudyEvidence, orphan_id) is None


def test_sweep_batches_skip_protected_candidates_and_delete_unprotected(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    protected_ids: list[str] = []
    for index in range(4):
        evidence = _evidence(client, f"Protected batch proof {index}")
        protected_ids.append(evidence["id"])
        note = client.post(
            "/api/v1/notes",
            json={
                "title": f"Protected batch note {index}",
                "body_md": "Body",
                "course_id": course_id,
                "evidence_ids": [evidence["id"]],
            },
        ).json()
        assert client.delete(f"/api/v1/notes/{note['id']}").status_code == 200
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Unprotected batch orphan")
        orphan_id = orphan.id

    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id, batch_size=2) == 1
        db.commit()
        assert db.get(StudyEvidence, orphan_id) is None
        for evidence_id in protected_ids:
            assert db.get(StudyEvidence, evidence_id) is not None


def test_scan_scheduler_logs_evidence_sweep_failure_without_content(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    def failing_sweep() -> int:
        raise RuntimeError("SENTINEL-SWEEP-CONTENT")

    scheduler = ScanScheduler(
        _app(client).state.session_factory,
        _app(client).state.blobs,
        _app(client).state.jobs,
        lambda _topic, _payload: None,
        evidence_sweep=failing_sweep,
    )
    with caplog.at_level(logging.WARNING):
        assert scheduler.scan_evidence_sweep() == 0
    assert "evidence_sweep_failed" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "SENTINEL-SWEEP-CONTENT" not in caplog.text


def test_operation_ledger_replay_after_delete_and_sweep_conflicts(
    client: TestClient, profile_id: str
) -> None:
    delete_payload = {
        "text": "Ledger delete replay proof",
        "label": "Ledger delete",
        "client_operation_id": "ledger-delete-op",
    }
    created = client.post("/api/v1/evidence", json=delete_payload)
    assert created.status_code == 201, created.text
    evidence_id = cast(dict[str, Any], created.json())["id"]
    assert client.delete(f"/api/v1/evidence/{evidence_id}").status_code == 204
    replay = client.post("/api/v1/evidence", json=delete_payload)
    assert replay.status_code == 409
    assert "missing" in replay.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence_id) is None
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "ledger-delete-op")
        )
        assert ledger is not None

    sweep_payload = {
        "text": "Ledger sweep replay proof",
        "label": "Ledger sweep",
        "client_operation_id": "ledger-sweep-op",
    }
    swept_created = client.post("/api/v1/evidence", json=sweep_payload)
    assert swept_created.status_code == 201, swept_created.text
    swept_id = cast(dict[str, Any], swept_created.json())["id"]
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) >= 1
        db.commit()
        assert db.get(StudyEvidence, swept_id) is None
    swept_replay = client.post("/api/v1/evidence", json=sweep_payload)
    assert swept_replay.status_code == 409
    assert "missing" in swept_replay.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, swept_id) is None
        ledger = db.scalar(
            select(OperationLedger).where(OperationLedger.client_operation_id == "ledger-sweep-op")
        )
        assert ledger is not None


def test_sweep_lock_first_makes_concurrent_link_fail_cleanly(
    client: TestClient, profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Sweep lock first proof")
    late_title = "Late concurrent linked note"
    locked = threading.Event()
    release = threading.Event()
    original_collect = evidence_service.collect_trash_referenced_evidence_ids

    def blocking_collect(session: Session, *, profile_id: str | None = None) -> set[str]:
        locked.set()
        assert release.wait(10)
        return original_collect(session, profile_id=profile_id)

    monkeypatch.setattr(evidence_service, "collect_trash_referenced_evidence_ids", blocking_collect)
    sweep_result: dict[str, int] = {}

    def run_sweep() -> None:
        with _factory(client)() as db:
            sweep_result["deleted"] = evidence_service.purge_orphan_evidence(
                db, profile_id=profile_id
            )
            db.commit()

    sweep_thread = threading.Thread(target=run_sweep)
    sweep_thread.start()
    assert locked.wait(10)

    link_started = threading.Event()
    link_result: dict[str, Any] = {}

    def create_linked_note() -> None:
        link_started.set()
        response = client.post(
            "/api/v1/notes",
            json={
                "title": late_title,
                "body_md": "Body",
                "course_id": course_id,
                "evidence_ids": [evidence["id"]],
            },
        )
        link_result["status"] = response.status_code

    link_thread = threading.Thread(target=create_linked_note)
    link_thread.start()
    assert link_started.wait(10)
    time.sleep(0.3)
    assert link_thread.is_alive()
    release.set()
    link_thread.join(timeout=20)
    assert not link_thread.is_alive()
    sweep_thread.join(timeout=20)
    assert not sweep_thread.is_alive()
    assert sweep_result["deleted"] == 1
    assert link_result["status"] == 404
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is None
        assert list(db.scalars(select(Note).where(Note.title == late_title))) == []
        assert (
            list(db.scalars(select(NoteEvidence).where(NoteEvidence.evidence_id == evidence["id"])))
            == []
        )


def test_sweep_waits_for_uncommitted_link_and_skips_committed_reference(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Committed link race proof")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Waits for link note",
            "body_md": "Body",
            "course_id": course_id,
        },
    ).json()
    note_id = note["id"]
    ready = threading.Event()
    proceed = threading.Event()
    link_errors: list[Exception] = []

    def link_transaction() -> None:
        try:
            with _factory(client)() as db:
                evidence_service.link_note_evidence(
                    db,
                    profile_id=profile_id,
                    note_id=note_id,
                    evidence_ids=[evidence["id"]],
                )
                ready.set()
                assert proceed.wait(10)
                db.commit()
        except Exception as error:
            link_errors.append(error)
            ready.set()

    link_thread = threading.Thread(target=link_transaction)
    link_thread.start()
    assert ready.wait(10)
    sweep_result: dict[str, int] = {}

    def sweeper() -> None:
        with _factory(client)() as db:
            sweep_result["deleted"] = evidence_service.purge_orphan_evidence(
                db, profile_id=profile_id
            )
            db.commit()

    sweep_thread = threading.Thread(target=sweeper)
    sweep_thread.start()
    time.sleep(0.3)
    assert sweep_thread.is_alive()
    proceed.set()
    link_thread.join(timeout=20)
    sweep_thread.join(timeout=20)
    assert not link_thread.is_alive()
    assert not sweep_thread.is_alive()
    assert link_errors == []
    assert sweep_result["deleted"] == 0
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is not None
        links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [link.evidence_id for link in links] == [evidence["id"]]


def test_concurrent_sweep_and_legacy_trash_restore_preserves_links(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Concurrent restore race proof")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Concurrent restore note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()
    note_id = note["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    with _factory(client)() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload.pop("evidence_rows", None)
        item.payload = payload
        db.commit()

    barrier = threading.Barrier(2)
    restore_status: dict[str, int] = {}
    sweep_result: dict[str, int] = {}
    errors: list[str] = []

    def restore() -> None:
        barrier.wait()
        response = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        restore_status["code"] = response.status_code
        if response.status_code != 200:
            errors.append(response.text)

    def sweep() -> None:
        barrier.wait()
        with _factory(client)() as db:
            sweep_result["deleted"] = evidence_service.purge_orphan_evidence(
                db, profile_id=profile_id
            )
            db.commit()

    restore_thread = threading.Thread(target=restore)
    sweep_thread = threading.Thread(target=sweep)
    restore_thread.start()
    sweep_thread.start()
    restore_thread.join(timeout=30)
    sweep_thread.join(timeout=30)
    assert not restore_thread.is_alive()
    assert not sweep_thread.is_alive()
    assert restore_status["code"] == 200, errors
    assert sweep_result["deleted"] == 0
    with _factory(client)() as db:
        assert db.get(StudyEvidence, evidence["id"]) is not None
        links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [link.evidence_id for link in links] == [evidence["id"]]
