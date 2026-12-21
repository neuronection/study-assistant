"""Thin Study stdio MCP adapter over the binding/service layer (plan 258 T3.1).

No request-selected profile argument, no oldest-profile fallback and no direct
SQLite engine per call: every tool verifies the opaque binding token through
``services.mcp.bindings``, executes through ``services.mcp.service`` with
profile/course/allowlist bounds and writes a redacted audit row.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy.orm import Session, sessionmaker

from ..services.mcp.bindings import (
    McpError,
    ensure_epoch_ready,
    verify_binding_token,
)
from ..services.mcp.local_stage_client import forward_stage_selection
from ..services.mcp.service import (
    ResourceError,
    execute_bound_tool,
    get_course_due,
    get_course_mistakes,
    get_course_plan,
    get_node_concepts,
    get_node_context,
    get_node_exercises,
    get_node_flashcards,
    get_node_materials,
    get_node_notes,
    get_node_overview,
    get_node_quizzes,
    list_courses,
)
from ..services.mcp.stage_flag import stage_flag_live_enabled
from ..services.mcp.tool_registry import (
    GET_COURSE_DUE_DESC,
    GET_COURSE_MISTAKES_DESC,
    GET_COURSE_PLAN_DESC,
    GET_NODE_CONCEPTS_DESC,
    GET_NODE_CONTEXT_DESC,
    GET_NODE_EXERCISES_DESC,
    GET_NODE_FLASHCARDS_DESC,
    GET_NODE_MATERIALS_DESC,
    GET_NODE_NOTES_DESC,
    GET_NODE_OVERVIEW_DESC,
    GET_NODE_QUIZZES_DESC,
    GET_PROPOSAL_DESC,
    LIST_COURSES_DESC,
    MCP_INSTRUCTIONS,
    MCP_SERVER_NAME,
    PROPOSE_CARD_DESC,
    PROPOSE_NOTE_DESC,
    STAGE_SELECTION_DESC,
    STAGE_TOOL_NAME,
    STUDY_READ_TOOL_SPECS,
    STUDY_TOOL_SPECS,
    TOOL_SPEC_BY_KEYWORD,
    tool_parameters,
)

# Back-compat names for internal chat callers/tests: these are aliases to the
# service functions, which require an explicit profile_id (never a fallback).
_list_courses = list_courses
_get_node_overview = get_node_overview
_get_node_materials = get_node_materials
_get_node_concepts = get_node_concepts
_get_node_exercises = get_node_exercises
_get_node_quizzes = get_node_quizzes
_get_node_notes = get_node_notes
_get_node_flashcards = get_node_flashcards
_get_course_mistakes = get_course_mistakes
_get_course_plan = get_course_plan
_get_course_due = get_course_due
_get_node_context = get_node_context

_CALLABLES = {
    "list_courses": list_courses,
    "get_node_overview": get_node_overview,
    "get_node_materials": get_node_materials,
    "get_node_concepts": get_node_concepts,
    "get_node_exercises": get_node_exercises,
    "get_node_quizzes": get_node_quizzes,
    "get_node_notes": get_node_notes,
    "get_node_flashcards": get_node_flashcards,
    "get_course_mistakes": get_course_mistakes,
    "get_course_plan": get_course_plan,
    "get_course_due": get_course_due,
    "get_node_context": get_node_context,
}

DESCRIPTION_BY_NAME = {
    "list_courses": LIST_COURSES_DESC,
    "get_node_overview": GET_NODE_OVERVIEW_DESC,
    "get_node_materials": GET_NODE_MATERIALS_DESC,
    "get_node_concepts": GET_NODE_CONCEPTS_DESC,
    "get_node_exercises": GET_NODE_EXERCISES_DESC,
    "get_node_quizzes": GET_NODE_QUIZZES_DESC,
    "get_node_notes": GET_NODE_NOTES_DESC,
    "get_node_flashcards": GET_NODE_FLASHCARDS_DESC,
    "get_course_mistakes": GET_COURSE_MISTAKES_DESC,
    "get_course_plan": GET_COURSE_PLAN_DESC,
    "get_course_due": GET_COURSE_DUE_DESC,
    "get_node_context": GET_NODE_CONTEXT_DESC,
    "study_propose_note": PROPOSE_NOTE_DESC,
    "study_propose_card": PROPOSE_CARD_DESC,
    "study_get_proposal": GET_PROPOSAL_DESC,
    "study_stage_selection": STAGE_SELECTION_DESC,
}


def _resource_tool_entry(spec: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "keyword": spec.keyword,
        "name": spec.name,
        "description": spec.description,
        "arg": spec.argument,
        "call": _CALLABLES[spec.name],
    }
    if spec.defaults:
        entry["kwargs"] = dict(spec.defaults)
    return entry


# Chat-callable resource tools (curated subset, read-only allowlist). The
# MCP-only get_node_context remains in the MCP allowlist but not the chat
# tool catalog (chat reaches the same resolver through its own paths).
CHAT_RESOURCE_TOOL_NAMES = frozenset(
    spec.name for spec in STUDY_READ_TOOL_SPECS if spec.name != "get_node_context"
)
RESOURCE_TOOLS: list[dict[str, Any]] = [
    _resource_tool_entry(spec)
    for spec in STUDY_READ_TOOL_SPECS
    if spec.name in CHAT_RESOURCE_TOOL_NAMES
]

RESOURCE_TOOL_BY_KEYWORD = {
    tool["keyword"]: tool for tool in RESOURCE_TOOLS if tool["keyword"] is not None
}


def _visible_resource_tools(
    bound_tool_keys: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    if bound_tool_keys is None:
        return list(RESOURCE_TOOLS)
    return [tool for tool in RESOURCE_TOOLS if tool["keyword"] in bound_tool_keys]


def resource_native_schemas(
    bound_tool_keys: frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for tool in _visible_resource_tools(bound_tool_keys):
        if tool["arg"] == "node":
            parameters: dict[str, Any] = {
                "type": "object",
                "properties": {
                    "node": {
                        "type": "string",
                        "description": "A node handle (T#) from the "
                        "referenceable-items manifest, or 'here' for the "
                        "current node",
                    }
                },
                "required": ["node"],
                "additionalProperties": False,
            }
        else:
            parameters = {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            }
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": tool["keyword"],
                    "description": tool["description"],
                    "parameters": parameters,
                },
            }
        )
    return schemas


def build_resource_tool_doc(
    bound_tool_keys: frozenset[str] | None = None,
) -> str:
    sections = [
        "You may also browse the learner's data with these read-only tools. "
        "Emit EXACTLY one tool line, nothing else:"
    ]
    for tool in _visible_resource_tools(bound_tool_keys):
        keyword = tool["keyword"]
        body = f"{keyword} <node>" if tool["arg"] == "node" else keyword
        lines = [body, f"  {tool['description'].splitlines()[0]}"]
        if tool["arg"] == "node":
            lines.append(
                "    <node>: a node handle (T#) from the referenceable-items "
                "manifest, or 'here' for the current node"
            )
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def _child_stage_enabled(session_factory: sessionmaker[Session]) -> bool:
    try:
        with session_factory() as session:
            return stage_flag_live_enabled(session)
    except Exception:
        return False


def create_resource_server(
    session_factory: sessionmaker[Session],
    binding_token: str,
    *,
    data_dir: Path | None = None,
) -> MCPServer:
    """Build the stdio MCPServer exposing the read/propose/stage allowlists.

    The subject/profile comes only from the verified binding token; no tool
    accepts a profile/user/tenant argument. ``study_stage_selection`` is
    exposed only while the DB flag row is enabled at child startup and is
    forwarded to the running Study app over the authenticated local IPC route.
    """
    if not isinstance(binding_token, str) or not binding_token:
        raise ValueError("binding_token is required")
    server = MCPServer(name=MCP_SERVER_NAME, instructions=MCP_INSTRUCTIONS)
    stage_enabled = _child_stage_enabled(session_factory)

    def run(tool_name: str, args: dict[str, Any]) -> Any:
        return execute_bound_tool(session_factory, binding_token, tool_name, args)

    def forward_stage(arguments: dict[str, Any]) -> Any:
        if not _child_stage_enabled(session_factory):
            return {"error": "forbidden_scope"}
        if data_dir is not None:
            resolved_data_dir = data_dir
        else:
            from ..core.config import get_settings

            resolved_data_dir = get_settings().data_dir
        return forward_stage_selection(
            binding_token,
            arguments,
            data_dir=resolved_data_dir,
        )

    @server.tool(name="list_courses", description=LIST_COURSES_DESC)
    def list_courses_tool() -> Any:
        return run("list_courses", {})

    @server.tool(name="get_node_overview", description=GET_NODE_OVERVIEW_DESC)
    def get_node_overview_tool(node_id: str) -> Any:
        return run("get_node_overview", {"node_id": node_id})

    @server.tool(name="get_node_materials", description=GET_NODE_MATERIALS_DESC)
    def get_node_materials_tool(node_id: str, include_children: bool = True) -> Any:
        return run(
            "get_node_materials",
            {"node_id": node_id, "include_children": include_children},
        )

    @server.tool(name="get_node_concepts", description=GET_NODE_CONCEPTS_DESC)
    def get_node_concepts_tool(node_id: str) -> Any:
        return run("get_node_concepts", {"node_id": node_id})

    @server.tool(name="get_node_exercises", description=GET_NODE_EXERCISES_DESC)
    def get_node_exercises_tool(node_id: str, include_children: bool = True) -> Any:
        return run(
            "get_node_exercises",
            {"node_id": node_id, "include_children": include_children},
        )

    @server.tool(name="get_node_quizzes", description=GET_NODE_QUIZZES_DESC)
    def get_node_quizzes_tool(node_id: str, include_children: bool = True) -> Any:
        return run(
            "get_node_quizzes",
            {"node_id": node_id, "include_children": include_children},
        )

    @server.tool(name="get_node_notes", description=GET_NODE_NOTES_DESC)
    def get_node_notes_tool(node_id: str, include_children: bool = True) -> Any:
        return run(
            "get_node_notes",
            {"node_id": node_id, "include_children": include_children},
        )

    @server.tool(name="get_node_flashcards", description=GET_NODE_FLASHCARDS_DESC)
    def get_node_flashcards_tool(node_id: str, include_children: bool = True) -> Any:
        return run(
            "get_node_flashcards",
            {"node_id": node_id, "include_children": include_children},
        )

    @server.tool(name="get_course_mistakes", description=GET_COURSE_MISTAKES_DESC)
    def get_course_mistakes_tool(course_id: str) -> Any:
        return run("get_course_mistakes", {"course_id": course_id})

    @server.tool(name="get_course_plan", description=GET_COURSE_PLAN_DESC)
    def get_course_plan_tool(course_id: str) -> Any:
        return run("get_course_plan", {"course_id": course_id})

    @server.tool(name="get_course_due", description=GET_COURSE_DUE_DESC)
    def get_course_due_tool(course_id: str) -> Any:
        return run("get_course_due", {"course_id": course_id})

    @server.tool(name="get_node_context", description=GET_NODE_CONTEXT_DESC)
    def get_node_context_tool(
        node_id: str,
        scope: str = "subtree",
        query: str | None = None,
        max_chunks: int = 12,
    ) -> Any:
        return run(
            "get_node_context",
            {
                "node_id": node_id,
                "scope": scope,
                "query": query,
                "max_chunks": max_chunks,
            },
        )

    @server.tool(name="study_propose_note", description=PROPOSE_NOTE_DESC)
    def study_propose_note_tool(
        course_id: str,
        title: str,
        evidence_ids: list[str],
        client_operation_id: str,
        body_md: str = "",
        node_id: str | None = None,
        tags: list[str] | None = None,
    ) -> Any:
        args: dict[str, Any] = {
            "course_id": course_id,
            "title": title,
            "body_md": body_md,
            "evidence_ids": evidence_ids,
            "client_operation_id": client_operation_id,
        }
        if node_id is not None:
            args["node_id"] = node_id
        if tags is not None:
            args["tags"] = tags
        return run("study_propose_note", args)

    @server.tool(name="study_propose_card", description=PROPOSE_CARD_DESC)
    def study_propose_card_tool(
        course_id: str,
        kind: str,
        front_md: str,
        back_md: str,
        evidence_ids: list[str],
        client_operation_id: str,
        node_id: str | None = None,
    ) -> Any:
        args: dict[str, Any] = {
            "course_id": course_id,
            "kind": kind,
            "front_md": front_md,
            "back_md": back_md,
            "evidence_ids": evidence_ids,
            "client_operation_id": client_operation_id,
        }
        if node_id is not None:
            args["node_id"] = node_id
        return run("study_propose_card", args)

    @server.tool(name="study_get_proposal", description=GET_PROPOSAL_DESC)
    def study_get_proposal_tool(proposal_id: str) -> Any:
        return run("study_get_proposal", {"proposal_id": proposal_id})

    if stage_enabled:
        unset: Any = "\x00__study_stage_selection_unset__"

        @server.tool(name="study_stage_selection", description=STAGE_SELECTION_DESC)
        def study_stage_selection_tool(
            client_operation_id: str,
            approved_until: str,
            intent: str,
            selection: dict[str, Any],
            question: Any = unset,
            course_id: Any = unset,
            node_id: Any = unset,
        ) -> Any:
            arguments: dict[str, Any] = {
                "client_operation_id": client_operation_id,
                "approved_until": approved_until,
                "intent": intent,
                "selection": selection,
            }
            for key, value in (
                ("question", question),
                ("course_id", course_id),
                ("node_id", node_id),
            ):
                if value is not unset:
                    arguments[key] = value
            return forward_stage(arguments)

    # Bind the live tools/list JSON schema to the product capability registry
    # so MCP clients, the descriptor and the registry cannot drift.
    registered = server._tool_manager._tools
    expected_registered = {
        spec.name for spec in STUDY_TOOL_SPECS if spec.name != STAGE_TOOL_NAME or stage_enabled
    }
    if set(registered) != expected_registered:
        raise AssertionError("registered MCP tools do not match the Study tool allowlist")
    for spec in STUDY_TOOL_SPECS:
        if spec.name in registered:
            registered[spec.name].parameters = tool_parameters(spec)
    return server


def run_mcp_stdio() -> None:
    """Open the bound stdio server; fail closed before serving on bad epoch."""
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    from ..core.config import get_settings
    from ..storage.db import make_engine, make_session_factory

    settings = get_settings()
    if not settings.db_path.exists():
        raise SystemExit(f"no database at {settings.db_path} — start the app once before using MCP")
    engine = make_engine(settings.db_path)
    try:
        session_factory = make_session_factory(engine)
        try:
            ensure_epoch_ready(
                session_factory,
                data_dir=settings.data_dir,
                initialize_if_missing=True,
                manage_stage_flag=False,
            )
        except McpError as error:
            raise SystemExit(f"mcp unavailable: {error.code}") from error
        token = settings.mcp_binding_token or os.environ.get("SA_MCP_BINDING_TOKEN")
        if not token:
            raise SystemExit("mcp binding token required (SA_MCP_BINDING_TOKEN)")
        try:
            with session_factory() as session:
                verify_binding_token(session, token, required_scope=None)
        except McpError as error:
            raise SystemExit(f"mcp binding rejected: {error.code}") from error
        server = create_resource_server(session_factory, token, data_dir=settings.data_dir)
        server.run(transport="stdio")
    finally:
        engine.dispose()


__all__ = [
    "DESCRIPTION_BY_NAME",
    "MCP_INSTRUCTIONS",
    "MCP_SERVER_NAME",
    "RESOURCE_TOOLS",
    "RESOURCE_TOOL_BY_KEYWORD",
    "TOOL_SPEC_BY_KEYWORD",
    "ResourceError",
    "build_resource_tool_doc",
    "create_resource_server",
    "resource_native_schemas",
    "run_mcp_stdio",
]
