"""Every sandbox service: the built-in ones plus those contributed by plugins."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from platybus.errors import ConfigError, NotFoundError
from platybus.log import get_logger
from platybus.sandbox.base import SandboxService
from platybus.sandbox.builtin import BUILTIN_SERVICES

log = get_logger(__name__)

#: ``plugin`` of the services that ship with the core.
CORE = "core"
_NAME = re.compile(r"[a-z][a-z0-9-]{0,39}")


@dataclass(frozen=True)
class RegisteredService:
    """A sandbox service and who contributed it."""

    service: SandboxService
    #: Plugin name, or ``core`` for the built-in services.
    plugin: str

    @property
    def name(self) -> str:
        return self.service.name


def validate_services(entries: Sequence[RegisteredService]) -> None:
    """Check a set of services for conflicts; raises :class:`ConfigError` on the first one.

    Rules: valid unique names (init containers included, they share the compose
    namespace), ``depends_on`` naming known services without cycles, no host port or
    volume used twice.
    """
    names: dict[str, str] = {}
    ports: dict[int, str] = {}
    volumes: dict[str, str] = {}
    for entry in entries:
        service = entry.service
        for name in (service.name, *(init.name for init in service.init)):
            if not _NAME.fullmatch(name):
                raise ConfigError(
                    f"sandbox service '{name}' (plugin {entry.plugin}): invalid name, use "
                    "lowercase letters, digits and hyphens"
                )
            if name in names:
                raise ConfigError(
                    f"sandbox service '{name}' is defined twice "
                    f"(by {names[name]} and {entry.plugin})"
                )
            names[name] = entry.plugin
        for host_port in service.ports:
            if not 1 <= host_port <= 65535:
                raise ConfigError(f"sandbox service '{service.name}': invalid port {host_port}")
            if host_port in ports:
                raise ConfigError(
                    f"sandbox services '{ports[host_port]}' and '{service.name}' both "
                    f"publish host port {host_port}"
                )
            ports[host_port] = service.name
        for volume in service.volumes:
            if volume in volumes:
                raise ConfigError(
                    f"sandbox services '{volumes[volume]}' and '{service.name}' both use "
                    f"volume '{volume}'"
                )
            volumes[volume] = service.name
    services = {e.name: e.service for e in entries}
    for service in services.values():
        for dep in service.depends_on:
            if dep not in services:
                raise ConfigError(
                    f"sandbox service '{service.name}' depends on unknown service '{dep}'"
                )
    _check_cycles(services)


def _check_cycles(services: dict[str, SandboxService]) -> None:
    done: set[str] = set()

    def visit(name: str, path: tuple[str, ...]) -> None:
        if name in path:
            cycle = " -> ".join((*path[path.index(name) :], name))
            raise ConfigError(f"sandbox services depend on each other: {cycle}")
        if name in done:
            return
        for dep in services[name].depends_on:
            visit(dep, (*path, name))
        done.add(name)

    for name in services:
        visit(name, ())


def _plugin_entries() -> list[RegisteredService]:
    from platybus.plugins.registry import load_plugins

    return [
        RegisteredService(service, loaded.name)
        for loaded in sorted(load_plugins().values(), key=lambda p: p.name)
        if loaded.plugin is not None
        for service in loaded.plugin.sandbox
    ]


def sandbox_services() -> list[RegisteredService]:
    """Built-in services followed by plugin services (sorted by plugin name).

    A plugin whose services conflict with what is already registered is skipped with a
    warning: one broken plugin must not take the whole sandbox down.
    """
    accepted = [RegisteredService(service, CORE) for service in BUILTIN_SERVICES]
    validate_services(accepted)
    by_plugin: dict[str, list[RegisteredService]] = {}
    for entry in _plugin_entries():
        by_plugin.setdefault(entry.plugin, []).append(entry)
    for plugin, entries in by_plugin.items():
        try:
            validate_services([*accepted, *entries])
        except ConfigError as exc:
            log.warning("sandbox services of a plugin ignored", plugin=plugin, error=exc.message)
            continue
        accepted.extend(entries)
    return accepted


def dependency_closure(
    entries: Sequence[RegisteredService], selected: Iterable[str] | None
) -> list[str]:
    """``selected`` plus everything they depend on, in definition order.

    The default (``None``) is every service that is not *on demand*.
    """
    known = {e.name: e.service for e in entries}
    if selected is None:
        return [name for name, service in known.items() if not service.on_demand]
    wanted: set[str] = set()
    stack = list(selected)
    while stack:
        name = stack.pop()
        if name not in known:
            raise NotFoundError(
                f"unknown sandbox service '{name}' (available: {', '.join(known) or 'none'})"
            )
        if name not in wanted:
            wanted.add(name)
            stack.extend(known[name].depends_on)
    return [name for name in known if name in wanted]
