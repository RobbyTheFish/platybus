"""Run the API server in the current process (``platybus server`` / ``up --lite``)."""

from __future__ import annotations

import os

import uvicorn

from platybus.config.loader import Project
from platybus.config.runtime import Mode
from platybus.deploy.lite import log_path
from platybus.deploy.state import ServerState, clear_state, write_state
from platybus.server.app import create_app


def serve(
    project: Project, *, host: str, port: int, mode: Mode = "lite", record_state: bool = True
) -> None:
    """Block serving the API + UI.

    With ``record_state`` the server registers itself in ``.platybus/server.json`` so the
    CLI can find it (disabled inside the full-mode container, where the host CLI owns it).
    """
    app = create_app(project, mode)
    pid = os.getpid()
    if not record_state:
        uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)
        return
    write_state(
        project,
        ServerState(mode=mode, host=host, port=port, pid=pid, log_file=str(log_path(project))),
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)
    finally:
        clear_state(project, pid=pid)
