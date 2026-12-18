"""Study MCP read-only allowlist/tool-registry tests (plan 258 T3.1)."""

from __future__ import annotations

from typing import Any, cast

import anyio
from conftest import mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.mcp_resources import RESOURCE_TOOLS, create_resource_server
from app.core.vocab import McpAuditOutcome
from app.domain.models import McpAudit
from app.services.mcp import service as mcp_service
from app.services.mcp import tool_registry
from app.services.mcp.bindings import verify_binding_token

EXPECTED_ALLOWLIST = {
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

EXCLUDED_NAMES = {
    "study_stage_selection",
    "study_propose_note",
    "study_propose_card",
    "write_note",
    "create_note",
    "update_note",
    "delete_note",
    "approve_proposal",
    "run_inference",
    "spend_budget",
}


def test_registry_equals_closed_read_only_allowlist() -> None:
    assert frozenset(EXPECTED_ALLOWLIST) == tool_registry.STUDY_TOOL_ALLOWLIST
    assert {spec.name for spec in tool_registry.STUDY_TOOL_SPECS} == EXPECTED_ALLOWLIST
    assert {tool["name"] for tool in RESOURCE_TOOLS} == EXPECTED_ALLOWLIST - {"get_node_context"}
    for spec in tool_registry.STUDY_TOOL_SPECS:
        assert spec.scope == "study.read"
        lowered = spec.name.lower()
        for forbidden in ("stage", "propose", "approve", "write", "infer", "budget", "delete"):
            assert forbidden not in lowered
        for token in ("profile_id", "user_id", "tenant_id"):
            assert token not in tool_registry.tool_parameters(spec).get("properties", {})
    descriptors = tool_registry.tool_descriptors()
    assert {entry["name"] for entry in descriptors} == EXPECTED_ALLOWLIST
    assert all(entry["read_only"] is True for entry in descriptors)
    assert EXCLUDED_NAMES.isdisjoint(tool_registry.STUDY_TOOL_ALLOWLIST)


def test_mcp_server_tools_list_equals_allowlist(tmp_path: Any) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)
    server = create_resource_server(cast(Any, factory), "dummy-token")
    try:
        tools = anyio.run(server.list_tools)
    finally:
        engine.dispose()
    assert {tool.name for tool in tools} == EXPECTED_ALLOWLIST
    for tool in tools:
        properties = (tool.input_schema or {}).get("properties") or {}
        assert "profile_id" not in properties
        assert "user_id" not in properties


def test_execute_tool_rejects_profile_arguments_and_mutation_names(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    token, binding_id = mint_binding_token(app, profile_id=profile_id)
    with app.state.session_factory() as session:
        binding = verify_binding_token(session, token)
        denied = mcp_service.execute_tool(
            session,
            binding,
            "get_node_overview",
            {
                "node_id": "00000000-0000-0000-0000-000000000000",
                "profile_id": profile_id,
            },
        )
        assert "error" in denied
        for name in sorted(EXCLUDED_NAMES):
            result = mcp_service.execute_tool(session, binding, name, {})
            assert result == {"error": "unknown tool"}
        session.commit()
        audits = list(
            session.scalars(
                select(McpAudit).where(
                    McpAudit.binding_id == binding_id,
                    McpAudit.outcome == McpAuditOutcome.DENIED.value,
                )
            )
        )
        assert audits
        assert all(row.created_via == "stdio" for row in audits)
