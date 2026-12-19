"""Study product capability registry and audience projection (plan 243 H0)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from app.ai.mcp_resources import RESOURCE_TOOL_BY_KEYWORD, RESOURCE_TOOLS
from app.core.vocab import McpScope
from app.services.mcp import tool_registry
from app.services.mcp.capability_registry import (
    DEFAULT_AUDIENCES,
    STUDY_CAPABILITY_REGISTRY,
    STUDY_INTERNAL_CAPABILITIES,
    STUDY_PUBLISHED_CAPABILITIES,
    CapabilityAudience,
    CapabilityDefinition,
    CapabilityKind,
    CapabilityRiskClass,
    capability_by_exposed_name,
    project_capabilities,
    published_tool_capabilities,
    validate_registry,
)


def test_default_audience_is_internal_only() -> None:
    assert frozenset({CapabilityAudience.INTERNAL}) == DEFAULT_AUDIENCES
    internal = CapabilityDefinition(
        id="study.synthetic_internal",
        kind=CapabilityKind.TOOL,
        title="synthetic internal tool",
        description="not published",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    )
    assert internal.audiences == DEFAULT_AUDIENCES
    assert internal.risk_class == CapabilityRiskClass.INTERNAL


def test_projection_hides_internal_only_and_shares_desktop_harness_catalog() -> None:
    validate_registry()
    harness_names = {
        entry.exposed_name for entry in project_capabilities(CapabilityAudience.HARNESS)
    }
    desktop_names = {
        entry.exposed_name for entry in project_capabilities(CapabilityAudience.DESKTOP)
    }
    assert harness_names == desktop_names == set(tool_registry.STUDY_TOOL_ALLOWLIST)

    internal = project_capabilities(CapabilityAudience.INTERNAL)
    internal_only = {entry.title for entry in STUDY_INTERNAL_CAPABILITIES}
    assert internal_only
    assert internal_only.isdisjoint(harness_names)
    assert internal_only.isdisjoint(desktop_names)
    assert len(internal) > len(harness_names)
    for entry in STUDY_INTERNAL_CAPABILITIES:
        assert entry.audiences == DEFAULT_AUDIENCES
        assert entry.exposed_name is None
        assert entry.risk_class == CapabilityRiskClass.INTERNAL
        assert entry not in project_capabilities(CapabilityAudience.HARNESS)
        assert entry not in project_capabilities(CapabilityAudience.DESKTOP)

    # Skills/personas and forbidden write/approve capabilities never appear in
    # any published projection.
    forbidden_names = {
        "run_skill",
        "ask_internal_assistant",
        "study_stage_selection",
        "study_propose_note",
        "study_propose_card",
        "approve_proposal",
        "write_note",
        "create_note",
        "run_inference",
        "spend_budget",
    }
    registry_names = {
        entry.exposed_name for entry in STUDY_CAPABILITY_REGISTRY if entry.exposed_name is not None
    }
    assert forbidden_names.isdisjoint(registry_names)
    assert forbidden_names.isdisjoint(harness_names)


def test_published_capabilities_match_mcp_and_chat_projections() -> None:
    published = published_tool_capabilities()
    assert published == STUDY_PUBLISHED_CAPABILITIES
    assert {entry.exposed_name for entry in published} == set(tool_registry.STUDY_TOOL_ALLOWLIST)

    for entry in published:
        assert entry.kind == CapabilityKind.TOOL
        assert entry.audiences == frozenset(
            {
                CapabilityAudience.INTERNAL,
                CapabilityAudience.DESKTOP,
                CapabilityAudience.HARNESS,
            }
        )
        assert entry.risk_class == CapabilityRiskClass.READ
        assert entry.required_scope == McpScope.READ.value
        assert entry.approval.value == "none"
        assert entry.version == 1
        assert entry.audit is True
        assert entry.exposed_name is not None
        assert capability_by_exposed_name(entry.exposed_name) is entry

        spec = tool_registry.TOOL_SPEC_BY_NAME[entry.exposed_name]
        assert spec.description == entry.description
        assert spec.scope == entry.required_scope
        assert _plain(tool_registry.tool_parameters(spec)) == _plain(entry.input_schema)

    descriptors = {row["name"]: row for row in tool_registry.tool_descriptors()}
    assert set(descriptors) == {entry.exposed_name for entry in published}
    for entry in published:
        assert entry.exposed_name is not None
        descriptor = descriptors[entry.exposed_name]
        assert descriptor["description"] == entry.description
        assert descriptor["scope"] == entry.required_scope
        assert descriptor["read_only"] is True
        assert descriptor["input_schema"] == _plain(entry.input_schema)

    for entry in published:
        key = entry.keyword
        if key is None or key not in RESOURCE_TOOL_BY_KEYWORD:
            continue
        tool = RESOURCE_TOOL_BY_KEYWORD[key]
        assert tool["name"] == entry.exposed_name
        assert tool["description"] == entry.description
        assert tool["call"] is not None
    assert {tool["name"] for tool in RESOURCE_TOOLS} == set(tool_registry.STUDY_TOOL_ALLOWLIST) - {
        "get_node_context"
    }


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return copy.deepcopy(value)
