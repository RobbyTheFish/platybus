"""Run the API server in the current process (``platybus server`` / ``up --lite``)."""

from __future__ import annotations

import os

import uvicorn

from platybus.config.loader import Project
from platybus.config.runtime import Mode
from platybus.deploy.lite import log_path
from platybus.deploy.state import ServerState, clear_state, write_state
from platybus.hub import Hub
from platybus.log import get_logger
from platybus.server.app import LOOPBACK_HOSTS, create_app


def serve(
    target: Hub | Project,
    *,
    host: str,
    port: int,
    mode: Mode = "lite",
    record_state: bool = True,
) -> None:
    """Block serving the API + UI of a hub, or of one project served directly.

    With ``record_state`` the server registers itself in ``.platybus/server.json`` so the
    CLI can find it (disabled inside the full-mode container, where the host CLI owns it).
    """
    app = create_app(target, None if isinstance(target, Hub) else mode)
    pid = os.getpid()
    if host not in LOOPBACK_HOSTS and not target.config.server.token:
        get_logger(__name__).warning(
            "API is bound to a non-loopback address without a token: it only answers to "
            "localhost and server.allowed_hosts; set server.token to expose it safely",
            host=host,
        )
    if not record_state:
        uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)
        return
    write_state(
        target,
        ServerState(mode=mode, host=host, port=port, pid=pid, log_file=str(log_path(target))),
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning", access_log=False)
    finally:
        clear_state(target, pid=pid)
