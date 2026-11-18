"""dbt worker process: runs dbt commands sent by Platybus over stdin, one at a time.

Started by :mod:`platybus_dbt.worker` as a *script* (``python -P _worker.py``), so it
imports nothing from Platybus and dbt's global state (logging, adapters, caches) never
touches the server process. Keeping the process alive between commands avoids paying
dbt's import time (seconds) for every parse/build.

Protocol (JSON lines):

- stdin:  ``{"id": 1, "args": ["build", "--select", ...], "env": {"NAME": "value"}}``
  (``env`` is applied to ``os.environ`` before the command; secrets travel only here)
- stdout: ``{"type": "ready", "dbt": "1.10.0"}`` once after start-up, then per command
  ``{"id": 1, "type": "event", "name": ..., "level": ..., "msg": ..., "data": {...}}``
  and finally ``{"id": 1, "type": "done", "success": true, "error": null}``.

The process exits when stdin is closed (the parent died or dropped the worker), even
in the middle of a command.
"""

from __future__ import annotations

import importlib.util
import json
import os
import queue
import sys
import threading
from pathlib import Path
from typing import IO, Any

#: Events whose structured payload the parent needs (the rest only carry their text).
DATA_EVENTS = frozenset({"NodeFinished"})
#: Purely cosmetic console events.
SKIPPED_EVENTS = frozenset({"Formatting"})
#: Module name of the dbt-duckdb plugin that attaches the stores (``attach.py`` next to
#: this script, registered under a top-level name so dbt-duckdb can import it without
#: importing the ``platybus_dbt`` package, and so Platybus, into the dbt process).
ATTACH_MODULE = "platybus_dbt_attach"


def _register_attach_plugin() -> None:
    spec = importlib.util.spec_from_file_location(
        ATTACH_MODULE, Path(__file__).with_name("attach.py")
    )
    if spec is None or spec.loader is None:
        raise ImportError("attach.py not found next to the dbt worker")
    module = importlib.util.module_from_spec(spec)
    sys.modules[ATTACH_MODULE] = module
    spec.loader.exec_module(module)


def _reader(commands: queue.Queue[dict[str, Any]]) -> None:
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            commands.put(json.loads(text))
        except ValueError:
            continue
    os._exit(0)  # parent is gone: stop whatever dbt is doing


def main() -> int:
    # The protocol owns the real stdout; anything dbt or a library prints goes to stderr.
    out: IO[str] = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    lock = threading.Lock()

    def emit(message: dict[str, Any]) -> None:
        text = json.dumps(message, default=str)
        with lock:
            out.write(text + "\n")
            out.flush()

    commands: queue.Queue[dict[str, Any]] = queue.Queue()
    threading.Thread(target=_reader, args=(commands,), daemon=True).start()

    try:
        from dbt.cli.main import dbtRunner
        from dbt.version import __version__ as dbt_version
        from google.protobuf.json_format import (  # type: ignore[import-untyped]
            MessageToDict,
        )

        _register_attach_plugin()
    except Exception as exc:
        emit({"type": "fatal", "error": f"cannot import dbt: {type(exc).__name__}: {exc}"})
        return 1
    emit({"type": "ready", "dbt": dbt_version})

    while True:
        command = commands.get()
        command_id = command.get("id")
        env = command.get("env")
        if isinstance(env, dict):
            os.environ.update({str(k): str(v) for k, v in env.items()})

        def callback(event: Any, command_id: Any = command_id) -> None:
            info = event.info
            name = info.name
            if name in SKIPPED_EVENTS:
                return
            wanted = name in DATA_EVENTS
            if info.level == "debug" and not wanted:
                return
            data: dict[str, Any] = {}
            if wanted:
                try:
                    data = MessageToDict(event.data, preserving_proto_field_name=True)
                except Exception:
                    data = {}
            emit(
                {
                    "id": command_id,
                    "type": "event",
                    "name": name,
                    "level": info.level,
                    "msg": info.msg,
                    "data": data,
                }
            )

        try:
            result = dbtRunner(callbacks=[callback]).invoke(list(command.get("args") or []))
            error = None
            if result.exception is not None:
                error = f"{type(result.exception).__name__}: {result.exception}"
            emit(
                {"id": command_id, "type": "done", "success": bool(result.success), "error": error}
            )
        except BaseException as exc:
            emit(
                {
                    "id": command_id,
                    "type": "done",
                    "success": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            if isinstance(exc, KeyboardInterrupt):
                return 130


if __name__ == "__main__":
    sys.exit(main())
