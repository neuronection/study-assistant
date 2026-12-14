"""Persona tool intersection, locks and binder filtering (plan 87b T2)."""

from __future__ import annotations

from typing import Any

import pytest
from persona_helpers import full_runtime, full_tool_keys

from app.ai.chat_models import chat_native_schemas
from app.ai.personas import policy as persona_policy
from app.ai.tools import CHAT_TOOL_CATALOG
from app.domain.models import AiPersonaToolRule
from app.services.platform.personas import (
    PersonaError,
    ToolRegistryEntry,
    ToolRuntime,
    check_persona_tool_escalation,
    check_skill_activation,
    resolve_tool_policy,
    runtime_entitlement,
    tool_registry,
)


def _rule(tool_key: str, mode: str) -> AiPersonaToolRule:
    return AiPersonaToolRule(tool_key=tool_key, mode=mode)


def test_persona_with_no_rules_equals_full_chat_set() -> None:
    runtime = full_runtime()
    policy = resolve_tool_policy(runtime, [])
    assert policy.bound == runtime_entitlement(runtime)
    assert policy.bound == full_tool_keys()
    assert policy.dropped == ()


def test_persona_deny_narrows_and_allow_closes_the_set() -> None:
    runtime = full_runtime()
    denied = resolve_tool_policy(runtime, [_rule("CALC", "deny")])
    assert "CALC" not in denied.bound
    assert ("CALC", "persona_deny") in denied.dropped

    allowlisted = resolve_tool_policy(runtime, [_rule("READ", "allow")])
    assert allowlisted.bound == {"READ"}
    reasons = dict(allowlisted.dropped)
    assert reasons["CALC"] == "persona_allowlist_closed"


def test_allow_cannot_escalate_an_unavailable_tool() -> None:
    runtime = ToolRuntime(has_course=True, has_registry=True, quizme=False)
    policy = resolve_tool_policy(runtime, [_rule("SEARCH", "allow")])
    assert "SEARCH" not in policy.bound
    assert dict(policy.dropped)["SEARCH"] == "unavailable"


def test_stale_rule_warns_but_never_widens_or_breaks() -> None:
    runtime = full_runtime()
    policy = resolve_tool_policy(runtime, [_rule("REMOVED_TOOL", "allow")])
    assert policy.bound == full_tool_keys()
    assert any("unknown tool" in warning for warning in policy.warnings)


def _policy_registry(tool_key: str = "TOOL", *, risk: str = "read-only") -> list[dict[str, Any]]:
    return [
        {
            "tool_key": tool_key,
            "category": "retrieval",
            "available": True,
            "internal": False,
            "persona_selectable": True,
            "always_on": False,
            "requires_deferred": False,
            "default_enabled": True,
            "risk_class": risk,
        }
    ]


def test_locked_scope_rules_win_over_persona_intent() -> None:
    def resolve(scope_rules: list[dict[str, Any]], persona_mode: str) -> dict[str, Any]:
        return persona_policy.resolve(
            {
                "schema_version": 1,
                "kind": "tool-policy",
                "registry": _policy_registry(),
                "entitlement": {"granted": ["TOOL"]},
                "scope_policies": [
                    {
                        "scope": "system",
                        "allowlist_mode": "open",
                        "rules": scope_rules,
                    }
                ],
                "persona": {"tool_rules": [{"tool_key": "TOOL", "mode": persona_mode}]},
                "disabled_infrastructure": [],
                "deferred_tools": False,
            }
        )

    locked_deny = resolve([{"tool_key": "TOOL", "decision": "deny", "locked": True}], "allow")
    assert locked_deny["bound"] == []
    assert locked_deny["dropped"][0]["reason"] == "locked_deny"

    locked_allow = resolve([{"tool_key": "TOOL", "decision": "allow", "locked": True}], "deny")
    assert locked_allow["bound"] == []
    assert locked_allow["dropped"][0]["reason"] == "persona_deny"


def test_state_changing_grant_cannot_be_supplied_by_a_persona() -> None:
    result = persona_policy.resolve(
        {
            "schema_version": 1,
            "kind": "tool-policy",
            "registry": _policy_registry("WRITE_TOOL", risk="state-changing"),
            "entitlement": {"granted": []},
            "scope_policies": [],
            "persona": {"tool_rules": [{"tool_key": "WRITE_TOOL", "mode": "allow"}]},
            "disabled_infrastructure": [],
            "deferred_tools": False,
        }
    )
    assert result["bound"] == []
    assert result["dropped"][0]["reason"] == "grant_missing"


def test_save_rejects_unknown_and_infrastructure_tools() -> None:
    runtime = full_runtime()
    with pytest.raises(PersonaError) as unknown:
        check_persona_tool_escalation(["NOT_A_TOOL"], runtime)
    assert unknown.value.code == "tool_unavailable"
    for infra in ("ask_user", "load_skill", "tool_search"):
        with pytest.raises(PersonaError):
            check_persona_tool_escalation([infra], runtime)
    # A known but currently unconfigured tool is selectable (resolves off).
    check_persona_tool_escalation(["SEARCH"], ToolRuntime())


def test_save_rejects_infrastructure_or_non_selectable_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    infra = ToolRegistryEntry(
        tool_key="INFRA",
        category="agentic",
        requires=(),
        available=True,
        internal=False,
        persona_selectable=False,
        always_on=True,
    )
    monkeypatch.setattr(
        "app.services.platform.personas.tool_registry",
        lambda runtime: (*tool_registry(runtime), infra),
    )
    for key in ("INFRA", "NOPE"):
        with pytest.raises(PersonaError) as error:
            check_persona_tool_escalation([key], full_runtime())
        assert error.value.code == "tool_unavailable"


def test_native_binder_never_sees_a_hidden_tool() -> None:
    hidden = frozenset(full_tool_keys() - {"CALC", "QUIZ"})
    names = {schema["function"]["name"] for schema in chat_native_schemas(hidden)}
    assert "CALC" not in names
    assert "QUIZ" not in names
    assert "READ" in names
    assert "CALC" in {
        schema["function"]["name"] for schema in chat_native_schemas(full_tool_keys())
    }


def test_catalog_has_no_always_on_or_agentic_infrastructure_rows() -> None:
    entries = tool_registry(full_runtime())
    assert all(entry.always_on is False for entry in entries)
    keys = {entry.tool_key for entry in entries}
    assert keys.isdisjoint({"ask_user", "load_skill", "tool_search", "delegate_task"})
    assert len(keys) == len(CHAT_TOOL_CATALOG) + 11 + 1


def test_skill_activation_supports_always_manual_and_off() -> None:
    check_skill_activation("always")
    check_skill_activation("manual")
    check_skill_activation("off")
    for value in ("available",):
        with pytest.raises(PersonaError) as error:
            check_skill_activation(value)
        assert error.value.code == "activation_unsupported"
    for value in ("manual", "off"):
        with pytest.raises(PersonaError) as protected:
            check_skill_activation(value, task_skill=True)
        assert protected.value.code == "task_skill_protected"
