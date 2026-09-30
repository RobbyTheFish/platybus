"""URL scheme → connector class registry and resolution of connection references."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from platybus.config.connections import ConnectionConfig
from platybus.config.loader import Project
from platybus.config.secrets import mask
from platybus.connectors.base import Connector, ParsedUrl
from platybus.errors import ConfigError, NotFoundError

_REGISTRY: dict[str, type[Connector]] = {}


def register(cls: type[Connector]) -> type[Connector]:
    """Class decorator: register a connector for all of its schemes."""
    for scheme in cls.scheme:
        _REGISTRY[scheme.lower()] = cls
    return cls


def registered_schemes() -> list[str]:
    _load_builtin()
    return sorted(_REGISTRY)


def connector_class(scheme: str) -> type[Connector]:
    _load_builtin()
    try:
        return _REGISTRY[scheme.lower()]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY)) or "none"
        raise ConfigError(f"no connector for scheme '{scheme}://' (supported: {known})") from None


def create_connector(name: str, url: str) -> Connector:
    """Instantiate the connector for a resolved URL."""
    parsed = ParsedUrl.parse(url)
    return connector_class(parsed.scheme)(name, parsed)


def connector_for(
    name: str,
    conn: ConnectionConfig,
    environ: Mapping[str, str],
    root: Path | None = None,
) -> Connector:
    """Connector for one ``connections.yml`` entry.

    ``${ENV}`` references are resolved from ``environ``; relative ``file://`` and
    ``sqlite:`` paths are made absolute against ``root`` (the project directory).
    """
    url = conn.resolve_url(environ, name=name)
    if root is not None:
        from platybus.connectors.common import absolutize_local_url

        url = absolutize_local_url(url, root)
    try:
        return create_connector(name, url)
    except ConfigError as exc:
        raise ConfigError(f"connection '{name}' ({mask(conn.url)}): {exc}") from exc


def resolve_connector(project: Project, ref: str) -> Connector:
    """Connector for a connection name from ``connections.yml`` or an inline URL.

    Inline URLs (e.g. ``https://example.com/fx.csv`` in a pipeline) get a name derived
    from their scheme; ``${ENV}`` references are resolved from the project environment.
    Connection names are looked up in the current ``connections.yml`` (re-read when the
    file changes), falling back to the connections loaded with the project.
    """
    if "://" in ref or ref.startswith("sqlite:"):
        from platybus.config.env import interpolate
        from platybus.connectors.common import absolutize_local_url

        url = interpolate(ref, project.environ, where="inline connection URL")
        url = absolutize_local_url(url, project.root)
        scheme = url.split(":", 1)[0].lower()
        return create_connector(f"inline_{scheme}", url)
    from platybus.connectors.manage import current_connections

    connections = current_connections(project)
    conn = connections.get(ref)
    if conn is None:
        raise NotFoundError(f"connection '{ref}' is not defined in connections.yml")
    return connector_for(ref, conn, project.environ, project.root)


_loaded = False


def _load_builtin() -> None:
    """Import built-in connector modules so their ``@register`` decorators run."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    from platybus.connectors import builtin  # noqa: F401
