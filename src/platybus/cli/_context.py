"""Which hub and project a CLI command works on."""

from __future__ import annotations

import os
from pathlib import Path

from platybus.cli._output import state
from platybus.config.loader import PROJECT_FILE, Project, find_project_root, load_project
from platybus.errors import ProjectNotFoundError
from platybus.hub import Hub


def current_hub() -> Hub | None:
    """The hub whose directory contains the working directory."""
    return Hub.find()


def _selected() -> str | None:
    return state.project or os.environ.get("PLATYBUS_PROJECT") or None


def current_project() -> Project:
    """The project a command addresses.

    Order: ``--project`` / ``$PLATYBUS_PROJECT`` (a project id of the current hub, or a
    path), the project containing the working directory, the default project of the hub
    in the working directory.
    """
    selected = _selected()
    hub = current_hub()
    if selected:
        path = Path(selected)
        if (path / PROJECT_FILE).is_file():
            return load_project(path)
        if hub is not None:
            return hub.load_project(selected)
        raise ProjectNotFoundError(
            f"project '{selected}' not found: not a project directory, and the working "
            "directory is not inside a hub"
        )
    try:
        return load_project()
    except ProjectNotFoundError:
        if hub is None:
            raise
        default = hub.default_project_id()
        if default is None:
            ids = ", ".join(ref.id for ref in hub.refs()) or "none yet"
            raise ProjectNotFoundError(
                f"this hub has several projects ({ids}): pick one with --project ID"
            ) from None
        return hub.load_project(default)


def current_target() -> Hub | Project:
    """What ``platybus up`` serves from here: the hub if there is one, else the project.

    A project directory that merely sits below some unrelated ``hub.yml`` is served on
    its own.
    """
    hub = current_hub()
    try:
        root = find_project_root()
    except ProjectNotFoundError:
        root = None
    if _selected() and hub is None:
        return current_project()
    if hub is not None and (root is None or any(ref.path == root for ref in hub.refs())):
        return hub
    if root is None:
        raise ProjectNotFoundError(
            "no hub.yml or platybus.yml here: create a hub with `platybus hub init` "
            "or a project with `platybus init`"
        )
    return load_project(root)
