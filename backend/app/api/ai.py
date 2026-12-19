import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from nx_auth.deps import get_current_user
from nx_auth.principal import Principal
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..ai.gateway import BudgetExceeded, ProviderError, TaskUnassigned
from ..ai.mcp_resources import RESOURCE_TOOLS
from ..ai.providers.errors import sanitize_provider_error
from ..ai.speech import MAX_TTS_CHARS
from ..ai.tools import CHAT_CAPABILITY_CATALOG, CHAT_TOOL_CATALOG
from ..core.vocab import ToolEntryKind
from ..services.knowledge.context import (
    ContextError,
    ContextParams,
    ContextResolver,
    ContextSpec,
)
from ..services.platform.editor_ai import (
    EDITOR_PRESETS,
    MAX_CONTEXT_CHARS,
    MAX_DIAGNOSTIC_CHARS,
    MAX_INSTRUCTION_CHARS,
    MAX_TEXT_CHARS,
    EditorTransformService,
)
from ..services.platform.skills import SkillService
from .deprecations import deprecation_headers
from .deps import get_session, owned_course_or_404
from .mcp_server import McpDescriptorOut, build_descriptor

router = APIRouter(prefix="/ai", tags=["ai"])
tools_router = APIRouter(tags=["ai"])

MAX_AUDIO_BYTES = 25 * 1024 * 1024
_LANGUAGE_RE = re.compile(r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})?$")

MCP_TOOL_RESPONSE = 'JSON object with the requested rows; failures return {"error": …}.'
CHAT_RESOURCE_SCOPE = (
    "Read-only — lists the learner's courses and node resources; also served "
    "to external agents via the MCP resource server."
)


class PreviewIn(ContextParams):
    course_id: str
    node_id: str | None = None
    query: str | None = Field(default=None, max_length=500)
    max_chunks: int = Field(default=12, ge=0, le=32)
    chunk_chars: int = Field(default=1000, ge=200, le=4000)


class PreviewOut(BaseModel):
    stats: dict[str, object]
    rendered: str


class EditorTransformIn(BaseModel):
    text: str = Field(default="", max_length=MAX_TEXT_CHARS)
    instruction: str = Field(default="", max_length=MAX_INSTRUCTION_CHARS)
    preset: str | None = None
    mode: Literal["transform", "write"] = "transform"
    include_context: bool = False
    context_document: str = Field(default="", max_length=MAX_CONTEXT_CHARS)
    ground_in_material: bool = False
    course_id: str | None = None
    node_id: str | None = None
    diagnostic: str = Field(default="", max_length=MAX_DIAGNOSTIC_CHARS)


class EditorTransformJobOut(BaseModel):
    job_id: str


class EditorTransformStatusOut(BaseModel):
    status: str
    result_md: str = ""
    error: str | None = None
    problems: list[str] = []
    rounds: int = 0


def _caller_user_id(request: Request) -> str | None:
    """The verified principal's user id (identity-auth §10 — the kit
    middleware stashed it in scope state)."""
    principal = request.scope.get("state", {}).get("nx_principal")
    return str(principal.user_id) if principal is not None else None


def _owned_editor_job(request: Request, job_id: str) -> Any:
    """The job when the caller owns it (or is admin) — 404 otherwise,
    so foreign job ids are indistinguishable from missing ones."""
    service: EditorTransformService = request.app.state.editor_ai
    job = service.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="editor transform job not found")
    principal = request.scope.get("state", {}).get("nx_principal")
    is_admin = bool(principal is not None and principal.is_admin)
    owner = job.user_id
    if not is_admin and (owner is None or str(owner) != _caller_user_id(request)):
        raise HTTPException(status_code=404, detail="editor transform job not found")
    return job


@router.post("/editor/transform", response_model=EditorTransformJobOut)
def editor_transform(
    body: EditorTransformIn,
    request: Request,
    session: Session = Depends(get_session),
) -> EditorTransformJobOut:
    if body.preset is not None and body.preset not in EDITOR_PRESETS:
        raise HTTPException(status_code=422, detail=f"unknown preset '{body.preset}'")
    if body.mode == "transform" and not body.text.strip():
        raise HTTPException(status_code=422, detail="text is required in transform mode")
    if body.ground_in_material and body.course_id is None:
        raise HTTPException(status_code=422, detail="ground_in_material requires course_id")
    if body.course_id is not None:
        owned_course_or_404(session, body.course_id)
    context_material: str | None = None
    if body.ground_in_material:
        try:
            bundle = ContextResolver(session, request.app.state.embedder.embed).resolve(
                ContextSpec(
                    course_id=body.course_id or "",
                    node_id=body.node_id,
                    query=body.text[:500] or None,
                    max_chunks=8,
                    chunk_chars=1000,
                )
            )
        except ContextError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        context_material = bundle.render_prompt()[:MAX_CONTEXT_CHARS]
    service: EditorTransformService = request.app.state.editor_ai
    job = service.start_transform(
        text=body.text,
        instruction=body.instruction,
        preset=body.preset,
        mode=body.mode,
        context_document=body.context_document if body.include_context else None,
        context_material=context_material,
        course_id=body.course_id,
        bus=request.app.state.bus,
        diagnostic=body.diagnostic or None,
        user_id=_caller_user_id(request),
    )
    return EditorTransformJobOut(job_id=job.id)


@router.get("/editor/jobs/{job_id}", response_model=EditorTransformStatusOut)
def editor_transform_job(job_id: str, request: Request) -> EditorTransformStatusOut:
    job = _owned_editor_job(request, job_id)
    return EditorTransformStatusOut(
        status=job.status,
        result_md=job.result_md,
        error=job.error,
        problems=job.problems,
        rounds=job.rounds,
    )


class EditorCancelOut(BaseModel):
    cancelled: bool


@router.post("/editor/jobs/{job_id}/cancel", response_model=EditorCancelOut)
def editor_transform_cancel(job_id: str, request: Request) -> dict[str, bool]:
    _owned_editor_job(request, job_id)
    cancelled = request.app.state.editor_ai.cancel_job(job_id)
    if not cancelled:
        raise HTTPException(status_code=404, detail="editor transform job not found or finished")
    return {"cancelled": True}


class TranscribeOut(BaseModel):
    text: str
    model: str


@router.post("/transcribe", response_model=TranscribeOut)
async def transcribe_audio(
    request: Request,
    file: Annotated[UploadFile, File()],
    language: Annotated[str | None, Form()] = None,
    actor: Principal = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> TranscribeOut:
    if language is not None:
        language = language.strip() or None
        if language is not None and not _LANGUAGE_RE.match(language):
            raise HTTPException(
                status_code=422,
                detail="language must be an ISO language code like 'en' or 'de'",
            )
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if not mime.startswith("audio/") and mime != "video/webm":
        raise HTTPException(status_code=422, detail="file must be an audio recording")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="audio file is empty")
    if len(data) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="audio file too large (max 25 MB)")
    version = SkillService(session).resolve("transcribe.audio")
    instruction = version.system_template if version is not None else None
    try:
        from ..ai.gateway import owner_kwargs

        gateway = request.app.state.gateway
        owner_id = str(actor.user_id)
        return await run_in_threadpool(
            gateway.transcribe,
            data,
            mime,
            language=language,
            instruction=instruction,
            **owner_kwargs(gateway.transcribe, owner_id),
        )
    except TaskUnassigned as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except BudgetExceeded as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TTS_CHARS)
    voice: str | None = Field(default=None, max_length=100)


@router.post("/speak")
async def speak_text(
    body: SpeakIn,
    request: Request,
    actor: Principal = Depends(get_current_user),
) -> Response:
    try:
        from ..ai.gateway import owner_kwargs

        gateway = request.app.state.gateway
        result = await run_in_threadpool(
            gateway.speak,
            body.text,
            voice=body.voice,
            **owner_kwargs(gateway.speak, str(actor.user_id)),
        )
    except TaskUnassigned as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except BudgetExceeded as error:
        raise HTTPException(status_code=429, detail=str(error)) from error
    except ProviderError as error:
        raise HTTPException(status_code=502, detail=sanitize_provider_error(error)) from error
    return Response(
        content=result.audio,
        media_type=result.mime,
        headers={"X-Speech-Model": result.model},
    )


@router.post("/context/preview", response_model=PreviewOut)
def preview_context(
    body: PreviewIn,
    request: Request,
    session: Session = Depends(get_session),
) -> PreviewOut:
    owned_course_or_404(session, body.course_id)
    try:
        bundle = ContextResolver(session, request.app.state.embedder.embed).resolve(
            body.to_spec(
                course_id=body.course_id,
                node_id=body.node_id,
                query=body.query,
                max_chunks=body.max_chunks,
                chunk_chars=body.chunk_chars,
            )
        )
    except ContextError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return PreviewOut(stats=bundle.stats(), rendered=bundle.render_prompt()[:8000])


def _schema_arguments(schema: dict[str, Any]) -> list[dict[str, Any]]:
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    arguments: list[dict[str, Any]] = []
    for name, spec in properties.items():
        if isinstance(spec.get("anyOf"), list):
            variants = [
                str(variant.get("type"))
                for variant in spec["anyOf"]
                if isinstance(variant, dict) and variant.get("type") != "null"
            ]
            arg_type = variants[0] if variants else "any"
            if len(variants) > 1:
                arg_type = " | ".join(variants)
        else:
            arg_type = str(spec.get("type") or "any")
        arguments.append(
            {
                "name": name,
                "type": arg_type,
                "required": name in required,
                "description": spec.get("description"),
            }
        )
    return arguments


def _resource_tool_info(tool: dict[str, Any]) -> dict[str, Any]:
    keyword = str(tool["keyword"])
    arguments: list[dict[str, Any]] = []
    if tool.get("arg") == "node":
        arguments.append(
            {
                "name": "node",
                "type": "string",
                "required": False,
                "description": (
                    "a node handle (T#) from the referenceable-items manifest, "
                    "or 'here' for the current node"
                ),
            }
        )
    return {
        "name": keyword,
        "description": str(tool["description"]),
        "example": f"{keyword} here" if tool.get("arg") == "node" else keyword,
        "arguments": arguments,
        "response": MCP_TOOL_RESPONSE,
        "scope": CHAT_RESOURCE_SCOPE,
    }


class ToolArgumentOut(BaseModel):
    name: str
    type: str
    required: bool
    description: str | None


class ToolInfoOut(BaseModel):
    name: str
    description: str
    example: str | None = None
    arguments: list[ToolArgumentOut]
    response: str | None = None
    scope: str | None = None
    kind: ToolEntryKind = ToolEntryKind.TOOL
    hitl: bool = False


class ToolsOut(BaseModel):
    tools: list[ToolInfoOut]


@tools_router.get("", response_model=ToolsOut)
async def list_tools(request: Request) -> dict[str, Any]:
    return {
        "tools": [
            *CHAT_TOOL_CATALOG,
            *CHAT_CAPABILITY_CATALOG,
            *(_resource_tool_info(tool) for tool in RESOURCE_TOOLS),
        ]
    }


@router.get(
    "/mcp",
    response_model=McpDescriptorOut,
    deprecated=True,  # gate-allow: deprecated
    dependencies=[Depends(deprecation_headers)],
)
def mcp_info(request: Request, response: Response) -> dict[str, Any]:
    """Deprecated descriptor alias pointing at /api/v1/mcp-server/descriptor."""
    response.headers["Link"] = '</api/v1/mcp-server/descriptor>; rel="successor-version"'
    response.headers["Cache-Control"] = "no-store"
    return build_descriptor(request).model_dump()
