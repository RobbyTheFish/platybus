"""Provider adapters against mocked HTTP (httpx2.MockTransport): no network, no real keys."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest

import platybus_assistant._http as http
from platybus.assistant.base import (
    AssistantTurn,
    ModelRequest,
    ProviderContext,
    TextDelta,
    ToolCall,
    ToolResultContent,
    ToolResultsTurn,
    ToolSpec,
    TurnEnd,
    UserTurn,
)
from platybus.errors import AssistantError
from platybus_assistant.anthropic_provider import AnthropicProvider, AnthropicSettings
from platybus_assistant.openai_provider import (
    OllamaSettings,
    OpenAICompatibleProvider,
    OpenAISettings,
)

TOOLS = (
    ToolSpec(
        "run_sql",
        "Run SQL.",
        {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
    ),
)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A fake HTTP backend: ``state["respond"]`` builds the response, requests are recorded."""
    state: dict[str, Any] = {"requests": [], "respond": None}

    def handler(request: httpx2.Request) -> httpx2.Response:
        state["requests"].append(request)
        respond: Callable[[httpx2.Request], httpx2.Response] = state["respond"]
        return respond(request)

    monkeypatch.setattr(
        http,
        "HTTP_CLIENT_FACTORY",
        lambda: httpx2.Client(transport=httpx2.MockTransport(handler)),
    )
    yield state


def sse(events: list[tuple[str | None, Any]]) -> httpx2.Response:
    lines = []
    for name, data in events:
        if name:
            lines.append(f"event: {name}")
        lines.append(f"data: {data if isinstance(data, str) else json.dumps(data)}")
        lines.append("")
    return httpx2.Response(
        200, content="\n".join(lines).encode(), headers={"content-type": "text/event-stream"}
    )


def request(model: str, turns: Any) -> ModelRequest:
    return ModelRequest(model=model, system="SYSTEM", turns=turns, tools=TOOLS, max_tokens=1000)


# ---------------------------------------------------------------------- Anthropic
def anthropic_stream(stop_reason: str = "tool_use") -> httpx2.Response:
    def block(index: int, block: dict[str, Any]) -> tuple[str, Any]:
        return "content_block_start", {
            "type": "content_block_start",
            "index": index,
            "content_block": block,
        }

    def delta(index: int, delta: dict[str, Any]) -> tuple[str, Any]:
        return "content_block_delta", {
            "type": "content_block_delta",
            "index": index,
            "delta": delta,
        }

    def stop(index: int) -> tuple[str, Any]:
        return "content_block_stop", {"type": "content_block_stop", "index": index}

    return sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "model": "claude-sonnet-5-5",
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {"input_tokens": 12, "output_tokens": 1},
                    },
                },
            ),
            block(0, {"type": "text", "text": ""}),
            delta(0, {"type": "text_delta", "text": "Let me "}),
            delta(0, {"type": "text_delta", "text": "check."}),
            stop(0),
            block(1, {"type": "tool_use", "id": "toolu_1", "name": "run_sql", "input": {}}),
            delta(1, {"type": "input_json_delta", "partial_json": '{"sql": "sel'}),
            delta(1, {"type": "input_json_delta", "partial_json": 'ect 1"}'}),
            stop(1),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                    "usage": {"output_tokens": 20},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
    )


def anthropic(settings: dict[str, Any] | None = None) -> AnthropicProvider:
    return AnthropicProvider(
        ProviderContext(
            settings=AnthropicSettings.model_validate(
                {"base_url": "https://api.test", **(settings or {})}
            ),
            environ={},
            api_key="test-key",
        )
    )


def test_anthropic_streams_text_and_tool_calls(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: anthropic_stream()
    provider = anthropic({"effort": "low"})
    history = [
        UserTurn("first question"),
        AssistantTurn(
            (
                {"type": "text", "text": "old"},
                {"type": "tool_call", "id": "t0", "name": "run_sql", "input": {"sql": "select 0"}},
            ),
            raw=[
                {"type": "thinking", "thinking": "", "signature": "sig"},
                {"type": "text", "text": "old"},
                {"type": "tool_use", "id": "t0", "name": "run_sql", "input": {"sql": "select 0"}},
            ],
            raw_provider="anthropic",
        ),
        ToolResultsTurn((ToolResultContent("t0", "run_sql", "[[0]]", False),)),
        UserTurn("next"),
    ]
    events = list(provider.stream(request("claude-sonnet-5-5", history)))
    assert events[:2] == [TextDelta("Let me "), TextDelta("check.")]
    assert events[2] == ToolCall("toolu_1", "run_sql", {"sql": "select 1"})
    end = events[3]
    assert isinstance(end, TurnEnd) and end.stop_reason == "tool_use"
    assert end.usage is not None and end.usage.output_tokens == 20
    assert end.raw == [
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "id": "toolu_1", "name": "run_sql", "input": {"sql": "select 1"}},
    ]

    sent = server["requests"][0]
    assert sent.url.path == "/v1/messages"
    assert sent.headers["authorization"] == "Bearer test-key"
    assert "server-side-fallback" in sent.headers.get("anthropic-beta", "")
    body = json.loads(sent.content)
    assert body["model"] == "claude-sonnet-5-5" and body["stream"] is True
    assert body["fallbacks"] == "default"
    assert body["system"] == [{"type": "text", "text": "SYSTEM"}]
    assert body["tools"][0]["name"] == "run_sql"
    assert body["output_config"] == {"effort": "low"}
    assert body["cache_control"] == {"type": "ephemeral"}
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["user", "assistant", "user"]
    # Raw blocks (thinking signatures) are replayed unchanged; results then the new question.
    assert body["messages"][1]["content"][0]["signature"] == "sig"
    assert [b["type"] for b in body["messages"][2]["content"]] == ["tool_result", "text"]
    assert body["messages"][2]["content"][0]["tool_use_id"] == "t0"


def test_anthropic_rebuilds_foreign_turns_and_skips_fallbacks(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: anthropic_stream("end_turn")
    provider = anthropic({"refusal_fallback": False})
    turns = [
        UserTurn("q"),
        AssistantTurn(
            ({"type": "tool_call", "id": "call_9", "name": "run_sql", "input": {"sql": "x"}},),
            raw=None,
            raw_provider="openai",
        ),
        ToolResultsTurn((ToolResultContent("call_9", "run_sql", "boom", True),)),
    ]
    list(provider.stream(request("claude-haiku-5-5", turns)))
    sent = server["requests"][0]
    assert "anthropic-beta" not in sent.headers
    body = json.loads(sent.content)
    assert "fallbacks" not in body
    assert body["messages"][1]["content"] == [
        {"type": "tool_use", "id": "call_9", "name": "run_sql", "input": {"sql": "x"}}
    ]
    assert body["messages"][2]["content"][0]["is_error"] is True


def test_anthropic_errors_are_readable_and_keyless(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: httpx2.Response(
        401,
        json={
            "type": "error",
            "error": {"type": "authentication_error", "message": "invalid x-api-key"},
        },
    )
    with pytest.raises(AssistantError, match="authentication failed") as info:
        list(anthropic().stream(request("claude-sonnet-5-5", [UserTurn("hi")])))
    assert "test-key" not in info.value.message

    server["respond"] = lambda _: httpx2.Response(
        400,
        json={"type": "error", "error": {"type": "invalid_request_error", "message": "bad model"}},
    )
    with pytest.raises(AssistantError, match="400: bad model"):
        list(anthropic().stream(request("nope", [UserTurn("hi")])))


# ---------------------------------------------------------------------- OpenAI-compatible
def chunk(
    delta: dict[str, Any] | None = None, finish: str | None = None, usage: Any = None
) -> dict[str, Any]:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    data: dict[str, Any] = {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "m",
        "choices": choices,
    }
    if usage is not None:
        data["usage"] = usage
    return data


def openai_stream() -> httpx2.Response:
    return sse(
        [
            (None, chunk({"role": "assistant", "content": "Look"})),
            (None, chunk({"content": "ing."})),
            (
                None,
                chunk(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "run_sql", "arguments": '{"sql"'},
                            }
                        ]
                    }
                ),
            ),
            (
                None,
                chunk({"tool_calls": [{"index": 0, "function": {"arguments": ': "select 1"}'}}]}),
            ),
            (None, chunk({}, finish="tool_calls")),
            (
                None,
                chunk(None, usage={"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12}),
            ),
            (None, "[DONE]"),
        ]
    )


def test_openai_compatible_streams_tool_calls(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: openai_stream()
    provider = OpenAICompatibleProvider(
        ProviderContext(
            settings=OpenAISettings.model_validate({"base_url": "http://127.0.0.1:8000/v1"}),
            environ={},
            api_key="test-key",
        )
    )
    turns = [
        UserTurn("q"),
        AssistantTurn(
            (
                {"type": "text", "text": "a"},
                {"type": "tool_call", "id": "t0", "name": "run_sql", "input": {"sql": "x"}},
            ),
        ),
        ToolResultsTurn((ToolResultContent("t0", "run_sql", "boom", True),)),
        UserTurn("again"),
    ]
    events = list(provider.stream(request("my-model", turns)))
    assert events[:2] == [TextDelta("Look"), TextDelta("ing.")]
    assert events[2] == ToolCall("call_1", "run_sql", {"sql": "select 1"})
    end = events[3]
    assert isinstance(end, TurnEnd) and end.stop_reason == "tool_use"
    assert end.usage is not None and (end.usage.input_tokens, end.usage.output_tokens) == (5, 7)

    sent = server["requests"][0]
    assert str(sent.url) == "http://127.0.0.1:8000/v1/chat/completions"
    assert sent.headers["authorization"] == "Bearer test-key"
    body = json.loads(sent.content)
    assert body["stream"] is True and body["max_completion_tokens"] == 1000
    assert body["stream_options"] == {"include_usage": True}
    assert body["tools"][0]["function"]["name"] == "run_sql"
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "user"]
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"sql": "x"}'
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "t0", "content": "ERROR: boom"}


def test_ollama_preset(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: sse(
        [(None, chunk({"content": "hi"})), (None, chunk({}, finish="stop")), (None, "[DONE]")]
    )
    provider = OpenAICompatibleProvider(
        ProviderContext(settings=OllamaSettings.model_validate({}), environ={}),
        key="ollama",
        title="Ollama",
    )
    events = list(provider.stream(request("qwen3", [UserTurn("hi")])))
    assert events == [TextDelta("hi"), TurnEnd("end_turn", None)]
    sent = server["requests"][0]
    assert str(sent.url) == "http://127.0.0.1:11434/v1/chat/completions"
    body = json.loads(sent.content)
    assert body["max_tokens"] == 1000 and "stream_options" not in body


def test_openai_errors(server: dict[str, Any]) -> None:
    server["respond"] = lambda _: httpx2.Response(429, json={"error": {"message": "slow down"}})
    provider = OpenAICompatibleProvider(
        ProviderContext(
            settings=OpenAISettings.model_validate({"base_url": "http://127.0.0.1:1/v1"}),
            environ={},
            api_key="k",
        )
    )
    provider.client = provider.client.with_options(max_retries=0)
    with pytest.raises(AssistantError, match="rate limited"):
        list(provider.stream(request("m", [UserTurn("hi")])))
