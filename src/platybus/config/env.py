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


def interpolate_url(url: str, environ: Mapping[str, str], *, where: str = "config") -> str:
    """Substitute ``${VAR}`` in a connection URL, percent-encoding values where needed.

    Values placed in the userinfo (``user:password@``) or in the query string are
    percent-encoded, so a password such as ``p@ss/w0rd`` cannot change how the URL
    parses. Values anywhere else (host, path, or a variable holding the whole URL) are
    inserted verbatim.
    """
    from urllib.parse import quote

    # Locate URL parts on a copy where placeholders cannot contain delimiters.
    shape = _VAR_RE.sub(lambda m: "x" * len(m.group(0)), url)
    start = shape.find("://")
    if start < 0:
        return interpolate(url, environ, where=where)
    start += 3
    tail = re.search(r"[/?#]", shape[start:])
    authority_end = start + tail.start() if tail else len(shape)
    at = shape.rfind("@", start, authority_end)
    query = shape.find("?", authority_end)

    def _sub(match: re.Match[str]) -> str:
        escaped, name, default = match.group(1), match.group(2), match.group(3)
        if escaped:
            return match.group(0)[1:]
        value = environ.get(name)
        if not value:
            if default is None:
                raise ConfigError(
                    f"{where}: environment variable ${{{name}}} is not set "
                    f"(set it in the environment or in .env)"
                )
            value = default
        pos = match.start()
        in_userinfo = at >= 0 and start <= pos < at
        in_query = query >= 0 and pos > query
        return quote(value, safe="") if in_userinfo or in_query else value

    return _VAR_RE.sub(_sub, url)


def set_dotenv_value(path: Path, key: str, value: str) -> None:
    """Insert or replace ``KEY=value`` in a ``.env`` file (created private if missing).

    This is where secrets typed into the UI are kept: the file is gitignored and only
    referenced from YAML as ``${KEY}``.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ConfigError(f"invalid environment variable name {key!r}")
    if "\n" in value or "\r" in value:
        raise ConfigError("secret values cannot contain line breaks")
    if not re.search(r"[\s#'\"]", value):
        rendered = value
    elif '"' not in value:
        rendered = f'"{value}"'
    elif "'" not in value:
        rendered = f"'{value}'"
    else:
        raise ConfigError("secret values cannot contain both single and double quotes")
    line = f"{key}={rendered}"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    pattern = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=")
    for index, existing in enumerate(lines):
        if pattern.match(existing):
            lines[index] = line
            break
    else:
        lines.append(line)
    created = not path.exists()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if created and os.name != "nt":
        tmp.chmod(0o600)
    tmp.replace(path)
