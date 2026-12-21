"""Study MCP proposal tools, registry, descriptor and adapter tests (plan 243 H1A)."""

from __future__ import annotations

from typing import Any, cast

import anyio
from conftest import mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.mcp_resources import RESOURCE_TOOLS, create_resource_server
from app.services.mcp import service as mcp_service
from app.services.mcp import tool_registry
from app.services.mcp.capability_registry import (
    STUDY_CAPABILITY_REGISTRY,
    CapabilityApproval,
    CapabilityAudience,
    CapabilityKind,
    CapabilityRiskClass,
    capability_by_exposed_name,
    project_capabilities,
    published_tool_capabilities,
)

READ_NAMES = {
    "list_courses",
    "get_node_overview",
    "get_node_materials",
    "get_node_concepts",
    "get_node_exercises",
    "get_node_quizzes",
    "get_node_notes",
    "get_node_flashcards",
    "get_course_mistakes",
    "get_course_plan",
    "get_course_due",
    "get_node_context",
}
PROPOSAL_NAMES = {"study_propose_note", "study_propose_card", "study_get_proposal"}
STAGE_NAMES = {"study_stage_selection"}
ALL_NAMES = READ_NAMES | PROPOSAL_NAMES | STAGE_NAMES


def _setup(client: TestClient) -> tuple[str, str, str]:
    course = client.post("/api/v1/courses", json={"title": "Calculus"}).json()
    course_id = str(course["id"])
    root_id = str(client.get(f"/api/v1/courses/{course_id}/tree").json()[0]["id"])
    node = client.post(
        f"/api/v1/courses/{course_id}/nodes",
        json={"course_id": course_id, "parent_id": root_id, "title": "Derivatives"},
    )
    assert node.status_code == 201, node.text
    evidence = client.post(
        "/api/v1/evidence",
        json={"text": "A derivative measures instantaneous change.", "label": "Lecture"},
    )
    assert evidence.status_code == 201, evidence.text
    return course_id, str(node.json()["id"]), str(evidence.json()["id"])


def test_allowlist_registry_descriptor_and_live_server_schemas(client: TestClient) -> None:
    assert tool_registry.STUDY_TOOL_ALLOWLIST == ALL_NAMES
    assert {spec.name for spec in tool_registry.STUDY_TOOL_SPECS} == ALL_NAMES
    assert {spec.name for spec in tool_registry.STUDY_READ_TOOL_SPECS} == READ_NAMES
    assert {spec.name for spec in tool_registry.STUDY_PROPOSE_TOOL_SPECS} == PROPOSAL_NAMES
    assert {tool["name"] for tool in RESOURCE_TOOLS} == READ_NAMES - {"get_node_context"}
    assert {
        entry.exposed_name
        for entry in project_capabilities(CapabilityAudience.HARNESS)
        if entry.exposed_name
    } == ALL_NAMES
    assert {
        entry.exposed_name
        for entry in project_capabilities(CapabilityAudience.DESKTOP)
        if entry.exposed_name
    } == ALL_NAMES
    assert {entry.exposed_name for entry in published_tool_capabilities()} == ALL_NAMES
    for forbidden in (
        "approve_proposal",
        "write_note",
        "create_note",
        "run_inference",
        "spend_budget",
        "study_propose_exercise",
        "study_propose_quiz",
    ):
        assert forbidden not in tool_registry.STUDY_TOOL_ALLOWLIST
        assert capability_by_exposed_name(forbidden) is None, (
            f"forbidden capability published: {forbidden}"
        )
    for entry in STUDY_CAPABILITY_REGISTRY:
        if entry.exposed_name in {"study_propose_note", "study_propose_card"}:
            assert entry.kind == CapabilityKind.TOOL
            assert entry.risk_class == CapabilityRiskClass.PROPOSE
            assert entry.required_scope == "study.propose"
            assert entry.approval == CapabilityApproval.HITL_CARD
            assert entry.audiences == {
                CapabilityAudience.INTERNAL,
                CapabilityAudience.DESKTOP,
                CapabilityAudience.HARNESS,
            }
        if entry.exposed_name == "study_get_proposal":
            assert entry.risk_class == CapabilityRiskClass.READ
            assert entry.required_scope == "study.propose"
            assert entry.approval == CapabilityApproval.NONE
    for spec in tool_registry.STUDY_READ_TOOL_SPECS:
        assert spec.scope == "study.read"
        assert spec.read_only is True
    for spec in tool_registry.STUDY_PROPOSE_TOOL_SPECS:
        assert spec.scope == "study.propose"
        assert spec.read_only is (spec.name == "study_get_proposal")
        for token in ("profile_id", "user_id", "tenant_id"):
            assert token not in tool_registry.tool_parameters(spec).get("properties", {})
    for name in PROPOSAL_NAMES:
        assert "approve" not in name and "write" not in name and "stage" not in name

    descriptors = {row["name"]: row for row in tool_registry.tool_descriptors()}
    assert set(descriptors) == ALL_NAMES
    assert descriptors["study_propose_note"]["read_only"] is False
    assert descriptors["study_propose_card"]["read_only"] is False
    assert descriptors["study_get_proposal"]["read_only"] is True
    assert descriptors["study_propose_note"]["scope"] == "study.propose"
    assert descriptors["study_propose_note"]["input_schema"]["required"] == [
        "course_id",
        "title",
        "evidence_ids",
        "client_operation_id",
    ]
    assert descriptors["study_propose_card"]["input_schema"]["properties"]["kind"]["enum"] == [
        "card_basic",
        "card_cloze",
        "card_reverse",
    ]

    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)
    server = create_resource_server(cast(Any, factory), "dummy-token")
    try:
        tools = {tool.name: tool for tool in anyio.run(server.list_tools)}
    finally:
        engine.dispose()
    assert set(tools) == ALL_NAMES - STAGE_NAMES
    for exposed_name, entry in {
        e.exposed_name: e for e in published_tool_capabilities() if e.exposed_name
    }.items():
        if exposed_name in STAGE_NAMES:
            continue
        assert tools[exposed_name].input_schema == dict(entry.input_schema)

    descriptor_response = client.get("/api/v1/mcp-server/descriptor")
    assert descriptor_response.status_code == 200
    descriptor = descriptor_response.json()
    assert descriptor["remote_enabled"] is False
    assert descriptor["stage_enabled"] is False
    assert {tool["name"] for tool in descriptor["tools"]} == ALL_NAMES - STAGE_NAMES
    by_name = {tool["name"]: tool for tool in descriptor["tools"]}
    assert by_name["study_propose_note"]["read_only"] is False
    assert by_name["study_propose_card"]["read_only"] is False
    assert by_name["study_get_proposal"]["read_only"] is True
    assert by_name["study_get_proposal"]["scope"] == "study.propose"
    assert "study_stage_selection" not in by_name
    assert "approve_proposal" not in by_name


def test_live_stdio_resource_server_exposes_proposal_shapes_and_closed_codes(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    course_id, node_id, evidence_id = _setup(client)
    token, _binding_id = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="stdio-like"
    )
    server = create_resource_server(app.state.session_factory, token)
    tools = cast(Any, server)._tool_manager._tools
    note_args = {
        "course_id": course_id,
        "node_id": node_id,
        "title": "Derivative note",
        "body_md": "Derivative as a limit.",
        "evidence_ids": [evidence_id],
        "client_operation_id": "op-live-note",
    }
    proposed = tools["study_propose_note"].fn(**note_args)
    assert set(proposed) == {
        "proposal_id",
        "kind",
        "status",
        "expires_at",
        "approval_path",
    }
    assert proposed["kind"] == "note"
    assert proposed["approval_path"] == f"/proposals?proposal={proposed['proposal_id']}"
    card = tools["study_propose_card"].fn(
        course_id=course_id,
        kind="card_cloze",
        front_md="The derivative of x^2 is {{c1::2x}}.",
        back_md="Power rule",
        evidence_ids=[evidence_id],
        client_operation_id="op-live-card",
    )
    assert set(card) == {
        "proposal_id",
        "kind",
        "status",
        "expires_at",
        "approval_path",
    }
    assert card["kind"] == "card"
    got = tools["study_get_proposal"].fn(proposal_id=proposed["proposal_id"])
    assert got["status"] == "pending"
    assert "result_kind" not in got
    approved = client.post(f"/api/v1/proposals/{proposed['proposal_id']}/approve")
    assert approved.status_code == 200, approved.text
    got_after = tools["study_get_proposal"].fn(proposal_id=proposed["proposal_id"])
    assert got_after["status"] == "approved"
    assert got_after["result_kind"] == "note"
    assert got_after["result_id"] == approved.json()["result_id"]
    bad = tools["study_get_proposal"].fn(proposal_id="not-a-uuid")
    assert bad == {"error": "not_found"}
    assert (
        tools["study_propose_note"].fn(**{**note_args, "client_operation_id": "op-throw"})["status"]
        == "pending"
    )
    assert tools["study_propose_note"].fn(
        **{
            **note_args,
            "client_operation_id": "op-throw",
            "title": "Changed",
        }
    ) == {"error": "operation_conflict"}


def test_mcp_scope_matrix_closed_codes_and_audit_redaction(client: TestClient, caplog: Any) -> None:
    app = cast(FastAPI, client.app)
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    course_id, node_id, evidence_id = _setup(client)
    read_token, _ = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.read"], client_id="m-read"
    )
    propose_token, _ = mint_binding_token(
        app, profile_id=profile_id, scopes=["study.propose"], client_id="m-propose"
    )
    args = {
        "course_id": course_id,
        "node_id": node_id,
        "title": "MCP note",
        "body_md": "MCP body",
        "evidence_ids": [evidence_id],
        "client_operation_id": "op-mcp-scope",
    }
    assert mcp_service.execute_bound_tool(
        app.state.session_factory, read_token, "study_propose_note", args
    ) == {"error": "forbidden_scope"}
    assert mcp_service.execute_bound_tool(
        app.state.session_factory,
        read_token,
        "study_get_proposal",
        {"proposal_id": "00000000-0000-0000-0000-000000000000"},
    ) == {"error": "forbidden_scope"}
    assert mcp_service.execute_bound_tool(
        app.state.session_factory, propose_token, "list_courses", {}
    ) == {"error": "forbidden_scope"}
    assert mcp_service.execute_bound_tool(
        app.state.session_factory, read_token, "approve_proposal", {}
    ) == {"error": "unknown tool"}
    assert mcp_service.execute_bound_tool(
        app.state.session_factory, propose_token, "run_inference", {}
    ) == {"error": "unknown tool"}
    assert mcp_service.execute_bound_tool(
        app.state.session_factory, propose_token, "study_propose_note", {"profile_id": profile_id}
    ) == {"error": "invalid_request"}
    assert (
        mcp_service.execute_bound_tool(
            app.state.session_factory, propose_token, "study_propose_note", args
        )["status"]
        == "pending"
    )
    sentinel = "SENTINEL_MCP_PROPOSAL_BODY"
    secret_args = {
        **args,
        "client_operation_id": "op-mcp-sentinel",
        "title": f"{sentinel} title",
        "body_md": f"{sentinel} body",
    }
    with caplog.at_level("DEBUG"):
        result = mcp_service.execute_bound_tool(
            app.state.session_factory, propose_token, "study_propose_note", secret_args
        )
    assert "error" not in result
    assert sentinel not in caplog.text
    assert propose_token not in caplog.text
