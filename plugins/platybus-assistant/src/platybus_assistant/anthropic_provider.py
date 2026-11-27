"""Anthropic Messages API provider (streaming, tool use, prompt caching)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, ConfigDict, Field

from platybus.assistant.base import (
    AssistantTurn,
    ModelRequest,
    ProviderContext,
    ProviderEvent,
    TextDelta,
    ToolCall,
    ToolResultsTurn,
    TurnEnd,
    Usage,
    UserTurn,
)
from platybus.errors import AssistantError
from platybus_assistant._http import api_message, http_client, short

KEY = "anthropic"
MODELS = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5")
DEFAULT_MODEL = "claude-sonnet-5-5"
#: Models that accept server-side refusal fallbacks (beta), and the beta flag.
FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicSettings(BaseModel):
    """``assistant.settings`` for the Anthropic provider."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(
        None, description="API key (default: the ANTHROPIC_API_KEY environment variable)."
    )
    base_url: str | None = Field(
        None, description="API base URL, for a proxy or gateway (default: Anthropic's API)."
    )
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = Field(
        None, description="Reasoning effort (output_config.effort); default: the model's."
    )
    refusal_fallback: bool = Field(
        True,
        description="Let the API retry a declined request on a fallback model "
        "(server-side fallbacks beta; only for models that support it).",
    )


def _messages(turns: Any) -> list[dict[str, Any]]:
    """Provider-neutral turns → Messages API ``messages`` (same-role turns merged)."""
    messages: list[dict[str, Any]] = []

    def add(role: str, content: list[dict[str, Any]]) -> None:
        if not content:
            return
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"].extend(content)
        else:
            messages.append({"role": role, "content": list(content)})

    for turn in turns:
        if isinstance(turn, UserTurn):
            add("user", [{"type": "text", "text": turn.text}])
        elif isinstance(turn, AssistantTurn):
            if turn.raw_provider == KEY and isinstance(turn.raw, list) and turn.raw:
                add("assistant", [dict(block) for block in turn.raw])
                continue
            content: list[dict[str, Any]] = []
            for block in turn.blocks:
                if block.get("type") == "text" and block.get("text"):
                    content.append({"type": "text", "text": block["text"]})
                elif block.get("type") == "tool_call":
                    content.append(
                        {
                            "type": "tool_use",
                            "id": block["id"],
                            "name": block["name"],
                            "input": block.get("input") or {},
                        }
                    )
            add("assistant", content)
        elif isinstance(turn, ToolResultsTurn):
            add(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": r.tool_call_id,
                        "content": r.content or "(empty)",
                        "is_error": r.is_error,
                    }
                    for r in turn.results
                ],
            )
    return messages


def _error(exc: anthropic.AnthropicError) -> AssistantError:
    if isinstance(exc, anthropic.AuthenticationError):
        return AssistantError("Anthropic API: authentication failed (check the API key)")
    if isinstance(exc, anthropic.RateLimitError):
        return AssistantError("Anthropic API: rate limited, try again later")
    if isinstance(exc, anthropic.APIStatusError):
        message = api_message(exc.body, exc.message)
        return AssistantError(f"Anthropic API error {exc.status_code}: {short(message)}")
    if isinstance(exc, anthropic.APITimeoutError):
        return AssistantError("Anthropic API: the request timed out")
    if isinstance(exc, anthropic.APIConnectionError):
        return AssistantError("Anthropic API: cannot connect (check the network or base_url)")
    return AssistantError(f"Anthropic API: {short(str(exc))}")


class AnthropicProvider:
    key = KEY

    def __init__(self, context: ProviderContext) -> None:
        settings = context.settings
        self.settings = (
            settings
            if isinstance(settings, AnthropicSettings)
            else AnthropicSettings.model_validate({})
        )
        self.client = anthropic.Anthropic(
            api_key=context.api_key,
            base_url=self.settings.base_url or None,
            timeout=context.timeout,
            max_retries=2,
            http_client=http_client(),
        )

    def _params(self, request: ModelRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [{"type": "text", "text": request.system}],
            "messages": _messages(request.turns),
            # Tools and the system prompt are stable: cache the prefix.
            "cache_control": {"type": "ephemeral"},
        }
        if request.tools:
            params["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in request.tools
            ]
        if self.settings.effort:
            params["output_config"] = {"effort": self.settings.effort}
        return params

    def stream(self, request: ModelRequest) -> Iterator[ProviderEvent]:
        params = self._params(request)
        try:
            if self.settings.refusal_fallback and request.model in FALLBACK_MODELS:
                manager: Any = self.client.beta.messages.stream(
                    **params, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                manager = self.client.messages.stream(**params)
            with manager as stream:
                for event in stream:
                    if event.type == "text" and event.text:
                        yield TextDelta(event.text)
                final = stream.get_final_message()
        except anthropic.AnthropicError as exc:
            raise _error(exc) from None
        raw: list[dict[str, Any]] = []
        for block in final.content:
            raw.append(block.to_dict())
            if block.type == "tool_use":
                yield ToolCall(block.id, block.name, dict(block.input or {}))
        usage = final.usage
        input_tokens = (
            (usage.input_tokens or 0)
            + (getattr(usage, "cache_read_input_tokens", None) or 0)
            + (getattr(usage, "cache_creation_input_tokens", None) or 0)
        )
        yield TurnEnd(
            stop_reason=str(final.stop_reason or "end_turn"),
            usage=Usage(input_tokens, usage.output_tokens or 0),
            raw=raw,
        )

    def close(self) -> None:
        self.client.close()


def factory(context: ProviderContext) -> AnthropicProvider:
    return AnthropicProvider(context)
