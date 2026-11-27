"""``assistant:`` section of ``platybus.yml`` — the project's AI assistant."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from platybus.config.base import StrictModel

#: Name of a skill folder: lower-case words joined by dashes (``sql-analyst``).
SKILL_NAME_PATTERN = r"^[a-z0-9][a-z0-9\-]{0,63}$"


class AssistantConfig(StrictModel):
    """Chat assistant and MCP tools of a project (see docs/assistant.md)."""

    enabled: bool = Field(
        False, description="Offer the assistant chat in the UI and `platybus assistant ask`."
    )
    provider: str | None = Field(
        None,
        description="LLM provider: anthropic, openai (any OpenAI-compatible API) or ollama. "
        "Providers come from plugins (`platybus plugins`).",
    )
    model: str | None = Field(
        None, description="Model id, e.g. claude-sonnet-5-5 (default: the provider's default)."
    )
    settings: dict[str, Any] = Field(
        default_factory=dict,
        description="Provider settings, e.g. base_url and api_key. Secrets must be ${ENV} "
        "references (the UI writes typed keys to .env).",
    )
    allow_dashboard_writes: bool = Field(
        False,
        description="Let the assistant (and MCP clients) create and update native dashboards "
        "in dashboards/. Everything else it does is read-only.",
    )
    max_steps: Annotated[int, Field(ge=1, le=50)] = Field(
        12, description="Maximum model calls (tool-use rounds) per answer."
    )
    row_limit: Annotated[int, Field(ge=1, le=10_000)] = Field(
        200, description="Maximum rows a run_sql tool call returns."
    )
    max_output_tokens: Annotated[int, Field(ge=256, le=128_000)] = Field(
        16_000, description="Maximum tokens the model may generate per call."
    )
    tool_output_chars: Annotated[int, Field(ge=1_000, le=200_000)] = Field(
        20_000, description="Maximum characters of one tool result sent back to the model."
    )
    skills_enabled: list[Annotated[str, Field(pattern=SKILL_NAME_PATTERN)]] | None = Field(
        None,
        description="Project skills (skills/<name>/SKILL.md) the assistant may load. "
        "Unset = every installed skill; [] = none.",
    )
    marketplace_url: str | None = Field(
        None,
        description='Optional remote skills index: JSON {"skills": [{name, title, description, '
        "version, tags, author, url}]} where url points at a raw SKILL.md.",
    )
