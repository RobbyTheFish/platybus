"""Running-server discovery: ``.platybus/server.json`` + HTTP health checks."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from platybus.config.loader import Project

STATE_FILE = "server.json"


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


def state_path(project: Project) -> Path:
    return project.state_dir / STATE_FILE


def read_state(project: Project) -> ServerState | None:
    path = state_path(project)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ServerState(**data)
    except (FileNotFoundError, ValueError, TypeError):
        return None


def write_state(project: Project, state: ServerState) -> None:
    path = state_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(state)
    if not data["started_at"]:
        data["started_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def clear_state(project: Project, *, pid: int | None = None) -> None:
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


def running_server(project: Project) -> ServerState | None:
    """State of a live server for this project, or ``None``."""
    state = read_state(project)
    if state is None:
        return None
    try:
        health = check_health(state.url)
    except (OSError, ValueError):
        return None
    if health.get("project") != project.name:
        return None
    return state
