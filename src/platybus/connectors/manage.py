"""Connection management service: ``connections.yml`` editing, listing, testing.

Used by ``platybus connect`` and ``/api/connections``. The file is edited line by line so
comments and formatting of other entries survive; ``${ENV}`` placeholders are written
exactly as typed (resolved secrets are never written back).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
from pydantic import ValidationError

from platybus.config.connections import ConnectionConfig
from platybus.config.env import referenced_vars
from platybus.config.loader import (
    Project,
    format_validation_error,
    load_connections,
)
from platybus.config.project import IDENT_PATTERN
from platybus.config.secrets import mask, redact
from platybus.connectors.base import ConnectionCheck, ParsedUrl
from platybus.connectors.registry import connector_class, connector_for, create_connector
from platybus.errors import AlreadyExistsError, ConfigError, ConnectorError, NotFoundError

if TYPE_CHECKING:
    from platybus.engine import Engine

#: DuckDB catalog names a connection may not use (it is attached under its name).
RESERVED_NAMES = frozenset({"memory", "system", "temp", "main"})
_SECRET_PARAMS = {"password", "secret", "token", "key", "session_token", "api_key", "sig"}
_TOP_KEY = re.compile(r"""^(?P<q>["']?)(?P<name>[A-Za-z0-9_\-]+)(?P=q)\s*:(?:\s|$)""")
_PLAIN_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:\S*$")


@dataclass(frozen=True)
class ConnectionInfo:
    """A connection as shown to users (URL masked, placeholders kept)."""

    name: str
    scheme: str
    url: str
    description: str | None
    strategy: str | None = None


@dataclass(frozen=True)
class AddResult:
    info: ConnectionInfo
    replaced: bool
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------- reading
_cache_lock = threading.Lock()
_cache: dict[Path, tuple[str, dict[str, ConnectionConfig]]] = {}


def current_connections(project: Project) -> dict[str, ConnectionConfig]:
    """Connections from ``connections.yml``, re-parsed when the file content changes.

    Falls back to the connections loaded with the project when the file is missing.
    """
    path = project.connections_file
    try:
        key = hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return dict(project.connections)
    with _cache_lock:
        cached = _cache.get(path)
        if cached is not None and cached[0] == key:
            return dict(cached[1])
    connections = load_connections(path)
    with _cache_lock:
        _cache[path] = (key, connections)
    return dict(connections)


def _info(name: str, conn: ConnectionConfig) -> ConnectionInfo:
    try:
        strategy: str | None = connector_class(conn.scheme).strategy
    except ConfigError:
        strategy = None
    return ConnectionInfo(
        name=name,
        scheme=conn.scheme,
        url=conn.masked_url,
        description=conn.description,
        strategy=strategy,
    )


def list_connections(project: Project) -> list[ConnectionInfo]:
    return [_info(n, c) for n, c in sorted(current_connections(project).items())]


def get_connection(project: Project, name: str) -> ConnectionInfo:
    conn = current_connections(project).get(name)
    if conn is None:
        raise NotFoundError(f"connection '{name}' is not defined in connections.yml")
    return _info(name, conn)


# ---------------------------------------------------------------------- validation
def validate_name(name: str, project: Project | None = None) -> None:
    if not re.match(IDENT_PATTERN, name) or len(name) > 63:
        raise ConfigError(
            f"invalid connection name {name!r}: use lowercase letters, digits and _ "
            "(starting with a letter or _)"
        )
    reserved = set(RESERVED_NAMES)
    if project is not None:
        reserved.add(project.config.catalog.name)
    if name in reserved:
        raise ConfigError(f"connection name {name!r} is reserved")
    if project is not None and name in project.stores:
        # Stores and connections are both attached as DuckDB catalogs by name.
        raise ConfigError(
            f"connection name {name!r} is already the name of a store; "
            "names share one SQL namespace"
        )


def validate_url(name: str, url: str, environ: dict[str, str]) -> list[str]:
    """Validate a connection URL as typed (with ``${ENV}`` placeholders); return warnings."""
    try:
        conn = ConnectionConfig(url=url, description=None)
    except ValidationError as exc:
        raise ConfigError(format_validation_error("URL", exc)) from None
    connector_class(conn.scheme)  # unknown scheme -> ConfigError listing supported ones
    warnings: list[str] = []
    env = dict(environ)
    for var in referenced_vars(url):
        if not env.get(var):
            warnings.append(f"environment variable ${{{var}}} is not set (add it to .env)")
            env[var] = "1"  # placeholder: validate the URL shape only
    create_connector(name, conn.resolve_url(env, name=name))
    warnings.extend(_literal_secret_warnings(url))
    return warnings


def _literal_secret_warnings(url: str) -> list[str]:
    try:
        parsed = ParsedUrl.parse(url)
    except ConfigError:
        return []
    found = []
    if parsed.password and "${" not in parsed.password:
        found.append("password")
    found += [
        k for k, v in parsed.params.items() if k.lower() in _SECRET_PARAMS and v and "${" not in v
    ]
    if not found:
        return []
    return [
        f"the URL contains a literal secret ({', '.join(found)}); "
        "prefer ${ENV} references and put values in .env"
    ]


# ---------------------------------------------------------------------- file editing
def _yaml_scalar(value: str) -> str:
    if _PLAIN_URL.match(value):
        return value
    return json.dumps(value, ensure_ascii=False)


def render_entry(name: str, url: str, description: str | None = None) -> list[str]:
    """YAML lines for one connection (shorthand form when there is no description)."""
    if not description:
        return [f"{name}: {_yaml_scalar(url)}"]
    return [
        f"{name}:",
        f"  url: {_yaml_scalar(url)}",
        f"  description: {json.dumps(description, ensure_ascii=False)}",
    ]


def _is_top_level_content(line: str) -> bool:
    return bool(line.strip()) and not line[0].isspace() and not line.lstrip().startswith("#")


def find_entry(lines: list[str], name: str) -> tuple[int, int] | None:
    """Line range ``[start, end)`` of the top-level entry ``name``."""
    start = None
    for i, line in enumerate(lines):
        m = _TOP_KEY.match(line)
        if m and m.group("name") == name:
            start = i
            break
    if start is None:
        return None
    end = start + 1
    while end < len(lines) and not _is_top_level_content(lines[end]):
        end += 1
    # Trailing blank lines and column-0 comments belong to whatever follows.
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    return start, end


def remove_entry(text: str, name: str) -> str:
    lines = text.splitlines()
    span = find_entry(lines, name)
    if span is None:
        raise NotFoundError(f"connection '{name}' is not defined in connections.yml")
    start, end = span
    del lines[start:end]
    return "\n".join(lines) + ("\n" if lines else "")


def add_entry(text: str, name: str, url: str, description: str | None = None) -> str:
    """Append (or replace in place) the entry ``name``."""
    lines = text.splitlines()
    # An empty flow mapping ("{}") cannot be extended line by line.
    lines = [ln for ln in lines if ln.strip() != "{}"]
    if any(_is_top_level_content(ln) and ln.lstrip().startswith("{") for ln in lines):
        raise ConfigError("connections.yml uses flow style ({...}); convert it to block style")
    entry = render_entry(name, url, description)
    span = find_entry(lines, name)
    if span is not None:
        start, end = span
        lines[start:end] = entry
    else:
        while lines and not lines[-1].strip():
            lines.pop()
        lines.extend(entry)
    return "\n".join(lines) + "\n"


def _read_text(path: Path) -> tuple[str, str]:
    """File text with ``\\n`` line ends, and the original newline sequence."""
    if not path.is_file():
        return "", "\n"
    with path.open(encoding="utf-8", newline="") as fh:
        raw = fh.read()
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def _write_text(path: Path, text: str, newline: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text.replace("\n", newline))
    tmp.replace(path)


def _check_parses(path: Path, text: str, name: str, url: str | None) -> None:
    """Validate the edited file before writing it."""
    import yaml

    from platybus.config.connections import ConnectionsFile
    from platybus.config.loader import validate_model

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: edit would produce invalid YAML: {exc}") from None
    parsed = validate_model(ConnectionsFile, data, source=path.name).root
    if url is not None and (name not in parsed or parsed[name].url != url):
        raise ConfigError(f"{path.name}: could not write connection '{name}' safely")
    if url is None and name in parsed:
        raise ConfigError(f"{path.name}: could not remove connection '{name}' safely")


def add_connection(
    project: Project,
    name: str,
    url: str,
    *,
    description: str | None = None,
    force: bool = False,
) -> AddResult:
    """Validate and write a connection to ``connections.yml``."""
    validate_name(name, project)
    warnings = validate_url(name, url, project.environ)
    path = project.connections_file
    text, newline = _read_text(path)
    existing = load_connections(path) if path.is_file() else {}
    replaced = name in existing
    if replaced and not force:
        raise AlreadyExistsError(f"connection '{name}' already exists (use --force to replace)")
    new_text = add_entry(text, name, url, description)
    _check_parses(path, new_text, name, url)
    _write_text(path, new_text, newline)
    info = _info(name, ConnectionConfig(url=url, description=description))
    return AddResult(info=info, replaced=replaced, warnings=warnings)


def remove_connection(project: Project, name: str) -> None:
    path = project.connections_file
    if not path.is_file():
        raise NotFoundError(f"connection '{name}' is not defined in connections.yml")
    text, newline = _read_text(path)
    new_text = remove_entry(text, name)
    _check_parses(path, new_text, name, None)
    _write_text(path, new_text, newline)


# ---------------------------------------------------------------------- engine-backed
def test_connection(project: Project, engine: Engine, name: str) -> ConnectionCheck:
    """Run the connector's cheap check; configuration problems become ``ok=False``."""
    conn = current_connections(project).get(name)
    if conn is None:
        raise NotFoundError(f"connection '{name}' is not defined in connections.yml")
    try:
        connector = connector_for(name, conn, project.environ, project.root)
    except ConfigError as exc:
        return ConnectionCheck(ok=False, message=mask(exc.message))
    with engine.connection() as con:
        return connector.test(con)


test_connection.__test__ = False  # type: ignore[attr-defined]  # not a pytest test


def list_objects(project: Project, engine: Engine, name: str, prefix: str = "") -> list[str]:
    """Tables (databases) or object keys (stores) of a connection."""
    conn = current_connections(project).get(name)
    if conn is None:
        raise NotFoundError(f"connection '{name}' is not defined in connections.yml")
    connector = connector_for(name, conn, project.environ, project.root)
    if connector.strategy == "attach":  # read-strategy connectors list through their client
        engine.attach_connector(connector)
    with engine.connection() as con:
        try:
            return connector.list_objects(con, prefix)
        except duckdb.Error as exc:
            raise ConnectorError(
                f"cannot list objects of '{name}' ({connector.url.masked}): "
                f"{redact(str(exc), connector.url.secrets())}"
            ) from None
