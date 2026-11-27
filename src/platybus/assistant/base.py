"""Provider contract of the project assistant.

An LLM provider (Anthropic, an OpenAI-compatible API, ...) is contributed by a plugin as an
:class:`AssistantProviderSpec`. The agent loop talks to it through
:class:`AssistantProvider`: one streamed model call per tool-use round, over a
provider-neutral conversation (:class:`Turn`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel

#: A content block as stored and returned by the API (``text``, ``tool_call``, ``tool_result``).
Block = dict[str, Any]


@dataclass(frozen=True)
class ToolSpec:
    """A tool offered to the model (and to MCP clients)."""

    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool = True


# ---------------------------------------------------------------------- conversation
@dataclass(frozen=True)
class UserTurn:
    """What the user typed."""

    text: str
    kind: Literal["user"] = "user"


@dataclass(frozen=True)
class AssistantTurn:
    """One model response: text and tool calls, in order.

    ``raw`` is the provider's own serialization of the response (e.g. Anthropic content
    blocks with thinking signatures) and ``raw_provider`` names who wrote it: a provider
    replays its own ``raw`` unchanged and rebuilds the turn from ``blocks`` otherwise.
    """

    blocks: tuple[Block, ...]
    raw: Any = None
    raw_provider: str | None = None
    kind: Literal["assistant"] = "assistant"

    @property
    def text(self) -> str:
        return "".join(str(b.get("text", "")) for b in self.blocks if b.get("type") == "text")

    @property
    def tool_calls(self) -> list[Block]:
        return [b for b in self.blocks if b.get("type") == "tool_call"]


@dataclass(frozen=True)
class ToolResultsTurn:
    """Results of the tool calls of the preceding assistant turn."""

    results: tuple[ToolResultContent, ...]
    kind: Literal["tool_results"] = "tool_results"


@dataclass(frozen=True)
class ToolResultContent:
    tool_call_id: str
    name: str
    content: str
    is_error: bool = False


Turn = UserTurn | AssistantTurn | ToolResultsTurn


# ---------------------------------------------------------------------- stream events
@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens
        )


@dataclass(frozen=True)
class TurnEnd:
    """Last event of a model call.

    ``stop_reason`` is normalized: ``end_turn``, ``tool_use``, ``max_tokens``, ``refusal``
    or the provider's own value.
    """

    stop_reason: str
    usage: Usage | None = None
    raw: Any = None


ProviderEvent = TextDelta | ToolCall | TurnEnd


@dataclass(frozen=True)
class ModelRequest:
    """One model call."""

    model: str
    system: str
    turns: Sequence[Turn]
    tools: Sequence[ToolSpec]
    max_tokens: int = 16_000


class AssistantProvider(Protocol):
    """A configured LLM client.

    ``stream`` yields :class:`TextDelta` and :class:`ToolCall` events and ends with exactly
    one :class:`TurnEnd`. Closing the iterator early (the user aborted) must release the
    HTTP connection. Errors are raised as :class:`platybus.errors.AssistantError` with a
    message that contains no secrets.
    """

    #: Provider key (``anthropic``, ``openai``, ...): marks ``raw`` turns it can replay.
    key: str

    def stream(self, request: ModelRequest) -> Iterator[ProviderEvent]: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class ProviderContext:
    """What a provider factory gets: validated settings and the project's environment."""

    settings: BaseModel | None
    environ: Mapping[str, str]
    #: API key resolved from ``settings.api_key`` or the provider's conventional env var.
    api_key: str | None = None
    timeout: float = 120.0


@dataclass(frozen=True)
class AssistantProviderSpec:
    """An LLM provider and what the UI needs to offer it."""

    key: str
    title: str
    factory: Callable[[ProviderContext], AssistantProvider]
    description: str = ""
    #: Pydantic model of ``assistant.settings`` (``api_key`` and ``base_url`` are conventional).
    settings_model: type[BaseModel] | None = None
    #: Suggested model ids (the user may type any other).
    models: tuple[str, ...] = ()
    default_model: str | None = None
    requires_key: bool = True
    #: Environment variable read when ``settings.api_key`` is empty (e.g. ANTHROPIC_API_KEY).
    key_env: str | None = None
    #: Free text shown next to the settings form (e.g. where to get a key).
    help: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)
