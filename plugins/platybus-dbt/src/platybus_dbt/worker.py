"""Client side of the dbt worker process (see :mod:`platybus_dbt._worker`).

dbt never runs inside the Platybus process: every command goes to a child Python process
started with an argv list (no shell) in the project root. The child is kept for
``keep_alive`` seconds after its last command, because importing dbt costs seconds;
it is killed when a run is cancelled, when it stays idle, and when Platybus exits.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import re
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from platybus.errors import PipelineError
from platybus.log import get_logger

log = get_logger(__name__)

WORKER_SCRIPT = Path(__file__).with_name("_worker.py")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
#: Environment of the child: anything that makes dbt interactive or chatty is turned off.
_CHILD_ENV = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
_CHILD_ENV_DEFAULTS = {"DBT_SEND_ANONYMOUS_USAGE_STATS": "False", "DO_NOT_TRACK": "1"}


@dataclass(frozen=True)
class DbtEvent:
    """One structured dbt log event forwarded by the worker."""

    name: str
    level: str
    msg: str
    data: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class DbtResult:
    success: bool
    error: str | None = None
    #: Text of the error-level events of the command (dbt reports most failures this way).
    errors: list[str] = field(default_factory=list)

    def describe(self) -> str:
        parts = [*self.errors]
        if self.error and self.error not in parts:
            parts.append(self.error)
        return "; ".join(p for p in parts if p) or "dbt failed"


EventFn = Callable[[DbtEvent], None]


def clean(text: str) -> str:
    """dbt message without ANSI colours and surrounding whitespace."""
    return _ANSI.sub("", text).strip()


class DbtWorker:
    """One child process executing dbt commands sequentially."""

    def __init__(self, cwd: Path, log_file: Path) -> None:
        self.cwd = cwd
        self.log_file = log_file
        self.dbt_version: str | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._stderr: IO[bytes] | None = None
        self._lock = threading.Lock()  # one command at a time
        self._counter = 0
        self._signature = ""
        self._idle_timer: threading.Timer | None = None

    # ------------------------------------------------------------------ lifecycle
    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def busy(self) -> bool:
        """Whether a command is running right now."""
        return self._lock.locked()

    def _start(self, env: Mapping[str, str]) -> subprocess.Popen[str]:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self._stderr = self.log_file.open("wb")
        # ``-P``: do not put the script's directory on sys.path (modules of this package
        # must not shadow the standard library inside the child).
        argv = [sys.executable, "-P", str(WORKER_SCRIPT)]
        proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            argv,
            cwd=self.cwd,
            env={**_CHILD_ENV_DEFAULTS, **env, **_CHILD_ENV},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._proc = proc
        first = self._read(proc)
        if first is None or first.get("type") != "ready":
            detail = (first or {}).get("error") or self._stderr_tail() or "no output"
            self.kill()
            raise PipelineError(f"dbt worker failed to start: {clean(str(detail))}")
        self.dbt_version = str(first.get("dbt") or "")
        log.debug("dbt worker started", pid=proc.pid, dbt=self.dbt_version)
        return proc

    def _stderr_tail(self) -> str:
        try:
            text = self.log_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return " | ".join(clean(line) for line in text.splitlines()[-5:] if line.strip())

    @staticmethod
    def _read(proc: subprocess.Popen[str]) -> dict[str, Any] | None:
        stdout = proc.stdout
        if stdout is None:
            return None
        while True:
            line = stdout.readline()
            if not line:
                return None
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                return message

    def kill(self) -> None:
        """Stop the child now (also interrupts a running command)."""
        self._cancel_idle()
        proc, self._proc = self._proc, None
        if proc is not None:
            with contextlib.suppress(OSError):
                if proc.stdin is not None:
                    proc.stdin.close()
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=5)
            with contextlib.suppress(OSError):
                if proc.stdout is not None:
                    proc.stdout.close()
        stderr, self._stderr = self._stderr, None
        if stderr is not None:
            with contextlib.suppress(OSError):
                stderr.close()

    def _cancel_idle(self) -> None:
        timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()

    def _idle_expired(self) -> None:
        if self._lock.acquire(blocking=False):
            try:
                self.kill()
            finally:
                self._lock.release()

    # ------------------------------------------------------------------ commands
    def invoke(
        self,
        args: Sequence[str],
        on_event: EventFn | None = None,
        *,
        env: Mapping[str, str],
        keep_alive: float = 0,
        signature: str = "",
    ) -> DbtResult:
        """Run ``dbt <args>`` in the child and block until it finishes.

        ``env`` is the environment dbt sees (``env_var()``); it starts the child and is
        re-applied before every command, so a reloaded project gets its new values.
        ``signature`` identifies the connection (profile): dbt-duckdb keeps its DuckDB
        instance open between commands, so a child started for another signature is
        replaced instead of reused.

        Never raises for a failed command: the result carries dbt's error text. A child
        that dies (or is killed by :meth:`kill`) mid-command yields a failed result too.
        """
        with self._lock:
            self._cancel_idle()
            if self.alive and self._signature != signature:
                self.kill()
            self._signature = signature
            try:
                proc = self._proc if self.alive and self._proc is not None else self._start(env)
            except OSError as exc:
                return DbtResult(False, f"cannot start the dbt worker: {exc}")
            except PipelineError as exc:
                return DbtResult(False, exc.message)
            self._counter += 1
            command_id = self._counter
            result = self._run(proc, command_id, list(args), dict(env), on_event)
            if self._proc is proc and proc.poll() is None:
                if keep_alive > 0:
                    timer = threading.Timer(keep_alive, self._idle_expired)
                    timer.daemon = True
                    timer.start()
                    self._idle_timer = timer
                else:
                    self.kill()
            return result

    def _run(
        self,
        proc: subprocess.Popen[str],
        command_id: int,
        args: list[str],
        env: dict[str, str],
        on_event: EventFn | None,
    ) -> DbtResult:
        errors: list[str] = []
        try:
            if proc.stdin is None:
                raise OSError("worker has no stdin")
            proc.stdin.write(json.dumps({"id": command_id, "args": args, "env": env}) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError) as exc:
            self.kill()
            return DbtResult(False, f"dbt worker is not reachable: {exc}")
        while True:
            try:
                message = self._read(proc)
            except (OSError, ValueError):
                message = None
            if message is None:
                killed = self._proc is not proc
                if not killed:
                    self.kill()
                reason = "dbt was stopped" if killed else "dbt worker exited unexpectedly"
                tail = "" if killed else self._stderr_tail()
                return DbtResult(False, f"{reason}{': ' + tail if tail else ''}", errors)
            if message.get("id") != command_id:
                continue
            if message.get("type") == "done":
                error = message.get("error")
                return DbtResult(
                    bool(message.get("success")), clean(str(error)) if error else None, errors
                )
            if message.get("type") != "event":
                continue
            event = DbtEvent(
                name=str(message.get("name") or ""),
                level=str(message.get("level") or "info"),
                msg=clean(str(message.get("msg") or "")),
                data=message.get("data") or {},
            )
            if event.level == "error" and event.msg:
                errors.append(event.msg)
            if on_event is not None:
                try:
                    on_event(event)
                except Exception:  # pragma: no cover - a consumer bug must not hang the run
                    log.exception("dbt event handler failed")


# ---------------------------------------------------------------------- pool
_pool_lock = threading.Lock()
_pool: dict[str, DbtWorker] = {}


def worker_for(cwd: Path, log_file: Path) -> DbtWorker:
    """The (possibly already running) worker of a project directory."""
    key = str(cwd)
    with _pool_lock:
        worker = _pool.get(key)
        if worker is None:
            worker = DbtWorker(cwd, log_file)
            _pool[key] = worker
        return worker


def _belongs(cwd: Path, root: Path) -> bool:
    """Whether a worker runs in ``root`` or below it (a mirrored dbt project)."""
    try:
        return cwd.resolve().is_relative_to(root.resolve())
    except OSError:  # pragma: no cover - unresolvable path
        return cwd == root


def shutdown_workers(root: Path | None = None) -> None:
    """Stop every dbt worker (of one project when ``root`` is given)."""
    with _pool_lock:
        items = list(_pool.items())
        for key, worker in items:
            if root is None or _belongs(worker.cwd, root):
                del _pool[key]
    for _key, worker in items:
        if root is None or _belongs(worker.cwd, root):
            worker.kill()


atexit.register(shutdown_workers)
