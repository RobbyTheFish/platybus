"""Full mode: docker compose with SeaweedFS, Postgres and the Platybus container.

Placeholder until M6 (PLAN.md §6): the functions below define the contract used by the CLI.
"""

from __future__ import annotations

from platybus.config.loader import Project
from platybus.deploy.state import ServerState
from platybus.errors import DeployError

_NOT_YET = "full mode (docker compose) is not implemented yet; use `platybus up --lite`"


def up(project: Project, *, host: str, port: int) -> ServerState:
    """Render compose.yml, start the stack and wait for health."""
    raise DeployError(_NOT_YET)


def down(project: Project, *, volumes: bool = False) -> None:
    """Stop the stack (and delete volumes with ``volumes=True``)."""
    raise DeployError(_NOT_YET)


def services_status(project: Project) -> list[str]:
    """Human-readable status line per compose service."""
    return []
