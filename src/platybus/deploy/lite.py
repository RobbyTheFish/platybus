"""Lite-mode supervisor: run the server as a detached background process."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path

from platybus.deploy.state import (
    Served,
    ServerState,
    check_health,
    clear_state,
    read_state,
    running_server,
    server_status,
)
from platybus.errors import AlreadyExistsError, DeployError, NotFoundError


def log_path(project: Served) -> Path:
    return project.state_dir / "logs" / "server.log"


def tail_log(
    project: Served,
    *,
    lines: int = 100,
    follow: bool = False,
    poll: float = 0.5,
    should_stop: Callable[[], bool] | None = None,
) -> Iterator[str]:
    """Yield the last ``lines`` lines of the lite server log, then new lines if ``follow``.

    ``should_stop`` ends following (tests); otherwise following runs until interrupted.
    """
    path = log_path(project)
    if not path.is_file():
        raise NotFoundError(
            f"no server log at {path} (logs are written by `platybus up --lite --detach`)"
        )
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        yield from deque((line.rstrip("\n") for line in handle), maxlen=max(lines, 0))
        while follow and not (should_stop and should_stop()):
            line = handle.readline()
            if line:
                yield line.rstrip("\n")
            else:
                time.sleep(poll)


def server_command(project: Served, host: str, port: int, mode: str = "lite") -> list[str]:
    """Command line of the foreground server for a hub (``--hub``) or a project."""
    is_hub = (project.root / "hub.yml").is_file()
    return [
        sys.executable,
        "-m",
        "platybus",
        "server",
        "--hub" if is_hub else "--project",
        str(project.root),
        "--host",
        host,
        "--port",
        str(port),
        "--mode",
        mode,
    ]


def start_detached(project: Served, host: str, port: int, *, wait: float = 60.0) -> ServerState:
    """Start ``platybus server`` in the background and wait until it is healthy."""
    live = running_server(project)
    if live is not None:
        raise AlreadyExistsError(f"platybus is already running at {live.url}")
    log_file = log_path(project)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        kwargs["creationflags"] = flags | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    with log_file.open("ab") as out:
        process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            server_command(project, host, port),
            stdout=out,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            cwd=project.root,
            **kwargs,  # type: ignore[call-overload]
        )
    url = ServerState(mode="lite", host=host, port=port).url
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise DeployError(f"server exited with code {process.returncode}; see {log_file}")
        try:
            check_health(url, timeout=1.0)
        except (OSError, ValueError):
            time.sleep(0.3)
            continue
        state = read_state(project)
        return state or ServerState(mode="lite", host=host, port=port, pid=process.pid)
    process.terminate()
    raise DeployError(f"server did not become healthy within {wait:.0f}s; see {log_file}")


def stop_lite(project: Served, *, timeout: float = 10.0) -> ServerState | None:
    """Stop the lite server started for this hub or project. Returns its state, or ``None``.

    The recorded PID is only signalled after the server answered ``/api/health`` as this
    hub/project: a stale state file must never get an unrelated process killed.
    """
    state = read_state(project)
    if state is None or state.mode != "lite" or state.pid is None:
        return None
    status, _ = server_status(project)
    if status == "stopped":  # stale state file: the server is gone
        clear_state(project)
        return state
    if status == "unresponsive":
        raise DeployError(
            f"process {state.pid} recorded for this server does not answer at {state.url}; "
            "not stopping it because it may be an unrelated process. Stop it yourself, "
            f"then delete {project.state_dir / 'server.json'}"
        )
    try:
        os.kill(state.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        clear_state(project)
        return state
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            check_health(state.url, timeout=0.5)
        except (OSError, ValueError):
            break
        time.sleep(0.2)
    clear_state(project)
    return state
