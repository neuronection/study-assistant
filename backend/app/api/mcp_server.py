"""Canonical Study MCP server descriptor (plan 258 T3.1).

Exact ``GET /api/v1/mcp-server/descriptor`` is a session route and returns the
stdio descriptor/tool allowlist. Study H0 exposes no hosted OAuth or remote
MCP mount; ``remote_enabled`` is always false here.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from .. import __version__
from ..services.mcp.tool_registry import (
    MCP_INSTRUCTIONS,
    MCP_SERVER_NAME,
    MCP_TOOL_DESCRIPTOR_ORDER,
    STUDY_TOOL_SPECS,
    TOOL_SPEC_BY_NAME,
    tool_parameters,
)

router = APIRouter(prefix="/mcp-server", tags=["mcp-server"])


class McpToolArgumentOut(BaseModel):
    name: str
    type: str
    required: bool
    description: str | None = None


class McpServerToolOut(BaseModel):
    name: str
    description: str
    scope: str
    read_only: bool = True
    arguments: list[McpToolArgumentOut]


class McpDescriptorOut(BaseModel):
    name: str
    version: str
    command: str
    transport: str = "stdio"
    instructions: str
    remote_enabled: bool = False
    local_only: bool = True
    descriptor_path: str = "/api/v1/mcp-server/descriptor"
    pairing_path: str = "/api/v1/me/mcp-clients/pair"
    exchange_path: str = "/api/v1/me/mcp-clients/exchange"
    tools: list[McpServerToolOut]


def _argument_list(spec_name: str) -> list[McpToolArgumentOut]:
    spec = next(item for item in STUDY_TOOL_SPECS if item.name == spec_name)
    schema = tool_parameters(spec)
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    arguments: list[McpToolArgumentOut] = []
    for name, raw in properties.items():
        if not isinstance(raw, dict):
            continue
        enum = raw.get("enum")
        arg_type = "string"
        if isinstance(enum, list):
            arg_type = "enum(" + "|".join(str(item) for item in enum) + ")"
        else:
            arg_type = str(raw.get("type") or "string")
        arguments.append(
            McpToolArgumentOut(
                name=name,
                type=arg_type,
                required=name in required,
                description=None,
            )
        )
    return arguments


def build_descriptor(request: Request) -> McpDescriptorOut:
    settings = request.app.state.settings
    return McpDescriptorOut(
        name=MCP_SERVER_NAME,
        version=__version__,
        command="python -m studyassistant mcp",
        instructions=MCP_INSTRUCTIONS,
        remote_enabled=bool(getattr(settings, "mcp_remote_enabled", False)),
        local_only=True,
        tools=[
            McpServerToolOut(
                name=spec.name,
                description=spec.description,
                scope=spec.scope,
                read_only=spec.read_only,
                arguments=_argument_list(spec.name),
            )
            for spec in (TOOL_SPEC_BY_NAME[name] for name in MCP_TOOL_DESCRIPTOR_ORDER)
        ],
    )


@router.get("/descriptor", response_model=McpDescriptorOut)
def get_descriptor(request: Request) -> dict[str, Any]:
    return build_descriptor(request).model_dump()


__all__ = [
    "McpDescriptorOut",
    "McpServerToolOut",
    "McpToolArgumentOut",
    "build_descriptor",
    "router",
]
