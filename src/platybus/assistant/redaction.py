"""Secret values to redact from everything the assistant sees or returns."""

from __future__ import annotations

import re
from collections.abc import Iterable

from platybus.config.env import read_dotenv
from platybus.config.loader import Project
from platybus.config.secrets import redact
from platybus.errors import PlatybusError

#: ``.env`` variables whose values are secrets by name.
_SECRET_NAME = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PWD|PASS|CREDENTIAL|AUTH|PRIVATE)", re.IGNORECASE
)
#: Shorter values are not redacted (they would mangle ordinary text).
MIN_SECRET_LENGTH = 6


def project_secrets(project: Project, extra: Iterable[str | None] = ()) -> list[str]:
    """Values that must never reach the model, the UI or an MCP client.

    Secrets referenced by connections, ``.env`` variables with secret-looking names, the
    API token and anything in ``extra`` (e.g. the provider's API key).
    """
    values: set[str] = set(project.secret_values())
    try:
        dotenv = read_dotenv(project.root / ".env")
    except PlatybusError:
        dotenv = {}
    for name, value in dotenv.items():
        if _SECRET_NAME.search(name):
            values.add(value)
    for name, value in project.environ.items():
        if name.startswith("PLATYBUS_") and _SECRET_NAME.search(name):
            values.add(value)
    if project.config.server.token:
        values.add(project.config.server.token)
    values.update(v for v in extra if v)
    return sorted(v for v in values if v and len(v) >= MIN_SECRET_LENGTH)


def scrub(text: str, secrets: Iterable[str]) -> str:
    """Mask URL credentials and known secret values in ``text``."""
    return redact(text, secrets)
