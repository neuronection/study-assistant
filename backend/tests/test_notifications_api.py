from datetime import timedelta
from typing import Any, cast

from fastapi.testclient import TestClient

from app.domain.models import utcnow


def make_course(client: TestClient, title: str, exam_date: str | None = None) -> str:
    course_id = str(client.post("/api/v1/courses", json={"title": title}).json()["id"])
    if exam_date is not None:
        patched = client.patch(f"/api/v1/courses/{course_id}", json={"exam_date": exam_date})
        assert patched.status_code == 200, patched.text
    return course_id


def make_card(client: TestClient, course_id: str, front: str) -> str:
    response = client.post(
        "/api/v1/flashcards",
        json={
            "kind": "card_basic",
            "front_md": front,
            "back_md": f"back {front}",
            "course_id": course_id,
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def make_plan_item(client: TestClient, course_id: str, title: str, due_date: str) -> str:
    created = client.post(
        f"/api/v1/courses/{course_id}/plan",
        json={"title": title, "due_date": due_date},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def test_notifications_aggregate_shape_and_content(client: TestClient) -> None:
    with client:
        exam_day = (utcnow().date() + timedelta(days=5)).isoformat()
        calc = make_course(client, "Calculus", exam_date=exam_day)
        algebra = make_course(client, "Linear Algebra")
        make_card(client, calc, "card one")
        make_card(client, calc, "card two")
        make_card(client, algebra, "card three")
        today = utcnow().date().isoformat()
        yesterday = (utcnow().date() - timedelta(days=1)).isoformat()
        make_plan_item(client, calc, "overdue task", yesterday)
        make_plan_item(client, calc, "today task", today)

        body = client.get("/api/v1/notifications").json()
        assert body["due_cards"] == 3
        assert len(body["due_reviews"]) == 3
        assert {entry["course_title"] for entry in body["due_reviews"]} == {
            "Calculus",
            "Linear Algebra",
        }
        assert {entry["kind"] for entry in body["due_reviews"]} == {"card_basic"}

        assert body["plan_overdue_count"] == 1
        titles = {entry["title"]: entry for entry in body["plan_today"]}
        assert titles["overdue task"]["overdue"] is True
        assert titles["today task"]["overdue"] is False

        exams = body["exams"]
        assert len(exams) == 1
        assert exams[0]["course_title"] == "Calculus"
        assert exams[0]["days_left"] == 5
        assert exams[0]["exam_date"] == exam_day

        assert body["generated_at"]


def test_notifications_reviewed_cards_leave_the_queue(client: TestClient) -> None:
    with client:
        course = make_course(client, "Calculus")
        card_id = make_card(client, course, "only card")

        before = client.get("/api/v1/notifications").json()
        assert before["due_cards"] == 1

        reviewed = client.post(f"/api/v1/flashcards/{card_id}/review", json={"rating": 3})
        assert reviewed.status_code == 200

        after = client.get("/api/v1/notifications").json()
        assert after["due_cards"] == 0
        assert after["due_reviews"] == []


def test_notifications_done_plan_items_invisible(client: TestClient) -> None:
    with client:
        course = make_course(client, "Calculus")
        yesterday = (utcnow().date() - timedelta(days=1)).isoformat()
        item_id = make_plan_item(client, course, "done already", yesterday)

        before = client.get("/api/v1/notifications").json()
        assert before["plan_overdue_count"] == 1

        done = client.patch(f"/api/v1/courses/{course}/plan/{item_id}", json={"done": True})
        assert done.status_code == 200, done.text

        after = client.get("/api/v1/notifications").json()
        assert after["plan_overdue_count"] == 0
        assert after["plan_today"] == []


def test_notifications_delivers_active_admin_retrieval_alerts(client: TestClient) -> None:
    from sqlalchemy import select

    from app.domain.models import User
    from app.services.platform.notifications import NotificationService

    with client:
        with cast(Any, client.app).state.session_factory() as session:
            user = session.scalars(select(User).where(User.email == "session@study.local")).one()
            NotificationService(session).emit(
                "retrieval.quality_gate",
                [user.id],
                title="Retrieval quality below floor",
                body="A compare missed the floor.",
                payload={"link": "/settings?tab=tools&section=indexing", "space_id": "s"},
                dedup_key="retrieval.quality_gate:s",
                max_per_day=3,
            )
            session.commit()

        body = client.get("/api/v1/notifications").json()
        assert body["alerts"] == [
            {
                "id": body["alerts"][0]["id"],
                "kind": "retrieval.quality_gate",
                "severity": "warning",
                "title": "Retrieval quality below floor",
                "body": "A compare missed the floor.",
                "link": "/settings?tab=tools&section=indexing",
                "created_at": body["alerts"][0]["created_at"],
            }
        ]


def test_notifications_ignores_scratch_courses(client: TestClient) -> None:
    with client:
        scratch = str(client.get("/api/v1/courses/scratchpad").json()["course"]["id"])
        make_card(client, scratch, "scratch card")

        body = client.get("/api/v1/notifications").json()
        assert body["due_cards"] == 0
        assert body["due_reviews"] == []


def test_notifications_pending_staged_selections_count_and_lazy_expiry(
    client: TestClient,
) -> None:
    from datetime import UTC, datetime, timedelta
    from typing import cast

    from conftest import mint_binding_token

    from app.domain.models import ContextReceipt, Profile
    from app.services.study.stage_selection_store import StagePayload

    app = cast(Any, client.app)
    with client:
        profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
        receipt_id = str(__import__("uuid").uuid4())
        token, binding_id = mint_binding_token(
            app,
            profile_id=profile_id,
            scopes=["study.read"],
        )
        del token
        with app.state.session_factory() as session:
            profile = session.get(Profile, profile_id)
            assert profile is not None
            user_id = profile.user_id
            binding = session.get(
                __import__("app.domain.models", fromlist=["McpBinding"]).McpBinding,
                binding_id,
            )
            assert binding is not None
            epoch = binding.epoch
            now = datetime.now(UTC).replace(tzinfo=None)
            session.add(
                ContextReceipt(
                    id=receipt_id,
                    profile_id=profile_id,
                    binding_id=binding_id,
                    binding_epoch=epoch,
                    client_id="notify-client",
                    client_kind="harness",
                    created_via="external_harness",
                    operation_id=str(__import__("uuid").uuid4()),
                    request_mac="a" * 64,
                    request_mac_version="v1",
                    status="staged",
                    intent="explain",
                    selection_kind="text",
                    has_question=False,
                    byte_size=5,
                    created_at=now,
                    updated_at=now,
                    expires_at=now + timedelta(minutes=10),
                    purge_after=now + timedelta(hours=24),
                )
            )
            session.commit()
        app.state.stage_selections.put(
            StagePayload(
                receipt_id=receipt_id,
                profile_id=profile_id,
                user_id=user_id,
                binding_id=binding_id,
                binding_epoch=1,
                client_id="notify-client",
                client_kind="harness",
                created_via="external_harness",
                intent="explain",
                question=None,
                selection={"kind": "text", "text": "hello", "redacted": False},
                suggested_course_id=None,
                suggested_node_id=None,
                byte_size=5,
                claim_mac_version=None,
                created_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
        )
        body = client.get("/api/v1/notifications").json()
        assert body["pending_staged_selections"] == 1
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            old = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
            row.created_at = old
            row.updated_at = old
            row.expires_at = old + timedelta(seconds=1)
            row.purge_after = old + timedelta(hours=25)
            session.commit()
        body2 = client.get("/api/v1/notifications").json()
        assert body2["pending_staged_selections"] == 0
        with app.state.session_factory() as session:
            row = session.get(ContextReceipt, receipt_id)
            assert row is not None
            assert row.status == "expired"
            assert row.expire_reason == "ttl_expired"
        assert app.state.stage_selections.get(receipt_id) is None
