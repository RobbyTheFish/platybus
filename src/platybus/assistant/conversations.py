"""Assistant conversations: one JSON file per conversation in ``.platybus/assistant/``.

A message is ``{id, role, created_at, content: [Block]}`` (the API shape) plus ``meta``,
which keeps what the provider needs to continue the conversation (e.g. the raw response
blocks with thinking signatures) and is never returned over the API.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from platybus.config.loader import Project
from platybus.errors import InvalidRequestError, NotFoundError

_ID = re.compile(r"^[a-z0-9]{8,40}$")
MAX_TITLE = 200
#: Default title until the first message gives one.
NEW_TITLE = "New conversation"

_locks: dict[Path, threading.RLock] = {}
_locks_guard = threading.Lock()


def _lock(root: Path) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(root, threading.RLock())


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def title_from(text: str) -> str:
    line = " ".join(text.split())
    return (line[:77] + "...") if len(line) > 80 else (line or NEW_TITLE)


class ConversationStore:
    """CRUD of the conversations of one project (thread-safe within a process)."""

    def __init__(self, project: Project) -> None:
        self.root = project.state_dir / "assistant" / "conversations"
        self._lock = _lock(self.root.absolute())

    def _path(self, conversation_id: str) -> Path:
        if not _ID.match(conversation_id):
            raise NotFoundError(f"conversation '{conversation_id}' not found")
        return self.root / f"{conversation_id}.json"

    def _read(self, conversation_id: str) -> dict[str, Any]:
        path = self._path(conversation_id)
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise NotFoundError(f"conversation '{conversation_id}' not found") from None
        except (OSError, ValueError) as exc:
            raise InvalidRequestError(
                f"conversation '{conversation_id}' is unreadable: {exc}"
            ) from None
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(str(data["id"]))
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def summary(data: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": data["id"],
            "title": data.get("title") or NEW_TITLE,
            "created_at": data["created_at"],
            "updated_at": data["updated_at"],
            "message_count": len(data.get("messages") or []),
        }

    # ------------------------------------------------------------------ CRUD
    def list(self) -> list[dict[str, Any]]:
        """Summaries, most recently updated first (unreadable files are skipped)."""
        if not self.root.is_dir():
            return []
        items = []
        with self._lock:
            for path in self.root.glob("*.json"):
                try:
                    items.append(self.summary(self._read(path.stem)))
                except (NotFoundError, InvalidRequestError, KeyError):
                    continue
        return sorted(items, key=lambda c: str(c["updated_at"]), reverse=True)

    def create(self, title: str | None = None) -> dict[str, Any]:
        stamp = now()
        data: dict[str, Any] = {
            "id": new_id(),
            "title": (title or "").strip()[:MAX_TITLE] or None,
            "created_at": stamp,
            "updated_at": stamp,
            "messages": [],
        }
        with self._lock:
            self._write(data)
        return data

    def get(self, conversation_id: str) -> dict[str, Any]:
        with self._lock:
            return self._read(conversation_id)

    def rename(self, conversation_id: str, title: str) -> dict[str, Any]:
        clean = title.strip()[:MAX_TITLE]
        if not clean:
            raise InvalidRequestError("title must not be empty")
        with self._lock:
            data = self._read(conversation_id)
            data["title"] = clean
            data["updated_at"] = now()
            self._write(data)
        return data

    def delete(self, conversation_id: str) -> None:
        path = self._path(conversation_id)
        with self._lock:
            if not path.is_file():
                raise NotFoundError(f"conversation '{conversation_id}' not found")
            path.unlink()

    # ------------------------------------------------------------------ messages
    def add_message(self, conversation_id: str, message: dict[str, Any]) -> dict[str, Any]:
        """Append a message; the first user message names an untitled conversation."""
        with self._lock:
            data = self._read(conversation_id)
            data.setdefault("messages", []).append(message)
            if not data.get("title") and message.get("role") == "user":
                text = "".join(
                    str(b.get("text", "")) for b in message["content"] if b.get("type") == "text"
                )
                data["title"] = title_from(text)
            data["updated_at"] = now()
            self._write(data)
        return message

    def put_message(self, conversation_id: str, message: dict[str, Any]) -> None:
        """Replace the message with the same id (append when it is not there yet)."""
        with self._lock:
            data = self._read(conversation_id)
            messages: list[dict[str, Any]] = data.setdefault("messages", [])
            for index, existing in enumerate(messages):
                if existing.get("id") == message["id"]:
                    messages[index] = message
                    break
            else:
                messages.append(message)
            data["updated_at"] = now()
            self._write(data)


def public_message(message: dict[str, Any]) -> dict[str, Any]:
    """A stored message without provider state (the API shape)."""
    return {k: v for k, v in message.items() if k != "meta"}
