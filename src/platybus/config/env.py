"""``${ENV}`` interpolation and ``.env`` loading.

Supported syntax inside YAML string values:

- ``${NAME}`` — required variable; a missing one is a :class:`ConfigError`.
- ``${NAME:-default}`` — falls back to ``default`` when unset or empty.
- ``$${NAME}`` — escape, produces the literal text ``${NAME}``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from platybus.errors import ConfigError

_VAR_RE = re.compile(r"\$(\$?)\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def read_dotenv(path: Path) -> dict[str, str]:
    """Parse a ``.env`` file (``KEY=value`` lines, ``#`` comments, optional quotes)."""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ").strip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ConfigError(f"{path.name}:{lineno}: expected KEY=value")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        result[key] = value
    return result


def build_environ(project_dir: Path | None = None) -> dict[str, str]:
    """Process environment overlaid on top of ``<project>/.env`` (real env wins)."""
    env: dict[str, str] = {}
    if project_dir is not None:
        env.update(read_dotenv(project_dir / ".env"))
    env.update(os.environ)
    return env


def interpolate(text: str, environ: Mapping[str, str], *, where: str = "config") -> str:
    """Substitute ``${VAR}`` references in ``text``."""

    def _sub(match: re.Match[str]) -> str:
        escaped, name, default = match.group(1), match.group(2), match.group(3)
        if escaped:
            return match.group(0)[1:]
        value = environ.get(name)
        if value:
            return value
        if default is not None:
            return default
        raise ConfigError(
            f"{where}: environment variable ${{{name}}} is not set "
            f"(set it in the environment or in .env)"
        )

    return _VAR_RE.sub(_sub, text)


def referenced_vars(text: str) -> list[str]:
    """Names of variables referenced by ``text`` (without escapes)."""
    return [m.group(2) for m in _VAR_RE.finditer(text) if not m.group(1)]


def interpolate_tree(data: Any, environ: Mapping[str, str], *, where: str = "config") -> Any:
    """Recursively interpolate every string in a parsed YAML tree."""
    if isinstance(data, str):
        return interpolate(data, environ, where=where)
    if isinstance(data, list):
        return [interpolate_tree(item, environ, where=where) for item in data]
    if isinstance(data, dict):
        return {k: interpolate_tree(v, environ, where=where) for k, v in data.items()}
    return data
