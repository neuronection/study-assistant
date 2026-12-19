"""Native Study proposals API tests (plan 243 H1A)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.domain.models import McpBinding
from app.services.mcp import service as mcp_service


def _profile_id(client: TestClient) -> str:
    return str(client.get("/api/v1/profiles").json()[0]["id"])


def _setup_commerce(client: TestClient) -> tuple[str, str]:
    course = client.post("/api/v1/courses", json={"title": "Calculus"})
    assert course.status_code == 201, course.text
    course_id = str(course.json()["id"])
    evidence = client.post(
        "/api/v1/evidence",
        json={"text": "A derivative measures change.", "label": "Lecture"},
    )
    assert evidence.status_code == 201, evidence.text
    return course_id, str(evidence.json()["id"])


def _note_args(
    course_id: str, evidence_id: str, op: str, title: str = "Derivative notes"
) -> dict[str, Any]:
    return {
        "course_id": course_id,
        "title": title,
        "body_md": "The derivative is a rate of change.",
        "evidence_ids": [evidence_id],
        "client_operation_id": op,
    }


def _card_args(course_id: str, evidence_id: str, op: str) -> dict[str, Any]:
    return {
        "course_id": course_id,
        "kind": "card_basic",
        "front_md": "What is a derivative?",
        "back_md": "A rate of change.",
        "evidence_ids": [evidence_id],
        "client_operation_id": op,
    }


def _propose(app: FastAPI, token: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return mcp_service.execute_bound_tool(app.state.session_factory, token, tool, args)


def test_native_routes_enforce_session_machine_anon_and_csrf(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    proposed = _propose(
        app, token, "study_propose_note", _note_args(course_id, evidence_id, "op-csrf")
    )
    proposal_id = str(proposed["proposal_id"])

    anonymous = AnonymousTestClient(app)
    assert anonymous.get("/api/v1/proposals").status_code == 401
    assert anonymous.post(f"/api/v1/proposals/{proposal_id}/approve").status_code == 401

    machine = AnonymousTestClient(
        app,
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}", "X-Profile-Id": profile_id},
    )
    assert machine.get("/api/v1/proposals").status_code == 403
    assert machine.get(f"/api/v1/proposals/{proposal_id}").status_code == 403
    assert machine.post(f"/api/v1/proposals/{proposal_id}/approve").status_code == 403

    cookie = cast(Any, client).session_cookie
    no_csrf = AnonymousTestClient(
        app,
        headers={"Cookie": cookie, "X-Profile-Id": profile_id},
    )
    missing = no_csrf.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert missing.status_code == 403
    assert no_csrf.post(f"/api/v1/proposals/{proposal_id}/reject").status_code == 403
    assert no_csrf.get("/api/v1/proposals").status_code == 200


def test_foreign_and_other_profile_proposals_are_hidden_404(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    proposal_id = str(
        _propose(
            app, token, "study_propose_note", _note_args(course_id, evidence_id, "op-foreign")
        )["proposal_id"]
    )
    other_cookie, other_csrf, other_profile = mint_session(app, "proposals-foreign@study.local")
    other = AnonymousTestClient(
        app,
        headers={
            "Cookie": other_cookie,
            "X-CSRF-Token": other_csrf,
            "X-Profile-Id": other_profile,
        },
    )
    hidden = other.get(f"/api/v1/proposals/{proposal_id}")
    assert hidden.status_code == 404
    assert hidden.headers["cache-control"] == "no-store"
    assert hidden.json()["detail"]["code"] == "proposal_not_found"
    assert other.post(f"/api/v1/proposals/{proposal_id}/approve").status_code == 404
    assert other.get("/api/v1/proposals").json()["items"] == []

    second = client.post("/api/v1/profiles", json={"name": "Second profile"})
    assert second.status_code == 201, second.text
    second_id = str(second.json()["id"])
    same_user_other = AnonymousTestClient(
        app,
        headers={
            "Cookie": cast(Any, client).session_cookie,
            "X-CSRF-Token": cast(Any, client).headers["X-CSRF-Token"],
            "X-Profile-Id": second_id,
        },
    )
    assert same_user_other.get(f"/api/v1/proposals/{proposal_id}").status_code == 404
    assert same_user_other.get("/api/v1/proposals").json()["items"] == []

    malformed = client.get("/api/v1/proposals/not-a-uuid")
    assert malformed.status_code == 404
    assert malformed.headers["cache-control"] == "no-store"
    assert malformed.json()["detail"]["code"] == "proposal_not_found"


def test_list_filters_cursor_limit_and_notifications_aggregate(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    ids: list[str] = []
    for index in range(3):
        proposal = _propose(
            app,
            token,
            "study_propose_note",
            _note_args(course_id, evidence_id, f"op-list-{index}", title=f"Note {index}"),
        )
        ids.append(str(proposal["proposal_id"]))
    card = _propose(
        app, token, "study_propose_card", _card_args(course_id, evidence_id, "op-list-card")
    )
    card_id = str(card["proposal_id"])

    before = client.get("/api/v1/notifications").json()
    assert before["pending_proposals"] == 4

    first = client.get("/api/v1/proposals", params={"limit": "1"})
    assert first.status_code == 200
    first_body = first.json()
    assert len(first_body["items"]) == 1
    assert first_body["next_cursor"]
    second = client.get(
        "/api/v1/proposals",
        params={"limit": "1", "cursor": first_body["next_cursor"]},
    )
    assert second.status_code == 200
    assert len(second.json()["items"]) == 1
    assert second.json()["items"][0]["id"] != first_body["items"][0]["id"]

    notes = client.get("/api/v1/proposals", params={"kind": "note", "limit": "10"})
    assert notes.status_code == 200
    assert {item["id"] for item in notes.json()["items"]} == set(ids)
    cards = client.get("/api/v1/proposals", params={"kind": "card"})
    assert {item["id"] for item in cards.json()["items"]} == {card_id}
    by_course = client.get("/api/v1/proposals", params={"course_id": course_id})
    assert {item["id"] for item in by_course.json()["items"]} == set(ids) | {card_id}

    assert client.post(f"/api/v1/proposals/{card_id}/reject").status_code == 200
    after_reject = client.get("/api/v1/notifications").json()
    assert after_reject["pending_proposals"] == 3
    rejected = client.get("/api/v1/proposals", params={"status": "rejected"})
    assert [item["id"] for item in rejected.json()["items"]] == [card_id]

    bad_cursor = client.get("/api/v1/proposals", params={"cursor": "not-cursor"})
    assert bad_cursor.status_code == 422
    assert bad_cursor.headers["cache-control"] == "no-store"
    assert bad_cursor.json()["detail"]["code"] == "invalid_cursor"
    bad_limit = client.get("/api/v1/proposals", params={"limit": "0"})
    assert bad_limit.status_code == 422
    assert bad_limit.headers["cache-control"] == "no-store"
    assert bad_limit.json()["detail"]["code"] == "validation_error"
    bad_status = client.get("/api/v1/proposals", params={"status": "unknown"})
    assert bad_status.status_code == 422
    assert bad_status.headers["cache-control"] == "no-store"


def test_native_approve_reject_conflict_payloads_are_structured_no_store(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    rejected_id = str(
        _propose(app, token, "study_propose_note", _note_args(course_id, evidence_id, "op-rej"))[
            "proposal_id"
        ]
    )
    assert client.post(f"/api/v1/proposals/{rejected_id}/reject").status_code == 200
    conflict = client.post(f"/api/v1/proposals/{rejected_id}/approve")
    assert conflict.status_code == 409
    assert conflict.headers["cache-control"] == "no-store"
    detail = conflict.json()["detail"]
    assert detail["code"] == "proposal_rejected"
    assert detail["message"]
    assert "request_id" in detail
    assert "Derivative notes" not in conflict.text

    approved_id = str(
        _propose(app, token, "study_propose_note", _note_args(course_id, evidence_id, "op-ok"))[
            "proposal_id"
        ]
    )
    approved = client.post(f"/api/v1/proposals/{approved_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.headers["cache-control"] == "no-store"
    assert approved.headers["pragma"] == "no-cache"
    approve_again = client.post(f"/api/v1/proposals/{approved_id}/approve")
    assert approve_again.status_code == 200
    assert approve_again.json()["result_id"] == approved.json()["result_id"]
    reject_after = client.post(f"/api/v1/proposals/{approved_id}/reject")
    assert reject_after.status_code == 409
    assert reject_after.headers["cache-control"] == "no-store"
    assert reject_after.json()["detail"]["code"] == "proposal_conflict"

    missing = client.get("/api/v1/proposals/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    assert missing.headers["cache-control"] == "no-store"
    assert missing.json()["detail"]["code"] == "proposal_not_found"
    assert "token" not in missing.text.lower()
    assert "audit" not in approved.text.lower()


def test_proposal_detail_returns_full_content_while_list_preview_is_bounded(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    tail = "FULL_DETAIL_SENTINEL_END"
    body = ("A" * 6000) + tail
    args = _note_args(course_id, evidence_id, "op-full-detail")
    args["body_md"] = body
    proposed = _propose(app, token, "study_propose_note", args)
    proposal_id = str(proposed["proposal_id"])

    listed = client.get("/api/v1/proposals", params={"limit": "10"})
    assert listed.status_code == 200
    item = listed.json()["items"][0]
    assert len(item["preview"]["body_md"]) == 4000
    assert item["preview"]["body_truncated"] is True
    assert tail not in listed.text

    detail = client.get(f"/api/v1/proposals/{proposal_id}")
    assert detail.status_code == 200
    assert detail.headers["cache-control"] == "no-store"
    preview = detail.json()["preview"]
    assert preview["body_md"] == body
    assert preview["body_truncated"] is False
    assert preview["body_md"].endswith(tail)
    assert len(preview["body_md"]) == len(body)

    approved = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["preview"]["body_md"] == body
    assert approved.json()["preview"]["body_truncated"] is False


def test_notifications_expire_pending_proposals_before_counting(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, evidence_id = _setup_commerce(client)
    token, binding_id = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="notify-expiry"
    )
    proposed = _propose(
        app, token, "study_propose_note", _note_args(course_id, evidence_id, "op-notify-exp")
    )
    proposal_id = str(proposed["proposal_id"])
    assert client.get("/api/v1/notifications").json()["pending_proposals"] == 1
    with app.state.session_factory() as session:
        binding = session.get(McpBinding, binding_id)
        assert binding is not None
        binding.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    after = client.get("/api/v1/notifications")
    assert after.status_code == 200
    assert after.json()["pending_proposals"] == 0
    detail = client.get(f"/api/v1/proposals/{proposal_id}").json()
    assert detail["status"] == "expired"
    assert detail["stale_reason"] == "binding_expired"
