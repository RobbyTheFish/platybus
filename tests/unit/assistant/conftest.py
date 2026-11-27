"""A scripted fake LLM provider, registered as a plugin for the assistant tests."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from platybus.assistant.base import (
    AssistantProviderSpec,
    ModelRequest,
    ProviderContext,
    ProviderEvent,
    TextDelta,
    ToolCall,
    TurnEnd,
    Usage,
)
from platybus.assistant.settings import save_config
from platybus.config import Project
from platybus.errors import AssistantError
from platybus.plugins import Plugin, register_plugin, unregister_plugin

#: One model call: a list of events, or a callable producing them from the request.
Script = list[ProviderEvent] | Callable[[ModelRequest], Iterator[ProviderEvent]]


def say(text: str, *, usage: tuple[int, int] = (10, 5)) -> list[ProviderEvent]:
    """A model call that answers with text."""
    return [TextDelta(text), TurnEnd("end_turn", Usage(*usage))]


def call(
    name: str, args: dict[str, Any], call_id: str = "call_1", text: str = ""
) -> list[ProviderEvent]:
    """A model call that requests one tool."""
    events: list[ProviderEvent] = [TextDelta(text)] if text else []
    return [*events, ToolCall(call_id, name, args), TurnEnd("tool_use", Usage(10, 5))]


@dataclass
class FakeLLM:
    """Plays scripts in order; records every request it receives."""

    scripts: list[Script] = field(default_factory=list)
    requests: list[ModelRequest] = field(default_factory=list)
    closed: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def play(self, request: ModelRequest) -> Iterator[ProviderEvent]:
        with self.lock:
            self.requests.append(request)
            if not self.scripts:
                raise AssistantError("fake provider: no script left")
            script = self.scripts.pop(0)
        if callable(script):
            yield from script(request)
        else:
            yield from script


class FakeProvider:
    key = "fake"

    def __init__(self, llm: FakeLLM) -> None:
        self.llm = llm

    def stream(self, request: ModelRequest) -> Iterator[ProviderEvent]:
        return self.llm.play(request)

    def close(self) -> None:
        self.llm.closed += 1


@pytest.fixture
def llm() -> Iterator[FakeLLM]:
    fake = FakeLLM()

    def factory(_: ProviderContext) -> FakeProvider:
        return FakeProvider(fake)

    spec = AssistantProviderSpec(
        key="fake",
        title="Fake",
        factory=factory,
        models=("fake-model",),
        default_model="fake-model",
        requires_key=False,
    )
    register_plugin(Plugin(name="fake-llm", kind="assistant", title="Fake", assistants=(spec,)))
    try:
        yield fake
    finally:
        unregister_plugin("fake-llm")


@pytest.fixture
def assistant_project(project: Project, llm: FakeLLM) -> Project:
    """The fixture project with the assistant enabled on the fake provider."""
    return save_config(project, {"enabled": True, "provider": "fake"})
