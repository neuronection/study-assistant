"""Study product capability registry with explicit audience projection (plan 243 H0).

One registry entry owns a capability's kind, description/input schema,
explicit audiences, risk class, required scope, approval mode, limits/version
and audit flag. The default audience is internal-only: a capability is never
published to Desktop or external harnesses unless its entry declares that
audience explicitly. Product skills and personas are not tools and are never
registered here or projected as MCP tools.

Study H0 declares the existing read resources for internal assistant, Desktop
and harness (same published catalog for both product clients), while the
existing internal-only chat helpers stay internal-only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from ...ai.tools import CHAT_TOOL_CATALOG, QUIZ_TOOL
from ...core.vocab import McpScope


class CapabilityAudience(StrEnum):
    INTERNAL = "internal"
    DESKTOP = "desktop"
    HARNESS = "harness"
    PUBLIC_PROMPT = "public_prompt"


class CapabilityKind(StrEnum):
    TOOL = "tool"
    RESOURCE = "resource"
    PROMPT = "prompt"


class CapabilityRiskClass(StrEnum):
    READ = "read"
    STAGE = "stage"
    PROPOSE = "propose"
    INTERNAL = "internal"


class CapabilityApproval(StrEnum):
    NONE = "none"
    HITL_CARD = "hitl_card"


DEFAULT_AUDIENCES = frozenset({CapabilityAudience.INTERNAL})
PUBLISHED_AUDIENCES = frozenset(
    {
        CapabilityAudience.INTERNAL,
        CapabilityAudience.DESKTOP,
        CapabilityAudience.HARNESS,
    }
)


@dataclass(frozen=True)
class CapabilityDefinition:
    id: str
    kind: CapabilityKind
    title: str
    description: str
    input_schema: Mapping[str, Any]
    audiences: frozenset[CapabilityAudience] = DEFAULT_AUDIENCES
    risk_class: CapabilityRiskClass = CapabilityRiskClass.INTERNAL
    required_scope: str | None = None
    approval: CapabilityApproval = CapabilityApproval.NONE
    version: int = 1
    availability: str = "available"
    audit: bool = True
    # Product-adapter metadata (Study tool-line keyword / MCP exposed name).
    keyword: str | None = None
    exposed_name: str | None = None
    argument_kind: str | None = None
    call_name: str | None = None
    defaults: tuple[tuple[str, Any], ...] = field(default_factory=tuple)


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
PROPOSE_NOTE_DESC = (
    "Create a pending Class-B note proposal with evidence references; never "
    "writes the note until the learner approves it in Study."
)
PROPOSE_CARD_DESC = (
    "Create a pending Class-B flashcard proposal with evidence references; never "
    "writes the card until the learner approves it in Study."
)
GET_PROPOSAL_DESC = (
    "Read the status and approved result reference of a proposal created by this client binding."
)
STAGE_SELECTION_DESC = (
    "Stage one bounded selection/locator/question for the learner to claim in Study "
    "within 10 minutes. Creates a receipt only: no model call, no note/card/evidence "
    "write and no course content read; the learner claims or discards it natively in Study."
)


def _object_schema(
    properties: dict[str, Any], required: list[str] | None = None
) -> Mapping[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return MappingProxyType(schema)


def _node_schema(
    *,
    include_children: bool = False,
    context: bool = False,
) -> Mapping[str, Any]:
    properties: dict[str, Any] = {"node_id": {"type": "string", "maxLength": 64}}
    if include_children:
        properties["include_children"] = {"type": "boolean", "default": True}
    if context:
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
    return _object_schema(properties, ["node_id"])


_COURSE_SCHEMA = _object_schema({"course_id": {"type": "string", "maxLength": 64}}, ["course_id"])

_EVIDENCE_IDS_SCHEMA: Mapping[str, Any] = {
    "type": "array",
    "items": {"type": "string", "maxLength": 64},
    "minItems": 1,
    "maxItems": 10,
}
_PROPOSE_NOTE_SCHEMA = _object_schema(
    {
        "course_id": {"type": "string", "maxLength": 64},
        "node_id": {"type": "string", "maxLength": 64},
        "title": {"type": "string", "minLength": 1, "maxLength": 300},
        "body_md": {"type": "string", "maxLength": 20000, "default": ""},
        "tags": {
            "type": "array",
            "items": {"type": "string", "maxLength": 60},
            "maxItems": 20,
        },
        "evidence_ids": _EVIDENCE_IDS_SCHEMA,
        "client_operation_id": {"type": "string", "minLength": 1, "maxLength": 120},
    },
    ["course_id", "title", "evidence_ids", "client_operation_id"],
)
_PROPOSE_CARD_SCHEMA = _object_schema(
    {
        "course_id": {"type": "string", "maxLength": 64},
        "node_id": {"type": "string", "maxLength": 64},
        "kind": {
            "type": "string",
            "enum": ["card_basic", "card_cloze", "card_reverse"],
        },
        "front_md": {"type": "string", "minLength": 1, "maxLength": 2000},
        "back_md": {"type": "string", "minLength": 1, "maxLength": 2000},
        "evidence_ids": _EVIDENCE_IDS_SCHEMA,
        "client_operation_id": {"type": "string", "minLength": 1, "maxLength": 120},
    },
    ["course_id", "kind", "front_md", "back_md", "evidence_ids", "client_operation_id"],
)
_GET_PROPOSAL_SCHEMA = _object_schema(
    {"proposal_id": {"type": "string", "maxLength": 64}},
    ["proposal_id"],
)
_STAGE_SELECTION_SCHEMA = _object_schema(
    {
        "client_operation_id": {
            "type": "string",
            "pattern": ("^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"),
        },
        "approved_until": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$",
        },
        "intent": {"enum": ["explain", "quiz", "quote", "theory"]},
        "question": {
            "type": "string",
            "minLength": 1,
            "maxLength": 4000,
            "pattern": (
                "^[^\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f"
                "\u200e\u200f\u202a-\u202e\u2066-\u2069]+$"
            ),
        },
        "course_id": {"type": "string", "maxLength": 64},
        "node_id": {"type": "string", "maxLength": 64},
        "selection": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind", "text", "redacted"],
            "properties": {
                "kind": {"enum": ["text", "code", "cell"]},
                "label": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 100,
                    "pattern": ("^[^/\\\\\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]+$"),
                },
                "language": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 32,
                    "pattern": "^[a-zA-Z0-9_+#.-]+$",
                },
                "text": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 65536,
                    "pattern": "^[^\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]*$",
                },
                "redacted": {"type": "boolean"},
                "locator": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["start", "end", "revision"],
                    "properties": {
                        "start": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 2,
                            "items": {
                                "type": "integer",
                                "minimum": 0,
                                "maximum": 2147483647,
                            },
                        },
                        "end": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 2,
                            "items": {
                                "type": "integer",
                                "minimum": 0,
                                "maximum": 2147483647,
                            },
                        },
                        "revision": {"enum": ["snapshot", "unsaved"]},
                        "unit_id": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 64,
                            "pattern": "^[A-Za-z0-9_-]+$",
                        },
                    },
                },
            },
        },
    },
    ["client_operation_id", "approved_until", "intent", "selection"],
)


def _read_capability(
    *,
    id: str,
    keyword: str,
    exposed_name: str,
    description: str,
    input_schema: Mapping[str, Any],
    argument_kind: str | None,
    call_name: str,
    defaults: tuple[tuple[str, Any], ...] = (),
) -> CapabilityDefinition:
    return CapabilityDefinition(
        id=id,
        kind=CapabilityKind.TOOL,
        title=exposed_name,
        description=description,
        input_schema=input_schema,
        audiences=PUBLISHED_AUDIENCES,
        risk_class=CapabilityRiskClass.READ,
        required_scope=McpScope.READ.value,
        approval=CapabilityApproval.NONE,
        keyword=keyword,
        exposed_name=exposed_name,
        argument_kind=argument_kind,
        call_name=call_name,
        defaults=defaults,
    )


STUDY_PUBLISHED_CAPABILITIES: tuple[CapabilityDefinition, ...] = (
    _read_capability(
        id="study.list_courses",
        keyword="COURSES",
        exposed_name="list_courses",
        description=LIST_COURSES_DESC,
        input_schema=_object_schema({}, []),
        argument_kind=None,
        call_name="list_courses",
    ),
    _read_capability(
        id="study.get_node_overview",
        keyword="NODE_OVERVIEW",
        exposed_name="get_node_overview",
        description=GET_NODE_OVERVIEW_DESC,
        input_schema=_node_schema(),
        argument_kind="node",
        call_name="get_node_overview",
    ),
    _read_capability(
        id="study.get_node_materials",
        keyword="NODE_MATERIALS",
        exposed_name="get_node_materials",
        description=GET_NODE_MATERIALS_DESC,
        input_schema=_node_schema(include_children=True),
        argument_kind="node",
        call_name="get_node_materials",
        defaults=(("include_children", False),),
    ),
    _read_capability(
        id="study.get_node_quizzes",
        keyword="NODE_QUIZZES",
        exposed_name="get_node_quizzes",
        description=GET_NODE_QUIZZES_DESC,
        input_schema=_node_schema(include_children=True),
        argument_kind="node",
        call_name="get_node_quizzes",
    ),
    _read_capability(
        id="study.get_node_exercises",
        keyword="NODE_EXERCISES",
        exposed_name="get_node_exercises",
        description=GET_NODE_EXERCISES_DESC,
        input_schema=_node_schema(include_children=True),
        argument_kind="node",
        call_name="get_node_exercises",
    ),
    _read_capability(
        id="study.get_node_notes",
        keyword="NODE_NOTES",
        exposed_name="get_node_notes",
        description=GET_NODE_NOTES_DESC,
        input_schema=_node_schema(include_children=True),
        argument_kind="node",
        call_name="get_node_notes",
    ),
    _read_capability(
        id="study.get_node_concepts",
        keyword="NODE_CONCEPTS",
        exposed_name="get_node_concepts",
        description=GET_NODE_CONCEPTS_DESC,
        input_schema=_node_schema(),
        argument_kind="node",
        call_name="get_node_concepts",
    ),
    _read_capability(
        id="study.get_node_flashcards",
        keyword="NODE_FLASHCARDS",
        exposed_name="get_node_flashcards",
        description=GET_NODE_FLASHCARDS_DESC,
        input_schema=_node_schema(include_children=True),
        argument_kind="node",
        call_name="get_node_flashcards",
    ),
    _read_capability(
        id="study.get_course_mistakes",
        keyword="MISTAKES",
        exposed_name="get_course_mistakes",
        description=GET_COURSE_MISTAKES_DESC,
        input_schema=_COURSE_SCHEMA,
        argument_kind="course",
        call_name="get_course_mistakes",
    ),
    _read_capability(
        id="study.get_course_plan",
        keyword="PLAN",
        exposed_name="get_course_plan",
        description=GET_COURSE_PLAN_DESC,
        input_schema=_COURSE_SCHEMA,
        argument_kind="course",
        call_name="get_course_plan",
    ),
    _read_capability(
        id="study.get_course_due",
        keyword="DUE",
        exposed_name="get_course_due",
        description=GET_COURSE_DUE_DESC,
        input_schema=_COURSE_SCHEMA,
        argument_kind="course",
        call_name="get_course_due",
    ),
    _read_capability(
        id="study.get_node_context",
        keyword="NODE_CONTEXT",
        exposed_name="get_node_context",
        description=GET_NODE_CONTEXT_DESC,
        input_schema=_node_schema(context=True),
        argument_kind="node",
        call_name="get_node_context",
    ),
    CapabilityDefinition(
        id="study.propose_note",
        kind=CapabilityKind.TOOL,
        title="study_propose_note",
        description=PROPOSE_NOTE_DESC,
        input_schema=_PROPOSE_NOTE_SCHEMA,
        audiences=PUBLISHED_AUDIENCES,
        risk_class=CapabilityRiskClass.PROPOSE,
        required_scope=McpScope.PROPOSE.value,
        approval=CapabilityApproval.HITL_CARD,
        exposed_name="study_propose_note",
        call_name="propose_note",
    ),
    CapabilityDefinition(
        id="study.propose_card",
        kind=CapabilityKind.TOOL,
        title="study_propose_card",
        description=PROPOSE_CARD_DESC,
        input_schema=_PROPOSE_CARD_SCHEMA,
        audiences=PUBLISHED_AUDIENCES,
        risk_class=CapabilityRiskClass.PROPOSE,
        required_scope=McpScope.PROPOSE.value,
        approval=CapabilityApproval.HITL_CARD,
        exposed_name="study_propose_card",
        call_name="propose_card",
    ),
    CapabilityDefinition(
        id="study.get_proposal",
        kind=CapabilityKind.TOOL,
        title="study_get_proposal",
        description=GET_PROPOSAL_DESC,
        input_schema=_GET_PROPOSAL_SCHEMA,
        audiences=PUBLISHED_AUDIENCES,
        risk_class=CapabilityRiskClass.READ,
        required_scope=McpScope.PROPOSE.value,
        approval=CapabilityApproval.NONE,
        exposed_name="study_get_proposal",
        call_name="get_proposal",
    ),
    CapabilityDefinition(
        id="study.stage_selection",
        kind=CapabilityKind.TOOL,
        title="study_stage_selection",
        description=STAGE_SELECTION_DESC,
        input_schema=_STAGE_SELECTION_SCHEMA,
        audiences=PUBLISHED_AUDIENCES,
        risk_class=CapabilityRiskClass.STAGE,
        required_scope=McpScope.STAGE.value,
        approval=CapabilityApproval.NONE,
        exposed_name="study_stage_selection",
        call_name="stage_selection",
    ),
)


def _chat_input_schema(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    for argument in entry.get("arguments", []):
        name = argument["name"]
        json_type = argument.get("type", "string")
        prop: dict[str, Any] = {
            "type": json_type,
            "description": argument.get("description", ""),
        }
        if json_type == "array":
            items = argument.get("items")
            prop["items"] = items if isinstance(items, dict) else {"type": "string"}
        properties[name] = prop
        if argument.get("required"):
            required.append(name)
    return _object_schema(properties, required)


STUDY_INTERNAL_CAPABILITIES: tuple[CapabilityDefinition, ...] = tuple(
    CapabilityDefinition(
        id=f"study.internal.chat_{str(entry['name']).lower()}",
        kind=CapabilityKind.TOOL,
        title=str(entry["name"]),
        description=str(entry["description"]),
        input_schema=_chat_input_schema(entry),
        risk_class=CapabilityRiskClass.INTERNAL,
    )
    for entry in (*CHAT_TOOL_CATALOG, QUIZ_TOOL)
)


STUDY_CAPABILITY_REGISTRY: tuple[CapabilityDefinition, ...] = (
    STUDY_PUBLISHED_CAPABILITIES + STUDY_INTERNAL_CAPABILITIES
)


def project_capabilities(
    audience: CapabilityAudience,
) -> tuple[CapabilityDefinition, ...]:
    """Return only capabilities that explicitly declare ``audience``."""
    if not isinstance(audience, CapabilityAudience):
        raise TypeError("audience must be a CapabilityAudience")
    return tuple(entry for entry in STUDY_CAPABILITY_REGISTRY if audience in entry.audiences)


def published_tool_capabilities() -> tuple[CapabilityDefinition, ...]:
    """Product tools published to an MCP/HTTP Surface (harness projection)."""
    return tuple(
        entry
        for entry in project_capabilities(CapabilityAudience.HARNESS)
        if entry.kind == CapabilityKind.TOOL and entry.exposed_name is not None
    )


def capability_by_exposed_name(name: str) -> CapabilityDefinition | None:
    for entry in STUDY_CAPABILITY_REGISTRY:
        if entry.exposed_name == name:
            return entry
    return None


def validate_registry() -> None:
    ids = [entry.id for entry in STUDY_CAPABILITY_REGISTRY]
    if len(ids) != len(set(ids)):
        raise AssertionError("duplicate capability id")
    exposed = [
        entry.exposed_name for entry in STUDY_CAPABILITY_REGISTRY if entry.exposed_name is not None
    ]
    if len(exposed) != len(set(exposed)):
        raise AssertionError("duplicate exposed capability name")
    for entry in STUDY_CAPABILITY_REGISTRY:
        if not entry.audiences:
            raise AssertionError(f"capability has no audience: {entry.id}")
        if entry.risk_class == CapabilityRiskClass.INTERNAL and entry.audiences & {
            CapabilityAudience.HARNESS,
            CapabilityAudience.DESKTOP,
        }:
            raise AssertionError(
                f"internal-risk capability published to Desktop/harness: {entry.id}"
            )
        if entry.exposed_name is not None and not isinstance(entry.input_schema, Mapping):
            raise AssertionError(f"published capability lacks input schema: {entry.id}")


validate_registry()


__all__ = [
    "DEFAULT_AUDIENCES",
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
    "PROPOSE_CARD_DESC",
    "PROPOSE_NOTE_DESC",
    "PUBLISHED_AUDIENCES",
    "STAGE_SELECTION_DESC",
    "STUDY_CAPABILITY_REGISTRY",
    "STUDY_INTERNAL_CAPABILITIES",
    "STUDY_PUBLISHED_CAPABILITIES",
    "CapabilityApproval",
    "CapabilityAudience",
    "CapabilityDefinition",
    "CapabilityKind",
    "CapabilityRiskClass",
    "capability_by_exposed_name",
    "project_capabilities",
    "published_tool_capabilities",
    "validate_registry",
]
