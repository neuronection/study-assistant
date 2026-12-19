import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.gateway import LLMGateway, Message, ResolvedModel
from app.core.config import Settings
from app.domain.models import (
    Answer,
    Attempt,
    CardEvidence,
    ChatMessage,
    ChatMessageEvidence,
    ChatSession,
    DeletedItem,
    Exercise,
    ExerciseStep,
    NoteEvidence,
    Question,
    ReviewLog,
    StudyEvidence,
)
from app.main import create_app


class Scripted(LLMGateway):
    def __init__(self) -> None:
        super().__init__(session_factory=None)

    def resolve(
        self, task: str, course_id: str | None = None, *, owner_user_id: str | None = None
    ) -> ResolvedModel:
        return ResolvedModel(
            provider_id="1",
            provider_type="openai_compatible",
            base_url="http://localhost/v1",
            external_id="m",
            label="m",
            caps=["text", "vision"],
            api_key=None,
        )

    def generate(
        self,
        task: str,
        messages: list[Message],
        model: Any = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> str:
        return "ok"


class NoAI:
    def embed(self, texts: list[str]) -> tuple[str, list[list[float]]] | None:
        return None

    def describe(
        self,
        title: str,
        markdown: str,
        course_id: str | None = None,
    ) -> dict[str, Any] | None:
        return None


def make_client(tmp: Any) -> TestClient:
    import tempfile
    from pathlib import Path

    data_dir = Path(tempfile.mkdtemp(prefix="sa-trash-"))
    app = create_app(
        Settings(data_dir=data_dir, log_level="WARNING"),
        gateway=Scripted(),
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    return TestClient(app)


def make_course(client: TestClient) -> str:
    return str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])


def _evidence_fields(row: StudyEvidence) -> dict[str, Any]:
    return {
        "id": row.id,
        "profile_id": row.profile_id,
        "evidence_kind": row.evidence_kind,
        "format_id": row.format_id,
        "safe_label": row.safe_label,
        "retention": row.retention,
        "quote": row.quote,
        "quote_mac": row.quote_mac,
        "mac_key_version": row.mac_key_version,
        "locator_schema_version": row.locator_schema_version,
        "locator": row.locator,
        "verification_state": row.verification_state,
        "created_via": row.created_via,
        "material_id": row.material_id,
        "note_id": row.note_id,
        "anchor_id": row.anchor_id,
        "revision_id": row.revision_id,
    }


def _capture_evidence(app: FastAPI, evidence_id: str, *, locator: bool = False) -> dict[str, Any]:
    with app.state.session_factory() as db:
        row = db.get(StudyEvidence, evidence_id)
        assert row is not None
        if locator:
            row.locator = {"coordinate_space": "chunk", "chunk_id": str(uuid.uuid4())}
            row.verification_state = "exact"
            db.commit()
        return _evidence_fields(row)


def _sweep_evidence(app: FastAPI, profile_id: str) -> int:
    from app.services.platform.evidence import purge_orphan_evidence

    with app.state.session_factory() as db:
        deleted = purge_orphan_evidence(db, profile_id=profile_id, grace_seconds=0)
        db.commit()
        return deleted


def _create_evidence(client: TestClient, text: str, **extra: Any) -> dict[str, Any]:
    response = client.post("/api/v1/evidence", json={"text": text, **extra})
    assert response.status_code == 201, response.text
    return dict(response.json())


def test_note_delete_and_restore_round_trip() -> None:
    import tempfile

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        note_id = client.post(
            "/api/v1/notes",
            json={"title": "Trashed note", "body_md": "body", "course_id": course_id},
        ).json()["id"]
        import base64

        client.post(
            f"/api/v1/notes/{note_id}/drawings",
            json={
                "strokes": [{"points": [[0, 0], [5, 5]], "width": 2}],
                "png_base64": base64.b64encode(b"png-bytes").decode(),
                "ocr": False,
            },
        )
        client.patch(f"/api/v1/notes/{note_id}", json={"body_md": "v2", "force_version": True})

        deleted = client.delete(f"/api/v1/notes/{note_id}")
        assert deleted.status_code == 200, deleted.text
        item_id = deleted.json()["deleted_item_id"]
        assert client.get(f"/api/v1/notes/{note_id}").status_code == 404

        trash_list = client.get("/api/v1/deleted-items").json()
        assert [entry["id"] for entry in trash_list] == [item_id]
        assert trash_list[0]["entity_type"] == "note"
        assert trash_list[0]["title"] == "Trashed note"

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        assert restored.json()["entity_type"] == "note"

        detail = client.get(f"/api/v1/notes/{note_id}").json()
        assert detail["body"][0]["md"] == "v2"
        assert len(detail["drawings"]) == 1
        versions = client.get(f"/api/v1/notes/{note_id}/versions").json()
        assert len(versions) >= 1

        assert client.get("/api/v1/deleted-items").json() == []


def test_quiz_delete_and_restore_with_attempts() -> None:
    import tempfile

    from app.domain.models import Activity, Mistake

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        app = client.app
        assert isinstance(app, FastAPI)
        from conftest import mint_session

        _, _, profile_id = mint_session(app)
        with app.state.session_factory() as db:
            activity = Activity(
                profile_id=profile_id,
                course_id=course_id,
                type="quiz",
                title="Trash quiz",
            )
            db.add(activity)
            db.flush()
            question = Question(
                activity_id=activity.id,
                type="single",
                stem=[{"type": "text", "md": "1+1?"}],
                options=[{"type": "text", "md": "2"}],
                answer={"index": 0},
            )
            db.add(question)
            db.flush()
            attempt = Attempt(activity_id=activity.id, mode="practice")
            db.add(attempt)
            db.flush()
            db.add(Answer(attempt_id=attempt.id, question_id=question.id, correct=False))
            db.add(Mistake(profile_id=profile_id, question_id=question.id))
            db.commit()
            activity_id = activity.id

        deleted = client.delete(f"/api/v1/quiz/activities/{activity_id}")
        assert deleted.status_code == 200
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert db.query(Question).count() == 0
            assert db.query(Answer).count() == 0
            assert db.query(Attempt).count() == 0
            assert db.query(Mistake).count() == 0

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text

        with app.state.session_factory() as db:
            assert db.get(Activity, activity_id) is not None
            assert db.query(Question).count() == 1
            assert db.query(Answer).count() == 1
            assert db.query(Attempt).count() == 1
            assert db.query(Mistake).count() == 1


def test_exercise_delete_and_restore_with_review_log() -> None:
    import tempfile

    from app.domain.models import Exercise

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        app = client.app
        assert isinstance(app, FastAPI)
        from conftest import mint_session

        _, _, profile_id = mint_session(app)
        with app.state.session_factory() as db:
            exercise = Exercise(
                profile_id=profile_id, course_id=course_id, title="Trashed exercise"
            )
            db.add(exercise)
            db.flush()
            db.add(
                ExerciseStep(
                    exercise_id=exercise.id,
                    order_idx=0,
                    prompt=[{"type": "text", "md": "Solve"}],
                    expected={"answer": "42"},
                )
            )
            db.add(ReviewLog(card_id=exercise.id, rating=3, interval_days=1, elapsed_days=0))
            db.commit()
            exercise_id = exercise.id

        deleted = client.delete(f"/api/v1/exercises/{exercise_id}")
        assert deleted.status_code == 200
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert db.query(ExerciseStep).count() == 0
            assert db.query(ReviewLog).count() == 0

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as db:
            assert db.get(Exercise, exercise_id) is not None
            assert db.query(ExerciseStep).count() == 1
            assert db.query(ReviewLog).count() == 1
        detail = client.get(f"/api/v1/exercises/{exercise_id}").json()
        assert detail["title"] == "Trashed exercise"


def test_chat_delete_and_restore_with_messages() -> None:
    import tempfile

    from app.domain.models import ChatSession

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        session_id = client.post(
            "/api/v1/chat/sessions", json={"course_id": course_id, "title": "Tutoring"}
        ).json()["id"]

        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as db:
            db.add(
                ChatMessage(
                    session_id=session_id,
                    role="user",
                    blocks=[{"type": "text", "md": "hello"}],
                )
            )
            db.commit()

        deleted = client.delete(f"/api/v1/chat/sessions/{session_id}")
        assert deleted.status_code == 200
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert db.query(ChatMessage).count() == 0

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200
        with app.state.session_factory() as db:
            assert db.get(ChatSession, session_id) is not None
            assert db.query(ChatMessage).count() == 1


def test_note_trash_restore_preserves_evidence_links() -> None:
    import tempfile

    from sqlalchemy import select

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        first = client.post("/api/v1/evidence", json={"text": "First proof"}).json()
        second = client.post("/api/v1/evidence", json={"text": "Second proof"}).json()
        note_id = client.post(
            "/api/v1/notes",
            json={
                "title": "Evidence note",
                "body_md": "body",
                "course_id": course_id,
                "evidence_ids": [first["id"], second["id"]],
            },
        ).json()["id"]
        other_note_id = client.post(
            "/api/v1/notes",
            json={
                "title": "Other note",
                "body_md": "body",
                "course_id": course_id,
                "evidence_ids": [second["id"]],
            },
        ).json()["id"]
        app = client.app
        assert isinstance(app, FastAPI)
        deleted = client.delete(f"/api/v1/notes/{note_id}")
        assert deleted.status_code == 200, deleted.text
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert (
                list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id))) == []
            )
            item = db.get(DeletedItem, item_id)
            assert item is not None
            snapshot_rows = item.payload["tables"]["note_evidence"]
            assert len(snapshot_rows) == 2
            assert {row["note_id"] for row in snapshot_rows} == {note_id}
            assert sorted(row["handle"] for row in snapshot_rows) == ["e0", "e1"]
            assert db.get(StudyEvidence, first["id"]) is not None
            other_links = list(
                db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == other_note_id))
            )
            assert len(other_links) == 1

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as db:
            links = list(
                db.scalars(
                    select(NoteEvidence)
                    .where(NoteEvidence.note_id == note_id)
                    .order_by(NoteEvidence.ordinal)
                )
            )
            assert [link.evidence_id for link in links] == [first["id"], second["id"]]
            assert [link.ordinal for link in links] == [0, 1]
            assert [link.handle for link in links] == ["e0", "e1"]
            assert len({link.profile_id for link in links}) == 1
            other_links = list(
                db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == other_note_id))
            )
            assert len(other_links) == 1


def test_chat_trash_restore_preserves_evidence_links() -> None:
    import tempfile

    from sqlalchemy import select

    client = make_client(tempfile.mkdtemp())
    with client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        first = client.post("/api/v1/evidence", json={"text": "Chat proof one"}).json()
        second = client.post("/api/v1/evidence", json={"text": "Chat proof two"}).json()
        session = client.post("/api/v1/chat/sessions", json={"title": "Evidence chat"}).json()
        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as db:
            message = ChatMessage(
                session_id=session["id"],
                profile_id=profile_id,
                role="user",
                blocks=[{"type": "text", "md": "Explain"}],
            )
            db.add(message)
            db.flush()
            for ordinal, evidence_id in enumerate((first["id"], second["id"])):
                db.add(
                    ChatMessageEvidence(
                        profile_id=profile_id,
                        message_id=message.id,
                        evidence_id=evidence_id,
                        ordinal=ordinal,
                        handle=f"e{ordinal}",
                    )
                )
            db.commit()
            message_id = message.id

        deleted = client.delete(f"/api/v1/chat/sessions/{session['id']}")
        assert deleted.status_code == 200, deleted.text
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert (
                list(
                    db.scalars(
                        select(ChatMessageEvidence).where(
                            ChatMessageEvidence.message_id == message_id
                        )
                    )
                )
                == []
            )
            item = db.get(DeletedItem, item_id)
            assert item is not None
            snapshot_rows = item.payload["tables"]["chat_message_evidence"]
            assert len(snapshot_rows) == 2
            assert {row["message_id"] for row in snapshot_rows} == {message_id}
            assert db.get(StudyEvidence, first["id"]) is not None

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as db:
            assert db.get(ChatSession, session["id"]) is not None
            restored_message = db.get(ChatMessage, message_id)
            assert restored_message is not None
            assert restored_message.profile_id == profile_id
            links = list(
                db.scalars(
                    select(ChatMessageEvidence)
                    .where(ChatMessageEvidence.message_id == message_id)
                    .order_by(ChatMessageEvidence.ordinal)
                )
            )
            assert [link.evidence_id for link in links] == [first["id"], second["id"]]
            assert [link.ordinal for link in links] == [0, 1]
            assert [link.handle for link in links] == ["e0", "e1"]
            assert all(link.profile_id == profile_id for link in links)


def test_exercise_trash_restore_preserves_evidence_links() -> None:
    import tempfile

    from sqlalchemy import select

    client = make_client(tempfile.mkdtemp())
    with client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        evidence = client.post("/api/v1/evidence", json={"text": "Card proof"}).json()
        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as db:
            exercise = Exercise(
                profile_id=profile_id,
                course_id=course_id,
                title="Evidence card",
                kind="card_basic",
            )
            db.add(exercise)
            db.flush()
            db.add(
                CardEvidence(
                    profile_id=profile_id,
                    card_id=exercise.id,
                    evidence_id=evidence["id"],
                    ordinal=0,
                    handle="e0",
                )
            )
            db.commit()
            exercise_id = exercise.id
        deleted = client.delete(f"/api/v1/exercises/{exercise_id}")
        assert deleted.status_code == 200, deleted.text
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            assert (
                list(db.scalars(select(CardEvidence).where(CardEvidence.card_id == exercise_id)))
                == []
            )
        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as db:
            links = list(
                db.scalars(select(CardEvidence).where(CardEvidence.card_id == exercise_id))
            )
            assert len(links) == 1
            assert links[0].evidence_id == evidence["id"]
            assert links[0].handle == "e0"
            assert links[0].profile_id == profile_id


def test_trash_snapshot_and_restore_are_profile_scoped() -> None:
    import tempfile

    from app.services.platform.trash import TrashError, restore, snapshot

    client = make_client(tempfile.mkdtemp())
    with client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
        course_id = make_course(client)
        note_id = client.post(
            "/api/v1/notes",
            json={"title": "Scoped note", "body_md": "body", "course_id": course_id},
        ).json()["id"]
        app = client.app
        assert isinstance(app, FastAPI)
        with app.state.session_factory() as db:
            with pytest.raises(TrashError):
                snapshot(db, "note", note_id, "Scoped note", second_profile)
            item_id = snapshot(db, "note", note_id, "Scoped note", profile_id)
            item = db.get(DeletedItem, item_id)
            assert item is not None
            payload = dict(item.payload)
            tables = dict(payload["tables"])
            tables["notes"] = [{**row, "profile_id": second_profile} for row in tables["notes"]]
            payload["tables"] = tables
            item.payload = payload
            db.commit()
            with pytest.raises(TrashError):
                restore(db, item)


def test_trash_expiry_purges_old_items() -> None:
    import tempfile

    from app.domain.models import DeletedItem
    from app.services.platform.trash import purge_expired, snapshot

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        note_id = client.post(
            "/api/v1/notes",
            json={"title": "Expired", "body_md": "x", "course_id": course_id},
        ).json()["id"]

        app = client.app
        assert isinstance(app, FastAPI)
        from conftest import mint_session

        _, _, profile_id = mint_session(app)
        with app.state.session_factory() as db:
            item_id = snapshot(db, "note", note_id, "Expired", profile_id)
            item = db.get(DeletedItem, item_id)
            assert item is not None
            item.purge_after = datetime.now(UTC) - timedelta(days=1)
            db.commit()

            client.delete(f"/api/v1/notes/{note_id}")

            assert purge_expired(db) >= 1
            assert db.get(DeletedItem, item_id) is None


def test_course_delete_requires_confirmed_backup() -> None:
    import tempfile

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        refused = client.delete(f"/api/v1/courses/{course_id}")
        assert refused.status_code == 409

        deleted = client.delete(f"/api/v1/courses/{course_id}", params={"confirmed_backup": True})
        assert deleted.status_code == 200
        assert client.get("/api/v1/courses").json() == []


def test_trash_purge_one_endpoint() -> None:
    import tempfile

    client = make_client(tempfile.mkdtemp())
    with client:
        course_id = make_course(client)
        note_id = client.post(
            "/api/v1/notes",
            json={"title": "Gone", "body_md": "x", "course_id": course_id},
        ).json()["id"]
        deleted = client.delete(f"/api/v1/notes/{note_id}")
        item_id = deleted.json()["deleted_item_id"]

        purged = client.delete(f"/api/v1/deleted-items/{item_id}")
        assert purged.status_code == 204
        assert client.get("/api/v1/deleted-items").json() == []
        assert client.get(f"/api/v1/notes/{note_id}").status_code == 404


def test_note_delete_sweep_restore_preserves_evidence_fields_and_links(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    first = _create_evidence(client, "First proof", label="First label")
    second = _create_evidence(client, "Second proof", label="Second label")
    expected = {
        first["id"]: _capture_evidence(app, first["id"], locator=True),
        second["id"]: _capture_evidence(app, second["id"]),
    }
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Sweep restore note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [first["id"], second["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]

    with app.state.session_factory() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        assert {row["id"] for row in item.payload["evidence_rows"]} == {
            first["id"],
            second["id"],
        }

    assert _sweep_evidence(app, profile_id) == 0
    with app.state.session_factory() as db:
        assert db.get(StudyEvidence, first["id"]) is not None
        assert db.get(StudyEvidence, second["id"]) is not None

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        for evidence_id, fields in expected.items():
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            assert _evidence_fields(row) == fields
        links = list(
            db.scalars(
                select(NoteEvidence)
                .where(NoteEvidence.note_id == note_id)
                .order_by(NoteEvidence.ordinal)
            )
        )
        assert [link.evidence_id for link in links] == [first["id"], second["id"]]
        assert [link.ordinal for link in links] == [0, 1]
        assert [link.handle for link in links] == ["e0", "e1"]
        assert all(link.profile_id == profile_id for link in links)


def test_chat_delete_sweep_restore_preserves_evidence_fields_and_links(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    first = _create_evidence(client, "Chat first proof", label="Chat one")
    second = _create_evidence(client, "Chat second proof", label="Chat two")
    expected = {
        first["id"]: _capture_evidence(app, first["id"], locator=True),
        second["id"]: _capture_evidence(app, second["id"]),
    }
    chat_session = client.post("/api/v1/chat/sessions", json={"title": "Sweep restore chat"}).json()
    with app.state.session_factory() as db:
        message = ChatMessage(
            session_id=chat_session["id"],
            profile_id=profile_id,
            role="user",
            blocks=[{"type": "text", "md": "Explain"}],
        )
        db.add(message)
        db.flush()
        for ordinal, evidence_id in enumerate((first["id"], second["id"])):
            db.add(
                ChatMessageEvidence(
                    profile_id=profile_id,
                    message_id=message.id,
                    evidence_id=evidence_id,
                    ordinal=ordinal,
                    handle=f"e{ordinal}",
                )
            )
        db.commit()
        message_id = message.id

    deleted = client.delete(f"/api/v1/chat/sessions/{chat_session['id']}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    assert _sweep_evidence(app, profile_id) == 0
    with app.state.session_factory() as db:
        assert db.get(StudyEvidence, first["id"]) is not None
        assert db.get(StudyEvidence, second["id"]) is not None

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        assert db.get(ChatSession, chat_session["id"]) is not None
        assert db.get(ChatMessage, message_id) is not None
        for evidence_id, fields in expected.items():
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            assert _evidence_fields(row) == fields
        links = list(
            db.scalars(
                select(ChatMessageEvidence)
                .where(ChatMessageEvidence.message_id == message_id)
                .order_by(ChatMessageEvidence.ordinal)
            )
        )
        assert [link.evidence_id for link in links] == [first["id"], second["id"]]
        assert [link.ordinal for link in links] == [0, 1]
        assert [link.handle for link in links] == ["e0", "e1"]
        assert all(link.profile_id == profile_id for link in links)


def test_card_delete_sweep_restore_preserves_evidence_fields_and_links(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    first = _create_evidence(client, "Card first proof", label="Card one")
    second = _create_evidence(client, "Card second proof", label="Card two")
    expected = {
        first["id"]: _capture_evidence(app, first["id"], locator=True),
        second["id"]: _capture_evidence(app, second["id"]),
    }
    card_id = client.post(
        "/api/v1/flashcards",
        json={
            "kind": "card_basic",
            "front_md": "Front",
            "back_md": "Back",
            "course_id": course_id,
            "evidence_ids": [first["id"], second["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/exercises/{card_id}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    assert _sweep_evidence(app, profile_id) == 0

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        assert db.get(Exercise, card_id) is not None
        for evidence_id, fields in expected.items():
            row = db.get(StudyEvidence, evidence_id)
            assert row is not None
            assert _evidence_fields(row) == fields
        links = list(
            db.scalars(
                select(CardEvidence)
                .where(CardEvidence.card_id == card_id)
                .order_by(CardEvidence.ordinal)
            )
        )
        assert [link.evidence_id for link in links] == [first["id"], second["id"]]
        assert [link.ordinal for link in links] == [0, 1]
        assert [link.handle for link in links] == ["e0", "e1"]
        assert all(link.profile_id == profile_id for link in links)


def test_exercise_delete_sweep_restore_preserves_evidence_fields_and_links(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Exercise proof", label="Exercise label")
    expected = _capture_evidence(app, evidence["id"], locator=True)
    with app.state.session_factory() as db:
        exercise = Exercise(
            profile_id=profile_id,
            course_id=course_id,
            title="Evidence exercise",
        )
        db.add(exercise)
        db.flush()
        db.add(
            CardEvidence(
                profile_id=profile_id,
                card_id=exercise.id,
                evidence_id=evidence["id"],
                ordinal=0,
                handle="e0",
            )
        )
        db.commit()
        exercise_id = exercise.id

    deleted = client.delete(f"/api/v1/exercises/{exercise_id}")
    assert deleted.status_code == 200, deleted.text
    item_id = deleted.json()["deleted_item_id"]
    assert _sweep_evidence(app, profile_id) == 0
    with app.state.session_factory() as db:
        assert db.get(StudyEvidence, evidence["id"]) is not None

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        assert db.get(Exercise, exercise_id) is not None
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert _evidence_fields(row) == expected
        links = list(db.scalars(select(CardEvidence).where(CardEvidence.card_id == exercise_id)))
        assert len(links) == 1
        assert links[0].evidence_id == evidence["id"]
        assert links[0].handle == "e0"
        assert links[0].profile_id == profile_id


def test_trash_restore_before_sweep_reuses_existing_evidence_without_duplicate(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Reuse proof", label="Original label")
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Reuse note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    with app.state.session_factory() as db:
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        row.safe_label = "Edited after snapshot"
        db.commit()

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        rows = list(db.scalars(select(StudyEvidence).where(StudyEvidence.id == evidence["id"])))
        assert len(rows) == 1
        assert rows[0].safe_label == "Edited after snapshot"
        assert rows[0].quote == "Reuse proof"
        links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [link.evidence_id for link in links] == [evidence["id"]]


def test_trash_restore_reinserts_missing_embedded_evidence(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Reinsert proof", label="Reinsert label")
    expected = _capture_evidence(app, evidence["id"], locator=True)
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Reinsert note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    with app.state.session_factory() as db:
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        db.delete(row)
        db.commit()
        assert db.get(StudyEvidence, evidence["id"]) is None

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert _evidence_fields(row) == expected
        links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [link.evidence_id for link in links] == [evidence["id"]]


def test_legacy_trash_snapshot_without_evidence_rows_restores_after_sweep(
    client: TestClient, profile_id: str
) -> None:
    from sqlalchemy import select

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Legacy proof", label="Legacy label")
    expected = _capture_evidence(app, evidence["id"], locator=True)
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Legacy note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    with app.state.session_factory() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload.pop("evidence_rows", None)
        item.payload = payload
        db.commit()

    assert _sweep_evidence(app, profile_id) == 0
    with app.state.session_factory() as db:
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert _evidence_fields(row) == expected

    restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
    assert restored.status_code == 200, restored.text
    with app.state.session_factory() as db:
        links = list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [link.evidence_id for link in links] == [evidence["id"]]
        assert db.get(StudyEvidence, evidence["id"]) is not None


def test_trash_snapshot_with_missing_evidence_rejected(client: TestClient, profile_id: str) -> None:
    from sqlalchemy import select

    from app.services.platform.trash import TrashError, restore

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Missing proof")
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Missing evidence note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    with app.state.session_factory() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload.pop("evidence_rows", None)
        item.payload = payload
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        db.delete(row)
        db.commit()
    with app.state.session_factory() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        with pytest.raises(TrashError, match="missing or cross-profile evidence"):
            restore(db, item)
        db.rollback()
        assert list(db.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id))) == []


def test_trash_restore_rejects_cross_profile_embedded_evidence(
    client: TestClient, profile_id: str
) -> None:
    from app.services.platform.trash import TrashError, restore

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Cross profile proof")
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Cross profile note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    with app.state.session_factory() as db:
        item = db.get(DeletedItem, item_id)
        assert item is not None
        payload = dict(item.payload)
        payload["evidence_rows"] = [
            {**row, "profile_id": second_profile} for row in payload["evidence_rows"]
        ]
        item.payload = payload
        db.commit()
        with pytest.raises(TrashError, match="another profile"):
            restore(db, item)
        db.rollback()


def test_trash_restore_rejects_existing_evidence_id_from_other_profile(
    client: TestClient, profile_id: str
) -> None:
    from app.services.platform.trash import TrashError, restore

    app = client.app
    assert isinstance(app, FastAPI)
    course_id = str(client.post("/api/v1/courses", json={"title": "Course"}).json()["id"])
    evidence = _create_evidence(client, "Owned proof")
    note_id = client.post(
        "/api/v1/notes",
        json={
            "title": "Owned note",
            "body_md": "body",
            "course_id": course_id,
            "evidence_ids": [evidence["id"]],
        },
    ).json()["id"]
    deleted = client.delete(f"/api/v1/notes/{note_id}")
    item_id = deleted.json()["deleted_item_id"]
    second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
    with app.state.session_factory() as db:
        existing = db.get(StudyEvidence, evidence["id"])
        assert existing is not None
        db.delete(existing)
        db.flush()
        db.add(
            StudyEvidence(
                id=evidence["id"],
                profile_id=second_profile,
                evidence_kind="paste",
                safe_label="Foreign replacement",
                retention="excerpt",
                quote="Foreign replacement quote",
                locator_schema_version=1,
                created_via="study_ui",
            )
        )
        db.commit()
        item = db.get(DeletedItem, item_id)
        assert item is not None
        with pytest.raises(TrashError, match="another profile"):
            restore(db, item)
        db.rollback()
        row = db.get(StudyEvidence, evidence["id"])
        assert row is not None
        assert row.profile_id == second_profile


def _source_material_client(tmp: Any) -> TestClient:
    from pathlib import Path

    data_dir = Path(tmp)
    app = create_app(
        Settings(
            data_dir=data_dir,
            log_level="WARNING",
            source_code_enabled=True,
            source_notebook_enabled=True,
        ),
        gateway=Scripted(),
        embedder=NoAI(),  # type: ignore[arg-type]
        describer=NoAI(),  # type: ignore[arg-type]
    )
    return TestClient(app)


def _seed_source_material(
    app: FastAPI,
    *,
    profile_id: str,
    course_id: str,
    data: bytes = b"alpha = 1\nbeta = 2\n",
    filename: str = "lesson.py",
    content_hash: str | None = None,
) -> tuple[str, str]:
    import hashlib

    from app.domain.models import Material
    from app.services.source.revisions import record_material_revision

    with app.state.session_factory() as db:
        blob = app.state.blobs.put(data, session=db)
        material = Material(
            profile_id=profile_id,
            course_id=course_id,
            kind="code",
            title="Lesson",
            filename=filename,
            blob_sha=blob.sha256,
            content_hash=content_hash or hashlib.sha256(data).hexdigest(),
            status="ready",
        )
        db.add(material)
        db.flush()
        revision = record_material_revision(db, material=material, blob_sha=blob.sha256)
        assert revision is not None
        db.commit()
        return material.id, revision.id


def _create_source_pins(
    client: TestClient,
    *,
    material_id: str,
    revision_id: str,
    start_byte: int = 0,
    end_byte: int = 9,
) -> tuple[dict[str, Any], dict[str, Any]]:
    evidence_response = client.post(
        "/api/v1/evidence",
        json={
            "source_selection": {
                "kind": "source_selection",
                "material_id": material_id,
                "revision_id": revision_id,
                "unit_key": "code",
                "start_byte": start_byte,
                "end_byte": end_byte,
            }
        },
    )
    assert evidence_response.status_code == 201, evidence_response.text
    anchor_response = client.post(
        f"/api/v1/materials/{material_id}/anchors",
        json={
            "anchor_kind": "code_range",
            "revision_id": revision_id,
            "unit_key": "code",
            "start_byte": start_byte,
            "end_byte": end_byte,
        },
    )
    assert anchor_response.status_code == 201, anchor_response.text
    return evidence_response.json(), anchor_response.json()


def test_source_material_trash_restore_preserves_revisions_units_anchors_and_evidence(
    tmp_path: Any,
) -> None:
    from sqlalchemy import select

    from app.domain.models import DocumentAnchor, SourceRevision, SourceUnit

    client = _source_material_client(tmp_path)
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        material_id, revision_id = _seed_source_material(
            app, profile_id=profile_id, course_id=course_id
        )
        evidence, anchor = _create_source_pins(
            client, material_id=material_id, revision_id=revision_id
        )
        with app.state.session_factory() as db:
            linked = db.get(StudyEvidence, evidence["id"])
            assert linked is not None
            linked.anchor_id = anchor["id"]
            db.commit()
        with app.state.session_factory() as db:
            original_evidence = db.get(StudyEvidence, evidence["id"])
            original_anchor = db.get(DocumentAnchor, anchor["id"])
            original_revision = db.get(SourceRevision, revision_id)
            original_unit = db.scalar(
                select(SourceUnit).where(SourceUnit.revision_id == revision_id)
            )
            assert original_evidence is not None and original_evidence.quote_mac is not None
            assert original_anchor is not None and original_anchor.quote_mac is not None
            assert original_revision is not None and original_unit is not None
            expected_evidence = {
                "quote": original_evidence.quote,
                "locator": original_evidence.locator,
                "quote_mac": original_evidence.quote_mac,
                "mac_key_version": original_evidence.mac_key_version,
                "safe_label": original_evidence.safe_label,
                "verification_state": original_evidence.verification_state,
                "locator_schema_version": original_evidence.locator_schema_version,
            }
            expected_anchor = {
                "quote": original_anchor.quote,
                "quote_mac": original_anchor.quote_mac,
                "mac_key_version": original_anchor.mac_key_version,
                "payload": original_anchor.payload,
            }
            expected_unit_text = original_unit.text

        deleted = client.delete(f"/api/v1/materials/{material_id}")
        assert deleted.status_code == 200, deleted.text
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            item = db.get(DeletedItem, item_id)
            assert item is not None
            tables = item.payload["tables"]
            assert len(tables["source_revisions"]) == 1
            assert len(tables["source_units"]) == 1
            assert len(tables["document_anchors"]) == 1
            assert tables["source_units"][0]["text"] == expected_unit_text
            assert tables["document_anchors"][0]["quote_mac"] == expected_anchor["quote_mac"]
            assert any(row["id"] == evidence["id"] for row in item.payload["evidence_rows"])
            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            assert row.material_id is None
            assert row.revision_id is None
            assert row.anchor_id is None
            assert row.quote_mac == expected_evidence["quote_mac"]

        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        restored_body = restored.json()
        assert restored_body["status"] == "restored"
        new_material_id = restored_body["material_id"]
        assert new_material_id is not None
        with app.state.session_factory() as db:
            revision = db.get(SourceRevision, revision_id)
            assert revision is not None
            assert revision.material_id == new_material_id
            unit = db.scalar(select(SourceUnit).where(SourceUnit.revision_id == revision_id))
            assert unit is not None and unit.text == expected_unit_text
            anchor_row = db.get(DocumentAnchor, anchor["id"])
            assert anchor_row is not None
            assert anchor_row.material_id == new_material_id
            assert anchor_row.quote == expected_anchor["quote"]
            assert anchor_row.quote_mac == expected_anchor["quote_mac"]
            assert anchor_row.mac_key_version == expected_anchor["mac_key_version"]
            assert anchor_row.payload == expected_anchor["payload"]
            evidence_row = db.get(StudyEvidence, evidence["id"])
            assert evidence_row is not None
            assert evidence_row.material_id == new_material_id
            assert evidence_row.revision_id == revision_id
            assert evidence_row.anchor_id == anchor["id"]
            assert evidence_row.quote == expected_evidence["quote"]
            assert evidence_row.locator == expected_evidence["locator"]
            assert evidence_row.quote_mac == expected_evidence["quote_mac"]
            assert evidence_row.mac_key_version == expected_evidence["mac_key_version"]
            assert evidence_row.safe_label == expected_evidence["safe_label"]
            assert evidence_row.verification_state == expected_evidence["verification_state"]
            assert (
                evidence_row.locator_schema_version == expected_evidence["locator_schema_version"]
            )

        source = client.get(f"/api/v1/materials/{new_material_id}/source")
        assert source.status_code == 200, source.text
        assert source.json()["projection_status"] == "ready"
        assert source.json()["units"][0]["bytes"] == len(expected_unit_text.encode())
        slice_response = client.get(
            f"/api/v1/materials/{new_material_id}/source/units/code",
            params={"start": 0, "count": 9},
        )
        assert slice_response.status_code == 200, slice_response.text
        assert slice_response.json()["text"] == "alpha = 1"


def test_source_material_restore_reinserts_missing_evidence_row(tmp_path: Any) -> None:
    client = _source_material_client(tmp_path)
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        material_id, revision_id = _seed_source_material(
            app, profile_id=profile_id, course_id=course_id
        )
        evidence, anchor = _create_source_pins(
            client, material_id=material_id, revision_id=revision_id
        )
        with app.state.session_factory() as db:
            linked = db.get(StudyEvidence, evidence["id"])
            assert linked is not None
            linked.anchor_id = anchor["id"]
            db.commit()
        deleted = client.delete(f"/api/v1/materials/{material_id}")
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            expected_quote_mac = row.quote_mac
            expected_locator = row.locator
            db.delete(row)
            db.commit()
        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            assert row.material_id == restored.json()["material_id"]
            assert row.revision_id == revision_id
            assert row.anchor_id == anchor["id"]
            assert row.quote_mac == expected_quote_mac
            assert row.locator == expected_locator


def test_source_bearing_snapshot_bypasses_content_hash_dedup(tmp_path: Any) -> None:
    client = _source_material_client(tmp_path)
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        data = b"alpha = 1\nbeta = 2\n"
        material_id, revision_id = _seed_source_material(
            app, profile_id=profile_id, course_id=course_id, data=data
        )
        _create_source_pins(client, material_id=material_id, revision_id=revision_id)
        deleted = client.delete(f"/api/v1/materials/{material_id}")
        item_id = deleted.json()["deleted_item_id"]
        reuploaded_id, _new_revision = _seed_source_material(
            app,
            profile_id=profile_id,
            course_id=course_id,
            data=data,
            filename="reuploaded.py",
        )
        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["status"] == "restored"
        assert body["material_id"] is not None
        assert body["material_id"] != reuploaded_id
        with app.state.session_factory() as db:
            from sqlalchemy import func, select

            from app.domain.models import Material, SourceRevision

            assert db.scalar(select(func.count()).select_from(Material)) == 2
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(SourceRevision)
                    .where(SourceRevision.material_id == body["material_id"])
                )
                == 1
            )
            assert db.get(Material, reuploaded_id) is not None


def test_legacy_snapshot_without_source_tables_accepts_loss_and_no_silent_repin(
    tmp_path: Any,
) -> None:
    client = _source_material_client(tmp_path)
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        material_id, revision_id = _seed_source_material(
            app, profile_id=profile_id, course_id=course_id
        )
        evidence, anchor = _create_source_pins(
            client, material_id=material_id, revision_id=revision_id
        )
        with app.state.session_factory() as db:
            linked = db.get(StudyEvidence, evidence["id"])
            assert linked is not None
            linked.anchor_id = anchor["id"]
            db.commit()
        deleted = client.delete(f"/api/v1/materials/{material_id}")
        item_id = deleted.json()["deleted_item_id"]
        with app.state.session_factory() as db:
            item = db.get(DeletedItem, item_id)
            assert item is not None
            payload = dict(item.payload)
            tables = dict(payload["tables"])
            for name in ("source_revisions", "source_units", "document_anchors"):
                tables.pop(name, None)
            payload["tables"] = tables
            item.payload = payload
            db.commit()
        restored = client.post(f"/api/v1/deleted-items/{item_id}/restore")
        assert restored.status_code == 200, restored.text
        new_material_id = restored.json()["material_id"]
        assert new_material_id is not None
        with app.state.session_factory() as db:
            from sqlalchemy import select

            from app.domain.models import DocumentAnchor, SourceRevision

            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            assert row.material_id == new_material_id
            assert row.revision_id is None
            assert row.anchor_id is None
            assert row.quote_mac is not None
            assert (
                db.scalar(
                    select(SourceRevision).where(SourceRevision.material_id == new_material_id)
                )
                is None
            )
            assert db.get(DocumentAnchor, anchor["id"]) is None

        source = client.get(f"/api/v1/materials/{new_material_id}/source")
        assert source.status_code == 200, source.text
        new_revision_id = source.json()["revision_id"]
        assert new_revision_id != revision_id
        with app.state.session_factory() as db:
            row = db.get(StudyEvidence, evidence["id"])
            assert row is not None
            assert row.revision_id is None
            assert row.anchor_id is None


def test_material_trash_snapshot_rejects_cross_profile_source_rows(tmp_path: Any) -> None:
    from app.services.platform.trash import TrashError, restore_material

    client = _source_material_client(tmp_path)
    with client:
        app = client.app
        assert isinstance(app, FastAPI)
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        course_id = make_course(client)
        material_id, revision_id = _seed_source_material(
            app, profile_id=profile_id, course_id=course_id
        )
        _create_source_pins(client, material_id=material_id, revision_id=revision_id)
        deleted = client.delete(f"/api/v1/materials/{material_id}")
        item_id = deleted.json()["deleted_item_id"]
        second_profile = client.post("/api/v1/profiles", json={"name": "Second"}).json()["id"]
        with app.state.session_factory() as db:
            item = db.get(DeletedItem, item_id)
            assert item is not None
            payload = dict(item.payload)
            tables = dict(payload["tables"])
            tables["source_revisions"] = [
                {**row, "profile_id": second_profile} for row in tables.get("source_revisions", [])
            ]
            payload["tables"] = tables
            item.payload = payload
            db.commit()
            with pytest.raises(TrashError, match="another profile"):
                restore_material(db, item)
            db.rollback()
