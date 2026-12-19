"""Explicit read-only Study MCP tool registry/allowlist (plan 258 T3.1).

Projection of the product capability registry (plan 243 H0): H0 publishes
exactly the read resources through the binding/service layer. No
stage/propose/write/approve/inference/budget tool is registered; excluded
mutation tools remain internal chat-only (or absent entirely).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from ...core.vocab import McpScope
from .capability_registry import (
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
    LIST_COURSES_DESC,
    CapabilityAudience,
    CapabilityRiskClass,
    capability_by_exposed_name,
    project_capabilities,
    published_tool_capabilities,
)

MCP_SERVER_NAME = "studyassistant"
MCP_INSTRUCTIONS = (
    "Read-only access to this learner's Study Assistant study resources via a "
    "verified local binding. Nodes form a per-course tree (root = the course "
    "itself, up to 4 levels); every node tool accepts a node_id and can roll up "
    "descendants via include_children. No write, stage, propose, approve, "
    "inference or budget tools exist by design."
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


STUDY_TOOL_SPECS: tuple[ToolSpec, ...] = tuple(
    ToolSpec(
        keyword=str(entry.keyword),
        name=str(entry.exposed_name),
        description=entry.description,
        argument=entry.argument_kind,
        scope=str(entry.required_scope),
        call_name=str(entry.call_name),
        defaults=entry.defaults,
    )
    for entry in published_tool_capabilities()
    if entry.risk_class == CapabilityRiskClass.READ and entry.required_scope == McpScope.READ.value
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
    harness_projection = project_capabilities(CapabilityAudience.HARNESS)
    assert {entry.exposed_name for entry in harness_projection if entry.exposed_name} == set(
        STUDY_TOOL_ALLOWLIST
    )
    for entry in harness_projection:
        if entry.risk_class == CapabilityRiskClass.INTERNAL:
            raise AssertionError(f"internal-only capability published to harness: {entry.id}")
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
    entry = capability_by_exposed_name(spec.name)
    if entry is None:
        raise KeyError(spec.name)
    return copy.deepcopy(dict(entry.input_schema))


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
