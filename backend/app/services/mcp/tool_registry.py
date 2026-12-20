"""Explicit Study MCP tool registry/allowlist (plan 258 T3.1, plan 243 H1A).

Projection of the product capability registry: H1A publishes the existing
read resources plus the three Class-B proposal tools (note/card proposals and
their status read). No stage/write/approve/inference/budget tool is
registered; approval is always native in Study.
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
    GET_PROPOSAL_DESC,
    LIST_COURSES_DESC,
    PROPOSE_CARD_DESC,
    PROPOSE_NOTE_DESC,
    STAGE_SELECTION_DESC,
    CapabilityAudience,
    CapabilityRiskClass,
    capability_by_exposed_name,
    project_capabilities,
    published_tool_capabilities,
)

MCP_SERVER_NAME = "studyassistant"
MCP_INSTRUCTIONS = (
    "Scoped access to this learner's Study Assistant study resources via a "
    "verified local binding. Nodes form a per-course tree (root = the course "
    "itself, up to 4 levels); every node tool accepts a node_id and can roll up "
    "descendants via include_children. Proposal tools never write study content: "
    "study_propose_note and study_propose_card create pending proposals with "
    "evidence references that the learner approves natively in Study, and "
    "study_get_proposal reports their status. study_stage_selection (when stage "
    "is enabled) creates a bounded staged-selection receipt only — no model call, "
    "no note/card/evidence write and no course-content read; the learner claims "
    "or discards it natively in Study within 10 minutes. No direct write, "
    "approve, inference or budget tool exists by design."
)

FORBIDDEN_TOOL_PREFIXES = ("write", "create", "delete", "update", "approve", "stage")
FORBIDDEN_TOOL_TOKENS = ("stage", "approve", "write", "infer", "budget")

PROPOSE_TOOL_NAME_SET = frozenset(
    {"study_propose_note", "study_propose_card", "study_get_proposal"}
)
STAGE_TOOL_NAME = "study_stage_selection"
STAGE_TOOL_NAME_SET = frozenset({STAGE_TOOL_NAME})
PROPOSE_TOOL_ORDER: tuple[str, ...] = (
    "study_propose_note",
    "study_propose_card",
    "study_get_proposal",
)
STAGE_TOOL_ORDER: tuple[str, ...] = (STAGE_TOOL_NAME,)
READ_TOOL_ORDER: tuple[str, ...] = (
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


@dataclass(frozen=True)
class ToolSpec:
    keyword: str | None
    name: str
    description: str
    argument: str | None  # "node" | "course" | None (chat line argument kind)
    scope: str
    call_name: str
    defaults: tuple[tuple[str, Any], ...] = ()
    read_only: bool = True
    risk_class: str = CapabilityRiskClass.READ.value


def _spec_from_capability(entry: Any) -> ToolSpec:
    return ToolSpec(
        keyword=str(entry.keyword) if entry.keyword is not None else None,
        name=str(entry.exposed_name),
        description=entry.description,
        argument=entry.argument_kind,
        scope=str(entry.required_scope),
        call_name=str(entry.call_name),
        defaults=entry.defaults,
        read_only=entry.risk_class == CapabilityRiskClass.READ,
        risk_class=str(entry.risk_class.value),
    )


STUDY_TOOL_SPECS: tuple[ToolSpec, ...] = tuple(
    _spec_from_capability(entry)
    for entry in published_tool_capabilities()
    if entry.required_scope in {McpScope.READ.value, McpScope.PROPOSE.value, McpScope.STAGE.value}
)
STUDY_READ_TOOL_SPECS: tuple[ToolSpec, ...] = tuple(
    spec for spec in STUDY_TOOL_SPECS if spec.scope == McpScope.READ.value
)
STUDY_PROPOSE_TOOL_SPECS: tuple[ToolSpec, ...] = tuple(
    spec for spec in STUDY_TOOL_SPECS if spec.scope == McpScope.PROPOSE.value
)
STUDY_STAGE_TOOL_SPECS: tuple[ToolSpec, ...] = tuple(
    spec for spec in STUDY_TOOL_SPECS if spec.scope == McpScope.STAGE.value
)
STUDY_STAGE_TOOL_SPEC: ToolSpec | None = next(iter(STUDY_STAGE_TOOL_SPECS), None)

STUDY_TOOL_ALLOWLIST: frozenset[str] = frozenset(spec.name for spec in STUDY_TOOL_SPECS)
MCP_TOOL_DESCRIPTOR_ORDER: tuple[str, ...] = READ_TOOL_ORDER + PROPOSE_TOOL_ORDER + STAGE_TOOL_ORDER
TOOL_SPEC_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in STUDY_TOOL_SPECS}
TOOL_SPEC_BY_KEYWORD: dict[str, ToolSpec] = {
    spec.keyword: spec for spec in STUDY_TOOL_SPECS if spec.keyword is not None
}


def _assert_allowlist_closed() -> None:
    assert len(STUDY_TOOL_ALLOWLIST) == len(STUDY_TOOL_SPECS), "duplicate MCP tool name"
    harness_projection = project_capabilities(CapabilityAudience.HARNESS)
    desktop_projection = project_capabilities(CapabilityAudience.DESKTOP)
    harness_names = {entry.exposed_name for entry in harness_projection if entry.exposed_name}
    desktop_names = {entry.exposed_name for entry in desktop_projection if entry.exposed_name}
    assert harness_names == set(STUDY_TOOL_ALLOWLIST)
    assert desktop_names == set(STUDY_TOOL_ALLOWLIST)
    for entry in harness_projection:
        if entry.risk_class == CapabilityRiskClass.INTERNAL:
            raise AssertionError(f"internal-only capability published to harness: {entry.id}")
    if set(PROPOSE_TOOL_NAME_SET) - set(STUDY_TOOL_ALLOWLIST):
        raise AssertionError("proposal tool missing from Study MCP allowlist")
    if set(STAGE_TOOL_NAME_SET) - set(STUDY_TOOL_ALLOWLIST):
        raise AssertionError("stage tool missing from Study MCP allowlist")
    if set(READ_TOOL_ORDER) - set(STUDY_TOOL_ALLOWLIST):
        raise AssertionError("read tool missing from Study MCP allowlist")
    for spec in STUDY_TOOL_SPECS:
        lowered = spec.name.lower()
        if lowered.startswith(FORBIDDEN_TOOL_PREFIXES):
            raise AssertionError(f"mutation tool leaked into Study MCP allowlist: {spec.name}")
        for token in FORBIDDEN_TOOL_TOKENS:
            if token in lowered and not (token == "stage" and spec.name in STAGE_TOOL_NAME_SET):
                raise AssertionError(f"forbidden tool token in Study MCP allowlist: {spec.name}")
        if spec.scope not in {
            McpScope.READ.value,
            McpScope.PROPOSE.value,
            McpScope.STAGE.value,
        }:
            raise AssertionError(f"unexpected tool scope registered: {spec.name}")
        if spec.scope == McpScope.PROPOSE.value and spec.name not in PROPOSE_TOOL_NAME_SET:
            raise AssertionError(f"unexpected proposal tool registered: {spec.name}")
        if spec.scope == McpScope.STAGE.value and spec.name not in STAGE_TOOL_NAME_SET:
            raise AssertionError(f"unexpected stage tool registered: {spec.name}")
        if spec.scope == McpScope.READ.value and spec.name in PROPOSE_TOOL_NAME_SET:
            raise AssertionError(f"proposal tool registered with read scope: {spec.name}")
        if spec.scope != McpScope.STAGE.value and spec.name in STAGE_TOOL_NAME_SET:
            raise AssertionError(f"stage tool registered with wrong scope: {spec.name}")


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
            "read_only": spec.read_only,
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
    "GET_PROPOSAL_DESC",
    "LIST_COURSES_DESC",
    "MCP_INSTRUCTIONS",
    "MCP_SERVER_NAME",
    "MCP_TOOL_DESCRIPTOR_ORDER",
    "PROPOSE_CARD_DESC",
    "PROPOSE_NOTE_DESC",
    "PROPOSE_TOOL_NAME_SET",
    "PROPOSE_TOOL_ORDER",
    "READ_TOOL_ORDER",
    "STAGE_SELECTION_DESC",
    "STAGE_TOOL_NAME",
    "STAGE_TOOL_NAME_SET",
    "STAGE_TOOL_ORDER",
    "STUDY_PROPOSE_TOOL_SPECS",
    "STUDY_READ_TOOL_SPECS",
    "STUDY_STAGE_TOOL_SPEC",
    "STUDY_STAGE_TOOL_SPECS",
    "STUDY_TOOL_ALLOWLIST",
    "STUDY_TOOL_SPECS",
    "TOOL_SPEC_BY_KEYWORD",
    "TOOL_SPEC_BY_NAME",
    "ToolSpec",
    "is_allowed_tool",
    "tool_descriptors",
    "tool_parameters",
]
