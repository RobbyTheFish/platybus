"""OpenAI-compatible Chat Completions provider (OpenAI, OpenRouter, vLLM, LM Studio, Ollama)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

import openai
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

KEY = "openai"
OLLAMA_KEY = "ollama"
OLLAMA_URL = "http://127.0.0.1:11434/v1"
_STOP_REASONS = {
    "stop": "end_turn",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "length": "max_tokens",
    "content_filter": "refusal",
}


class OpenAISettings(BaseModel):
    """``assistant.settings`` for an OpenAI-compatible API."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(
        None, description="API key (default: the OPENAI_API_KEY environment variable)."
    )
    base_url: str | None = Field(
        None,
        description="Base URL of the Chat Completions API, e.g. https://openrouter.ai/api/v1 "
        "or http://127.0.0.1:8000/v1 (default: OpenAI).",
    )
    max_tokens_param: Literal["max_completion_tokens", "max_tokens", "none"] = Field(
        "max_completion_tokens",
        description="How the output limit is sent: OpenAI uses max_completion_tokens, many "
        "compatible servers max_tokens.",
    )
    stream_usage: bool = Field(
        True, description="Ask for token usage in the stream (stream_options.include_usage)."
    )


class OllamaSettings(OpenAISettings):
    """``assistant.settings`` for a local Ollama (its OpenAI-compatible /v1 endpoint)."""

    base_url: str | None = Field(OLLAMA_URL, description="Ollama's OpenAI-compatible endpoint.")
    max_tokens_param: Literal["max_completion_tokens", "max_tokens", "none"] = Field(
        "max_tokens", description="How the output limit is sent."
    )
    stream_usage: bool = Field(False, description="Ask for token usage in the stream.")


def _messages(system: str, turns: Any) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in turns:
        if isinstance(turn, UserTurn):
            messages.append({"role": "user", "content": turn.text})
        elif isinstance(turn, AssistantTurn):
            calls = [
                {
                    "id": block["id"],
                    "type": "function",
                    "function": {
                        "name": block["name"],
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                }
                for block in turn.tool_calls
            ]
            message: dict[str, Any] = {"role": "assistant", "content": turn.text or None}
            if calls:
                message["tool_calls"] = calls
            if turn.text or calls:
                messages.append(message)
        elif isinstance(turn, ToolResultsTurn):
            for result in turn.results:
                content = result.content or "(empty)"
                if result.is_error:
                    content = f"ERROR: {content}"
                messages.append(
                    {"role": "tool", "tool_call_id": result.tool_call_id, "content": content}
                )
    return messages


@dataclass
class _PendingCall:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


def _error(exc: openai.OpenAIError, title: str) -> AssistantError:
    if isinstance(exc, openai.AuthenticationError):
        return AssistantError(f"{title}: authentication failed (check the API key)")
    if isinstance(exc, openai.RateLimitError):
        return AssistantError(f"{title}: rate limited, try again later")
    if isinstance(exc, openai.APIStatusError):
        message = api_message(exc.body, exc.message)
        return AssistantError(f"{title} error {exc.status_code}: {short(message)}")
    if isinstance(exc, openai.APITimeoutError):
        return AssistantError(f"{title}: the request timed out")
    if isinstance(exc, openai.APIConnectionError):
        return AssistantError(f"{title}: cannot connect (check the network or base_url)")
    return AssistantError(f"{title}: {short(str(exc))}")


class OpenAICompatibleProvider:
    def __init__(self, context: ProviderContext, *, key: str = KEY, title: str = "OpenAI") -> None:
        self.key = key
        self.title = title
        settings = context.settings
        self.settings = (
            settings if isinstance(settings, OpenAISettings) else OpenAISettings.model_validate({})
        )
        self.client = openai.OpenAI(
            # Local servers need no key, but the SDK requires a non-empty one.
            api_key=context.api_key or "not-needed",
            base_url=self.settings.base_url or None,
            timeout=context.timeout,
            max_retries=2,
            http_client=http_client(),
        )

    def _params(self, request: ModelRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": request.model,
            "messages": _messages(request.system, request.turns),
            "stream": True,
        }
        if request.tools:
            params["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.input_schema,
                    },
                }
                for t in request.tools
            ]
        if self.settings.max_tokens_param != "none":
            params[self.settings.max_tokens_param] = request.max_tokens
        if self.settings.stream_usage:
            params["stream_options"] = {"include_usage": True}
        return params

    def stream(self, request: ModelRequest) -> Iterator[ProviderEvent]:
        calls: dict[int, _PendingCall] = {}
        finish: str | None = None
        usage: Usage | None = None
        try:
            stream = self.client.chat.completions.create(**self._params(request))
            try:
                for chunk in stream:
                    if chunk.usage is not None:
                        usage = Usage(
                            chunk.usage.prompt_tokens or 0, chunk.usage.completion_tokens or 0
                        )
                    for choice in chunk.choices:
                        delta = choice.delta
                        if delta is not None and delta.content:
                            yield TextDelta(delta.content)
                        for call in (delta.tool_calls if delta is not None else None) or []:
                            pending = calls.setdefault(call.index, _PendingCall())
                            if call.id:
                                pending.id = call.id
                            if call.function is not None:
                                if call.function.name:
                                    pending.name += call.function.name
                                if call.function.arguments:
                                    pending.arguments.append(call.function.arguments)
                        if choice.finish_reason:
                            finish = choice.finish_reason
            finally:
                stream.close()
        except openai.OpenAIError as exc:
            raise _error(exc, self.title) from None
        for index in sorted(calls):
            pending = calls[index]
            text = "".join(pending.arguments).strip() or "{}"
            try:
                arguments = json.loads(text)
            except ValueError:
                arguments = {"__invalid_json__": text[:200]}
            if not isinstance(arguments, dict):
                arguments = {"__invalid_json__": text[:200]}
            yield ToolCall(pending.id or f"call_{index}", pending.name, arguments)
        stop = _STOP_REASONS.get(finish or "stop", finish or "end_turn")
        if calls and stop == "end_turn":
            stop = "tool_use"  # some servers report "stop" after tool calls
        yield TurnEnd(stop_reason=stop, usage=usage)

    def close(self) -> None:
        self.client.close()


def openai_factory(context: ProviderContext) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(context)


def ollama_factory(context: ProviderContext) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(context, key=OLLAMA_KEY, title="Ollama")
