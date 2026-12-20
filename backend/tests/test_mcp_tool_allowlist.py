"""Study MCP read-only allowlist/tool-registry tests (plan 258 T3.1)."""

from __future__ import annotations

import time
from typing import Any, cast

import anyio
from conftest import mint_binding_token
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.mcp_resources import RESOURCE_TOOLS, create_resource_server
from app.core.vocab import McpAuditOutcome
from app.domain.models import McpAudit, TreeNode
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
    "study_propose_note",
    "study_propose_card",
    "study_get_proposal",
    "study_stage_selection",
}

BASE_ALLOWLIST = EXPECTED_ALLOWLIST - {"study_stage_selection"}

READ_ALLOWLIST = EXPECTED_ALLOWLIST - {
    "study_propose_note",
    "study_propose_card",
    "study_get_proposal",
    "study_stage_selection",
}

EXCLUDED_NAMES = {
    "study_propose_exercise",
    "study_propose_quiz",
    "study_propose_note_approved",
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
    assert {spec.name for spec in tool_registry.STUDY_READ_TOOL_SPECS} == READ_ALLOWLIST
    assert {tool["name"] for tool in RESOURCE_TOOLS} == READ_ALLOWLIST - {"get_node_context"}
    for spec in tool_registry.STUDY_TOOL_SPECS:
        if spec.name in READ_ALLOWLIST:
            assert spec.scope == "study.read"
            assert spec.read_only is True
        elif spec.name == "study_stage_selection":
            assert spec.scope == "study.stage"
            assert spec.read_only is False
        else:
            assert spec.scope == "study.propose"
            assert spec.read_only is (spec.name == "study_get_proposal")
        lowered = spec.name.lower()
        for forbidden in ("stage", "approve", "write", "infer", "budget", "delete"):
            if spec.name == "study_stage_selection" and forbidden == "stage":
                continue
            assert forbidden not in lowered
        for token in ("profile_id", "user_id", "tenant_id"):
            assert token not in tool_registry.tool_parameters(spec).get("properties", {})
    descriptors = {entry["name"]: entry for entry in tool_registry.tool_descriptors()}
    assert set(descriptors) == EXPECTED_ALLOWLIST
    assert descriptors["study_propose_note"]["read_only"] is False
    assert descriptors["study_propose_card"]["read_only"] is False
    assert descriptors["study_get_proposal"]["read_only"] is True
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
    assert {tool.name for tool in tools} == BASE_ALLOWLIST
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


def _wait_material_ready(client: TestClient, material_id: str) -> None:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if client.get(f"/api/v1/materials/{material_id}").json()["material"]["status"] == "ready":
            return
        time.sleep(0.05)
    raise AssertionError("material not ready before timeout")


def _upload_linked(
    client: TestClient, course_id: str, node_id: str, filename: str, text: str
) -> tuple[str, str]:
    upload = client.post(
        "/api/v1/materials",
        params={"course_id": course_id},
        files={"file": (filename, text.encode("utf-8"), "text/plain")},
    )
    assert upload.status_code == 200, upload.text
    material = upload.json()["material"]
    material_id = str(material["id"])
    _wait_material_ready(client, material_id)
    linked = client.post(f"/api/v1/nodes/{node_id}/materials", json={"material_id": material_id})
    assert linked.status_code in {200, 201}, linked.text
    return material_id, str(material["title"])


def test_node_limited_binding_filters_context_and_rejects_course_scope(
    client: TestClient,
) -> None:
    app = cast(FastAPI, client.app)
    course = client.post("/api/v1/courses", json={"title": "NodeAllow Course"})
    assert course.status_code == 201, course.text
    course_id = str(course.json()["id"])
    root_id = str(client.get(f"/api/v1/courses/{course_id}/tree").json()[0]["id"])
    allowed = client.post(
        f"/api/v1/courses/{course_id}/nodes",
        json={"course_id": course_id, "parent_id": root_id, "title": "ALLOWED_NODE_TITLE"},
    )
    assert allowed.status_code == 201, allowed.text
    allowed_id = str(allowed.json()["id"])
    allowed_child = client.post(
        f"/api/v1/courses/{course_id}/nodes",
        json={"course_id": course_id, "parent_id": allowed_id, "title": "ALLOWED_CHILD_TITLE"},
    )
    assert allowed_child.status_code == 201
    allowed_child_id = str(allowed_child.json()["id"])
    sibling = client.post(
        f"/api/v1/courses/{course_id}/nodes",
        json={"course_id": course_id, "parent_id": root_id, "title": "SIBLING_TITLE_SECRET"},
    )
    assert sibling.status_code == 201
    sibling_id = str(sibling.json()["id"])
    other_course = client.post("/api/v1/courses", json={"title": "OTHER_COURSE_SECRET"})
    assert other_course.status_code == 201

    allowed_material_id, allowed_material_title = _upload_linked(
        client,
        course_id,
        allowed_id,
        "ALLOWED_MATERIAL_SECRET.txt",
        "allowed excerpt text and allowed notes about integrals",
    )
    child_material_id, child_material_title = _upload_linked(
        client,
        course_id,
        allowed_child_id,
        "ALLOWED_CHILD_MATERIAL.txt",
        "allowed child subtree excerpt text",
    )
    sibling_material_id, sibling_material_title = _upload_linked(
        client,
        course_id,
        sibling_id,
        "SIBLING_MATERIAL_SECRET.txt",
        "sibling excerpt text SIBLING_BODY_SECRET about derivatives",
    )
    for title, node_id in (
        ("ALLOWED_NOTE_TITLE", allowed_id),
        ("SIBLING_NOTE_TITLE_SECRET", sibling_id),
    ):
        note = client.post(
            "/api/v1/notes",
            json={"title": title, "course_id": course_id, "node_id": node_id},
        )
        assert note.status_code == 201, note.text

    with app.state.session_factory() as session:
        for node_id, summary, hint in (
            (root_id, "ROOT_SUMMARY_SECRET", "ROOT_HINT_SECRET"),
            (allowed_id, "ALLOWED_SUMMARY", "ALLOWED_HINT"),
            (allowed_child_id, "ALLOWED_CHILD_SUMMARY", "ALLOWED_CHILD_HINT"),
            (sibling_id, "SIBLING_SUMMARY_SECRET", "SIBLING_HINT_SECRET"),
        ):
            row = session.get(TreeNode, node_id)
            assert row is not None
            row.summary = summary
            row.ai_hint = hint
        session.commit()

    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    token, _binding_id = mint_binding_token(
        app, profile_id=profile_id, allowed_node_ids=[allowed_id]
    )
    sentinels = (
        "SIBLING_TITLE_SECRET",
        "SIBLING_SUMMARY_SECRET",
        "SIBLING_HINT_SECRET",
        "SIBLING_NOTE_TITLE_SECRET",
        sibling_material_title,
        sibling_material_id,
        "SIBLING_BODY_SECRET",
        "ROOT_SUMMARY_SECRET",
        "ROOT_HINT_SECRET",
        "OTHER_COURSE_SECRET",
    )

    course_scope = mcp_service.execute_bound_tool(
        app.state.session_factory,
        token,
        "get_node_context",
        {"node_id": allowed_id, "scope": "course"},
    )
    assert "course scope is not allowed" in str(course_scope)
    assert all(sentinel not in str(course_scope) for sentinel in sentinels)

    subtree = mcp_service.execute_bound_tool(
        app.state.session_factory,
        token,
        "get_node_context",
        {"node_id": allowed_id, "scope": "subtree", "query": "excerpt"},
    )
    assert "error" not in subtree, subtree
    subtree_text = str(subtree)
    assert all(sentinel not in subtree_text for sentinel in sentinels)
    assert allowed_material_id in subtree_text
    assert allowed_material_title in subtree_text
    assert child_material_id in subtree_text
    assert child_material_title in subtree_text
    assert "ALLOWED_HINT" in subtree_text
    node_ids = {entry["id"] for entry in subtree["stats"]["nodes"]}
    assert node_ids <= {allowed_id, allowed_child_id}
    chunk_materials = {chunk["material_id"] for chunk in subtree["stats"]["chunks"]}
    assert chunk_materials <= {allowed_material_id, child_material_id}

    node_scope = mcp_service.execute_bound_tool(
        app.state.session_factory,
        token,
        "get_node_context",
        {"node_id": allowed_id, "scope": "node"},
    )
    assert "error" not in node_scope, node_scope
    assert all(sentinel not in str(node_scope) for sentinel in sentinels)
    assert allowed_material_id in str(node_scope)

    listed = mcp_service.execute_bound_tool(app.state.session_factory, token, "list_courses", {})
    assert [entry["id"] for entry in listed["courses"]] == [course_id]
    assert "OTHER_COURSE_SECRET" not in str(listed)

    # A node-only grant must not use course-scoped aggregate tools unless a
    # course allowlist is explicit.
    denied_course_tool = mcp_service.execute_bound_tool(
        app.state.session_factory,
        token,
        "get_course_plan",
        {"course_id": course_id},
    )
    assert denied_course_tool == {"error": "course not found"}


def test_unexpected_errors_and_unknown_tool_names_never_leak_raw_text(
    client: TestClient, caplog: Any, monkeypatch: Any
) -> None:
    app = cast(FastAPI, client.app)
    profile_id = str(client.get("/api/v1/profiles").json()[0]["id"])
    token, binding_id = mint_binding_token(app, profile_id=profile_id)
    sentinel = "SENTINEL_EXCEPTION_AND_TOOL_SECRET"

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"{sentinel} raw database params")

    with app.state.session_factory() as session:
        binding = verify_binding_token(session, token)
        monkeypatch.setitem(mcp_service._CALLABLES, "list_courses", _boom)
        with caplog.at_level("ERROR", logger="app.services.mcp.service"):
            failed = mcp_service.execute_tool(session, binding, "list_courses", {})
        assert failed == {"error": "internal_error"}
        unknown_name = f"{sentinel}_UNKNOWN_TOOL"
        unknown = mcp_service.execute_tool(session, binding, unknown_name, {"query": sentinel})
        assert unknown == {"error": "unknown tool"}
        assert sentinel not in caplog.text
        session.commit()
        rows = list(session.scalars(select(McpAudit).where(McpAudit.binding_id == binding_id)))
        assert rows
        serialized = str([(row.tool, row.details) for row in rows])
        assert sentinel not in serialized
        assert all(
            row.tool in {"list_courses", "mcp.unknown", "mcp.pairing.exchange"} for row in rows
        )
        assert any(row.tool == "mcp.unknown" and row.outcome == "denied" for row in rows)
        assert any(row.tool == "list_courses" and row.outcome == "error" for row in rows)
