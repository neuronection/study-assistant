from __future__ import annotations

import logging
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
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
from sqlalchemy.exc import OperationalError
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
from app.services.platform import trash
from app.services.platform.scan_scheduler import ScanScheduler


def _factory(client: TestClient) -> Any:
    return cast(Any, client.app).state.session_factory


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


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


def _orphan_evidence(
    session: Session,
    profile_id: str,
    label: str = "Orphan",
    *,
    created_at: datetime | None = None,
) -> StudyEvidence:
    row = StudyEvidence(
        profile_id=profile_id,
        evidence_kind="paste",
        safe_label=label,
        retention="excerpt",
        quote=f"{label} quote",
        locator_schema_version=1,
        created_via="study_ui",
        **({"created_at": created_at} if created_at is not None else {}),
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
        deleted = evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
        db.commit()
        assert deleted == 2
        assert db.get(StudyEvidence, orphan_one.id) is None
        assert db.get(StudyEvidence, orphan_two.id) is None
        for evidence in (note_evidence, card_evidence, chat_evidence):
            assert db.get(StudyEvidence, evidence["id"]) is not None
            assert evidence_service.is_evidence_referenced(db, evidence["id"]) is True
        assert evidence_service.is_evidence_referenced(db, next(iter(orphan_ids))) is False
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 0
        )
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
        deleted = evidence_service.purge_orphan_evidence(
            db, profile_id=profile_id, batch_size=2, grace_seconds=0
        )
        db.commit()
        assert deleted == 6
        assert db.get(StudyEvidence, own_orphan.id) is None
        assert all(db.get(StudyEvidence, evidence_id) is None for evidence_id in own_ids)
        assert db.get(StudyEvidence, linked["id"]) is not None
        assert db.get(StudyEvidence, other_orphan.id) is not None
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 0
        )
        db.commit()

    with _factory(client)() as db:
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=second_profile, grace_seconds=0)
            == 1
        )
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
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 0
        )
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
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 1
        )
        db.commit()
        assert db.get(StudyEvidence, swept["id"]) is None


def test_scan_scheduler_runs_evidence_sweep_callback(client: TestClient, profile_id: str) -> None:
    scheduler = _app(client).state.scans
    backdated = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Scheduler orphan", created_at=backdated)
        orphan_id = orphan.id
    count = scheduler.scan_evidence_sweep()
    assert count == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is None

    with _factory(client)() as db:
        second = _orphan_evidence(db, profile_id, "Scheduler scan_all orphan", created_at=backdated)
        second_id = second.id
    assert scheduler.scan_all(force=True) == {}
    with _factory(client)() as db:
        assert db.get(StudyEvidence, second_id) is None

    with _factory(client)() as db:
        third = _orphan_evidence(db, profile_id, "Service sweep orphan", created_at=backdated)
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
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 0
        )
        db.commit()
    assert client.delete(f"/api/v1/deleted-items/{item_id}").status_code == 204
    with _factory(client)() as db:
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) >= 1
        )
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
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) >= 1
        )
        db.commit()
        assert db.get(StudyEvidence, second["id"]) is None


def test_malformed_trash_payloads_fail_closed_with_zero_deletions(
    client: TestClient, profile_id: str, caplog: pytest.LogCaptureFixture
) -> None:
    sentinel = "MALFORMED-TRASH-PAYLOAD-SENTINEL"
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
                        "sentinel": sentinel,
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
                        "sentinel": sentinel,
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    with _factory(client)() as db, pytest.raises(evidence_service.TrashSnapshotUnreadable):
        evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None
    scheduler = _app(client).state.scans
    with caplog.at_level(logging.WARNING):
        assert scheduler.scan_evidence_sweep() == 0
    assert "evidence_sweep_failed" in caplog.text
    assert "error_type=TrashSnapshotUnreadable" in caplog.text
    assert sentinel not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None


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
        assert (
            evidence_service.purge_orphan_evidence(
                db, profile_id=profile_id, batch_size=2, grace_seconds=0
            )
            == 1
        )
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
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) >= 1
        )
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
                db, profile_id=profile_id, grace_seconds=0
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
                db, profile_id=profile_id, grace_seconds=0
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
                db, profile_id=profile_id, grace_seconds=0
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


def _ledger_row(
    session: Session,
    *,
    profile_id: str,
    client_operation_id: str,
    expires_at: datetime,
    created_at: datetime | None = None,
    action: str = "evidence.create",
) -> OperationLedger:
    row = OperationLedger(
        profile_id=profile_id,
        action=action,
        client_operation_id=client_operation_id,
        request_digest="0" * 64,
        request_mac_version="v1",
        status="completed",
        result_kind="evidence",
        result_id=str(uuid.uuid4()),
        expires_at=expires_at,
        **({"created_at": created_at} if created_at is not None else {}),
    )
    session.add(row)
    session.flush()
    return row


def test_operation_ledger_expired_rows_purged_and_unexpired_kept(
    client: TestClient,
) -> None:
    expired = client.post(
        "/api/v1/evidence",
        json={"text": "Expired ledger bytes", "client_operation_id": "ledger-expired-op"},
    )
    assert expired.status_code == 201, expired.text
    kept = client.post(
        "/api/v1/evidence",
        json={"text": "Fresh ledger bytes", "client_operation_id": "ledger-fresh-op"},
    )
    assert kept.status_code == 201, kept.text
    now = datetime.now(UTC)
    with _factory(client)() as db:
        rows = {row.client_operation_id: row for row in db.scalars(select(OperationLedger))}
        rows["ledger-expired-op"].expires_at = now - timedelta(seconds=1)
        rows["ledger-fresh-op"].expires_at = now + timedelta(days=1)
        db.commit()
    with _factory(client)() as db:
        deleted = evidence_service.purge_expired_operation_ledger(db, now=now)
        db.commit()
        assert deleted == 1
        remaining = {row.client_operation_id for row in db.scalars(select(OperationLedger))}
        assert remaining == {"ledger-fresh-op"}
        assert db.get(StudyEvidence, expired.json()["id"]) is not None
        assert db.get(StudyEvidence, kept.json()["id"]) is not None


def test_operation_ledger_expired_row_replays_before_purge_then_fresh_after(
    client: TestClient,
) -> None:
    payload = {
        "text": "Expired replay proof",
        "label": "Expired replay",
        "client_operation_id": "ledger-expired-replay-op",
    }
    created = client.post("/api/v1/evidence", json=payload)
    assert created.status_code == 201, created.text
    original_id = created.json()["id"]
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(
                OperationLedger.client_operation_id == "ledger-expired-replay-op"
            )
        )
        assert ledger is not None
        ledger.expires_at = datetime.now(UTC) - timedelta(days=1)
        db.commit()
    before_purge = client.post("/api/v1/evidence", json=payload)
    assert before_purge.status_code == 201, before_purge.text
    assert before_purge.json()["id"] == original_id
    with _factory(client)() as db:
        assert evidence_service.purge_expired_operation_ledger(db) == 1
        db.commit()
    after_purge = client.post("/api/v1/evidence", json=payload)
    assert after_purge.status_code == 201, after_purge.text
    assert after_purge.json()["id"] != original_id
    with _factory(client)() as db:
        rows = list(db.scalars(select(OperationLedger)))
        assert len(rows) == 1
        assert rows[0].result_id == after_purge.json()["id"]
        assert _as_utc(rows[0].expires_at) > datetime.now(UTC)


def test_operation_ledger_replay_after_purge_creates_new_result(
    client: TestClient,
) -> None:
    payload = {
        "text": "Fresh result after purge",
        "client_operation_id": "ledger-new-result-op",
    }
    first = client.post("/api/v1/evidence", json=payload)
    assert first.status_code == 201, first.text
    with _factory(client)() as db:
        ledger = db.scalar(
            select(OperationLedger).where(
                OperationLedger.client_operation_id == "ledger-new-result-op"
            )
        )
        assert ledger is not None
        ledger.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    assert evidence_service.run_operation_ledger_purge(_factory(client)) == 1
    second = client.post("/api/v1/evidence", json=payload)
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first.json()["id"]


def test_operation_ledger_purge_batch_deterministic_and_profile_scoped(
    client: TestClient,
) -> None:
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    profile_id = client.get("/api/v1/profiles").json()[0]["id"]
    now = datetime.now(UTC)
    with _factory(client)() as db:
        expired_at = now - timedelta(minutes=5)
        for index in range(3):
            _ledger_row(
                db,
                profile_id=profile_id,
                client_operation_id=f"batch-own-{index}",
                expires_at=expired_at - timedelta(seconds=index),
            )
        for index in range(2):
            _ledger_row(
                db,
                profile_id=second_profile,
                client_operation_id=f"batch-other-{index}",
                expires_at=expired_at,
            )
        _ledger_row(
            db,
            profile_id=profile_id,
            client_operation_id="batch-own-kept",
            expires_at=now + timedelta(days=1),
        )
        db.commit()
    with _factory(client)() as db:
        with pytest.raises(evidence_service.EvidenceError):
            evidence_service.purge_expired_operation_ledger(db, batch_size=0)
        assert (
            evidence_service.purge_expired_operation_ledger(
                db, now=now, profile_id=profile_id, batch_size=2
            )
            == 3
        )
        db.commit()
        remaining = {row.client_operation_id for row in db.scalars(select(OperationLedger))}
        assert remaining == {"batch-other-0", "batch-other-1", "batch-own-kept"}
    with _factory(client)() as db:
        assert (
            evidence_service.purge_expired_operation_ledger(
                db, now=now, profile_id=second_profile, batch_size=1
            )
            == 2
        )
        db.commit()
        remaining = {row.client_operation_id for row in db.scalars(select(OperationLedger))}
        assert remaining == {"batch-own-kept"}


def test_ledger_sweep_failure_logs_content_free_warning(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    sentinel = "LEDGER-SWEEP-SENTINEL"

    def failing_ledger_sweep() -> int:
        raise RuntimeError(sentinel)

    scheduler = ScanScheduler(
        _factory(client),
        _app(client).state.blobs,
        _app(client).state.jobs,
        lambda _topic, _payload: None,
        ledger_sweep=failing_ledger_sweep,
    )
    with caplog.at_level(logging.WARNING):
        assert scheduler.scan_ledger_sweep() == 0
    ledger_records = [r for r in caplog.records if "ledger_sweep_failed" in r.getMessage()]
    assert len(ledger_records) == 1
    assert "RuntimeError" in ledger_records[0].getMessage()
    assert sentinel not in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        assert scheduler.scan_all(force=True) == {}
    ledger_records = [r for r in caplog.records if "ledger_sweep_failed" in r.getMessage()]
    assert len(ledger_records) == 1
    assert sentinel not in caplog.text


def _chat_client(tmp_path: Path) -> tuple[TestClient, Any]:
    from test_chat_api import NoDescriber, NoEmbedder, ScriptedGateway

    from app.core.config import Settings
    from app.main import create_app

    gateway = ScriptedGateway(["Answer."])
    settings = Settings(
        data_dir=tmp_path,
        config_dir=tmp_path / "config",
        spa_dist=tmp_path / "no-spa",
        log_level="WARNING",
        app_env="test",
    )
    app = create_app(
        settings,
        gateway=gateway,
        embedder=NoEmbedder(),  # type: ignore[arg-type]
        describer=NoDescriber(),  # type: ignore[arg-type]
    )
    return TestClient(app), gateway


def _approval_preview_and_send(
    client: TestClient,
    session_id: str,
    *,
    text: str,
    label: str,
    question: str,
    client_operation_id: str,
) -> dict[str, Any]:
    preview = client.post(
        "/api/v1/evidence/preview",
        json={
            "chat_session_id": session_id,
            "mode": "fresh",
            "intent": "ask",
            "input": {"kind": "text", "text": text, "label": label},
            "retention": "excerpt",
            "question": question,
        },
    )
    assert preview.status_code == 200, preview.text
    token = preview.json()["approval_token"]
    assert token
    send = client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        json={
            "content": question,
            "mode": "fresh",
            "intent": "ask",
            "input": {"kind": "text", "text": text, "label": label},
            "retention": "excerpt",
            "approval_token": token,
            "client_operation_id": client_operation_id,
        },
    )
    assert send.status_code == 200, send.text
    return cast(dict[str, Any], send.json())


def test_operation_ledger_write_sites_all_set_expires_at(tmp_path: Path) -> None:
    client, _gateway = _chat_client(tmp_path)
    with client:
        course_id = _course(client)
        paste = client.post(
            "/api/v1/evidence",
            json={"text": "Write site paste", "client_operation_id": "ws-paste"},
        )
        assert paste.status_code == 201, paste.text
        retention = client.patch(
            f"/api/v1/evidence/{paste.json()['id']}/retention",
            json={"retention": "reference_only", "client_operation_id": "ws-retention"},
        )
        assert retention.status_code == 200, retention.text
        note = client.post(
            "/api/v1/notes",
            json={
                "title": "Write site note",
                "body_md": "Body",
                "course_id": course_id,
                "client_operation_id": "ws-note",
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
                "client_operation_id": "ws-card",
            },
        )
        assert card.status_code == 201, card.text
        chat_session = client.post(
            "/api/v1/chat/sessions", json={"course_id": course_id, "title": "Write site"}
        ).json()
        plain = client.post(
            f"/api/v1/chat/sessions/{chat_session['id']}/messages",
            json={"content": "Plain write site message", "client_operation_id": "ws-chat-plain"},
        )
        assert plain.status_code == 200, plain.text
        _approval_preview_and_send(
            client,
            chat_session["id"],
            text="Approval write site",
            label="Selection",
            question="Why?",
            client_operation_id="ws-chat-approval",
        )
        with _factory(client)() as db:
            rows = list(db.scalars(select(OperationLedger)))
            assert {row.action for row in rows} == {
                evidence_service.EVIDENCE_CREATE_ACTION,
                evidence_service.EVIDENCE_RETENTION_UPDATE_ACTION,
                evidence_service.NOTE_CREATE_ACTION,
                evidence_service.CARD_CREATE_ACTION,
                "chat.turn.create",
            }
            chat_rows = [row for row in rows if row.action == "chat.turn.create"]
            assert len(chat_rows) == 2
            assert len(rows) == 6
            for row in rows:
                assert row.request_mac_version == "v1"
                created = _as_utc(row.created_at)
                expires = _as_utc(row.expires_at)
                assert timedelta(hours=167) < expires - created < timedelta(hours=169)


def test_chat_send_both_branches_record_ledger_expiry(tmp_path: Path) -> None:
    client, _gateway = _chat_client(tmp_path)
    with client:
        chat_session = client.post("/api/v1/chat/sessions", json={"title": "Branches"}).json()
        plain = client.post(
            f"/api/v1/chat/sessions/{chat_session['id']}/messages",
            json={"content": "Plain branch", "client_operation_id": "chat-branch-plain"},
        )
        assert plain.status_code == 200, plain.text
        _approval_preview_and_send(
            client,
            chat_session["id"],
            text="Approval branch text",
            label="Selection",
            question="Why?",
            client_operation_id="chat-branch-approval",
        )
        with _factory(client)() as db:
            rows = list(
                db.scalars(
                    select(OperationLedger).where(OperationLedger.action == "chat.turn.create")
                )
            )
            assert len(rows) == 2
            for row in rows:
                assert row.request_mac_version == "v1"
                assert _as_utc(row.expires_at) > _as_utc(row.created_at)


def test_trash_payload_truncation_aborts_sweep_with_zero_deletions(
    client: TestClient,
    profile_id: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    old = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Truncated-cap orphan", created_at=old)
        orphan_id = orphan.id
        referenced = [
            _orphan_evidence(db, profile_id, f"Cap referenced {index}", created_at=old)
            for index in range(3)
        ]
        referenced_ids = [row.id for row in referenced]
        db.add(
            DeletedItem(
                profile_id=profile_id,
                entity_type="note",
                title="TRUNCATION-CAP-SENTINEL",
                payload=cast(
                    Any,
                    {
                        "tables": {
                            "note_evidence": [
                                {"profile_id": profile_id, "evidence_id": evidence_id}
                                for evidence_id in referenced_ids
                            ]
                        }
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    monkeypatch.setattr(evidence_service, "_TRASH_EVIDENCE_SCAN_LIMIT", 2)
    with _factory(client)() as db, pytest.raises(evidence_service.TrashSnapshotUnreadable):
        evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None
        for evidence_id in referenced_ids:
            assert db.get(StudyEvidence, evidence_id) is not None
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 0
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "TrashSnapshotUnreadable" in warnings[0].getMessage()
    assert "TRUNCATION-CAP-SENTINEL" not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None
        for evidence_id in referenced_ids:
            assert db.get(StudyEvidence, evidence_id) is not None


def test_trash_payload_malformed_shapes_abort_sweep_with_zero_deletions(
    client: TestClient,
    profile_id: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Malformed shapes orphan")
        orphan_id = orphan.id
        db.commit()
    malformed_payloads: list[Any] = [
        "not-a-dict",
        [],
        {},
        {"tables": "bad"},
        {"tables": {"note_evidence": "bad"}},
        {"tables": {"note_evidence": [None]}},
        {"tables": {"note_evidence": [{"profile_id": "other", "evidence_id": orphan_id}]}},
        {"tables": {"note_evidence": [{"profile_id": profile_id}]}},
        {"tables": {"note_evidence": [{"profile_id": profile_id, "evidence_id": "bad"}]}},
        {"tables": {"note_evidence": [{"profile_id": profile_id, "evidence_id": 123}]}},
        {"tables": {}, "evidence_rows": "bad"},
        {"tables": {}, "evidence_rows": [None]},
        {"tables": {}, "evidence_rows": [{"profile_id": profile_id, "id": "bad"}]},
        {"tables": {}, "evidence_rows": [{"profile_id": "other", "id": orphan_id}]},
    ]
    for payload in malformed_payloads:
        with _factory(client)() as db:
            item = DeletedItem(
                profile_id=profile_id,
                entity_type="note",
                title="MALFORMED-SHAPE-SENTINEL",
                payload=cast(Any, payload),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
            db.add(item)
            db.commit()
            item_id = item.id
        with _factory(client)() as db, pytest.raises(evidence_service.TrashSnapshotUnreadable):
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
        with _factory(client)() as db:
            assert db.get(StudyEvidence, orphan_id) is not None
            item = db.get(DeletedItem, item_id)
            assert item is not None
            db.delete(item)
            db.commit()
    with _factory(client)() as db:
        db.add(
            DeletedItem(
                profile_id=profile_id,
                entity_type="note",
                title="MALFORMED-SHAPE-SENTINEL",
                payload=cast(Any, {"tables": "bad"}),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 0
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "TrashSnapshotUnreadable" in warnings[0].getMessage()
    assert "MALFORMED-SHAPE-SENTINEL" not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None


def test_node_trash_snapshot_does_not_abort_sweep(client: TestClient, profile_id: str) -> None:
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Node snapshot orphan")
        orphan_id = orphan.id
        db.add(
            DeletedItem(
                profile_id=profile_id,
                entity_type="node",
                title="Node snapshot",
                payload=cast(
                    Any,
                    {
                        "placements": [],
                        "course_id": str(uuid.uuid4()),
                        "nodes": [],
                        "links": [],
                        "folder_links": [],
                        "concepts": [],
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    with _factory(client)() as db:
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 1
        )
        db.commit()
        assert db.get(StudyEvidence, orphan_id) is None
        assert list(db.scalars(select(DeletedItem))) != []


def test_legacy_trash_snapshot_without_evidence_rows_protects_links_and_allows_other_orphan_delete(
    client: TestClient, profile_id: str
) -> None:
    course_id = _course(client)
    evidence = _evidence(client, "Legacy protection proof")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Legacy protection note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()
    deleted = client.delete(f"/api/v1/notes/{note['id']}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    with _factory(client)() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload.pop("evidence_rows", None)
        item.payload = payload
        orphan = _orphan_evidence(db, profile_id, "Other unprotected orphan")
        orphan_id = orphan.id
        db.commit()
    with _factory(client)() as db:
        assert (
            evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0) == 1
        )
        db.commit()
        assert db.get(StudyEvidence, evidence["id"]) is not None
        assert db.get(StudyEvidence, orphan_id) is None


def test_standalone_evidence_grace_preserves_fresh_and_sweeps_old_orphan(
    client: TestClient, profile_id: str
) -> None:
    old = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        old_orphan = _orphan_evidence(db, profile_id, "Old grace orphan", created_at=old)
        fresh_orphan = _orphan_evidence(db, profile_id, "Fresh grace orphan")
        old_id, fresh_id = old_orphan.id, fresh_orphan.id
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 1
        db.commit()
        assert db.get(StudyEvidence, old_id) is None
        assert db.get(StudyEvidence, fresh_id) is not None


def test_orphan_sweep_rejects_negative_bool_and_non_integer_grace(
    client: TestClient, profile_id: str
) -> None:
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Grace validation orphan")
        orphan_id = orphan.id
    for bad in (-1, True, False, 1.5, "60", None):
        with _factory(client)() as db:
            with pytest.raises(evidence_service.EvidenceError):
                evidence_service.purge_orphan_evidence(
                    db,
                    profile_id=profile_id,
                    grace_seconds=bad,  # type: ignore[arg-type]
                )
            assert db.get(StudyEvidence, orphan_id) is not None


def test_orphan_sweep_grace_boundaries_across_paste_material_note(
    client: TestClient, profile_id: str
) -> None:
    now = datetime.now(UTC)
    old = now - timedelta(hours=2)
    kinds = ("paste", "material", "note")
    with _factory(client)() as db:
        old_ids = []
        fresh_ids = []
        for kind in kinds:
            old_row = StudyEvidence(
                profile_id=profile_id,
                evidence_kind=kind,
                safe_label=f"Old {kind}",
                retention="excerpt",
                quote=f"Old {kind} quote",
                locator_schema_version=1,
                created_via="study_ui",
                created_at=old,
            )
            fresh_row = StudyEvidence(
                profile_id=profile_id,
                evidence_kind=kind,
                safe_label=f"Fresh {kind}",
                retention="excerpt",
                quote=f"Fresh {kind} quote",
                locator_schema_version=1,
                created_via="study_ui",
                created_at=now,
            )
            db.add_all([old_row, fresh_row])
            db.flush()
            old_ids.append(old_row.id)
            fresh_ids.append(fresh_row.id)
        db.commit()
    with _factory(client)() as db:
        assert evidence_service.purge_orphan_evidence(db, profile_id=profile_id) == 3
        db.commit()
        assert all(db.get(StudyEvidence, evidence_id) is None for evidence_id in old_ids)
        assert all(db.get(StudyEvidence, evidence_id) is not None for evidence_id in fresh_ids)


def test_scan_scheduler_uses_default_standalone_grace(client: TestClient, profile_id: str) -> None:
    old = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        old_orphan = _orphan_evidence(db, profile_id, "Scheduler old grace", created_at=old)
        fresh_orphan = _orphan_evidence(db, profile_id, "Scheduler fresh grace")
        old_id, fresh_id = old_orphan.id, fresh_orphan.id
    assert _app(client).state.scans.scan_evidence_sweep() == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, old_id) is None
        assert db.get(StudyEvidence, fresh_id) is not None


def test_trash_references_collected_once_per_sweep_and_protect_concurrent_snapshot(
    client: TestClient, profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id = _course(client)
    protected = _evidence(client, "Protected snapshot evidence")
    note = client.post(
        "/api/v1/notes",
        json={
            "title": "Protected snapshot note",
            "body_md": "Body",
            "course_id": course_id,
            "evidence_ids": [protected["id"]],
        },
    ).json()
    assert client.delete(f"/api/v1/notes/{note['id']}").status_code == 200
    with _factory(client)() as db:
        orphans = [
            _orphan_evidence(db, profile_id, f"Collect once orphan {index}") for index in range(3)
        ]
        orphan_ids = [row.id for row in orphans]
    calls = {"count": 0}
    original_collect = evidence_service.collect_trash_referenced_evidence_ids

    def counting_collect(session: Session, *, profile_id: str | None = None) -> set[str]:
        calls["count"] += 1
        return original_collect(session, profile_id=profile_id)

    monkeypatch.setattr(evidence_service, "collect_trash_referenced_evidence_ids", counting_collect)
    with _factory(client)() as db:
        deleted = evidence_service.purge_orphan_evidence(
            db, profile_id=profile_id, batch_size=1, grace_seconds=0
        )
        db.commit()
    assert deleted == 3
    assert calls["count"] == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, protected["id"]) is not None
        assert all(db.get(StudyEvidence, evidence_id) is None for evidence_id in orphan_ids)


def test_select_owned_evidence_for_link_orders_ids(client: TestClient, profile_id: str) -> None:
    with _factory(client)() as db:
        rows = [_orphan_evidence(db, profile_id, f"Ordered link row {index}") for index in range(3)]
        expected = sorted(row.id for row in rows)
        selected = evidence_service._select_owned_evidence_for_link(
            db,
            profile_id=profile_id,
            evidence_ids=[row.id for row in reversed(rows)],
        )
        assert [row.id for row in selected] == expected


class _FakeOrig(Exception):
    def __init__(self, message: str, *, sqlstate: str | None = None) -> None:
        super().__init__(message)
        if sqlstate is not None:
            self.sqlstate = sqlstate


def _lock_operational_error(
    *, sqlstate: str | None = None, message: str = "lock"
) -> OperationalError:
    return OperationalError("SELECT 1", {}, _FakeOrig(message, sqlstate=sqlstate))


def test_evidence_sweep_lock_timeout_fails_closed_without_deletions(
    client: TestClient,
    profile_id: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with _factory(client)() as db:
        orphan = _orphan_evidence(db, profile_id, "Lock timeout orphan")
        orphan_id = orphan.id

    def locked_collect(session: Session, *, profile_id: str | None = None) -> set[str]:
        raise _lock_operational_error(message="database is locked")

    monkeypatch.setattr(evidence_service, "collect_trash_referenced_evidence_ids", locked_collect)
    with _factory(client)() as db, pytest.raises(evidence_service.TrashLockTimeout):
        evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None

    monkeypatch.setattr(
        evidence_service,
        "collect_trash_referenced_evidence_ids",
        lambda session, *, profile_id=None: (_ for _ in ()).throw(
            _lock_operational_error(sqlstate="55P03", message="canceling statement")
        ),
    )
    with _factory(client)() as db, pytest.raises(evidence_service.TrashLockTimeout):
        evidence_service.purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None

    def locked_write(session: Session) -> None:
        raise _lock_operational_error(message="database is locked")

    monkeypatch.setattr(evidence_service, "_acquire_sqlite_write_lock", locked_write)
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 0
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "error_type=TrashLockTimeout" in warnings[0].getMessage()
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_id) is not None


def test_operation_ledger_purge_respects_total_cycle_batch_cap(
    client: TestClient,
) -> None:
    profile_id = client.get("/api/v1/profiles").json()[0]["id"]
    now = datetime.now(UTC)
    with _factory(client)() as db:
        for index in range(5):
            _ledger_row(
                db,
                profile_id=profile_id,
                client_operation_id=f"cap-{index}",
                expires_at=now - timedelta(minutes=1, seconds=index),
            )
        db.commit()
    with _factory(client)() as db:
        with pytest.raises(evidence_service.EvidenceError):
            evidence_service.purge_expired_operation_ledger(db, max_batches=0)
        with pytest.raises(evidence_service.EvidenceError):
            evidence_service.purge_expired_operation_ledger(db, max_batches=True)
        assert (
            evidence_service.purge_expired_operation_ledger(
                db, now=now, batch_size=2, max_batches=2
            )
            == 4
        )
        db.commit()
        remaining = {row.client_operation_id for row in db.scalars(select(OperationLedger))}
        assert remaining == {"cap-0"}
    with _factory(client)() as db:
        assert evidence_service.purge_expired_operation_ledger(db, now=now, batch_size=2) == 1
        db.commit()
        assert list(db.scalars(select(OperationLedger))) == []


def test_per_profile_sweep_isolates_unreadable_snapshot_and_sweeps_other_profile(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    profile_a = client.get("/api/v1/profiles").json()[0]["id"]
    profile_b = client.post("/api/v1/profiles", json={"name": "Sweep B"}).json()["id"]
    sentinel = "PER-PROFILE-MALFORMED-SENTINEL"
    old = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        orphan_a = _orphan_evidence(db, profile_a, "Profile A protected orphan", created_at=old)
        orphan_b = _orphan_evidence(db, profile_b, "Profile B sweepable orphan", created_at=old)
        orphan_a_id, orphan_b_id = orphan_a.id, orphan_b.id
        bad_item = DeletedItem(
            profile_id=profile_a,
            entity_type="note",
            title=sentinel,
            payload=cast(Any, {"tables": "bad", "sentinel": sentinel}),
            deleted_at=datetime.now(UTC),
            purge_after=datetime.now(UTC) + timedelta(days=1),
        )
        db.add(bad_item)
        db.commit()
        bad_item_id = bad_item.id
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 1
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "error_type=TrashSnapshotUnreadable" in warnings[0].getMessage()
    assert sentinel not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_a_id) is not None
        assert db.get(StudyEvidence, orphan_b_id) is None
        assert db.get(DeletedItem, bad_item_id) is not None
        bad = db.get(DeletedItem, bad_item_id)
        assert bad is not None
        db.delete(bad)
        db.commit()
    # Once the unreadable snapshot is gone the previously blocked profile sweeps too.
    assert _app(client).state.scans.scan_evidence_sweep() == 1
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_a_id) is None


def test_global_sweep_without_bad_snapshot_deletes_orphans_across_profiles(
    client: TestClient,
) -> None:
    profile_a = client.get("/api/v1/profiles").json()[0]["id"]
    profile_b = client.post("/api/v1/profiles", json={"name": "Sweep normal B"}).json()["id"]
    with _factory(client)() as db:
        orphan_a = _orphan_evidence(db, profile_a, "Normal global A")
        orphan_b = _orphan_evidence(db, profile_b, "Normal global B")
        orphan_a_id, orphan_b_id = orphan_a.id, orphan_b.id
        deleted = evidence_service.purge_orphan_evidence(db, grace_seconds=0)
        db.commit()
        assert deleted == 2
        assert db.get(StudyEvidence, orphan_a_id) is None
        assert db.get(StudyEvidence, orphan_b_id) is None


def test_valid_oversized_trash_snapshot_blocks_only_own_profile_sweep(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile_a = client.get("/api/v1/profiles").json()[0]["id"]
    profile_b = client.post("/api/v1/profiles", json={"name": "Oversize B"}).json()["id"]
    old = datetime.now(UTC) - timedelta(hours=2)
    with _factory(client)() as db:
        orphan_a = _orphan_evidence(db, profile_a, "Oversized snapshot A orphan", created_at=old)
        orphan_b = _orphan_evidence(db, profile_b, "Oversized snapshot B orphan", created_at=old)
        orphan_a_id, orphan_b_id = orphan_a.id, orphan_b.id
        db.add(
            DeletedItem(
                profile_id=profile_a,
                entity_type="chat",
                title="OVERSIZED-SNAPSHOT-SENTINEL",
                payload=cast(
                    Any,
                    {
                        "tables": {
                            "chat_message_evidence": [
                                {
                                    "profile_id": profile_a,
                                    "evidence_id": str(uuid.uuid4()),
                                }
                                for _ in range(3)
                            ]
                        }
                    },
                ),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
        )
        db.commit()
    monkeypatch.setattr(evidence_service, "_TRASH_EVIDENCE_SCAN_LIMIT", 2)
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 1
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "error_type=TrashSnapshotUnreadable" in warnings[0].getMessage()
    assert "OVERSIZED-SNAPSHOT-SENTINEL" not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_a_id) is not None
        assert db.get(StudyEvidence, orphan_b_id) is None


def test_trash_scan_cumulative_per_profile_cap_blocks_only_own_profile_sweep(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    profile_a = client.get("/api/v1/profiles").json()[0]["id"]
    profile_b = client.post("/api/v1/profiles", json={"name": "Cumulative B"}).json()["id"]
    sentinel = "CUMULATIVE-SCAN-SENTINEL"
    old = datetime.now(UTC) - timedelta(hours=2)
    now = datetime.now(UTC)
    evidence_ids = [str(uuid.uuid4()) for _ in range(4)]
    tracked_ids: set[str] = set(evidence_ids)
    with _factory(client)() as db:
        orphan_a = _orphan_evidence(db, profile_a, f"{sentinel} orphan A", created_at=old)
        orphan_b = _orphan_evidence(db, profile_b, f"{sentinel} orphan B", created_at=old)
        orphan_a_id, orphan_b_id = orphan_a.id, orphan_b.id
        tracked_ids.update({orphan_a_id, orphan_b_id})
        non_evidence_rows = [
            {"profile_id": profile_a, "id": str(uuid.uuid4()), "title": sentinel} for _ in range(6)
        ]
        snapshot_a_one = DeletedItem(
            profile_id=profile_a,
            entity_type="note",
            title=f"{sentinel} snapshot A1",
            payload=cast(
                Any,
                {
                    "tables": {
                        "note_evidence": [
                            {"profile_id": profile_a, "evidence_id": evidence_ids[0]},
                            {"profile_id": profile_a, "evidence_id": evidence_ids[1]},
                        ],
                        "notes": non_evidence_rows,
                    }
                },
            ),
            deleted_at=now,
            purge_after=now + timedelta(days=1),
        )
        snapshot_a_two = DeletedItem(
            profile_id=profile_a,
            entity_type="note",
            title=f"{sentinel} snapshot A2",
            payload=cast(
                Any,
                {
                    "tables": {"notes": non_evidence_rows},
                    "evidence_rows": [
                        {"profile_id": profile_a, "id": evidence_ids[2]},
                        {"profile_id": profile_a, "id": evidence_ids[3]},
                    ],
                },
            ),
            deleted_at=now,
            purge_after=now + timedelta(days=1),
        )
        snapshot_b_non_evidence = DeletedItem(
            profile_id=profile_b,
            entity_type="note",
            title=f"{sentinel} snapshot B notes",
            payload=cast(Any, {"tables": {"notes": non_evidence_rows}}),
            deleted_at=now,
            purge_after=now + timedelta(days=1),
        )
        snapshot_b_node = DeletedItem(
            profile_id=profile_b,
            entity_type="node",
            title=f"{sentinel} snapshot B node",
            payload=cast(
                Any,
                {
                    "tables": {
                        "note_evidence": [
                            {"profile_id": profile_b, "evidence_id": str(uuid.uuid4())}
                            for _ in range(6)
                        ]
                    },
                    "sentinel": sentinel,
                },
            ),
            deleted_at=now,
            purge_after=now + timedelta(days=1),
        )
        db.add_all([snapshot_a_one, snapshot_a_two, snapshot_b_non_evidence, snapshot_b_node])
        db.commit()
        snapshot_item_ids = {
            snapshot_a_one.id,
            snapshot_a_two.id,
            snapshot_b_non_evidence.id,
            snapshot_b_node.id,
        }
        tracked_ids.update(snapshot_item_ids)
    monkeypatch.setattr(evidence_service, "_TRASH_EVIDENCE_PROFILE_SCAN_LIMIT", 3)
    with _factory(client)() as db, pytest.raises(evidence_service.TrashSnapshotUnreadable) as error:
        evidence_service.purge_orphan_evidence(db, profile_id=profile_a, grace_seconds=0)
    assert sentinel not in str(error.value)
    for tracked_id in tracked_ids:
        assert tracked_id not in str(error.value)
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_a_id) is not None
        assert db.get(StudyEvidence, orphan_b_id) is not None
    with caplog.at_level(logging.WARNING):
        assert _app(client).state.scans.scan_evidence_sweep() == 1
    warnings = [r for r in caplog.records if "evidence_sweep_failed" in r.getMessage()]
    assert len(warnings) == 1
    assert "error_type=TrashSnapshotUnreadable" in warnings[0].getMessage()
    assert sentinel not in caplog.text
    for tracked_id in tracked_ids:
        assert tracked_id not in caplog.text
    with _factory(client)() as db:
        assert db.get(StudyEvidence, orphan_a_id) is not None
        assert db.get(StudyEvidence, orphan_b_id) is None
        assert all(db.get(DeletedItem, item_id) is not None for item_id in snapshot_item_ids)


def test_trash_scan_cumulative_cap_is_per_profile_without_profile_filter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile_a = client.get("/api/v1/profiles").json()[0]["id"]
    profile_b = client.post("/api/v1/profiles", json={"name": "Per-profile C"}).json()["id"]
    now = datetime.now(UTC)
    a_ids = [str(uuid.uuid4()) for _ in range(2)]
    b_ids = [str(uuid.uuid4()) for _ in range(2)]
    later_a_ids = [str(uuid.uuid4()) for _ in range(2)]
    with _factory(client)() as db:
        db.add_all(
            [
                DeletedItem(
                    profile_id=profile_a,
                    entity_type="note",
                    title="Per-profile A one",
                    payload=cast(
                        Any,
                        {
                            "tables": {},
                            "evidence_rows": [
                                {"profile_id": profile_a, "id": evidence_id}
                                for evidence_id in a_ids
                            ],
                        },
                    ),
                    deleted_at=now,
                    purge_after=now + timedelta(days=1),
                ),
                DeletedItem(
                    profile_id=profile_b,
                    entity_type="note",
                    title="Per-profile B one",
                    payload=cast(
                        Any,
                        {
                            "tables": {},
                            "evidence_rows": [
                                {"profile_id": profile_b, "id": evidence_id}
                                for evidence_id in b_ids
                            ],
                        },
                    ),
                    deleted_at=now,
                    purge_after=now + timedelta(days=1),
                ),
            ]
        )
        db.commit()
    monkeypatch.setattr(evidence_service, "_TRASH_EVIDENCE_PROFILE_SCAN_LIMIT", 3)
    with _factory(client)() as db:
        collected = evidence_service.collect_trash_referenced_evidence_ids(db)
    assert collected == set(a_ids) | set(b_ids)
    with _factory(client)() as db:
        db.add(
            DeletedItem(
                profile_id=profile_a,
                entity_type="note",
                title="Per-profile A over",
                payload=cast(
                    Any,
                    {
                        "tables": {},
                        "evidence_rows": [
                            {"profile_id": profile_a, "id": evidence_id}
                            for evidence_id in later_a_ids
                        ],
                    },
                ),
                deleted_at=now,
                purge_after=now + timedelta(days=1),
            )
        )
        db.commit()
    with _factory(client)() as db, pytest.raises(evidence_service.TrashSnapshotUnreadable) as error:
        evidence_service.collect_trash_referenced_evidence_ids(db)
    for evidence_id in [*a_ids, *b_ids, *later_a_ids]:
        assert evidence_id not in str(error.value)
    with _factory(client)() as db:
        b_collected = evidence_service.collect_trash_referenced_evidence_ids(
            db, profile_id=profile_b
        )
    assert b_collected == set(b_ids)


def test_partial_mid_sweep_statement_timeout_rolls_back_all_deletions(
    client: TestClient, profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _factory(client)() as db:
        orphans = [
            _orphan_evidence(db, profile_id, f"Mid-sweep rollback orphan {index}")
            for index in range(2)
        ]
        orphan_ids = [row.id for row in orphans]
    original_recheck = evidence_service._recheck_orphan_evidence_ids
    calls = {"count": 0}

    def failing_recheck(
        session: Session, candidate_ids: list[str], profile: str | None
    ) -> list[str]:
        calls["count"] += 1
        if calls["count"] == 2:
            raise _lock_operational_error(sqlstate="57014", message="statement timeout")
        return original_recheck(session, candidate_ids, profile)

    monkeypatch.setattr(evidence_service, "_recheck_orphan_evidence_ids", failing_recheck)
    with _factory(client)() as db, pytest.raises(evidence_service.TrashLockTimeout):
        evidence_service.purge_orphan_evidence(
            db, profile_id=profile_id, batch_size=1, grace_seconds=0
        )
    assert calls["count"] == 2
    with _factory(client)() as db:
        assert all(db.get(StudyEvidence, evidence_id) is not None for evidence_id in orphan_ids)


def test_trash_busy_lock_timeout_returns_503_without_details(
    client: TestClient, profile_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = "TRASH-BUSY-INTERNAL-SENTINEL"

    def busy_lock(session: Session) -> None:
        raise evidence_service.TrashBusyError(sentinel)

    monkeypatch.setattr(trash, "acquire_trash_writer_lock", busy_lock)
    for entity_type in ("note", "material", "node"):
        with _factory(client)() as db:
            item = DeletedItem(
                profile_id=profile_id,
                entity_type=entity_type,
                title=sentinel,
                payload=cast(Any, {"tables": {}, "blobs": {}}),
                deleted_at=datetime.now(UTC),
                purge_after=datetime.now(UTC) + timedelta(days=1),
            )
            db.add(item)
            db.commit()
            item_id = item.id
        response = client.post(
            f"/api/v1/deleted-items/{item_id}/restore",
            headers={"X-Request-ID": f"req-trash-busy-{entity_type}"},
        )
        assert response.status_code == 503, response.text
        assert response.headers["cache-control"] == "no-store"
        body = response.json()["detail"]
        assert body == {
            "code": "trash_busy",
            "message": "trash temporarily busy",
            "request_id": f"req-trash-busy-{entity_type}",
        }
        assert sentinel not in response.text
        assert item_id not in response.text
        with _factory(client)() as db:
            assert db.get(DeletedItem, item_id) is not None


def test_trash_busy_sqlite_write_contention_maps_503(client: TestClient, profile_id: str) -> None:
    from sqlalchemy import event

    course_id = _course(client)
    note = client.post(
        "/api/v1/notes",
        json={"title": "Busy contention note", "body_md": "Body", "course_id": course_id},
    ).json()
    deleted = client.delete(f"/api/v1/notes/{note['id']}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    app = _app(client)
    db_path = Path(app.state.settings.db_path)
    raw = sqlite3.connect(str(db_path), timeout=5, isolation_level=None)
    raw.execute("BEGIN IMMEDIATE")

    def _low_busy_timeout(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
        dbapi_connection.execute("PRAGMA busy_timeout=100")

    event.listen(app.state.engine, "checkout", _low_busy_timeout)
    try:
        started = time.monotonic()
        response = client.post(
            f"/api/v1/deleted-items/{item_id}/restore",
            headers={"X-Request-ID": "req-sqlite-busy"},
        )
        elapsed = time.monotonic() - started
    finally:
        event.remove(app.state.engine, "checkout", _low_busy_timeout)
        raw.rollback()
        raw.close()
    assert response.status_code == 503, response.text
    assert elapsed < 5
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "trash_busy",
        "message": "trash temporarily busy",
        "request_id": "req-sqlite-busy",
    }


def test_trash_busy_delete_route_driver_timeout_maps_503(
    client: TestClient,
    profile_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "TRASH-BUSY-DELETE-DRIVER-SENTINEL"
    course_id = _course(client)
    note = client.post(
        "/api/v1/notes",
        json={"title": "Busy delete note", "body_md": "Body", "course_id": course_id},
    ).json()

    def busy_serialize(
        session: Session, entity_type: str, root_id: str, owner_profile_id: str
    ) -> dict[str, Any]:
        raise _lock_operational_error(sqlstate="55P03", message=sentinel)

    monkeypatch.setattr(trash, "_serialize", busy_serialize)
    response = client.delete(
        f"/api/v1/notes/{note['id']}",
        headers={"X-Request-ID": "req-trash-busy-delete"},
    )
    assert response.status_code == 503, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "trash_busy",
        "message": "trash temporarily busy",
        "request_id": "req-trash-busy-delete",
    }
    assert sentinel not in response.text
    assert note["id"] not in response.text
    with _factory(client)() as db:
        assert db.get(Note, note["id"]) is not None


def test_trash_busy_node_restore_subtree_body_timeout_maps_503(
    client: TestClient,
    profile_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.knowledge.tree import TreeService

    sentinel = "TRASH-BUSY-SUBTREE-BODY-SENTINEL"
    with _factory(client)() as db:
        item = DeletedItem(
            profile_id=profile_id,
            entity_type="node",
            title=sentinel,
            payload=cast(
                Any,
                {"root_parent_id": "missing", "course_id": "missing", "nodes": []},
            ),
            deleted_at=datetime.now(UTC),
            purge_after=datetime.now(UTC) + timedelta(days=1),
        )
        db.add(item)
        db.commit()
        item_id = item.id

    def busy_restore(self: Any, payload: dict[str, Any]) -> dict[str, Any]:
        raise _lock_operational_error(sqlstate="57014", message=sentinel)

    monkeypatch.setattr(TreeService, "restore_subtree_from_trash", busy_restore)
    response = client.post(
        f"/api/v1/deleted-items/{item_id}/restore",
        headers={"X-Request-ID": "req-trash-busy-subtree"},
    )
    assert response.status_code == 503, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "trash_busy",
        "message": "trash temporarily busy",
        "request_id": "req-trash-busy-subtree",
    }
    assert sentinel not in response.text
    assert item_id not in response.text
    with _factory(client)() as db:
        assert db.get(DeletedItem, item_id) is not None


def test_trash_busy_delete_route_sqlite_contention_maps_503(client: TestClient) -> None:
    from sqlalchemy import event

    course_id = _course(client)
    note = client.post(
        "/api/v1/notes",
        json={"title": "Busy delete contention note", "body_md": "Body", "course_id": course_id},
    ).json()
    app = _app(client)
    db_path = Path(app.state.settings.db_path)
    raw = sqlite3.connect(str(db_path), timeout=5, isolation_level=None)
    raw.execute("BEGIN IMMEDIATE")

    def _low_busy_timeout(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
        dbapi_connection.execute("PRAGMA busy_timeout=100")

    event.listen(app.state.engine, "checkout", _low_busy_timeout)
    try:
        started = time.monotonic()
        response = client.delete(
            f"/api/v1/notes/{note['id']}",
            headers={"X-Request-ID": "req-sqlite-busy-delete"},
        )
        elapsed = time.monotonic() - started
    finally:
        event.remove(app.state.engine, "checkout", _low_busy_timeout)
        raw.rollback()
        raw.close()
    assert response.status_code == 503, response.text
    assert elapsed < 5
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"] == {
        "code": "trash_busy",
        "message": "trash temporarily busy",
        "request_id": "req-sqlite-busy-delete",
    }
    with _factory(client)() as db:
        assert db.get(Note, note["id"]) is not None
