"""Models of the assistant, skills and MCP endpoints."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from platybus.config.assistant import SKILL_NAME_PATTERN
from platybus.server.schemas.sql import JsonValue


# ---------------------------------------------------------------------- providers / config
class AssistantProviderModel(BaseModel):
    key: str = Field(..., description="Provider id used in assistant.provider.")
    title: str
    description: str = ""
    plugin: str = Field(..., description="Plugin that provides it.")
    settings_schema: dict[str, Any] | None = Field(
        None, description="JSON Schema of assistant.settings for this provider."
    )
    models: list[str] = Field(default_factory=list, description="Suggested model ids.")
    default_model: str | None = None
    requires_key: bool = True
    key_env: str | None = Field(
        None, description="Environment variable used when no api_key is set."
    )
    help: str | None = None


class AssistantConfigModel(BaseModel):
    enabled: bool
    provider: str | None
    model: str | None
    effective_model: str | None = Field(
        None, description="The model used: model, or the provider's default."
    )
    settings: dict[str, Any] = Field(
        default_factory=dict, description='Provider settings; secrets read "********" when set.'
    )
    allow_dashboard_writes: bool
    max_steps: int
    row_limit: int
    max_output_tokens: int = 16_000
    tool_output_chars: int = 20_000
    skills_enabled: list[str] = Field(
        default_factory=list, description="Installed project skills the assistant may load."
    )
    marketplace_url: str | None
    configured: bool = Field(..., description="Provider, key and model are usable.")
    ready: bool = Field(False, description="Configured and enabled.")
    problems: list[str] = Field(default_factory=list)


class AssistantConfigUpdate(BaseModel):
    """Fields to change; fields left out are kept."""

    enabled: bool | None = None
    provider: str | None = None
    model: str | None = None
    settings: dict[str, Any] | None = Field(
        None,
        description='Provider settings. Secrets go to .env; "********" or leaving the key '
        "out keeps the stored one, an empty value removes it.",
    )
    allow_dashboard_writes: bool | None = None
    max_steps: Annotated[int, Field(ge=1, le=50)] | None = None
    row_limit: Annotated[int, Field(ge=1, le=10_000)] | None = None
    max_output_tokens: Annotated[int, Field(ge=256, le=128_000)] | None = None
    tool_output_chars: Annotated[int, Field(ge=1_000, le=200_000)] | None = None
    skills_enabled: list[Annotated[str, Field(pattern=SKILL_NAME_PATTERN)]] | None = None
    marketplace_url: str | None = None


class ConfigTestResult(BaseModel):
    ok: bool
    message: str
    model: str | None = None


# ---------------------------------------------------------------------- messages
class ColumnInfo(BaseModel):
    name: str
    type: str


class TableData(BaseModel):
    kind: Literal["table"] = "table"
    columns: list[ColumnInfo]
    rows: list[list[JsonValue]]
    row_count: int
    truncated: bool
    sql: str


class DashboardData(BaseModel):
    kind: Literal["dashboard"] = "dashboard"
    name: str
    title: str
    path: str
    url: str = Field(..., description="UI route of the dashboard.")


class LogData(BaseModel):
    kind: Literal["log"] = "log"
    source: str
    lines: list[str]


class JsonData(BaseModel):
    kind: Literal["json"] = "json"
    value: JsonValue


ToolData = Annotated[TableData | DashboardData | LogData | JsonData, Field(discriminator="kind")]


class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolCallBlock(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    input: dict[str, JsonValue]


class ToolResultBlock(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    name: str
    ok: bool
    summary: str
    data: ToolData | None = None


Block = Annotated[TextBlock | ToolCallBlock | ToolResultBlock, Field(discriminator="type")]


class MessageModel(BaseModel):
    id: str
    role: Literal["user", "assistant"]
    created_at: str
    content: list[Block]


class ConversationSummary(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int


class ConversationDetail(BaseModel):
    id: str
    title: str
    created_at: str
    updated_at: str
    messages: list[MessageModel]


class ConversationCreate(BaseModel):
    title: str | None = Field(None, max_length=200)


class ConversationRename(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=100_000, description="The user's message.")


# ---------------------------------------------------------------------- skills
SkillSourceLiteral = Literal["bundled", "remote", "custom"]


class MarketplaceSkillModel(BaseModel):
    name: str
    title: str
    description: str
    version: str
    tags: list[str]
    author: str | None = None
    source: Literal["bundled", "remote"]
    plugin: str | None = None
    installed: bool


class ProjectSkillModel(BaseModel):
    name: str
    title: str
    description: str
    version: str
    tags: list[str]
    author: str | None = None
    source: SkillSourceLiteral
    enabled: bool
    error: str | None = Field(None, description="Why the SKILL.md is invalid (then disabled).")


class ProjectSkillDetail(ProjectSkillModel):
    content: str = Field(
        ..., description="The whole SKILL.md: YAML front matter followed by the instructions."
    )


class SkillCreate(BaseModel):
    name: str = Field(..., pattern=SKILL_NAME_PATTERN)
    content: str | None = Field(
        None,
        max_length=64 * 1024,
        description="Custom skill: a whole SKILL.md (front matter + body) or just the body. "
        "Omit to install the skill from the marketplace.",
    )


class SkillUpdate(BaseModel):
    enabled: bool | None = None
    content: str | None = Field(None, max_length=64 * 1024)


# ---------------------------------------------------------------------- MCP
class McpStdio(BaseModel):
    command: str
    args: list[str]


class McpTool(BaseModel):
    name: str
    description: str
    read_only: bool


class McpSnippets(BaseModel):
    claude_desktop: str
    cursor: str


class McpInfo(BaseModel):
    http_url: str = Field(..., description="Streamable HTTP endpoint of this project.")
    stdio: McpStdio
    tools: list[McpTool]
    client_snippets: McpSnippets
    auth: bool = Field(False, description="Whether the endpoint needs the server's bearer token.")
