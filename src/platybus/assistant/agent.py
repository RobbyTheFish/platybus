"""The agent loop: model call → tool calls → results → model call, streamed as events.

Events are ``(name, data)`` pairs with the shapes of the SSE API (docs/assistant.md):
``message``, ``text``, ``tool_call``, ``tool_result``, ``done``, ``error``. The assistant
message is saved after every round, so an aborted answer keeps what it had.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from platybus.assistant import skills as skills_service
from platybus.assistant.base import (
    AssistantProvider,
    AssistantTurn,
    Block,
    ModelRequest,
    TextDelta,
    ToolCall,
    ToolResultContent,
    ToolResultsTurn,
    Turn,
    TurnEnd,
    Usage,
    UserTurn,
)
from platybus.assistant.conversations import ConversationStore, new_id, now
from platybus.assistant.prompt import system_prompt
from platybus.assistant.redaction import scrub
from platybus.assistant.tools import ToolContext, available_tools, run_tool
from platybus.errors import AssistantError, PlatybusError
from platybus.log import get_logger

log = get_logger(__name__)

Event = tuple[str, dict[str, Any]]
#: Result sent to the model for a tool call that never ran (aborted, truncated input).
NOT_RUN = "the tool call was not run (the answer was interrupted)"
MAX_MESSAGE_CHARS = 100_000


def turns_from(messages: Sequence[dict[str, Any]]) -> list[Turn]:
    """Rebuild the provider-neutral history from stored messages.

    An assistant message holds several rounds (text + tool calls, then tool results);
    ``meta.rounds[i].raw`` is the provider's own copy of round ``i`` and
    ``meta.tool_outputs`` what each tool returned to the model. Tool calls without a
    result (an aborted answer) get an error result so the history stays valid.
    """
    turns: list[Turn] = []
    for message in messages:
        blocks: list[Block] = list(message.get("content") or [])
        if message.get("role") == "user":
            text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
            if text:
                turns.append(UserTurn(text))
            continue
        meta = message.get("meta") or {}
        rounds = list(meta.get("rounds") or [])
        outputs: dict[str, str] = dict(meta.get("tool_outputs") or {})
        provider = meta.get("provider")
        index = 0
        position = 0
        while position < len(blocks):
            round_blocks: list[Block] = []
            while position < len(blocks) and blocks[position].get("type") in ("text", "tool_call"):
                round_blocks.append(blocks[position])
                position += 1
            results: list[Block] = []
            while position < len(blocks) and blocks[position].get("type") == "tool_result":
                results.append(blocks[position])
                position += 1
            if not round_blocks and not results:
                position += 1  # unknown block type: skip it
                continue
            if round_blocks:
                raw = rounds[index].get("raw") if index < len(rounds) else None
                index += 1
                turns.append(AssistantTurn(tuple(round_blocks), raw=raw, raw_provider=provider))
            calls = [b for b in round_blocks if b.get("type") == "tool_call"]
            if not calls:
                continue
            by_id = {str(r.get("tool_call_id")): r for r in results}
            contents = []
            for call in calls:
                result = by_id.get(str(call.get("id")))
                if result is None:
                    contents.append(
                        ToolResultContent(str(call["id"]), str(call["name"]), NOT_RUN, True)
                    )
                    continue
                text = outputs.get(str(call["id"])) or str(result.get("summary") or "")
                contents.append(
                    ToolResultContent(
                        str(call["id"]), str(call["name"]), text, not bool(result.get("ok"))
                    )
                )
            turns.append(ToolResultsTurn(tuple(contents)))
    return turns


@dataclass
class TurnState:
    """The assistant message being built."""

    message: dict[str, Any]
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = "end_turn"

    @property
    def blocks(self) -> list[Block]:
        content: list[Block] = self.message["content"]
        return content

    @property
    def meta(self) -> dict[str, Any]:
        meta: dict[str, Any] = self.message["meta"]
        return meta


class Agent:
    """Runs one user message to completion against a provider and the project tools."""

    def __init__(
        self,
        ctx: ToolContext,
        provider: AssistantProvider,
        model: str,
        store: ConversationStore,
        *,
        cancel: threading.Event | None = None,
    ) -> None:
        self.ctx = ctx
        self.provider = provider
        self.model = model
        self.store = store
        self.cancel = cancel or threading.Event()

    @property
    def cancelled(self) -> bool:
        return self.cancel.is_set()

    def _save(self, conversation_id: str, state: TurnState) -> None:
        if state.blocks:
            self.store.put_message(conversation_id, state.message)

    def run(self, conversation_id: str, content: str) -> Iterator[Event]:
        """Store the user message, answer it, yield events; never raises PlatybusError."""
        text = content.strip()[:MAX_MESSAGE_CHARS]
        conversation = self.store.get(conversation_id)
        history = turns_from(conversation.get("messages") or [])
        user = {
            "id": new_id(),
            "role": "user",
            "created_at": now(),
            "content": [{"type": "text", "text": text}],
        }
        self.store.add_message(conversation_id, user)
        yield "message", {"id": user["id"], "role": "user"}
        history.append(UserTurn(text))
        state = TurnState(
            message={
                "id": new_id(),
                "role": "assistant",
                "created_at": now(),
                "content": [],
                "meta": {
                    "provider": self.provider.key,
                    "model": self.model,
                    "rounds": [],
                    "tool_outputs": {},
                },
            }
        )
        try:
            yield from self._loop(conversation_id, history, state)
        except PlatybusError as exc:
            self._save(conversation_id, state)
            yield "error", {"code": exc.code, "message": scrub(exc.message, self.ctx.secrets)}
            return
        except Exception:
            log.exception("assistant turn failed")
            self._save(conversation_id, state)
            yield "error", {"code": "internal_error", "message": "internal error (see server log)"}
            return
        self._save(conversation_id, state)
        usage = {
            "input_tokens": state.usage.input_tokens,
            "output_tokens": state.usage.output_tokens,
        }
        yield (
            "done",
            {
                "message_id": state.message["id"],
                "stop_reason": state.stop_reason,
                "usage": usage,
            },
        )

    def _loop(self, conversation_id: str, history: list[Turn], state: TurnState) -> Iterator[Event]:
        tools = available_tools(self.ctx.config)
        specs = [t.spec for t in tools]
        system = system_prompt(
            self.ctx.project,
            primary_store=self.ctx.engine.primary.name,
            config=self.ctx.config,
            tools=specs,
            skills=skills_service.enabled_skills(self.ctx.project),
        )
        for _step in range(self.ctx.config.max_steps):
            if self.cancelled:
                state.stop_reason = "cancelled"
                return
            request = ModelRequest(
                model=self.model,
                system=system,
                turns=tuple(history),
                tools=specs,
                max_tokens=self.ctx.config.max_output_tokens,
            )
            round_blocks: list[Block] = []
            end: TurnEnd | None = None
            stream = self.provider.stream(request)
            try:
                for event in stream:
                    if self.cancelled:
                        break
                    if isinstance(event, TextDelta):
                        if not event.text:
                            continue
                        if round_blocks and round_blocks[-1].get("type") == "text":
                            round_blocks[-1]["text"] += event.text
                        else:
                            round_blocks.append({"type": "text", "text": event.text})
                        yield "text", {"delta": event.text}
                    elif isinstance(event, ToolCall):
                        block: Block = {
                            "type": "tool_call",
                            "id": event.id,
                            "name": event.name,
                            "input": event.input,
                        }
                        round_blocks.append(block)
                        yield (
                            "tool_call",
                            {"id": event.id, "name": event.name, "input": event.input},
                        )
                    elif isinstance(event, TurnEnd):
                        end = event
            except BaseException:
                # Keep the text streamed so far (the provider failed mid-answer).
                state.blocks.extend(b for b in round_blocks if b["type"] == "text")
                state.meta["rounds"].append({"raw": None})
                raise
            finally:
                close = getattr(stream, "close", None)
                if close is not None:
                    close()
            state.blocks.extend(round_blocks)
            state.meta["rounds"].append({"raw": end.raw if end is not None else None})
            if end is not None and end.usage is not None:
                state.usage = state.usage + end.usage
            self._save(conversation_id, state)
            if self.cancelled:
                state.stop_reason = "cancelled"
                return
            if end is None:
                raise AssistantError("the model stream ended without a final event")
            history.append(
                AssistantTurn(tuple(round_blocks), raw=end.raw, raw_provider=self.provider.key)
            )
            calls = [b for b in round_blocks if b["type"] == "tool_call"]
            state.stop_reason = end.stop_reason
            if not calls or end.stop_reason in ("max_tokens", "refusal"):
                # A tool input cut off by max_tokens may be incomplete: never run it.
                return
            results: list[ToolResultContent] = []
            for call in calls:
                if self.cancelled:
                    state.stop_reason = "cancelled"
                    return
                outcome = run_tool(self.ctx, call["name"], call["input"])
                result_block: Block = {
                    "type": "tool_result",
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "ok": outcome.ok,
                    "summary": outcome.summary,
                    "data": outcome.data,
                }
                state.blocks.append(result_block)
                state.meta["tool_outputs"][call["id"]] = outcome.content
                results.append(
                    ToolResultContent(call["id"], call["name"], outcome.content, not outcome.ok)
                )
                self._save(conversation_id, state)
                yield "tool_result", result_block
            history.append(ToolResultsTurn(tuple(results)))
        state.stop_reason = "max_steps"
