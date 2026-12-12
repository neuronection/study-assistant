"""Restricted persona templates, allowlist intersection and engine assignment."""

from __future__ import annotations

from typing import Any

import pytest

from app.services.platform.personas import (
    PERSONA_VARIABLE_ALLOWLIST,
    PersonaError,
    PersonaSnapshot,
    assign_template_engine,
    effective_persona_variables,
    render_persona_overlay,
    validate_persona_save,
    validate_persona_variables_schema,
)

MALICIOUS = (
    "{{ cycler.__init__.__globals__.os.popen('id').read() }}",
    "{{ ''.__class__.__mro__ }}",
    "{% for x in y %}{{ x }}{% endfor %}",
    "{% include 'other.html' %}",
    "{{ env.SECRET }}",
    "{{ page.route }}",
    "{{ nope }}",
)


def _snapshot(
    *,
    prompt_template: str = "",
    variables_schema: dict[str, Any] | None = None,
    variable_snapshot: dict[str, Any] | None = None,
    fallback_template: str | None = None,
    template_engine: str = "restricted",
    language_notes: str = "",
) -> PersonaSnapshot:
    return PersonaSnapshot(
        enabled=True,
        persona_id="persona-1",
        version_id="version-1",
        version=1,
        scope="user",
        key="persona-1",
        name="Persona",
        description="",
        icon="sparkles",
        accent="neutral",
        status="published",
        locale="en",
        locale_id=None,
        prompt_template=prompt_template,
        template_engine=template_engine,
        variables_schema=variables_schema or {},
        language_notes=language_notes,
        response_language=None,
        content_hash="content-hash",
        bound_tool_keys=frozenset(),
        dropped_tools=(),
        warnings=(),
        tool_policy_hash="policy-hash",
        fallback_from=None,
        fallback_to=None,
        variable_snapshot=variable_snapshot or {},
        fallback_template=fallback_template,
    )


@pytest.mark.parametrize("template", MALICIOUS)
def test_malicious_templates_are_rejected_at_save(template: str) -> None:
    schema: dict[str, object] = {
        "user.display_name": {},
        "env.SECRET": {},
        "page.route": {},
        "nope": {},
    }
    with pytest.raises(PersonaError):
        validate_persona_save(template=template, variables_schema=schema)


def test_engine_is_server_assigned_and_never_client_selectable() -> None:
    assert assign_template_engine(None) == "restricted"
    assert assign_template_engine("restricted") == "restricted"
    assert assign_template_engine("jinja_sandboxed", seed=True) == "jinja_sandboxed"
    with pytest.raises(PersonaError) as error:
        assign_template_engine("jinja_sandboxed")
    assert error.value.code == "engine_not_assignable"
    with pytest.raises(PersonaError) as save_error:
        validate_persona_save(
            template="hi",
            variables_schema={},
            template_engine="jinja_sandboxed",
        )
    assert save_error.value.code == "engine_not_assignable"
    with pytest.raises(PersonaError) as unknown_engine:
        assign_template_engine("jinja")
    assert unknown_engine.value.code == "engine_invalid"


def test_allowlist_is_intersected_with_code_allowlist() -> None:
    assert "conversation.title" not in PERSONA_VARIABLE_ALLOWLIST
    assert "page.route" not in PERSONA_VARIABLE_ALLOWLIST
    assert "env.SECRET" not in PERSONA_VARIABLE_ALLOWLIST
    assert effective_persona_variables(
        {
            "user.display_name": {},
            "page.route": {},
            "env.SECRET": {},
        }
    ) == {"user.display_name"}
    cases: tuple[dict[str, object], ...] = (
        {"page.route": {}},
        {"env.SECRET": {}},
        {"conversation.title": {}},
    )
    for raw in cases:
        schema = raw
        with pytest.raises(PersonaError) as error:
            validate_persona_variables_schema(schema)
        assert error.value.code == "unknown_variable"

    snapshot = _snapshot(
        prompt_template="{{page.route}}",
        variables_schema={"page.route": {}},
    )
    rendered = render_persona_overlay(snapshot, context={"page": {"route": "/courses/secret"}})
    assert rendered.text == ""
    assert rendered.used_fallback is True
    assert "secret" not in rendered.text


def test_unknown_variable_is_rejected_at_save_not_only_render() -> None:
    with pytest.raises(PersonaError) as error:
        validate_persona_save(
            template="Hello {{user.display_name}}",
            variables_schema={},
        )
    assert error.value.code == "unknown_variable"

    engine, schema = validate_persona_save(
        template="Hello {{user.display_name}}",
        variables_schema={"user.display_name": {}},
    )
    assert engine == "restricted"
    assert schema == {"user.display_name": {}}


def test_template_and_substitution_caps_are_enforced_at_save() -> None:
    # 4097 two-byte characters = 8194 bytes, over the 8 KiB byte cap.
    with pytest.raises(PersonaError) as large:
        validate_persona_save(template="é" * 4097, variables_schema={})
    assert large.value.code == "template_too_large"

    with pytest.raises(PersonaError) as substitutions:
        validate_persona_save(
            template="{{now}} " * 101,
            variables_schema={"now": {}},
        )
    assert substitutions.value.code == "too_many_substitutions"


def test_rendered_output_is_bounded_before_substitution() -> None:
    snapshot = _snapshot(
        prompt_template="{{now}}",
        variables_schema={"now": {}},
        variable_snapshot={"now": "x" * 5_000_000},
    )
    rendered = render_persona_overlay(snapshot)
    assert rendered.text
    assert len(rendered.text.encode("utf-8")) <= 16 * 1024


def test_language_notes_are_an_appended_hint() -> None:
    snapshot = _snapshot(
        prompt_template="Overlay",
        variables_schema={},
        language_notes="Reply in Greek when the learner writes Greek.",
    )
    rendered = render_persona_overlay(snapshot)
    assert rendered.text.startswith("Overlay")
    assert "Reply in Greek" in rendered.text
