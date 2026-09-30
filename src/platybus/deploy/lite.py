"""Lite-mode supervisor: run the server as a detached background process."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from platybus.config.loader import Project
from platybus.deploy.state import (
    ServerState,
    check_health,
    clear_state,
    read_state,
    running_server,
)
from platybus.errors import AlreadyExistsError, DeployError


def log_path(project: Project) -> Path:
    return project.state_dir / "logs" / "server.log"


def server_command(project: Project, host: str, port: int, mode: str = "lite") -> list[str]:
    return [
        sys.executable,
        "-m",
        "platybus",
        "server",
        "--project",
        str(project.root),
        "--host",
        host,
        "--port",
        str(port),
        "--mode",
        mode,
    ]


def start_detached(project: Project, host: str, port: int, *, wait: float = 60.0) -> ServerState:
    """Start ``platybus server`` in the background and wait until it is healthy."""
    live = running_server(project)
    if live is not None:
        raise AlreadyExistsError(f"platybus is already running at {live.url}")
    log_file = log_path(project)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, object] = {}
    if os.name == "nt":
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


def stop_lite(project: Project, *, timeout: float = 10.0) -> ServerState | None:
    """Stop a lite server started for this project. Returns its state, or ``None``."""
    state = read_state(project)
    if state is None or state.mode != "lite" or state.pid is None:
        return None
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
