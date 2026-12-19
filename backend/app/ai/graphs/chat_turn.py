"""Chat-turn graph (plan 10 Phase 5, ADR-0008; the only chat engine since
plan 72-A removed the earlier loop).

Implements the chat turn as a checkpointed StateGraph:

    retrieve → contract_guard → agent_round ⇄ (tool rounds) → validate_repair → finalize

A custom StateGraph instead of `create_agent`: the turn interleaves two tool
modes (native `.bind_tools()` plus the degraded prompt-line grammar), enforces
per-kind budgets (math 2 / READ 3 / STATE 3 / resource 5 per turn), emits
family flow events (`ai/flow_events.py`), and runs the deterministic contract
repair loop — none of which agent middleware can host (the plan-10 §5.2
decision point).

Nodes call the gateway only for model I/O; retrieval, tools, contracts, and
persistence are the plain `ChatService` methods
(`prepare_turn_context` / `prepare_turn_contract` / `finalize_turn`).
`flow_started`, `node_started`, and `tool_call` events are emitted from nodes
through the injected `Emitter` (turn-semantic payloads with no LangGraph
projection); token
deltas flow through the raw `astream(stream_mode=["updates", "messages"])`
messages mode and are mapped onto `delta` by `chat_turn_adapter`.

Fault tolerance is layered over the gateway's own retries: the graph retries
only raw transport leaks (`httpx.HTTPError`) — `ProviderError` has already
been retried inside the gateway — and each node carries a hang-guard timeout
well above the gateway's per-request limit. Node timeouts require async
nodes, so every node body runs via `asyncio.to_thread` (which also preserves
the callback context that feeds the `messages` stream).
"""

import asyncio
import json
import re
import threading
import time
from collections.abc import Callable
from typing import Any, cast
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import structlog
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, TimeoutPolicy
from typing_extensions import TypedDict

from ...domain.models import ChatMessage, ChatSession
from ...services.platform.chat.service import (
    CHAT_TASK,
    MAX_DISCOVER_ROUNDS,
    MAX_FETCH_ROUNDS,
    MAX_FIND_ROUNDS,
    MAX_QUIZ_ROUNDS,
    MAX_READ_ROUNDS,
    MAX_REPAIR_ROUNDS,
    MAX_RESOURCE_ROUNDS,
    MAX_SEARCH_ROUNDS,
    MAX_STATE_ROUNDS,
    MAX_TOOL_ROUNDS,
    STOP_MESSAGE,
    ChatService,
    Emitter,
    TurnPrep,
)
from ...services.platform.personas import prompt_hash, record_persona_tool_denial
from ..chat_models import degrade_native_tools
from ..contracts.contracts import ValidationResult, validate
from ..flow_events_chat import flow_started_event, node_started_event, tool_call_event
from ..gateway import (
    LLMGateway,
    Message,
    ProviderError,
    ResolvedModel,
    is_tool_unsupported_error,
    owner_kwargs,
)
from ..language import apply_language
from ..mcp_resources import RESOURCE_TOOL_BY_KEYWORD
from ..tools import extract_tool_calls, run_tool_line, strip_tool_lines

logger = structlog.get_logger(__name__)

MAX_ROUND_BUDGET = MAX_TOOL_ROUNDS + MAX_READ_ROUNDS + 1
NODE_RUN_TIMEOUT_SEC = 600

DEGRADED = "@degraded"

_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")


def flatten_prompt(messages: list[Message]) -> str:
    return "\n".join(f"{message.role}: {message.content}" for message in messages)


def _native_call_args(name: str, arguments: dict[str, Any]) -> str:
    if name == "SYMPY":
        return f"{arguments.get('action', '')} {arguments.get('expression', '')}".strip()
    if name in ("CALC", "PLOT"):
        return str(arguments.get("expression", ""))
    if name == "READ":
        return str(arguments.get("handle", ""))
    if name == "STATE":
        return str(arguments.get("widget_id", ""))
    if name == "SEARCH":
        return str(arguments.get("query", ""))
    if name == "FETCH":
        return str(arguments.get("url", ""))
    if name in RESOURCE_TOOL_BY_KEYWORD:
        return str(arguments.get("node", ""))
    return json.dumps(arguments, ensure_ascii=False)


def _tool_result_summary(kind: str, raw: str) -> str | None:
    if kind == "READ":
        return f"read {len(raw)} chars"
    if kind == "PLOT":
        return "chart data"
    if kind == "STATE":
        return None
    if kind in ("SEARCH", "DISCOVER"):
        urls = _URL_RE.findall(raw)
        domains = sorted({urlsplit(url).netloc for url in urls})
        if domains:
            return f"{len(urls)} results: {', '.join(domains[:4])}"
        return raw[:200]
    if kind == "FETCH":
        return f"fetched {len(raw)} chars"
    return raw[:500]


READISH_TOOLS = frozenset(
    {
        "READ",
        "STATE",
        "SEARCH",
        "FETCH",
        "FIND",
        "DISCOVER",
        "QUIZ",
        *RESOURCE_TOOL_BY_KEYWORD,
    }
)


class ChatTurnState(TypedDict, total=False):
    session_id: str
    attempt: int
    round_index: int
    run_id: str
    model_name: str | None
    prompt_snapshot: str
    tool_log: str
    native_tools: bool
    native_round: list[dict[str, Any]]
    math_rounds: int
    read_used: int
    state_used: int
    resource_used: int
    search_used: int
    discover_used: int
    fetch_used: int
    find_used: int
    quiz_used: int
    search_sources: list[str]
    reads: list[dict[str, Any]]
    grounded_refs: list[str]
    tool_calls_seen: list[dict[str, Any]]
    trace_rounds: list[dict[str, Any]]
    reasoning_parts: list[str]
    round_had_tools: bool
    repair_pending: bool
    degraded: bool
    stream_interruption: str | None
    output: str
    feedback_text: str
    validation_ok: bool
    final_tool_calls: list[dict[str, Any]]
    final_events: list[dict[str, Any]]
    message_id: str
    finalized: bool


class ChatTurnDeps:
    """Per-turn collaborators closed over by the node functions."""

    def __init__(
        self,
        service: ChatService,
        gateway: LLMGateway,
        emit: Emitter,
        stop: threading.Event | None,
        chat_session: ChatSession,
        user_message: ChatMessage,
        on_round_stream_end: Callable[[bool], None] | None = None,
        *,
        persona_override: str | None = None,
        persona_override_locale: str | None = None,
        persona_override_version: str | None = None,
        persona_override_snapshot: dict[str, Any] | None = None,
        resolved_provider_chain: list[ResolvedModel] | None = None,
    ) -> None:
        self.service = service
        self.gateway = gateway
        self.emit = emit
        self.stop = stop
        self.chat_session = chat_session
        self.user_message = user_message
        self.started = time.monotonic()
        self.prep: TurnPrep | None = None
        self.validation: ValidationResult | None = None
        self.on_round_stream_end = on_round_stream_end
        self.persona_override = persona_override
        self.persona_override_locale = persona_override_locale
        self.persona_override_version = persona_override_version
        self.persona_override_snapshot = persona_override_snapshot
        self.resolved_provider_chain = resolved_provider_chain
        from ..scope import owner_user_id_for_profile

        session_obj = getattr(service, "_session", None)
        self.owner_user_id = (
            owner_user_id_for_profile(session_obj, chat_session.profile_id)
            if session_obj is not None
            else None
        )

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def stopped(self) -> bool:
        return self.stop is not None and self.stop.is_set()


def _fresh_round_scope() -> dict[str, Any]:
    return {
        "round_index": 0,
        "tool_log": "",
        "native_round": [],
        "math_rounds": 0,
        "read_used": 0,
        "state_used": 0,
        "resource_used": 0,
        "search_used": 0,
        "discover_used": 0,
        "fetch_used": 0,
        "find_used": 0,
        "quiz_used": 0,
        "search_sources": [],
        "reads": [],
        "tool_calls_seen": [],
        "round_had_tools": False,
    }


def _retrieve(deps: ChatTurnDeps, _state: ChatTurnState) -> dict[str, Any]:
    prep = deps.service.prepare_turn_context(
        deps.chat_session,
        deps.user_message,
        persona_override=deps.persona_override,
        persona_override_locale=deps.persona_override_locale,
        persona_override_version=deps.persona_override_version,
        persona_override_snapshot=deps.persona_override_snapshot,
    )
    deps.prep = prep
    native_tools = False
    if prep.tools_enabled:
        if deps.resolved_provider_chain:
            try:
                from ..chat_models import use_native_tools

                native_tools = use_native_tools(deps.resolved_provider_chain[0])
            except Exception:
                native_tools = False
        else:
            native_tools = deps.service.native_tools_enabled(
                deps.chat_session.course_id,
                owner_user_id=deps.owner_user_id,
            )
    return {
        "session_id": deps.chat_session.id,
        "attempt": 0,
        "run_id": uuid4().hex,
        "model_name": None,
        "prompt_snapshot": "",
        "native_tools": native_tools,
        "reasoning_parts": [],
        "trace_rounds": [],
        "degraded": False,
        "stream_interruption": None,
        "output": "",
        "feedback_text": "",
        "validation_ok": False,
        "final_tool_calls": [],
        "final_events": [],
        "finalized": False,
        "grounded_refs": [],
        **_fresh_round_scope(),
    }


def _contract_guard(deps: ChatTurnDeps, _state: ChatTurnState) -> dict[str, Any]:
    assert deps.prep is not None
    deps.service.prepare_turn_contract(deps.chat_session, deps.prep)
    return {}


def _round_messages(deps: ChatTurnDeps, prep: TurnPrep, state: ChatTurnState) -> list[Message]:
    attempt = state["attempt"]
    feedback = state["feedback_text"] if attempt > 0 else None
    if state["native_tools"]:
        base = deps.service._build_messages(
            prep.history,
            deps.user_message,
            prep.sources_block,
            "",
            feedback,
            prep.system_base,
            guard_rule_text=prep.guard_rule_text,
            proposals_enabled=prep.proposals_enabled,
            dismissal_note=prep.dismissal_note,
            native_tools=True,
            chat_session=deps.chat_session,
            proposal_feedback=prep.proposal_feedback,
            bound_tool_keys=getattr(prep, "bound_tool_keys", None),
            evidence_present=prep.evidence_present,
            tools_enabled=prep.tools_enabled,
            question=prep.question,
        )
        native_round = [
            Message(
                role=entry["role"],
                content=entry["content"],
                tool_calls=tuple(entry.get("tool_calls") or ()),
                tool_call_id=entry.get("tool_call_id"),
            )
            for entry in state["native_round"]
        ]
        return [*base, *native_round]
    return deps.service._build_messages(
        prep.history,
        deps.user_message,
        prep.sources_block,
        state["tool_log"],
        feedback,
        prep.system_base,
        guard_rule_text=prep.guard_rule_text,
        proposals_enabled=prep.proposals_enabled,
        dismissal_note=prep.dismissal_note,
        chat_session=deps.chat_session,
        proposal_feedback=prep.proposal_feedback,
        bound_tool_keys=getattr(prep, "bound_tool_keys", None),
        evidence_present=prep.evidence_present,
        tools_enabled=prep.tools_enabled,
        question=prep.question,
    )


def _consume_stream(
    deps: ChatTurnDeps, state: ChatTurnState, messages: list[Message]
) -> tuple[list[str], list[dict[str, Any]], list[str], str | None]:
    buffer: list[str] = []
    native_raw: list[dict[str, Any]] = []
    reasoning: list[str] = []
    prep = deps.prep
    bound = getattr(prep, "bound_tool_keys", None) if prep is not None else None
    stream_kwargs: dict[str, Any] = {}
    if bound is not None:
        # Only pass the filter when a persona is resolved: non-persona gateways
        # (flag off and pre-persona tests) keep their exact call signature.
        stream_kwargs["bound_tool_keys"] = bound
    pinned_chain = deps.resolved_provider_chain
    supports_pinned = pinned_chain is not None and (
        type(deps.gateway).stream_events is LLMGateway.stream_events
        or type(deps.gateway).stream_events_with_chain is not LLMGateway.stream_events_with_chain
    )
    try:
        language = getattr(prep, "language", None) if prep is not None else None
        if pinned_chain is not None and supports_pinned and language is not None:
            stream = deps.gateway.stream_events_with_language_and_chain(
                CHAT_TASK,
                messages,
                language=language,
                resolved_chain=pinned_chain,
                course_id=deps.chat_session.course_id,
                **stream_kwargs,
                **owner_kwargs(
                    deps.gateway.stream_events_with_language_and_chain,
                    deps.owner_user_id,
                ),
            )
        elif pinned_chain is not None and supports_pinned:
            stream = deps.gateway.stream_events_with_chain(
                CHAT_TASK,
                messages,
                resolved_chain=pinned_chain,
                course_id=deps.chat_session.course_id,
                **stream_kwargs,
                **owner_kwargs(deps.gateway.stream_events_with_chain, deps.owner_user_id),
            )
        elif language is not None:
            stream = deps.gateway.stream_events_with_language(
                CHAT_TASK,
                messages,
                language=language,
                course_id=deps.chat_session.course_id,
                **stream_kwargs,
                **owner_kwargs(deps.gateway.stream_events_with_language, deps.owner_user_id),
            )
        else:
            stream = deps.gateway.stream_events(
                CHAT_TASK,
                messages,
                course_id=deps.chat_session.course_id,
                **stream_kwargs,
                **owner_kwargs(deps.gateway.stream_events, deps.owner_user_id),
            )
        for part in stream:
            if deps.stopped():
                return buffer, native_raw, reasoning, STOP_MESSAGE
            if part.kind == "tool_call":
                native_raw.append(json.loads(part.text))
            elif part.kind == "reasoning":
                reasoning.append(part.text)
            else:
                buffer.append(part.text)
    except ProviderError as error:
        if buffer:
            from ..providers.errors import sanitize_provider_error

            return buffer, native_raw, reasoning, sanitize_provider_error(error)[:200]
        if state["native_tools"] and is_tool_unsupported_error(error):
            if deps.resolved_provider_chain:
                degrade_native_tools(deps.resolved_provider_chain[0])
            else:
                degrade_native_tools(
                    deps.gateway.resolve(
                        CHAT_TASK,
                        deps.chat_session.course_id,
                        **owner_kwargs(deps.gateway.resolve, deps.owner_user_id),
                    )
                )
            return buffer, native_raw, reasoning, DEGRADED
        raise
    if deps.on_round_stream_end is not None:
        had_tools = (
            bool(native_raw) if state["native_tools"] else bool(extract_tool_calls("".join(buffer)))
        )
        deps.on_round_stream_end(had_tools)
    return buffer, native_raw, reasoning, None


def _tool_entry(
    deps: ChatTurnDeps,
    kind: str,
    argument: str,
    phase: str,
    tool_start_ms: int,
    content: str,
    result_summary: str | None,
    title: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "name": kind,
        "argument": argument,
        "phase": phase,
        "status": "done",
        "start_ms": tool_start_ms,
        "duration_ms": deps.elapsed_ms() - tool_start_ms,
    }
    if result_summary:
        entry["result"] = result_summary
    if title is not None:
        entry["title"] = title
    return entry


def _execute_tools(
    deps: ChatTurnDeps,
    state: ChatTurnState,
    tool_calls: list[tuple[str, str]],
    native_raw: list[dict[str, Any]],
    phase: str,
) -> dict[str, Any]:
    assert deps.prep is not None
    if not getattr(deps.prep, "tools_enabled", True):
        return {}
    registry = deps.prep.registry
    bound_tool_keys = getattr(deps.prep, "bound_tool_keys", None)
    if bound_tool_keys is None:
        persona = getattr(deps.prep, "persona", None)
        bound_tool_keys = getattr(persona, "bound_tool_keys", None)
    results: list[str] = []
    executed_math = False
    read_used = state["read_used"]
    state_used = state["state_used"]
    resource_used = state["resource_used"]
    reads = list(state["reads"])
    grounded_refs = list(state["grounded_refs"])
    tool_calls_seen = list(state["tool_calls_seen"])
    for kind, argument in tool_calls:
        tool_start_ms = deps.elapsed_ms()
        if bound_tool_keys is not None and kind not in bound_tool_keys:
            # Executor re-check (plan 87 §4.7): filtering the model-facing
            # surface is not authorization. A hidden kind is typed, not
            # executed, and audited with ids only.
            denial = "error: tool not available in this persona"
            results.append(f"{kind} {argument} -> {denial}".strip())
            record_persona_tool_denial(
                deps.service._session,
                session_id=deps.chat_session.id,
                tool_key=kind,
            )
            denied_entry = _tool_entry(
                deps,
                kind,
                argument,
                "denied",
                tool_start_ms,
                denial,
                "tool not available",
            )
            denied_entry["status"] = "error"
            tool_calls_seen.append(denied_entry)
            deps.emit(tool_call_event(denied_entry))
            continue
        tool_phase = (
            "reading" if kind in READISH_TOOLS else "plotting" if kind == "PLOT" else "computing"
        )
        deps.emit(node_started_event(tool_phase))
        if kind == "READ":
            if read_used >= MAX_READ_ROUNDS:
                results.append(
                    f"READ {argument} -> error: READ budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            read_used += 1
            content = deps.service._read_handle(argument, registry)
            results.append(f"READ {argument} -> {content}")
            entry = registry.get(argument)
            if entry is not None and not (
                content.startswith("error:") or content.startswith("note:")
            ):
                reads.append(
                    {
                        "ref": entry.ref,
                        "kind": entry.kind,
                        "id": entry.id,
                        "title": entry.title,
                        "course_id": entry.course_id,
                        "chars": len(content),
                    }
                )
                if entry.ref not in grounded_refs:
                    grounded_refs.append(entry.ref)
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "READ",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("READ", content),
                    title=entry.title if entry is not None else None,
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "STATE":
            if state_used >= MAX_STATE_ROUNDS:
                results.append(
                    f"STATE {argument} -> error: STATE budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            state_used += 1
            content = deps.service._read_widget_state(deps.chat_session, argument)
            results.append(f"STATE {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "STATE",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("STATE", content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind in RESOURCE_TOOL_BY_KEYWORD:
            if resource_used >= MAX_RESOURCE_ROUNDS:
                results.append(
                    f"{kind} {argument} -> error: resource tool budget "
                    "for this turn is spent; answer from what you already have"
                )
                continue
            resource_used += 1
            content = deps.service._run_resource_tool(kind, argument, deps.chat_session, registry)
            results.append(f"{kind} {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    kind,
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary(kind, content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "FIND":
            if state["find_used"] >= MAX_FIND_ROUNDS:
                results.append(
                    f"FIND {argument} -> error: FIND budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            state["find_used"] += 1
            content = deps.service._find_local(argument, deps.chat_session, registry)
            results.append(f"FIND {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "FIND",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("FIND", content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "SEARCH":
            if state["search_used"] >= MAX_SEARCH_ROUNDS:
                results.append(
                    f"SEARCH {argument} -> error: SEARCH budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            state["search_used"] += 1
            content, urls = deps.service._search_web(argument)
            sources = list(state["search_sources"])
            for url in urls:
                if url not in sources:
                    sources.append(url)
            state["search_sources"] = sources
            results.append(f"SEARCH {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "SEARCH",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("SEARCH", content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "DISCOVER":
            if state["discover_used"] >= MAX_DISCOVER_ROUNDS:
                results.append(
                    f"DISCOVER {argument} -> error: DISCOVER budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            state["discover_used"] += 1
            content, urls = deps.service._discover(argument, deps.chat_session)
            sources = list(state["search_sources"])
            for url in urls:
                if url not in sources:
                    sources.append(url)
            state["search_sources"] = sources
            results.append(f"DISCOVER {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "DISCOVER",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("DISCOVER", content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "FETCH":
            if state["fetch_used"] >= MAX_FETCH_ROUNDS:
                results.append(
                    f"FETCH {argument} -> error: FETCH budget for this "
                    "turn is spent; answer from what you already have"
                )
                continue
            state["fetch_used"] += 1
            content = deps.service._fetch_url(argument)
            if not content.startswith("error:") and argument not in state["search_sources"]:
                state["search_sources"].append(argument)
            results.append(f"FETCH {argument} -> {content}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    "FETCH",
                    argument,
                    phase,
                    tool_start_ms,
                    content,
                    _tool_result_summary("FETCH", content),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
        elif kind == "QUIZ":
            if state["quiz_used"] >= MAX_QUIZ_ROUNDS:
                results.append("QUIZ -> error: QUIZ budget for this turn is spent")
                continue
            state["quiz_used"] += 1
            result, quiz_entry = deps.service._handle_quiz_tool(
                deps.chat_session,
                argument,
                phase,
                tool_start_ms,
                deps.elapsed_ms() - tool_start_ms,
                deps.emit,
            )
            results.append(f"QUIZ -> {result}")
            tool_calls_seen.append(quiz_entry)
        else:
            if state["math_rounds"] >= MAX_TOOL_ROUNDS:
                results.append(
                    f"{kind} {argument} -> error: math tool budget for this turn is spent"
                )
                continue
            executed_math = True
            result = run_tool_line(kind, argument, bound_tool_keys=bound_tool_keys)
            results.append(f"{kind} {argument} -> {result}")
            tool_calls_seen.append(
                _tool_entry(
                    deps,
                    kind,
                    argument,
                    phase,
                    tool_start_ms,
                    result,
                    _tool_result_summary(kind, result),
                )
            )
            deps.emit(tool_call_event(tool_calls_seen[-1]))
    updates: dict[str, Any] = {
        "read_used": read_used,
        "state_used": state_used,
        "resource_used": resource_used,
        "search_used": state["search_used"],
        "discover_used": state["discover_used"],
        "fetch_used": state["fetch_used"],
        "quiz_used": state["quiz_used"],
        "search_sources": state["search_sources"],
        "reads": reads,
        "grounded_refs": grounded_refs,
        "tool_calls_seen": tool_calls_seen,
        "math_rounds": state["math_rounds"] + (1 if executed_math else 0),
    }
    if state["native_tools"]:
        native_round = list(state["native_round"])
        native_round.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": tuple(
                    {
                        "id": call.get("id"),
                        "name": call["name"],
                        "args": call.get("arguments") or {},
                    }
                    for call in native_raw
                ),
            }
        )
        for index, call in enumerate(native_raw):
            native_round.append(
                {
                    "role": "tool",
                    "content": results[index].partition(" -> ")[2],
                    "tool_call_id": call.get("id") or "",
                }
            )
        updates["native_round"] = native_round
    else:
        results_text = "\n".join(results)
        updates["tool_log"] = (
            f"{state['tool_log']}\n{results_text}" if state["tool_log"] else results_text
        )
    return updates


def _agent_round(deps: ChatTurnDeps, state: ChatTurnState) -> dict[str, Any]:
    prep = deps.prep
    assert prep is not None
    if state.get("degraded"):
        reset: dict[str, Any] = dict(state)
        reset.update(_fresh_round_scope())
        reset["native_tools"] = False
        reset["degraded"] = False
        state = cast(ChatTurnState, reset)
    if deps.stopped():
        return {"stream_interruption": STOP_MESSAGE}
    round_index = state["round_index"]
    attempt = state["attempt"]
    round_start_ms = deps.elapsed_ms()
    if round_index == 0:
        deps.emit(flow_started_event(state["run_id"]))
    round_phase = "repairing" if attempt > 0 else "thinking"
    deps.emit(node_started_event(round_phase))
    messages = _round_messages(deps, prep, state)
    if getattr(prep, "persona", None) is not None and getattr(prep, "prompt_hash", None) is None:
        effective = apply_language(
            messages, task=CHAT_TASK, language=getattr(prep, "language", None)
        )
        prep.prompt_hash = prompt_hash(effective)
    buffer, native_raw, reasoning, interruption = _consume_stream(deps, state, messages)
    trace_rounds = list(state["trace_rounds"])
    reasoning_parts = list(state["reasoning_parts"])
    reasoning_parts.extend(reasoning)
    if interruption == DEGRADED:
        return {
            "degraded": True,
            "reasoning_parts": reasoning_parts,
            "round_had_tools": True,
        }
    output = "".join(buffer)
    round_duration_ms = deps.elapsed_ms() - round_start_ms
    logger.info(
        "chat_turn_timing",
        session_id=deps.chat_session.id,
        phase=round_phase,
        duration_ms=round_duration_ms,
    )
    trace_rounds.append(
        {
            "index": len(trace_rounds),
            "streamed": True,
            "start_ms": round_start_ms,
            "duration_ms": round_duration_ms,
            "phase": round_phase,
        }
    )
    if deps.resolved_provider_chain:
        model_name: str | None = deps.resolved_provider_chain[0].label
    else:
        try:
            model_name = deps.gateway.resolve(
                CHAT_TASK,
                deps.chat_session.course_id,
                **owner_kwargs(deps.gateway.resolve, deps.owner_user_id),
            ).label
        except Exception:
            model_name = None
    base_updates: dict[str, Any] = {
        "output": output,
        "trace_rounds": trace_rounds,
        "reasoning_parts": reasoning_parts,
        "model_name": model_name,
        "prompt_snapshot": flatten_prompt(messages),
        "stream_interruption": interruption,
    }
    if interruption is not None:
        return base_updates
    if not prep.tools_enabled:
        return {**base_updates, "round_had_tools": False}
    if state["native_tools"]:
        tool_calls = [
            (call["name"], _native_call_args(call["name"], call.get("arguments") or {}))
            for call in native_raw
        ]
    else:
        tool_calls = extract_tool_calls(output)
    if not tool_calls:
        return {**base_updates, "round_had_tools": False}
    call_kinds = {kind for kind, _argument in tool_calls}
    if call_kinds and call_kinds <= READISH_TOOLS:
        phase = "read"
    elif call_kinds & READISH_TOOLS:
        phase = "mixed"
    else:
        phase = "math"
    tool_updates = _execute_tools(deps, state, tool_calls, native_raw, phase)
    return {
        **base_updates,
        **tool_updates,
        "round_index": round_index + 1,
        "round_had_tools": True,
    }


def _validate_repair(deps: ChatTurnDeps, state: ChatTurnState) -> dict[str, Any]:
    assert deps.prep is not None
    output = strip_tool_lines(state["output"])
    if state.get("stream_interruption") is not None:
        return {"output": output}
    deps.prep.context["search_sources"] = list(state.get("search_sources") or [])
    deps.prep.context["read_refs"] = list(state.get("grounded_refs") or [])
    validation = validate(output, deps.prep.contract, deps.prep.context)
    deps.validation = validation
    if validation.ok:
        return {
            "output": output,
            "validation_ok": True,
            "repair_pending": False,
            "final_tool_calls": list(state["tool_calls_seen"]),
        }
    updates: dict[str, Any] = {
        "output": output,
        "feedback_text": validation.feedback(),
        "repair_pending": state["attempt"] < MAX_REPAIR_ROUNDS,
    }
    if state["attempt"] < MAX_REPAIR_ROUNDS:
        return {**updates, "attempt": state["attempt"] + 1, **_fresh_round_scope()}
    return updates


def _finalize(deps: ChatTurnDeps, state: ChatTurnState) -> dict[str, Any]:
    assert deps.prep is not None
    captured: list[dict[str, Any]] = []
    message = deps.service.finalize_turn(
        deps.chat_session,
        deps.user_message,
        deps.prep,
        started=deps.started,
        run_id=state["run_id"],
        model_name=state["model_name"],
        prompt_snapshot=state["prompt_snapshot"],
        final_output=state["output"],
        final_tool_calls=state["final_tool_calls"],
        reads=state["reads"],
        grounded_refs=list(state.get("grounded_refs") or []),
        repair_rounds=state["attempt"],
        trace_rounds=state["trace_rounds"],
        reasoning_parts=state["reasoning_parts"],
        stream_interruption=state.get("stream_interruption"),
        validation=deps.validation,
        emit=captured.append,
    )
    return {"finalized": True, "final_events": captured, "message_id": message.id}


class ChatTurnNodes:
    """Async node adapters: timeouts require async nodes; `asyncio.to_thread`
    keeps blocking work off the loop and preserves the callback context that
    feeds the `messages` stream."""

    def __init__(self, deps: ChatTurnDeps) -> None:
        self._deps = deps

    async def retrieve(self, state: ChatTurnState) -> dict[str, Any]:
        return await asyncio.to_thread(_retrieve, self._deps, state)

    async def contract_guard(self, state: ChatTurnState) -> dict[str, Any]:
        return await asyncio.to_thread(_contract_guard, self._deps, state)

    async def agent_round(self, state: ChatTurnState) -> dict[str, Any]:
        return await asyncio.to_thread(_agent_round, self._deps, state)

    async def validate_repair(self, state: ChatTurnState) -> dict[str, Any]:
        return await asyncio.to_thread(_validate_repair, self._deps, state)

    async def finalize(self, state: ChatTurnState) -> dict[str, Any]:
        return await asyncio.to_thread(_finalize, self._deps, state)


def _route_after_round(state: ChatTurnState) -> str:
    if state.get("stream_interruption") is not None:
        return "validate_repair"
    if state.get("round_had_tools") and state["round_index"] < MAX_ROUND_BUDGET:
        return "agent_round"
    return "validate_repair"


def _route_after_validation(state: ChatTurnState) -> str:
    if (
        state.get("stream_interruption") is not None
        or state.get("validation_ok")
        or not state.get("repair_pending")
    ):
        return "finalize"
    return "agent_round"


def build_chat_turn_graph(deps: ChatTurnDeps, checkpointer: Any) -> Any:
    builder = StateGraph(ChatTurnState)
    builder.set_node_defaults(
        retry_policy=RetryPolicy(max_attempts=2, retry_on=(httpx.HTTPError,)),
        timeout=TimeoutPolicy(run_timeout=NODE_RUN_TIMEOUT_SEC),
    )
    nodes = ChatTurnNodes(deps)
    builder.add_node("retrieve", nodes.retrieve)
    builder.add_node("contract_guard", nodes.contract_guard)
    builder.add_node("agent_round", nodes.agent_round)
    builder.add_node("validate_repair", nodes.validate_repair)
    builder.add_node("finalize", nodes.finalize)
    builder.add_edge(START, "retrieve")
    builder.add_edge("retrieve", "contract_guard")
    builder.add_edge("contract_guard", "agent_round")
    builder.add_conditional_edges(
        "agent_round", _route_after_round, ["agent_round", "validate_repair"]
    )
    builder.add_conditional_edges(
        "validate_repair", _route_after_validation, ["agent_round", "finalize"]
    )
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)
