"""External-harness Study proposal service tests (plan 243 H1A)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from conftest import AnonymousTestClient, mint_binding_token, mint_session
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.domain.models import (
    Exercise,
    FsrsState,
    McpBinding,
    McpGrant,
    Note,
    NoteEvidence,
    StudyEvidence,
    StudyProposal,
    StudyProposalEvidence,
    TreeNode,
)
from app.services.mcp import bindings as binding_service
from app.services.mcp import service as mcp_service
from app.services.platform import evidence as evidence_service
from app.services.study import proposals as proposal_service
from app.services.study.cards import card_parts

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)


def _profile_id(client: TestClient) -> str:
    return str(client.get("/api/v1/profiles").json()[0]["id"])


def _course(client: TestClient, title: str = "Calculus") -> tuple[str, str]:
    created = client.post("/api/v1/courses", json={"title": title})
    assert created.status_code == 201, created.text
    course_id = str(created.json()["id"])
    root = client.get(f"/api/v1/courses/{course_id}/tree").json()[0]
    return course_id, str(root["id"])


def _node(client: TestClient, course_id: str, parent_id: str, title: str = "Limits") -> str:
    created = client.post(
        f"/api/v1/courses/{course_id}/nodes",
        json={"course_id": course_id, "parent_id": parent_id, "title": title},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _evidence(client: TestClient, text: str = "A limit describes approach.") -> str:
    created = client.post(
        "/api/v1/evidence",
        json={"text": text, "label": "Lecture excerpt"},
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def _note_args(
    course_id: str,
    evidence_id: str,
    *,
    node_id: str | None = None,
    op: str = "op-note-1",
    title: str = "Limits summary",
    body_md: str = "Limits are about approaching values.",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "course_id": course_id,
        "title": title,
        "body_md": body_md,
        "tags": tags if tags is not None else [" Calculus ", "calculus", "Limits"],
        "evidence_ids": [evidence_id],
        "client_operation_id": op,
    }
    if node_id is not None:
        args["node_id"] = node_id
    return args


def _card_args(
    course_id: str,
    evidence_id: str,
    *,
    node_id: str | None = None,
    op: str = "op-card-1",
    kind: str = "card_basic",
    front_md: str = "What is 2 + 2?",
    back_md: str = "4",
) -> dict[str, Any]:
    args: dict[str, Any] = {
        "course_id": course_id,
        "kind": kind,
        "front_md": front_md,
        "back_md": back_md,
        "evidence_ids": [evidence_id],
        "client_operation_id": op,
    }
    if node_id is not None:
        args["node_id"] = node_id
    return args


def _mcp_call(app: FastAPI, token: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return mcp_service.execute_bound_tool(app.state.session_factory, token, tool, args)


def test_note_proposal_idempotency_approval_evidence_and_card_duplicate(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_id = _node(client, course_id, root_id)
    evidence_id = _evidence(client)
    token, binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])

    args = _note_args(course_id, evidence_id, node_id=node_id)
    proposed = _mcp_call(app, token, "study_propose_note", args)
    assert set(proposed) == {
        "proposal_id",
        "kind",
        "status",
        "expires_at",
        "approval_path",
    }
    proposal_id = str(proposed["proposal_id"])
    assert proposed["kind"] == "note"
    assert proposed["status"] == "pending"
    assert proposed["approval_path"] == f"/proposals?proposal={proposal_id}"
    expires = datetime.fromisoformat(str(proposed["expires_at"]))
    assert timedelta(days=6, hours=23) < expires - datetime.now(UTC) <= timedelta(days=7)

    replay = _mcp_call(app, token, "study_propose_note", args)
    assert replay == proposed
    changed = _mcp_call(
        app,
        token,
        "study_propose_note",
        {**args, "title": "Different title"},
    )
    assert changed == {"error": "operation_conflict"}

    other_token, _other_binding = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.propose"],
        client_id="other-harness",
    )
    other_proposal = _mcp_call(app, other_token, "study_propose_note", args)
    assert "error" not in other_proposal
    assert other_proposal["proposal_id"] != proposal_id
    foreign_binding_get = _mcp_call(
        app, other_token, "study_get_proposal", {"proposal_id": proposal_id}
    )
    assert foreign_binding_get == {"error": "not_found"}

    got = _mcp_call(app, token, "study_get_proposal", {"proposal_id": proposal_id})
    assert got["proposal_id"] == proposal_id
    assert got["status"] == "pending"
    assert "result_kind" not in got and "result_id" not in got

    detail = client.get(f"/api/v1/proposals/{proposal_id}")
    assert detail.status_code == 200, detail.text
    assert detail.headers["cache-control"] == "no-store"
    body = detail.json()
    assert body["created_via"] == "external_harness"
    assert body["client_kind"] == "harness"
    assert body["course_title"] == "Calculus"
    assert body["node_title"] == "Limits"
    assert body["approval_path"] == f"/proposals?proposal={proposal_id}"
    assert body["preview"]["title"] == "Limits summary"
    assert body["preview"]["tags"] == ["calculus", "limits"]
    assert body["evidence_links"][0]["evidence_id"] == evidence_id
    assert body["evidence_links"][0]["evidence"]["id"] == evidence_id
    assert "token" not in detail.text.lower()

    approved = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.headers["cache-control"] == "no-store"
    approved_body = approved.json()
    assert approved_body["status"] == "approved"
    assert approved_body["result_kind"] == "note"
    note_id = str(approved_body["result_id"])
    repeated = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert repeated.status_code == 200
    assert repeated.json()["result_id"] == note_id
    assert client.get(f"/api/v1/proposals/{proposal_id}").status_code == 200

    with app.state.session_factory() as session:
        note = session.get(Note, note_id)
        assert note is not None
        assert note.profile_id == profile_id
        assert note.course_id == course_id
        assert note.node_id == node_id
        assert note.title == "Limits summary"
        assert note.tags == ["calculus", "limits"]
        assert note.body == [{"type": "text", "md": "Limits are about approaching values."}]
        links = list(session.scalars(select(NoteEvidence).where(NoteEvidence.note_id == note_id)))
        assert [(link.evidence_id, link.handle, link.ordinal) for link in links] == [
            (evidence_id, "e0", 0)
        ]
        assert session.scalars(select(Note).where(Note.profile_id == profile_id)).all()
        assert len(list(session.scalars(select(Note).where(Note.id == note_id)))) == 1

    card_args = _card_args(course_id, evidence_id, node_id=node_id)
    card_proposed = _mcp_call(app, token, "study_propose_card", card_args)
    assert "error" not in card_proposed, card_proposed
    card_proposal_id = str(card_proposed["proposal_id"])
    card_approved = client.post(f"/api/v1/proposals/{card_proposal_id}/approve")
    assert card_approved.status_code == 200, card_approved.text
    card_body = card_approved.json()
    assert card_body["status"] == "approved"
    assert card_body["result_kind"] == "card"
    card_id = str(card_body["result_id"])
    with app.state.session_factory() as session:
        card = session.get(Exercise, card_id)
        assert card is not None
        assert card.kind == "card_basic"
        assert card.profile_id == profile_id
        assert card.course_id == course_id
        assert card.node_id == node_id
        parts = card_parts(card)
        assert parts is not None
        assert parts["front"] == [{"type": "text", "md": "What is 2 + 2?"}]
        assert parts["back"] == [{"type": "text", "md": "4"}]
        assert session.scalar(select(FsrsState).where(FsrsState.card_id == card_id)) is None
        assert (
            len(
                list(
                    session.scalars(
                        select(Exercise).where(
                            Exercise.profile_id == profile_id,
                            Exercise.kind == "card_basic",
                        )
                    )
                )
            )
            == 1
        )

    duplicate = _mcp_call(
        app,
        token,
        "study_propose_card",
        _card_args(course_id, evidence_id, node_id=node_id, op="op-card-dup"),
    )
    assert "error" not in duplicate, duplicate
    duplicate_id = str(duplicate["proposal_id"])
    dup_approve = client.post(f"/api/v1/proposals/{duplicate_id}/approve")
    assert dup_approve.status_code == 409, dup_approve.text
    assert dup_approve.headers["cache-control"] == "no-store"
    assert dup_approve.json()["detail"]["code"] == "proposal_stale"
    dup_detail = client.get(f"/api/v1/proposals/{duplicate_id}").json()
    assert dup_detail["status"] == "stale"
    assert dup_detail["stale_reason"] == "duplicate_card"
    assert dup_detail["result_id"] is None
    with app.state.session_factory() as session:
        assert (
            len(
                list(
                    session.scalars(
                        select(Exercise).where(
                            Exercise.profile_id == profile_id,
                            Exercise.kind == "card_basic",
                        )
                    )
                )
            )
            == 1
        )
        proposal_row = session.get(StudyProposal, proposal_id)
        assert proposal_row is not None and proposal_row.binding_id == binding_id
        assert proposal_row.evidence_digest != ""


def test_proposal_validation_boundaries_reject_bad_payloads(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    bad_arg_cases: list[tuple[str, dict[str, Any]]] = [
        ("study_propose_note", {**_note_args(course_id, evidence_id), "title": "x" * 301}),
        ("study_propose_note", {**_note_args(course_id, evidence_id), "body_md": "x" * 20001}),
        (
            "study_propose_note",
            {
                **_note_args(course_id, evidence_id),
                "tags": [f"t{index}" for index in range(21)],
            },
        ),
        ("study_propose_note", {**_note_args(course_id, evidence_id), "evidence_ids": []}),
        (
            "study_propose_note",
            {
                **_note_args(course_id, evidence_id),
                "evidence_ids": [evidence_id for _ in range(11)],
            },
        ),
        ("study_propose_note", {**_note_args(course_id, evidence_id), "client_operation_id": ""}),
        ("study_propose_card", {**_card_args(course_id, evidence_id), "front_md": "x" * 2001}),
        ("study_propose_card", {**_card_args(course_id, evidence_id), "back_md": "x" * 2001}),
        (
            "study_propose_card",
            {**_card_args(course_id, evidence_id), "kind": "card_cloze", "front_md": "no cloze"},
        ),
        ("study_propose_card", {**_card_args(course_id, evidence_id), "kind": "multi_step"}),
        (
            "study_propose_note",
            {**_note_args(course_id, evidence_id), "profile_id": profile_id},
        ),
        (
            "study_propose_note",
            {**_note_args(course_id, evidence_id), "unknown": "value"},
        ),
        ("study_get_proposal", {"proposal_id": "not-a-uuid"}),
    ]
    for tool, args in bad_arg_cases:
        result = _mcp_call(app, token, tool, args)
        assert "error" in result, (tool, args, result)
    with app.state.session_factory() as session:
        assert list(session.scalars(select(StudyProposal))) == []
        assert [item.id for item in session.scalars(select(StudyEvidence))] == [evidence_id]


def test_scope_matrix_and_foreign_resource_hiding(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_id = _node(client, course_id, root_id, "Allowed")
    sibling_id = _node(client, course_id, root_id, "Sibling")
    evidence_id = _evidence(client)

    read_token, _ = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.read"], client_id="read-only"
    )
    propose_token, _ = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="propose-only"
    )
    both_token, _ = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.read", "study.propose"],
        client_id="both",
    )
    assert _mcp_call(app, read_token, "study_propose_note", _note_args(course_id, evidence_id)) == {
        "error": "forbidden_scope"
    }
    assert _mcp_call(
        app,
        read_token,
        "study_get_proposal",
        {"proposal_id": "00000000-0000-0000-0000-000000000001"},
    ) == {"error": "forbidden_scope"}
    assert _mcp_call(app, propose_token, "list_courses", {}) == {"error": "forbidden_scope"}
    assert "error" not in _mcp_call(app, both_token, "list_courses", {})
    proposed = _mcp_call(app, both_token, "study_propose_note", _note_args(course_id, evidence_id))
    assert "error" not in proposed
    assert _mcp_call(
        app, propose_token, "study_get_proposal", {"proposal_id": proposed["proposal_id"]}
    ) == {"error": "not_found"}

    stage_pair = client.post(
        "/api/v1/me/mcp-clients/pair",
        json={
            "client_id": "stage",
            "client_kind": "harness",
            "scopes": ["study.stage"],
        },
    )
    assert stage_pair.status_code in {400, 422}
    ok_pair = client.post(
        "/api/v1/me/mcp-clients/pair",
        json={
            "client_id": "read-propose",
            "client_kind": "harness",
            "scopes": ["study.read", "study.propose"],
        },
    )
    assert ok_pair.status_code == 200, ok_pair.text

    sibling_evidence = _evidence(client, "Sibling evidence text")
    course_limited_token, _ = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.propose"],
        allowed_course_ids=["00000000-0000-0000-0000-000000000009"],
        client_id="course-limited",
    )
    assert _mcp_call(
        app,
        course_limited_token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id),
    ) == {"error": "not_found"}
    node_limited_token, _ = mint_binding_token(
        app,
        profile_id=profile_id,
        scopes=["study.propose"],
        allowed_node_ids=[node_id],
        client_id="node-limited",
    )
    assert _mcp_call(
        app,
        node_limited_token,
        "study_propose_note",
        _note_args(course_id, sibling_evidence, node_id=sibling_id),
    ) == {"error": "not_found"}
    allowed = _mcp_call(
        app,
        node_limited_token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id),
    )
    assert "error" not in allowed, allowed
    assert _mcp_call(
        app,
        node_limited_token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=None, op="op-root-denied"),
    ) == {"error": "not_found"}

    other_cookie, other_csrf, other_profile = mint_session(app, "foreign-proposal@study.local")
    other = AnonymousTestClient(
        app,
        headers={
            "Cookie": other_cookie,
            "X-CSRF-Token": other_csrf,
            "X-Profile-Id": other_profile,
        },
    )
    other_course = other.post("/api/v1/courses", json={"title": "Other"}).json()["id"]
    other_course_id = str(other_course)
    other_evidence = _evidence(other, "Foreign evidence text")
    foreign_course = _mcp_call(
        app,
        propose_token,
        "study_propose_note",
        _note_args(other_course_id, evidence_id, op="op-foreign-course"),
    )
    assert foreign_course == {"error": "not_found"}
    foreign_evidence = _mcp_call(
        app,
        propose_token,
        "study_propose_note",
        _note_args(course_id, other_evidence, op="op-foreign-evidence"),
    )
    assert foreign_evidence == {"error": "not_found"}
    assert _mcp_call(
        app, propose_token, "study_propose_note", _note_args(course_id, "", op="op-empty-ev")
    ) == {"error": "invalid_request"}


def test_stale_on_retention_evidence_and_target_changes(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_id = _node(client, course_id, root_id)
    evidence_id = _evidence(client)
    token, _ = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])

    retention_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-retention"),
    )
    changed = client.patch(
        f"/api/v1/evidence/{evidence_id}/retention",
        json={"retention": "reference_only"},
    )
    assert changed.status_code == 200, changed.text
    stale = client.post(f"/api/v1/proposals/{retention_proposal['proposal_id']}/approve")
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "proposal_stale"
    detail = client.get(f"/api/v1/proposals/{retention_proposal['proposal_id']}").json()
    assert detail["status"] == "stale"
    assert detail["stale_reason"] == "evidence_retention_changed"
    assert detail["result_id"] is None

    evidence_two = _evidence(client, "Evidence to delete")
    deleted_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_two, node_id=node_id, op="op-deleted-ev"),
    )
    deleted = client.delete(f"/api/v1/evidence/{evidence_two}")
    assert deleted.status_code == 204
    deleted_approve = client.post(f"/api/v1/proposals/{deleted_proposal['proposal_id']}/approve")
    assert deleted_approve.status_code == 409
    deleted_detail = client.get(f"/api/v1/proposals/{deleted_proposal['proposal_id']}").json()
    assert deleted_detail["status"] == "stale"
    assert deleted_detail["stale_reason"] == "evidence_missing"

    evidence_three = _evidence(client, "Evidence for node delete")
    target_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_three, node_id=node_id, op="op-target"),
    )
    with app.state.session_factory() as session:
        node = session.get(TreeNode, node_id)
        assert node is not None
        session.delete(node)
        session.commit()
    target_approve = client.post(f"/api/v1/proposals/{target_proposal['proposal_id']}/approve")
    assert target_approve.status_code == 409
    target_detail = client.get(f"/api/v1/proposals/{target_proposal['proposal_id']}").json()
    assert target_detail["status"] == "stale"
    assert target_detail["stale_reason"] == "target_invalid"
    assert target_detail["result_id"] is None
    with app.state.session_factory() as session:
        assert (
            list(
                session.scalars(
                    select(Note).where(
                        Note.profile_id == profile_id,
                        Note.course_id == course_id,
                    )
                )
            )
            == []
        )


def test_reject_expiry_binding_revoke_and_epoch_lifecycle(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_id = _node(client, course_id, root_id)
    evidence_id = _evidence(client)
    token, binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])

    rejected_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-reject"),
    )
    reject_id = str(rejected_proposal["proposal_id"])
    rejected = client.post(f"/api/v1/proposals/{reject_id}/reject")
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    repeated = client.post(f"/api/v1/proposals/{reject_id}/reject")
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "rejected"
    approve_rejected = client.post(f"/api/v1/proposals/{reject_id}/approve")
    assert approve_rejected.status_code == 409
    assert approve_rejected.json()["detail"]["code"] == "proposal_rejected"

    approved_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-approved"),
    )
    approved_id = str(approved_proposal["proposal_id"])
    assert client.post(f"/api/v1/proposals/{approved_id}/approve").status_code == 200
    reject_approved = client.post(f"/api/v1/proposals/{approved_id}/reject")
    assert reject_approved.status_code == 409
    assert reject_approved.json()["detail"]["code"] == "proposal_conflict"

    ttl_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-ttl"),
    )
    ttl_id = str(ttl_proposal["proposal_id"])
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, ttl_id)
        assert row is not None
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    ttl_detail = client.get(f"/api/v1/proposals/{ttl_id}").json()
    assert ttl_detail["status"] == "expired"
    assert ttl_detail["stale_reason"] == "ttl_expired"
    assert client.post(f"/api/v1/proposals/{ttl_id}/approve").status_code == 409
    assert client.post(f"/api/v1/proposals/{ttl_id}/reject").status_code == 409

    revoke_proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-revoke"),
    )
    revoke_id = str(revoke_proposal["proposal_id"])
    revoked = client.post(f"/api/v1/me/mcp-clients/{binding_id}/revoke")
    assert revoked.status_code == 200, revoked.text
    revoke_detail = client.get(f"/api/v1/proposals/{revoke_id}").json()
    assert revoke_detail["status"] == "expired"
    assert revoke_detail["stale_reason"] == "binding_revoked"
    assert client.post(f"/api/v1/proposals/{revoke_id}/approve").status_code == 409

    epoch_token, epoch_binding_id = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="epoch-harness"
    )
    epoch_proposal = _mcp_call(
        app,
        epoch_token,
        "study_propose_note",
        _note_args(course_id, evidence_id, node_id=node_id, op="op-epoch"),
    )
    epoch_id = str(epoch_proposal["proposal_id"])
    from app.services.mcp.stage_flag import force_stage_flag_off

    result = binding_service.ensure_epoch_ready(
        app.state.session_factory,
        data_dir=app.state.settings.data_dir,
        force_restore_bump=True,
        manage_stage_flag=True,
        stage_flag_callback=lambda session, reason: force_stage_flag_off(
            session,
            reason=reason,
            audit_mode="savepoint",
        ),
    )
    assert result.bumped is True
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, epoch_id)
        assert row is not None
        assert row.status == "expired"
        assert row.stale_reason == "binding_epoch_changed"
        binding = session.get(McpBinding, epoch_binding_id)
        assert binding is not None and binding.revoked_at is not None


def test_proposal_evidence_registry_orphan_protection_and_cross_profile_fk(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _ = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    proposed = _mcp_call(app, token, "study_propose_note", _note_args(course_id, evidence_id))
    proposal_id = str(proposed["proposal_id"])

    with app.state.session_factory() as session:
        assert evidence_service.is_evidence_referenced(session, evidence_id) is True
        deleted = evidence_service.purge_orphan_evidence(
            session, profile_id=profile_id, grace_seconds=0
        )
        session.commit()
        assert deleted == 0
        assert session.get(StudyEvidence, evidence_id) is not None
        other_cookie, other_csrf, other_profile = mint_session(
            app, "cross-profile-proposal@study.local"
        )
        del other_cookie, other_csrf
        session.add(
            StudyProposalEvidence(
                profile_id=other_profile,
                proposal_id=proposal_id,
                evidence_id=evidence_id,
                ordinal=9,
                handle="e9",
                retention="excerpt",
            )
        )
        try:
            session.flush()
            raise AssertionError("cross-profile proposal evidence link must fail FK")
        except IntegrityError:
            session.rollback()
    del token


def test_audit_rows_redact_proposal_content(client: TestClient, caplog: Any) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _ = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    sentinel = "SENTINEL_PROPOSAL_CONTENT_9f3a"
    args = _note_args(
        course_id,
        evidence_id,
        op=f"op-{sentinel}",
        title=f"{sentinel} title",
        body_md=f"{sentinel} body",
        tags=[sentinel],
    )
    with caplog.at_level("DEBUG"):
        result = _mcp_call(app, token, "study_propose_note", args)
    assert "error" not in result
    with app.state.session_factory() as session:
        from app.domain.models import McpAudit

        rows = list(session.scalars(select(McpAudit)))
        assert rows
        serialized = str([(row.tool, row.details) for row in rows])
        assert sentinel not in serialized
        assert token not in serialized
        proposal = session.get(StudyProposal, result["proposal_id"])
        assert proposal is not None
        assert sentinel in str(proposal.payload)
    assert sentinel not in caplog.text
    assert token not in caplog.text


def _action_worker(
    app: FastAPI,
    *,
    profile_id: str,
    proposal_id: str,
    action: str,
    barrier: threading.Barrier,
    outcomes: list[tuple[str, str, tuple[Any, ...]]],
    lock: threading.Lock,
) -> None:
    barrier.wait()
    fn = (
        proposal_service.approve_proposal
        if action == "approve"
        else proposal_service.reject_proposal
    )
    with app.state.session_factory() as session:
        try:
            row = fn(session, profile_id=profile_id, proposal_id=proposal_id)
            session.commit()
            payload: tuple[Any, ...] = ("ok", row.status, row.result_kind, row.result_id)
        except proposal_service.ProposalActionError as error:
            if error.persist:
                session.commit()
            else:
                session.rollback()
            payload = ("error", error.code, error.status)
        except Exception as error:
            session.rollback()
            payload = ("exception", type(error).__name__, str(error))
        with lock:
            outcomes.append((proposal_id, action, payload))


def _run_action_threads(
    app: FastAPI,
    *,
    profile_id: str,
    jobs: list[tuple[str, str]],
) -> list[tuple[str, str, tuple[Any, ...]]]:
    barrier = threading.Barrier(len(jobs))
    outcomes: list[tuple[str, str, tuple[Any, ...]]] = []
    lock = threading.Lock()
    threads = [
        threading.Thread(
            target=_action_worker,
            args=(app,),
            kwargs={
                "profile_id": profile_id,
                "proposal_id": proposal_id,
                "action": action,
                "barrier": barrier,
                "outcomes": outcomes,
                "lock": lock,
            },
        )
        for proposal_id, action in jobs
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
        assert not thread.is_alive()
    return outcomes


def test_concurrent_approve_same_proposal_creates_one_note(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    proposal = _mcp_call(
        app, token, "study_propose_note", _note_args(course_id, evidence_id, op="op-race-note")
    )
    proposal_id = str(proposal["proposal_id"])
    outcomes = _run_action_threads(
        app,
        profile_id=profile_id,
        jobs=[(proposal_id, "approve"), (proposal_id, "approve")],
    )
    assert len(outcomes) == 2
    assert all(payload[0] == "ok" for _pid, _action, payload in outcomes), outcomes
    result_ids = {payload[3] for _pid, _action, payload in outcomes}
    assert len(result_ids) == 1
    assert all(payload[1] == "approved" for _pid, _action, payload in outcomes)
    with app.state.session_factory() as session:
        notes = list(session.scalars(select(Note).where(Note.profile_id == profile_id)))
        assert len(notes) == 1
        assert str(notes[0].id) in result_ids
        links = list(session.scalars(select(NoteEvidence)))
        assert len(links) == 1
        row = session.get(StudyProposal, proposal_id)
        assert row is not None and row.status == "approved"
        assert row.result_id == notes[0].id
        assert list(session.scalars(select(FsrsState))) == []


def test_concurrent_approve_vs_reject_is_atomic(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-approve-reject"),
    )
    proposal_id = str(proposal["proposal_id"])
    outcomes = _run_action_threads(
        app,
        profile_id=profile_id,
        jobs=[(proposal_id, "approve"), (proposal_id, "reject")],
    )
    approved = next(payload for _pid, action, payload in outcomes if action == "approve")
    rejected = next(payload for _pid, action, payload in outcomes if action == "reject")
    if approved[0] == "ok":
        assert approved[1] == "approved", outcomes
        assert rejected[0] == "error" and rejected[1] == "proposal_conflict", outcomes
        expected_status = "approved"
    else:
        assert rejected[0] == "ok" and rejected[1] == "rejected", outcomes
        assert approved[0] == "error" and approved[1] == "proposal_rejected", outcomes
        expected_status = "rejected"
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, proposal_id)
        assert row is not None and row.status == expected_status
        notes = list(session.scalars(select(Note).where(Note.profile_id == profile_id)))
        if expected_status == "approved":
            assert row.result_kind == "note" and row.result_id == notes[0].id
            assert len(notes) == 1
        else:
            assert len(notes) == 0
            assert row.result_kind is None and row.result_id is None
        assert list(session.scalars(select(FsrsState))) == []


def test_concurrent_duplicate_card_proposals_create_one_card(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_id = _node(client, course_id, root_id)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    first = _mcp_call(
        app,
        token,
        "study_propose_card",
        _card_args(course_id, evidence_id, node_id=node_id, op="op-dup-race-1"),
    )
    second = _mcp_call(
        app,
        token,
        "study_propose_card",
        _card_args(course_id, evidence_id, node_id=node_id, op="op-dup-race-2"),
    )
    first_id = str(first["proposal_id"])
    second_id = str(second["proposal_id"])
    assert first_id != second_id
    outcomes = _run_action_threads(
        app,
        profile_id=profile_id,
        jobs=[(first_id, "approve"), (second_id, "approve")],
    )
    ok = [payload for _pid, _action, payload in outcomes if payload[0] == "ok"]
    errors = [payload for _pid, _action, payload in outcomes if payload[0] == "error"]
    assert len(ok) == 1 and len(errors) == 1, outcomes
    assert ok[0][1] == "approved" and ok[0][2] == "card"
    assert errors[0][1] == "proposal_stale"
    with app.state.session_factory() as session:
        cards = list(
            session.scalars(
                select(Exercise).where(
                    Exercise.profile_id == profile_id,
                    Exercise.kind == "card_basic",
                )
            )
        )
        assert len(cards) == 1
        rows = list(session.scalars(select(StudyProposal)))
        by_status = {row.status: row for row in rows}
        assert set(by_status) == {"approved", "stale"}
        assert by_status["stale"].stale_reason == "duplicate_card"
        assert by_status["stale"].result_id is None
        assert by_status["approved"].result_id == cards[0].id
        assert list(session.scalars(select(FsrsState))) == []


def test_duplicate_card_scope_is_profile_course_node_kind(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, root_id = _course(client)
    node_a = _node(client, course_id, root_id, "Node A")
    node_b = _node(client, course_id, root_id, "Node B")
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    cases = (
        ("op-scope-base", node_a, "card_basic"),
        ("op-scope-node", node_b, "card_basic"),
        ("op-scope-kind", node_a, "card_reverse"),
    )
    proposal_ids: list[str] = []
    for op, node_id, kind in cases:
        result = _mcp_call(
            app,
            token,
            "study_propose_card",
            _card_args(
                course_id,
                evidence_id,
                node_id=node_id,
                op=op,
                kind=kind,
                front_md="What is the derivative of x?",
                back_md="1",
            ),
        )
        assert "error" not in result, result
        proposal_id = str(result["proposal_id"])
        proposal_ids.append(proposal_id)
        approved = client.post(f"/api/v1/proposals/{proposal_id}/approve")
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "approved"
    duplicate = _mcp_call(
        app,
        token,
        "study_propose_card",
        _card_args(
            course_id,
            evidence_id,
            node_id=node_a,
            op="op-scope-dup",
            kind="card_basic",
            front_md="What is the derivative of x?",
            back_md="1",
        ),
    )
    duplicate_id = str(duplicate["proposal_id"])
    duplicate_approve = client.post(f"/api/v1/proposals/{duplicate_id}/approve")
    assert duplicate_approve.status_code == 409
    duplicate_detail = client.get(f"/api/v1/proposals/{duplicate_id}").json()
    assert duplicate_detail["status"] == "stale"
    assert duplicate_detail["stale_reason"] == "duplicate_card"
    with app.state.session_factory() as session:
        cards = list(session.scalars(select(Exercise).where(Exercise.profile_id == profile_id)))
        assert len(cards) == 3
        assert {(card.node_id, card.kind) for card in cards} == {
            (node_a, "card_basic"),
            (node_b, "card_basic"),
            (node_a, "card_reverse"),
        }
        assert list(session.scalars(select(FsrsState))) == []


def test_tag_validation_boundaries_and_control_characters(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    long_tag = "a" * 60
    ok = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tag-60", tags=[long_tag]),
    )
    assert "error" not in ok
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, ok["proposal_id"])
        assert row is not None
        assert row.payload["tags"] == [long_tag]
    assert _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tag-61", tags=["b" * 61]),
    ) == {"error": "invalid_request"}
    assert _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tag-21", tags=[f"t{i}" for i in range(21)]),
    ) == {"error": "invalid_request"}
    for index, bad_tag in enumerate(
        ("ctrl\x00tag", "bidi\u202etag", "line\ntag", "surrogate\ud800tag")
    ):
        assert _mcp_call(
            app,
            token,
            "study_propose_note",
            _note_args(course_id, evidence_id, op=f"op-tag-bad-{index}", tags=[bad_tag]),
        ) == {"error": "invalid_request"}
    mixed = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tag-raw", tags=["  MiXeD  "]),
    )
    assert "error" not in mixed
    changed = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tag-raw", tags=["mixed"]),
    )
    assert changed == {"error": "operation_conflict"}
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, mixed["proposal_id"])
        assert row is not None
        assert row.payload["tags"] == ["mixed"]
        assert len(list(session.scalars(select(StudyProposal)))) == 2


def test_drawing_and_image_reference_notes_are_rejected_or_stale(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, _binding_id = mint_binding_token(app, profile_id=profile_id, scopes=["study.propose"])
    for index, body in enumerate(
        (
            "Drawing ![d](sa-drawing://abc123)",
            "Image ![i](sa-image://img999)",
        )
    ):
        result = _mcp_call(
            app,
            token,
            "study_propose_note",
            _note_args(course_id, evidence_id, op=f"op-embed-{index}", body_md=body),
        )
        assert result == {"error": "invalid_request"}
    with app.state.session_factory() as session:
        assert list(session.scalars(select(StudyProposal))) == []
    proposed = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-tampered-drawing"),
    )
    proposal_id = str(proposed["proposal_id"])
    with app.state.session_factory() as session:
        row = session.get(StudyProposal, proposal_id)
        assert row is not None
        payload = dict(row.payload)
        payload["body_md"] = "Tampered ![d](sa-drawing://abc123)"
        row.payload = payload
        session.commit()
    approve = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert approve.status_code == 409
    detail = client.get(f"/api/v1/proposals/{proposal_id}").json()
    assert detail["status"] == "stale"
    assert detail["stale_reason"] == "target_invalid"
    with app.state.session_factory() as session:
        assert list(session.scalars(select(Note))) == []


def test_revoked_or_expired_propose_grant_blocks_pending_approval(client: TestClient) -> None:
    app = cast(FastAPI, client.app)
    profile_id = _profile_id(client)
    course_id, _root_id = _course(client)
    evidence_id = _evidence(client)
    token, binding_id = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="grant-recheck"
    )
    proposal = _mcp_call(
        app,
        token,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-grant-revoked"),
    )
    proposal_id = str(proposal["proposal_id"])
    with app.state.session_factory() as session:
        grant = session.scalar(
            select(McpGrant).where(
                McpGrant.binding_id == binding_id,
                McpGrant.scope == "study.propose",
            )
        )
        assert grant is not None
        grant.revoked_at = datetime.now(UTC)
        session.commit()
    detail = client.get(f"/api/v1/proposals/{proposal_id}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "expired"
    assert detail.json()["stale_reason"] == "binding_revoked"
    approve = client.post(f"/api/v1/proposals/{proposal_id}/approve")
    assert approve.status_code == 409
    assert approve.json()["detail"]["code"] == "proposal_expired"
    with app.state.session_factory() as session:
        assert list(session.scalars(select(Note))) == []

    token2, binding2 = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="grant-expired"
    )
    proposal2 = _mcp_call(
        app,
        token2,
        "study_propose_note",
        _note_args(course_id, evidence_id, op="op-grant-expired"),
    )
    proposal2_id = str(proposal2["proposal_id"])
    with app.state.session_factory() as session:
        grant = session.scalar(
            select(McpGrant).where(
                McpGrant.binding_id == binding2,
                McpGrant.scope == "study.propose",
            )
        )
        assert grant is not None
        grant.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    detail2 = client.get(f"/api/v1/proposals/{proposal2_id}").json()
    assert detail2["status"] == "expired"
    assert detail2["stale_reason"] == "binding_expired"
    assert client.post(f"/api/v1/proposals/{proposal2_id}/approve").status_code == 409
