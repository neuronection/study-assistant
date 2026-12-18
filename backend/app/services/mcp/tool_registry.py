"""Explicit read-only Study MCP tool registry/allowlist (plan 258 T3.1).

H0 exposes exactly the existing read resources through the binding/service
layer. No stage/propose/write/approve/inference/budget tool is registered;
excluded mutation tools remain internal chat-only (or absent entirely).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...core.vocab import McpScope

MCP_SERVER_NAME = "studyassistant"
MCP_INSTRUCTIONS = (
    "Read-only access to this learner's Study Assistant study resources via a "
    "verified local binding. Nodes form a per-course tree (root = the course "
    "itself, up to 4 levels); every node tool accepts a node_id and can roll up "
    "descendants via include_children. No write, stage, propose, approve, "
    "inference or budget tools exist by design."
)

LIST_COURSES_DESC = "List the learner's courses with their root node ids."
GET_NODE_OVERVIEW_DESC = (
    "One node of the course tree: breadcrumb, summary, objectives, "
    "children, and per-resource counts (direct vs with children)."
)
GET_NODE_MATERIALS_DESC = (
    "Materials assigned to a node (optionally incl. its descendants), "
    "with read status and allocation rationale."
)
GET_NODE_CONCEPTS_DESC = (
    "Knowledge-graph concepts covering a node's subtree "
    "(name, description, which nodes cover them)."
)
GET_NODE_EXERCISES_DESC = (
    "Multi-step exercises placed at a node (optionally incl. "
    "descendants) with difficulty and step counts."
)
GET_NODE_QUIZZES_DESC = (
    "Quizzes placed at a node (optionally incl. descendants) with question counts."
)
GET_NODE_NOTES_DESC = (
    "Study notes placed at a node (optionally incl. descendants) with tags and update times."
)
GET_NODE_FLASHCARDS_DESC = (
    "Flashcards placed at a node (optionally incl. descendants): total, "
    "due count, and up to 10 due card fronts. Never returns card backs."
)
GET_COURSE_MISTAKES_DESC = (
    "Recent wrong answers for the student's course: top error tags, the last "
    "few wrong answers (activity, question type, tags) and active system "
    "error patterns for the course type. Aggregates only."
)
GET_COURSE_PLAN_DESC = (
    "Study-plan summary for the student's course: exam date, days left, open "
    "plan items (oldest due first, overdue flagged), and the exam-readiness "
    "estimate with its honest not-enough-data state."
)
GET_COURSE_DUE_DESC = (
    "Due-flashcards overview for the student's course: total cards, due "
    "count, and up to 10 due card fronts. Never returns card backs."
)
GET_NODE_CONTEXT_DESC = (
    "Resolve the same study context the in-app AI sees for a node: materials with "
    "index-card summaries, attached notes, covered concepts, ancestor AI hints, "
    "and numbered source excerpts (hybrid retrieval when query is given). Use "
    "get_node_overview for a cheap summary first."
)

FORBIDDEN_TOOL_PREFIXES = ("write", "create", "delete", "update", "approve", "propose", "stage")
FORBIDDEN_TOOL_TOKENS = ("stage", "propose", "approve", "write", "infer", "budget")


@dataclass(frozen=True)
class ToolSpec:
    keyword: str
    name: str
    description: str
    argument: str | None  # "node" | "course" | None (chat line argument kind)
    scope: str
    call_name: str
    defaults: tuple[tuple[str, Any], ...] = ()


STUDY_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "COURSES", "list_courses", LIST_COURSES_DESC, None, McpScope.READ.value, "list_courses"
    ),
    ToolSpec(
        "NODE_OVERVIEW",
        "get_node_overview",
        GET_NODE_OVERVIEW_DESC,
        "node",
        McpScope.READ.value,
        "get_node_overview",
    ),
    ToolSpec(
        "NODE_MATERIALS",
        "get_node_materials",
        GET_NODE_MATERIALS_DESC,
        "node",
        McpScope.READ.value,
        "get_node_materials",
        (("include_children", False),),
    ),
    ToolSpec(
        "NODE_QUIZZES",
        "get_node_quizzes",
        GET_NODE_QUIZZES_DESC,
        "node",
        McpScope.READ.value,
        "get_node_quizzes",
    ),
    ToolSpec(
        "NODE_EXERCISES",
        "get_node_exercises",
        GET_NODE_EXERCISES_DESC,
        "node",
        McpScope.READ.value,
        "get_node_exercises",
    ),
    ToolSpec(
        "NODE_NOTES",
        "get_node_notes",
        GET_NODE_NOTES_DESC,
        "node",
        McpScope.READ.value,
        "get_node_notes",
    ),
    ToolSpec(
        "NODE_CONCEPTS",
        "get_node_concepts",
        GET_NODE_CONCEPTS_DESC,
        "node",
        McpScope.READ.value,
        "get_node_concepts",
    ),
    ToolSpec(
        "NODE_FLASHCARDS",
        "get_node_flashcards",
        GET_NODE_FLASHCARDS_DESC,
        "node",
        McpScope.READ.value,
        "get_node_flashcards",
    ),
    ToolSpec(
        "MISTAKES",
        "get_course_mistakes",
        GET_COURSE_MISTAKES_DESC,
        "course",
        McpScope.READ.value,
        "get_course_mistakes",
    ),
    ToolSpec(
        "PLAN",
        "get_course_plan",
        GET_COURSE_PLAN_DESC,
        "course",
        McpScope.READ.value,
        "get_course_plan",
    ),
    ToolSpec(
        "DUE",
        "get_course_due",
        GET_COURSE_DUE_DESC,
        "course",
        McpScope.READ.value,
        "get_course_due",
    ),
    ToolSpec(
        "NODE_CONTEXT",
        "get_node_context",
        GET_NODE_CONTEXT_DESC,
        "node",
        McpScope.READ.value,
        "get_node_context",
    ),
)

STUDY_TOOL_ALLOWLIST: frozenset[str] = frozenset(spec.name for spec in STUDY_TOOL_SPECS)
# Stable MCP descriptor/tools-list order (matches the pre-H0 stdio resources).
MCP_TOOL_DESCRIPTOR_ORDER: tuple[str, ...] = (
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
)
TOOL_SPEC_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in STUDY_TOOL_SPECS}
TOOL_SPEC_BY_KEYWORD: dict[str, ToolSpec] = {spec.keyword: spec for spec in STUDY_TOOL_SPECS}


def _assert_allowlist_closed() -> None:
    assert len(STUDY_TOOL_ALLOWLIST) == len(STUDY_TOOL_SPECS), "duplicate MCP tool name"
    for spec in STUDY_TOOL_SPECS:
        lowered = spec.name.lower()
        if lowered.startswith(FORBIDDEN_TOOL_PREFIXES):
            raise AssertionError(f"mutation tool leaked into Study MCP allowlist: {spec.name}")
        for token in FORBIDDEN_TOOL_TOKENS:
            if token in lowered:
                raise AssertionError(f"forbidden tool token in Study MCP allowlist: {spec.name}")
        if spec.scope != McpScope.READ.value:
            raise AssertionError(f"non-read H0 tool registered: {spec.name}")


_assert_allowlist_closed()


def tool_parameters(spec: ToolSpec) -> dict[str, Any]:
    if spec.name == "list_courses":
        return {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        }
    if spec.argument == "node":
        properties: dict[str, Any] = {
            "node_id": {"type": "string", "maxLength": 64},
        }
        if spec.name != "get_node_overview" and spec.name != "get_node_concepts":
            properties["include_children"] = {"type": "boolean", "default": True}
        if spec.name == "get_node_context":
            properties.update(
                {
                    "scope": {
                        "type": "string",
                        "enum": ["subtree", "node", "course"],
                        "default": "subtree",
                    },
                    "query": {"type": "string", "maxLength": 500},
                    "max_chunks": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 32,
                        "default": 12,
                    },
                }
            )
        return {
            "type": "object",
            "properties": properties,
            "required": ["node_id"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": {"course_id": {"type": "string", "maxLength": 64}},
        "required": ["course_id"],
        "additionalProperties": False,
    }


def tool_descriptors() -> list[dict[str, Any]]:
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "scope": spec.scope,
            "input_schema": tool_parameters(spec),
            "read_only": True,
        }
        for spec in (TOOL_SPEC_BY_NAME[name] for name in MCP_TOOL_DESCRIPTOR_ORDER)
    ]


def is_allowed_tool(name: str) -> bool:
    return name in STUDY_TOOL_ALLOWLIST


__all__ = [
    "FORBIDDEN_TOOL_PREFIXES",
    "FORBIDDEN_TOOL_TOKENS",
    "GET_COURSE_DUE_DESC",
    "GET_COURSE_MISTAKES_DESC",
    "GET_COURSE_PLAN_DESC",
    "GET_NODE_CONCEPTS_DESC",
    "GET_NODE_CONTEXT_DESC",
    "GET_NODE_EXERCISES_DESC",
    "GET_NODE_FLASHCARDS_DESC",
    "GET_NODE_MATERIALS_DESC",
    "GET_NODE_NOTES_DESC",
    "GET_NODE_OVERVIEW_DESC",
    "GET_NODE_QUIZZES_DESC",
    "LIST_COURSES_DESC",
    "MCP_INSTRUCTIONS",
    "MCP_SERVER_NAME",
    "STUDY_TOOL_ALLOWLIST",
    "STUDY_TOOL_SPECS",
    "TOOL_SPEC_BY_KEYWORD",
    "TOOL_SPEC_BY_NAME",
    "ToolSpec",
    "is_allowed_tool",
    "tool_descriptors",
    "tool_parameters",
]
