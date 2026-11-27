"""``/assistant`` (config, conversations, streamed answers, MCP info) and ``/skills``."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from platybus.assistant import service
from platybus.assistant import skills as skills_service
from platybus.assistant.agent import Event
from platybus.assistant.conversations import ConversationStore, public_message
from platybus.assistant.settings import save_config
from platybus.log import get_logger
from platybus.server.context import AppContext, get_context, get_hub
from platybus.server.providers import reload_project
from platybus.server.schemas.assistant import (
    AssistantConfigModel,
    AssistantConfigUpdate,
    AssistantProviderModel,
    ConfigTestResult,
    ConversationCreate,
    ConversationDetail,
    ConversationRename,
    ConversationSummary,
    MarketplaceSkillModel,
    McpInfo,
    MessageCreate,
    ProjectSkillDetail,
    ProjectSkillModel,
    SkillCreate,
    SkillUpdate,
)
from platybus.server.schemas.common import ErrorResponse

log = get_logger(__name__)

router = APIRouter(tags=["assistant"])
#: Hub-level routes (absolute paths).
hub_router = APIRouter(tags=["assistant"])
Ctx = Annotated[AppContext, Depends(get_context)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}
#: Seconds between SSE keep-alive comments while a tool runs.
KEEPALIVE = 15.0


def _apply(ctx: AppContext, project: Any) -> None:
    """Make the open project see files just written (config, skills)."""
    if project is not ctx.project:
        reload_project(ctx)


# ---------------------------------------------------------------------- providers / config
@hub_router.get("/api/assistant/providers", response_model=list[AssistantProviderModel])
def list_providers() -> list[AssistantProviderModel]:
    """LLM providers offered by installed plugins."""
    return [AssistantProviderModel.model_validate(p) for p in service.providers_view()]


@router.get("/assistant/config", response_model=AssistantConfigModel)
def get_config(ctx: Ctx) -> AssistantConfigModel:
    """The project's assistant settings (secrets masked) and whether they are usable."""
    return AssistantConfigModel.model_validate(service.config_view(ctx.project))


@router.put("/assistant/config", response_model=AssistantConfigModel, responses=_ERRORS)
def put_config(body: AssistantConfigUpdate, ctx: Ctx) -> AssistantConfigModel:
    """Change the assistant section of platybus.yml (typed secrets go to .env)."""
    update = {k: getattr(body, k) for k in body.model_fields_set}
    project = save_config(ctx.project, update)
    _apply(ctx, project)
    return AssistantConfigModel.model_validate(service.config_view(ctx.project))


@router.post("/assistant/config:test", response_model=ConfigTestResult)
def test_config(ctx: Ctx) -> ConfigTestResult:
    """Send a tiny prompt to the configured provider."""
    return ConfigTestResult.model_validate(service.test_config(ctx.project))


# ---------------------------------------------------------------------- conversations
def _summary(data: dict[str, Any]) -> ConversationSummary:
    return ConversationSummary.model_validate(ConversationStore.summary(data))


@router.get("/assistant/conversations", response_model=list[ConversationSummary])
def list_conversations(ctx: Ctx) -> list[ConversationSummary]:
    """Conversations, most recently updated first."""
    return [ConversationSummary.model_validate(c) for c in ConversationStore(ctx.project).list()]


@router.post("/assistant/conversations", response_model=ConversationSummary, status_code=201)
def create_conversation(ctx: Ctx, body: ConversationCreate | None = None) -> ConversationSummary:
    """Start a conversation (titled after the first message unless a title is given)."""
    title = body.title if body else None
    return _summary(ConversationStore(ctx.project).create(title))


@router.get(
    "/assistant/conversations/{conversation_id}",
    response_model=ConversationDetail,
    responses=_ERRORS,
)
def get_conversation(conversation_id: str, ctx: Ctx) -> ConversationDetail:
    """A conversation with its messages."""
    data = ConversationStore(ctx.project).get(conversation_id)
    summary = ConversationStore.summary(data)
    messages = [public_message(m) for m in data.get("messages") or []]
    return ConversationDetail.model_validate(
        {k: v for k, v in summary.items() if k != "message_count"} | {"messages": messages}
    )


@router.patch(
    "/assistant/conversations/{conversation_id}",
    response_model=ConversationSummary,
    responses=_ERRORS,
)
def rename_conversation(
    conversation_id: str, body: ConversationRename, ctx: Ctx
) -> ConversationSummary:
    """Rename a conversation."""
    return _summary(ConversationStore(ctx.project).rename(conversation_id, body.title))


@router.delete("/assistant/conversations/{conversation_id}", status_code=204, responses=_ERRORS)
def delete_conversation(conversation_id: str, ctx: Ctx) -> Response:
    """Delete a conversation."""
    ConversationStore(ctx.project).delete(conversation_id)
    return Response(status_code=204)


def _sse(name: str, data: dict[str, Any]) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {name}\ndata: {payload}\n\n".encode()


async def stream_events(events: Iterator[Event], cancel: threading.Event) -> AsyncIterator[bytes]:
    """Run the (blocking) agent loop in a thread and relay its events as SSE.

    When the client goes away the response task is cancelled: ``cancel`` is set, and the
    loop stops at its next check, saving what it has.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Event | None] = asyncio.Queue()

    def put(item: Event | None) -> None:
        with contextlib.suppress(RuntimeError):  # the event loop is gone
            loop.call_soon_threadsafe(queue.put_nowait, item)

    def worker() -> None:
        try:
            for event in events:
                put(event)
        except Exception:  # the agent reports its own errors; this is a last resort
            log.exception("assistant stream failed")
            put(("error", {"code": "internal_error", "message": "internal error"}))
        finally:
            put(None)

    thread = threading.Thread(target=worker, name="platybus-assistant", daemon=True)
    thread.start()
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE)
            except TimeoutError:
                yield b": keep-alive\n\n"
                continue
            if item is None:
                break
            yield _sse(*item)
    finally:
        cancel.set()


@router.post(
    "/assistant/conversations/{conversation_id}/messages",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "Server-sent events: message, text, tool_call, tool_result, done, "
            "error (see docs/assistant.md).",
        },
        **_ERRORS,
    },
)
def send_message(conversation_id: str, body: MessageCreate, ctx: Ctx) -> StreamingResponse:
    """Send a message and stream the assistant's answer as server-sent events."""
    cancel = threading.Event()
    hub_root = ctx.hub.hub.root if ctx.hub is not None else None
    events = service.answer(
        ctx.project, ctx.engine, conversation_id, body.content, cancel=cancel, hub_root=hub_root
    )
    return StreamingResponse(
        stream_events(events, cancel),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------- MCP info
@router.get("/assistant/mcp", response_model=McpInfo)
def mcp_info(request: Request, ctx: Ctx) -> McpInfo:
    """How to connect an MCP client (Claude Desktop, Cursor, ...) to this project."""
    project = ctx.project
    base = str(request.base_url).rstrip("/")
    http_url = f"{base}/mcp/{project.name}"
    args = ["mcp", "--project", str(project.root)]
    key = f"platybus-{project.name}"
    token = bool(ctx.hub.hub.config.server.token) if ctx.hub is not None else False
    http_entry: dict[str, Any] = {"url": http_url}
    if token:
        http_entry["headers"] = {"Authorization": "Bearer <server.token>"}
    desktop = {"mcpServers": {key: {"command": "platybus", "args": args}}}
    cursor = {"mcpServers": {key: http_entry}}
    return McpInfo.model_validate(
        {
            "http_url": http_url,
            "stdio": {"command": "platybus", "args": args},
            "tools": service.mcp_tools(project),
            "client_snippets": {
                "claude_desktop": json.dumps(desktop, indent=2),
                "cursor": json.dumps(cursor, indent=2),
            },
            "auth": token,
        }
    )


# ---------------------------------------------------------------------- skills
@hub_router.get("/api/skills/marketplace", response_model=list[MarketplaceSkillModel])
def marketplace(
    request: Request,
    project: Annotated[
        str | None, Query(description="Project whose remote index and installs to use.")
    ] = None,
) -> list[MarketplaceSkillModel]:
    """Installable skills: bundled with plugins, plus the project's remote index."""
    hub = get_hub(request)
    project_id = project or hub.default_id()
    target = hub.get(project_id).project if project_id else None
    return [MarketplaceSkillModel.model_validate(s) for s in service.marketplace_view(target)]


@router.get("/skills", response_model=list[ProjectSkillModel])
def list_skills(ctx: Ctx) -> list[ProjectSkillModel]:
    """Skills installed in the project (skills/<name>/SKILL.md)."""
    return [
        ProjectSkillModel.model_validate(service.skill_view(s))
        for s in skills_service.project_skills(ctx.project)
    ]


def _detail(ctx: AppContext, name: str) -> ProjectSkillDetail:
    item = skills_service.get_project_skill(ctx.project, name)
    return ProjectSkillDetail.model_validate(service.skill_view(item, content=True))


@router.get("/skills/{name}", response_model=ProjectSkillDetail, responses=_ERRORS)
def get_skill(name: str, ctx: Ctx) -> ProjectSkillDetail:
    """One skill with its instructions."""
    return _detail(ctx, name)


@router.post(
    "/skills",
    response_model=ProjectSkillDetail,
    status_code=201,
    responses={**_ERRORS, 409: {"model": ErrorResponse}},
)
def install_skill(body: SkillCreate, ctx: Ctx) -> ProjectSkillDetail:
    """Install a marketplace skill (``{name}``) or create a custom one (``{name, content}``)."""
    _apply(ctx, service.install_skill(ctx.project, body.name, body.content))
    return _detail(ctx, body.name)


@router.patch("/skills/{name}", response_model=ProjectSkillDetail, responses=_ERRORS)
def update_skill(name: str, body: SkillUpdate, ctx: Ctx) -> ProjectSkillDetail:
    """Enable/disable a skill or replace its instructions."""
    _apply(ctx, service.update_skill(ctx.project, name, enabled=body.enabled, content=body.content))
    return _detail(ctx, name)


@router.delete("/skills/{name}", status_code=204, responses=_ERRORS)
def delete_skill(name: str, ctx: Ctx) -> Response:
    """Remove a skill folder from the project."""
    _apply(ctx, service.remove_skill(ctx.project, name))
    return Response(status_code=204)
