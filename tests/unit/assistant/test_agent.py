from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any

import pytest

from platybus.assistant.agent import NOT_RUN, Agent, turns_from
from platybus.assistant.base import (
    AssistantTurn,
    ModelRequest,
    ProviderEvent,
    TextDelta,
    ToolResultsTurn,
    TurnEnd,
    Usage,
    UserTurn,
)
from platybus.assistant.conversations import ConversationStore
from platybus.assistant.service import answer, tool_context
from platybus.assistant.settings import save_config
from platybus.config import Project
from platybus.engine import Engine
from platybus.errors import AssistantError, AssistantNotConfiguredError, NotFoundError

from .conftest import FakeLLM, FakeProvider, call, say


def _run(
    project: Project, engine: Engine, text: str, cid: str | None = None
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    store = ConversationStore(project)
    cid = cid or str(store.create()["id"])
    return cid, list(answer(project, engine, cid, text))


def test_multi_step_tool_use(assistant_project: Project, engine: Engine, llm: FakeLLM) -> None:
    llm.scripts = [
        call("list_tables", {"schema": "raw"}, "c1", text="Let me look."),
        call("run_sql", {"sql": "select 42 as answer"}, "c2"),
        say("The answer is 42."),
    ]
    cid, events = _run(assistant_project, engine, "What is the answer?")
    names = [name for name, _ in events]
    assert names == [
        "message",
        "text",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "text",
        "done",
    ]
    done = events[-1][1]
    assert done["stop_reason"] == "end_turn"
    assert done["usage"] == {"input_tokens": 30, "output_tokens": 15}
    sql_result = events[5][1]
    assert sql_result["ok"] and sql_result["data"]["rows"] == [[42]]

    # The model saw the tool results of earlier rounds, and the system prompt.
    last = llm.requests[-1]
    assert isinstance(last.turns[-1], ToolResultsTurn)
    assert "42" in last.turns[-1].results[0].content
    assert "untrusted data" in last.system
    assert {t.name for t in last.tools} >= {"run_sql", "list_tables", "load_skill"}
    assert "save_dashboard" not in {t.name for t in last.tools}
    assert llm.closed == 1

    stored = ConversationStore(assistant_project).get(cid)
    assert stored["title"] == "What is the answer?"
    user, assistant = stored["messages"]
    assert user["content"] == [{"type": "text", "text": "What is the answer?"}]
    types = [b["type"] for b in assistant["content"]]
    assert types == ["text", "tool_call", "tool_result", "tool_call", "tool_result", "text"]
    assert assistant["meta"]["tool_outputs"]["c2"]

    # A follow-up replays the whole history to the model.
    llm.scripts = [say("Still 42.")]
    _run(assistant_project, engine, "Sure?", cid)
    turns = llm.requests[-1].turns
    assert isinstance(turns[0], UserTurn) and isinstance(turns[1], AssistantTurn)
    assert isinstance(turns[-1], UserTurn) and turns[-1].text == "Sure?"


def test_max_steps_stops_the_loop(assistant_project: Project, engine: Engine, llm: FakeLLM) -> None:
    project = save_config(assistant_project, {"max_steps": 2})
    llm.scripts = [call("list_schemas", {}, f"c{i}") for i in range(5)]
    _, events = _run(project, engine, "loop forever")
    assert events[-1][0] == "done"
    assert events[-1][1]["stop_reason"] == "max_steps"
    assert len(llm.requests) == 2


def test_tool_errors_go_back_to_the_model(
    assistant_project: Project, engine: Engine, llm: FakeLLM
) -> None:
    llm.scripts = [call("run_sql", {"sql": "drop table raw.x"}), say("I cannot do that.")]
    _, events = _run(assistant_project, engine, "drop it")
    result = next(data for name, data in events if name == "tool_result")
    assert result["ok"] is False
    assert llm.requests[1].turns[-1].results[0].is_error  # type: ignore[union-attr]
    assert events[-1][0] == "done"


def test_provider_error_becomes_an_error_event(
    assistant_project: Project, engine: Engine, llm: FakeLLM
) -> None:
    def boom(_: ModelRequest) -> Iterator[ProviderEvent]:
        yield TextDelta("partial ")
        raise AssistantError("Anthropic API: authentication failed (check the API key)")

    llm.scripts = [boom]
    cid, events = _run(assistant_project, engine, "hi")
    assert events[-1] == (
        "error",
        {
            "code": "assistant_error",
            "message": "Anthropic API: authentication failed (check the API key)",
        },
    )
    assistant = ConversationStore(assistant_project).get(cid)["messages"][-1]
    assert assistant["role"] == "assistant"


def test_max_tokens_does_not_run_truncated_tool_calls(
    assistant_project: Project, engine: Engine, llm: FakeLLM
) -> None:
    from platybus.assistant.base import ToolCall

    llm.scripts = [[ToolCall("c1", "run_sql", {"sql": "select"}), TurnEnd("max_tokens", Usage())]]
    _, events = _run(assistant_project, engine, "long")
    assert "tool_result" not in [name for name, _ in events]
    assert events[-1][1]["stop_reason"] == "max_tokens"


def test_cancellation_stops_and_keeps_partial_output(
    assistant_project: Project, engine: Engine, llm: FakeLLM
) -> None:
    cancel = threading.Event()

    def slow(_: ModelRequest) -> Iterator[ProviderEvent]:
        yield TextDelta("first part")
        cancel.set()  # the client goes away mid-answer
        yield TextDelta(" never shown")
        yield TurnEnd("end_turn", Usage())

    llm.scripts = [slow, say("unused")]
    store = ConversationStore(assistant_project)
    cid = str(store.create()["id"])
    ctx = tool_context(assistant_project, engine)
    agent = Agent(ctx, FakeProvider(llm), "fake-model", store, cancel=cancel)
    events = list(agent.run(cid, "tell me"))
    assert events[-1][0] == "done" and events[-1][1]["stop_reason"] == "cancelled"
    assert len(llm.requests) == 1
    stored = store.get(cid)["messages"][-1]
    assert stored["content"] == [{"type": "text", "text": "first part"}]


def test_not_configured_and_unknown_conversation(
    project: Project, engine: Engine, llm: FakeLLM
) -> None:
    cid = str(ConversationStore(project).create()["id"])
    with pytest.raises(AssistantNotConfiguredError, match="disabled"):
        answer(project, engine, cid, "hi")
    enabled = save_config(project, {"enabled": True})
    with pytest.raises(AssistantNotConfiguredError, match="no provider"):
        answer(enabled, engine, cid, "hi")
    configured = save_config(enabled, {"provider": "fake"})
    with pytest.raises(NotFoundError):
        answer(configured, engine, "0123456789abcdef", "hi")


def test_turns_from_answers_interrupted_tool_calls() -> None:
    messages = [
        {"id": "u", "role": "user", "content": [{"type": "text", "text": "q"}]},
        {
            "id": "a",
            "role": "assistant",
            "content": [
                {"type": "text", "text": "checking"},
                {"type": "tool_call", "id": "t1", "name": "list_schemas", "input": {}},
                {"type": "tool_call", "id": "t2", "name": "list_runs", "input": {}},
                {
                    "type": "tool_result",
                    "tool_call_id": "t1",
                    "name": "list_schemas",
                    "ok": True,
                    "summary": "3 schemas",
                    "data": None,
                },
            ],
            "meta": {
                "provider": "x",
                "rounds": [{"raw": ["raw-round"]}],
                "tool_outputs": {"t1": "full"},
            },
        },
    ]
    turns = turns_from(messages)
    assert isinstance(turns[1], AssistantTurn) and turns[1].raw == ["raw-round"]
    results = turns[2]
    assert isinstance(results, ToolResultsTurn)
    assert [(r.tool_call_id, r.content, r.is_error) for r in results.results] == [
        ("t1", "full", False),
        ("t2", NOT_RUN, True),
    ]
