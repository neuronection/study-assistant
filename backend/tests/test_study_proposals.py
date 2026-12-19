"""External-harness Study proposal service tests (plan 243 H1A)."""

from __future__ import annotations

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
    result = binding_service.ensure_epoch_ready(
        app.state.session_factory,
        data_dir=app.state.settings.data_dir,
        force_restore_bump=True,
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
