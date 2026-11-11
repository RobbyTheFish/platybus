"""Running-server discovery: ``.platybus/server.json`` + HTTP health checks."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

STATE_FILE = "server.json"


class Served(Protocol):
    """Something `platybus up` serves: a hub, or a project served directly."""

    @property
    def name(self) -> str: ...

    @property
    def root(self) -> Path: ...

    @property
    def state_dir(self) -> Path: ...


@dataclass(frozen=True)
class ServerState:
    """How to reach the platform started by ``platybus up``."""

    mode: str  # "lite" | "full"
    host: str
    port: int
    pid: int | None = None
    started_at: str = ""
    log_file: str | None = None
    compose_file: str | None = None

    @property
    def url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host  # noqa: S104
        return f"http://{host}:{self.port}"


def state_path(project: Served) -> Path:
    return project.state_dir / STATE_FILE


def read_state(project: Served) -> ServerState | None:
    path = state_path(project)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ServerState(**data)
    except (FileNotFoundError, ValueError, TypeError):
        return None


def write_state(project: Served, state: ServerState) -> None:
    path = state_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(state)
    if not data["started_at"]:
        data["started_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def clear_state(project: Served, *, pid: int | None = None) -> None:
    """Remove the state file (only if it still belongs to ``pid`` when given)."""
    current = read_state(project)
    if current is None:
        return
    if pid is not None and current.pid not in (None, pid):
        return
    state_path(project).unlink(missing_ok=True)


def check_health(url: str, *, timeout: float = 1.0, token: str | None = None) -> dict[str, object]:
    """GET ``/api/health``; returns the JSON body or raises ``OSError``."""
    request = urllib.request.Request(f"{url}/api/health")  # noqa: S310 - http(s) only
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        body: dict[str, object] = json.loads(response.read().decode("utf-8"))
        return body


def serves(health: dict[str, object], name: str) -> bool:
    """Whether a server's health body says it serves hub or project ``name``."""
    projects = health.get("projects")
    listed = isinstance(projects, list) and name in projects
    return listed or health.get("project") == name or health.get("hub") == name


def pid_alive(pid: int | None) -> bool:
    """Whether a process with this id exists (never signals it)."""
    if pid is None or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined,unused-ignore]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


#: How long discovery waits for /api/health. A busy server must not look stopped.
DISCOVERY_TIMEOUT = 3.0


def server_status(project: Served) -> tuple[str, ServerState | None]:
    """``("running", state)``, ``("unresponsive", state)`` or ``("stopped", None)``.

    *unresponsive* means the recorded server exists but does not answer as this hub or
    project: its process is alive (lite) or it was deployed with compose (full). Callers
    must not treat that as "no server" and silently open the stores themselves.
    """
    state = read_state(project)
    if state is None:
        return "stopped", None
    try:
        health = check_health(state.url, timeout=DISCOVERY_TIMEOUT)
    except (OSError, ValueError):
        health = None
    if health is not None and serves(health, project.name):
        return "running", state
    if state.mode == "full" or pid_alive(state.pid):
        return "unresponsive", state
    return "stopped", None


def running_server(project: Served) -> ServerState | None:
    """State of a live server started for this hub or project, or ``None``."""
    status, state = server_status(project)
    return state if status == "running" else None
