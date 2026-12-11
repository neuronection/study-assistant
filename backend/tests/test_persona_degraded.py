"""Degraded prompt-line executor re-check (plan 87b §6.3)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.graphs.chat_turn import _execute_tools, _fresh_round_scope
from app.ai.tools import extract_tool_calls, run_tool_line
from app.domain.models import AuditEvent
from app.services.platform.personas import PERSONA_TOOL_DENIED_ACTION


def _state() -> Any:
    state = _fresh_round_scope()
    state["grounded_refs"] = []
    state["native_tools"] = False
    return state


def _deps(db_session: Session, *, bound: frozenset[str]) -> Any:
    return SimpleNamespace(
        prep=SimpleNamespace(
            registry=None,
            persona=SimpleNamespace(bound_tool_keys=bound),
        ),
        service=SimpleNamespace(_session=db_session),
        chat_session=SimpleNamespace(id="session-1", course_id=None, quizme=False),
        elapsed_ms=lambda: 0,
        stopped=lambda: False,
        emit=lambda event: None,
    )


def test_hidden_prompt_line_tool_is_typed_denied_and_audited(db_session: Session) -> None:
    deps = _deps(db_session, bound=frozenset({"READ"}))
    state = _state()
    updates = _execute_tools(deps, state, [("CALC", "2+2")], [], "math")
    log = updates["tool_log"]
    assert "error: tool not available in this persona" in log
    assert " -> 4" not in log
    assert updates["math_rounds"] == 0

    rows = list(
        db_session.scalars(
            select(AuditEvent).where(AuditEvent.action == PERSONA_TOOL_DENIED_ACTION)
        )
    )
    assert len(rows) == 1
    assert rows[0].resource == "session-1:CALC"
    assert rows[0].outcome == "tool_not_available"


def test_hidden_native_tool_is_denied_before_the_branch_runs(db_session: Session) -> None:
    deps = _deps(db_session, bound=frozenset({"CALC"}))
    # The fake service has no `_read_handle`; a leaked READ would raise.
    state = _state()
    updates = _execute_tools(deps, state, [("READ", "M1")], [], "read")
    assert "READ M1 -> error: tool not available in this persona" in updates["tool_log"]
    assert updates["reads"] == []


def test_run_tool_line_rechecks_the_frozen_set() -> None:
    assert run_tool_line("CALC", "2+2") == "4"
    assert (
        run_tool_line("CALC", "2+2", bound_tool_keys=frozenset({"READ"}))
        == "error: tool not available in this persona"
    )
    assert (
        run_tool_line("SYMPY", "diff x**2", bound_tool_keys=frozenset({"QUIZ"}))
        == "error: tool not available in this persona"
    )


def test_prompt_regex_still_parses_a_hidden_line() -> None:
    calls = extract_tool_calls("Let me compute.\nCALC 2+2\n")
    assert calls == [("CALC", "2+2")]
    # Parsing is not authorization: the frozen set still denies execution.
    assert run_tool_line(
        calls[0][0], calls[0][1], bound_tool_keys=frozenset()
    ).startswith("error: tool not available")


def test_denial_audit_carries_no_prompt_text(db_session: Session) -> None:
    deps = _deps(db_session, bound=frozenset({"READ"}))
    state = _state()
    _execute_tools(deps, state, [("CALC", "SECRET student prompt")], [], "math")
    row = db_session.scalars(
        select(AuditEvent).where(AuditEvent.action == PERSONA_TOOL_DENIED_ACTION)
    ).first()
    assert row is not None
    assert "SECRET" not in row.resource
    assert "SECRET" not in row.outcome
