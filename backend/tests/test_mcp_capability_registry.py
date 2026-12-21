"""Study product capability registry and audience projection (plan 243 H0)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

import anyio
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ai.mcp_resources import (
    RESOURCE_TOOL_BY_KEYWORD,
    RESOURCE_TOOLS,
    create_resource_server,
)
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
    assert {"QUIZ", "CALC", "READ"} <= internal_only
    assert {"PROPOSE_EDITS", "PROPOSE_GENERATIONS"}.isdisjoint(internal_only)
    assert "PROPOSE_EDITS" not in {
        entry.exposed_name for entry in STUDY_CAPABILITY_REGISTRY if entry.exposed_name
    }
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
        "study_propose_exercise",
        "study_propose_quiz",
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
        is_proposal = entry.exposed_name in {"study_propose_note", "study_propose_card"}
        is_get_proposal = entry.exposed_name == "study_get_proposal"
        is_stage = entry.exposed_name == "study_stage_selection"
        if is_proposal:
            assert entry.risk_class == CapabilityRiskClass.PROPOSE
            assert entry.required_scope == McpScope.PROPOSE.value
            assert entry.approval.value == "hitl_card"
        elif is_get_proposal:
            assert entry.risk_class == CapabilityRiskClass.READ
            assert entry.required_scope == McpScope.PROPOSE.value
            assert entry.approval.value == "none"
        elif is_stage:
            assert entry.risk_class == CapabilityRiskClass.STAGE
            assert entry.required_scope == McpScope.STAGE.value
            assert entry.approval.value == "none"
        else:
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
        assert descriptor["read_only"] is (entry.risk_class == CapabilityRiskClass.READ)
        assert descriptor["input_schema"] == _plain(entry.input_schema)

    for entry in published:
        key = entry.keyword
        if key is None or key not in RESOURCE_TOOL_BY_KEYWORD:
            continue
        tool = RESOURCE_TOOL_BY_KEYWORD[key]
        assert tool["name"] == entry.exposed_name
        assert tool["description"] == entry.description
        assert tool["call"] is not None
    assert {tool["name"] for tool in RESOURCE_TOOLS} == {
        entry.exposed_name for entry in published if entry.required_scope == McpScope.READ.value
    } - {"get_node_context"}


@pytest.mark.parametrize(
    "audience",
    [CapabilityAudience.DESKTOP, CapabilityAudience.HARNESS],
)
def test_validate_registry_rejects_internal_risk_published_resource(
    monkeypatch: pytest.MonkeyPatch,
    audience: CapabilityAudience,
) -> None:
    bad = CapabilityDefinition(
        id="study.synthetic_internal_resource",
        kind=CapabilityKind.RESOURCE,
        title="synthetic internal resource",
        description="not published",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        audiences=frozenset({CapabilityAudience.INTERNAL, audience}),
        risk_class=CapabilityRiskClass.INTERNAL,
    )
    monkeypatch.setattr(
        "app.services.mcp.capability_registry.STUDY_CAPABILITY_REGISTRY",
        (*STUDY_CAPABILITY_REGISTRY, bad),
    )
    with pytest.raises(AssertionError, match="internal-risk capability"):
        validate_registry()


def test_live_mcp_server_schemas_match_registry() -> None:
    engine = create_engine("sqlite://")
    factory = sessionmaker(bind=engine)
    server = create_resource_server(factory, "dummy-token")
    try:
        tools = {tool.name: tool for tool in anyio.run(server.list_tools)}
    finally:
        engine.dispose()
    published = {entry.exposed_name: entry for entry in published_tool_capabilities()}
    expected_live = set(published) - {"study_stage_selection"}
    assert set(tools) == expected_live
    for name, entry in published.items():
        if name == "study_stage_selection":
            continue
        assert isinstance(name, str)
        assert tools[name].description == entry.description
        assert tools[name].input_schema == _plain(entry.input_schema)
    context_schema = tools["get_node_context"].input_schema
    assert "include_children" not in context_schema["properties"]
    assert context_schema["properties"]["scope"]["enum"] == ["subtree", "node", "course"]
    assert context_schema["properties"]["query"] == {"type": "string", "maxLength": 500}
    assert context_schema["properties"]["max_chunks"]["default"] == 12


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return copy.deepcopy(value)
