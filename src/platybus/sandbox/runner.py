"""Run the sandbox services as one docker compose project.

The compose file is rendered from the service definitions (:mod:`platybus.sandbox.registry`)
and written, with the files of init containers, to the sandbox state directory.

**Where the state lives.** In a per-user directory (``~/.platybus/sandbox``, overridable
with ``$PLATYBUS_SANDBOX_DIR``), not inside a hub or project: host ports and the compose
project name are fixed, so there is exactly one sandbox per machine and every hub,
project and bare ``platybus sandbox`` call must address the same containers. The
directory holds nothing but generated files; the data is in named Docker volumes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from platybus.config.secrets import redact
from platybus.deploy.full import ServiceStatus as ComposeStatus
from platybus.deploy.full import parse_ps_output
from platybus.errors import DeployError, NotFoundError
from platybus.log import get_logger
from platybus.sandbox.base import SANDBOX_PASSWORD, SandboxInit, SandboxKind, SandboxService
from platybus.sandbox.registry import RegisteredService, dependency_closure, sandbox_services

log = get_logger(__name__)

#: Compose project name: one sandbox per machine (see the module docstring).
DEFAULT_PROJECT = "platybus-sandbox"
#: Environment variable overriding the state directory.
DIR_ENV = "PLATYBUS_SANDBOX_DIR"
COMPOSE_FILE = "compose.yml"
INIT_DIR = "init"
#: ``SandboxService.start_period`` of services that need no extra time to start.
DEFAULT_START_PERIOD = 5
#: Sub-directory with the files mounted into services (``SandboxService.files``).
FILES_DIR = "files"
#: ``docker compose up`` includes image pulls, which can take minutes on first use.
UP_TIMEOUT = 1800.0
#: How long to wait for services to become healthy once the containers are created.
WAIT_TIMEOUT = 300.0

ServiceState = Literal["running", "starting", "exited", "missing"]
SandboxState = Literal["stopped", "starting", "running", "partial", "error"]


class SandboxUnavailableError(DeployError):
    """Docker is missing or its daemon is not running."""

    code = "sandbox_unavailable"
    status_code = 400
    exit_code = 1


def default_state_dir(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    override = (env.get(DIR_ENV) or "").strip()
    return Path(override) if override else Path.home() / ".platybus" / "sandbox"


# --------------------------------------------------------------------------- status
@dataclass(frozen=True)
class SandboxServiceStatus:
    """One sandbox service: its definition plus what Docker reports."""

    name: str
    title: str
    kind: SandboxKind
    description: str
    image: str
    plugin: str
    state: ServiceState
    #: Running, passing its healthcheck, and every init container finished successfully.
    healthy: bool
    #: Host ports (bound to 127.0.0.1).
    ports: list[int] = field(default_factory=list)
    endpoints: dict[str, str] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    #: Started only when asked for by name (see :attr:`SandboxService.on_demand`).
    on_demand: bool = False


@dataclass(frozen=True)
class SandboxStatus:
    #: Whether Docker can be used at all.
    available: bool
    #: Why not, when ``available`` is false.
    reason: str | None
    state: SandboxState
    error: str | None
    services: list[SandboxServiceStatus] = field(default_factory=list)


def _service_status(
    entry: RegisteredService, containers: Mapping[str, ComposeStatus], ports: list[int]
) -> tuple[SandboxServiceStatus, str | None]:
    """Status of one service and, if something is wrong with it, a short problem text."""
    service = entry.service
    main = containers.get(service.name)
    state: ServiceState
    healthy = False
    problem: str | None = None
    if main is None:
        state = "missing"
    elif main.state in ("exited", "dead", "removing"):
        state = "exited"
    elif main.state != "running" or main.health == "starting":
        state = "starting"  # created, restarting, or the healthcheck has not passed yet
    else:
        state = "running"
        healthy = main.health in ("", "healthy")
        if not healthy:
            problem = f"service '{service.name}' is unhealthy"
        for init in service.init:
            done = containers.get(init.name)
            if done is None or done.state != "exited":
                # not created yet, or still running
                healthy = False
                if problem is None:
                    state = "starting"
            elif done.exit_code != 0:
                healthy = False
                state = "running"
                problem = f"init container '{init.name}' failed (exit code {done.exit_code})"
                break
    return (
        SandboxServiceStatus(
            name=service.name,
            title=service.title,
            kind=service.kind,
            description=service.description,
            image=service.image,
            plugin=entry.plugin,
            state=state,
            healthy=healthy,
            ports=ports,
            endpoints=dict(service.endpoints),
            depends_on=list(service.depends_on),
            on_demand=service.on_demand,
        ),
        problem,
    )


def summarize(services: Sequence[SandboxServiceStatus], problems: Sequence[str]) -> SandboxStatus:
    """Overall state from the per-service ones.

    On-demand services count only while they are up: a sandbox with every default service
    healthy and Superset not started is "running", not "partly running".
    """
    state: SandboxState
    counted = [s for s in services if not s.on_demand or s.state in ("running", "starting")]
    if problems:
        state = "error"
    elif any(s.state == "starting" for s in counted):
        state = "starting"
    elif counted and all(s.state == "running" and s.healthy for s in counted):
        state = "running"
    elif any(s.state == "running" for s in counted):
        state = "partial"
    else:
        state = "stopped"
    return SandboxStatus(
        available=True,
        reason=None,
        state=state,
        error="; ".join(problems) or None,
        services=list(services),
    )


# --------------------------------------------------------------------------- docker
def find_docker() -> str:
    """Path of the ``docker`` CLI (not checking the daemon)."""
    docker = shutil.which("docker")
    if docker is None:
        raise SandboxUnavailableError(
            "Docker is not installed or the `docker` command is not on PATH. The sandbox "
            "runs in containers: install Docker Desktop / Docker Engine with the compose "
            "plugin and make sure `docker` works in this shell."
        )
    return docker


def _daemon_problem(docker: str) -> str | None:
    """``None`` if the Docker daemon answers, else why not."""
    try:
        info = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"cannot run docker: {exc}"
    if info.returncode != 0:
        return "the Docker daemon is not running or not reachable. Start Docker and retry."
    return None


def require_docker() -> str:
    """Path of the ``docker`` CLI, with a clear error if Docker is missing or stopped."""
    docker = find_docker()
    problem = _daemon_problem(docker)
    if problem is not None:
        raise SandboxUnavailableError(problem)
    return docker


# --------------------------------------------------------------------------- runner
def _esc(value: str) -> str:
    """Escape ``$`` so compose does not interpolate it."""
    return value.replace("$", "$$")


class SandboxRunner:
    """Renders, starts, stops and inspects the sandbox compose project."""

    def __init__(
        self,
        services: Sequence[RegisteredService] | None = None,
        *,
        state_dir: Path | None = None,
        project_name: str = DEFAULT_PROJECT,
        port_map: Mapping[int, int] | None = None,
    ) -> None:
        self._services = list(services) if services is not None else None
        self.state_dir = state_dir or default_state_dir()
        self.project_name = project_name
        #: Host port overrides (declared port -> actual port); tests use it to run a
        #: second sandbox next to the developer's one.
        self.port_map = dict(port_map or {})

    # ------------------------------------------------------------------ definitions
    @property
    def services(self) -> list[RegisteredService]:
        if self._services is None:
            self._services = sandbox_services()
        return self._services

    def host_port(self, declared: int) -> int:
        return self.port_map.get(declared, declared)

    def _entry(self, name: str) -> RegisteredService:
        for entry in self.services:
            if entry.name == name:
                return entry
        known = ", ".join(e.name for e in self.services)
        raise NotFoundError(f"unknown sandbox service '{name}' (available: {known})")

    def select(self, services: Iterable[str] | None = None) -> list[str]:
        """The named services plus their dependencies (default: all)."""
        return dependency_closure(self.services, services)

    @property
    def compose_path(self) -> Path:
        return self.state_dir / COMPOSE_FILE

    # ------------------------------------------------------------------ rendering
    def _init_spec(self, service: SandboxService, init: SandboxInit) -> dict[str, Any]:
        spec: dict[str, Any] = {"image": init.image}
        if init.entrypoint is not None:
            spec["entrypoint"] = [_esc(part) for part in init.entrypoint]
        spec["command"] = [_esc(part) for part in init.command]
        if init.environment:
            spec["environment"] = {k: _esc(v) for k, v in init.environment.items()}
        if init.files:
            spec["volumes"] = [f"./{INIT_DIR}/{init.name}:/init:ro"]
        spec["depends_on"] = {service.name: {"condition": "service_healthy"}}
        spec["restart"] = "no"
        return spec

    def compose(self) -> dict[str, Any]:
        """The compose project as a mapping (pure: nothing is written)."""
        by_name = {e.name: e.service for e in self.services}
        services: dict[str, Any] = {}
        volumes: dict[str, Any] = {}
        for entry in self.services:
            service = entry.service
            spec: dict[str, Any] = {"image": service.image}
            if service.command is not None:
                spec["command"] = [_esc(part) for part in service.command]
            if service.environment:
                spec["environment"] = {k: _esc(v) for k, v in service.environment.items()}
            if service.ports:
                # loopback only: the sandbox uses well-known credentials
                spec["ports"] = [
                    f"127.0.0.1:{self.host_port(host)}:{container}"
                    for host, container in service.ports.items()
                ]
            mounts = [f"{name}:{path}" for name, path in service.volumes.items()]
            volumes.update(dict.fromkeys(service.volumes))
            if service.files:
                mounts.append(f"./{FILES_DIR}/{service.name}:/sandbox:ro")
            if mounts:
                spec["volumes"] = mounts
            if service.healthcheck is not None:
                spec["healthcheck"] = {
                    "test": [_esc(part) for part in service.healthcheck],
                    "interval": "2s",
                    "timeout": "5s",
                    "retries": 60,
                    "start_period": f"{max(service.start_period, 1)}s",
                }
            if service.depends_on:
                # a dependency is ready when it is healthy *and* initialised
                depends: dict[str, Any] = {}
                for dep in service.depends_on:
                    depends[dep] = {"condition": "service_healthy"}
                    for init in by_name[dep].init:
                        depends[init.name] = {"condition": "service_completed_successfully"}
                spec["depends_on"] = depends
            spec["restart"] = "unless-stopped"
            services[service.name] = spec
            for init in service.init:
                services[init.name] = self._init_spec(service, init)
        project: dict[str, Any] = {"name": self.project_name, "services": services}
        if volumes:
            project["volumes"] = volumes
        return project

    def render(self) -> str:
        header = (
            "# Generated by `platybus sandbox` - do not edit: it is rewritten on every command.\n"
            "# Local development containers with fixed, well-known credentials; every port is\n"
            "# bound to 127.0.0.1 only.\n"
        )
        body: str = yaml.safe_dump(self.compose(), sort_keys=False, width=1000)
        return header + body

    def write(self) -> Path:
        """Write the compose file and the files of services and init containers."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        for entry in self.services:
            groups = [(FILES_DIR, entry.service.name, entry.service.files)]
            groups += [(INIT_DIR, init.name, init.files) for init in entry.service.init]
            for subdir, owner, files in groups:
                if not files:
                    continue
                directory = self.state_dir / subdir / owner
                directory.mkdir(parents=True, exist_ok=True)
                for file_name, content in files.items():
                    if Path(file_name).name != file_name:
                        raise DeployError(
                            f"sandbox service '{owner}': invalid file name '{file_name}'"
                        )
                    # LF line endings: the files are read inside Linux containers
                    (directory / file_name).write_text(content, encoding="utf-8", newline="\n")
        path = self.compose_path
        path.write_text(self.render(), encoding="utf-8", newline="\n")
        return path

    # ------------------------------------------------------------------ docker compose
    def _argv(self, docker: str, *args: str) -> list[str]:
        return [docker, "compose", "-p", self.project_name, "-f", str(self.compose_path), *args]

    def _run(
        self, docker: str, *args: str, capture: bool = True, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        log.debug("docker compose (sandbox)", args=list(args))
        try:
            return subprocess.run(  # noqa: S603 - argv list built from fixed parts, no shell
                self._argv(docker, *args),
                capture_output=capture,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=self.state_dir,
                stdin=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeployError(f"docker compose {args[0]} failed: {exc}") from exc

    @staticmethod
    def _redact(text: str) -> str:
        return redact(text, [SANDBOX_PASSWORD])

    def _compose(self, docker: str, *args: str, timeout: float | None = None) -> str:
        result = self._run(docker, *args, timeout=timeout)
        if result.returncode != 0:
            detail = self._redact((result.stderr or result.stdout or "").strip())
            raise DeployError(f"docker compose {args[0]} failed: {detail[-2000:]}")
        return result.stdout

    # ------------------------------------------------------------------ status
    def _definitions(self, containers: Mapping[str, ComposeStatus]) -> SandboxStatus:
        statuses: list[SandboxServiceStatus] = []
        problems: list[str] = []
        for entry in self.services:
            ports = sorted(self.host_port(p) for p in entry.service.ports)
            status, problem = _service_status(entry, containers, ports)
            statuses.append(status)
            if problem is not None:
                problems.append(problem)
        return summarize(statuses, problems)

    def _unavailable(self, reason: str) -> SandboxStatus:
        stopped = self._definitions({})
        return SandboxStatus(
            available=False, reason=reason, state="stopped", error=None, services=stopped.services
        )

    def status(self) -> SandboxStatus:
        """Every service with its state. Never raises because of Docker: a missing or
        stopped Docker is reported as ``available=False`` with the reason."""
        try:
            docker = find_docker()
        except SandboxUnavailableError as exc:
            return self._unavailable(exc.message)
        try:
            self.write()
            result = self._run(docker, "ps", "--all", "--format", "json", timeout=60)
        except (DeployError, OSError) as exc:
            return self._unavailable(self._redact(str(exc)))
        if result.returncode != 0:
            problem = _daemon_problem(docker)
            if problem is not None:
                return self._unavailable(problem)
            detail = self._redact((result.stderr or result.stdout or "").strip())[-2000:]
            stopped = self._definitions({})
            return SandboxStatus(
                available=True,
                reason=None,
                state="error",
                error=f"docker compose ps failed: {detail}",
                services=stopped.services,
            )
        containers = {c.service: c for c in parse_ps_output(result.stdout)}
        return self._definitions(containers)

    # ------------------------------------------------------------------ lifecycle
    def start(
        self,
        services: Iterable[str] | None = None,
        *,
        wait: float | None = WAIT_TIMEOUT,
        capture: bool = True,
    ) -> SandboxStatus:
        """Start the named services and their dependencies (default: all).

        Blocks while images are pulled and containers are created; with ``wait`` it then
        blocks until the started services are healthy and initialised (seconds; ``None``
        returns right away). ``capture=False`` lets compose print its progress to the
        terminal.
        """
        names = self.select(services)
        docker = require_docker()
        self.write()
        targets = list(names)
        for name in names:
            targets.extend(init.name for init in self._entry(name).service.init)
        result = self._run(docker, "up", "--detach", *targets, capture=capture, timeout=UP_TIMEOUT)
        if result.returncode != 0:
            detail = self._redact((result.stderr or result.stdout or "").strip())[-2000:]
            hint = ""
            if "port is already allocated" in detail or "address already in use" in detail:
                hint = " (a host port of the sandbox is used by another program)"
            raise DeployError(
                "docker compose up failed"
                + (f": {detail}" if detail else f" with exit code {result.returncode}")
                + hint
            )
        if wait is None:
            return self.status()
        return self.wait_ready(names, timeout=wait)

    def wait_ready(self, names: Sequence[str], *, timeout: float = WAIT_TIMEOUT) -> SandboxStatus:
        """Poll until the named services are healthy and initialised.

        Services with a long ``start_period`` (first-start migrations) extend ``timeout``.
        """
        slow = [e.service.start_period for e in self.services if e.name in names]
        if max(slow, default=0) > DEFAULT_START_PERIOD:
            timeout = max(timeout, max(slow) + 60)
        deadline = time.monotonic() + timeout
        while True:
            status = self.status()
            if not status.available:
                raise SandboxUnavailableError(status.reason or "Docker is not available")
            if status.error:
                raise DeployError(f"sandbox failed to start: {status.error}")
            pending = [s.name for s in status.services if s.name in names and not s.healthy]
            if not pending:
                return status
            if time.monotonic() >= deadline:
                raise DeployError(
                    f"sandbox services did not become healthy within {timeout:.0f}s: "
                    f"{', '.join(pending)} (see `platybus sandbox logs SERVICE`)"
                )
            time.sleep(1.0)

    def stop(
        self, services: Iterable[str] | None = None, *, volumes: bool = False
    ) -> SandboxStatus:
        """Stop and remove the containers (and the data volumes with ``volumes=True``).

        With ``services`` only those are removed, together with the on-demand services
        they depend on that nothing else needs (stopping ``redash`` also stops its Redis);
        the rest of the sandbox keeps running.
        """
        docker = require_docker()
        self.write()
        if services is None:
            args = ["down", "--remove-orphans"]
            if volumes:
                args.append("--volumes")
            self._compose(docker, *args, timeout=300)
            return self.status()
        names = self.stop_set(services)
        targets: list[str] = []
        for name in names:
            targets += [name, *(init.name for init in self._entry(name).service.init)]
        self._compose(docker, "rm", "--stop", "--force", *targets, timeout=300)
        if volumes:
            for name in names:
                for volume in self._entry(name).service.volumes:
                    self._docker(docker, "volume", "rm", "--force", f"{self.project_name}_{volume}")
        return self.status()

    def _docker(self, docker: str, *args: str) -> None:
        """A plain ``docker`` command (not compose); failures are logged, not raised."""
        try:
            result = subprocess.run(  # noqa: S603 - argv list built from fixed parts, no shell
                [docker, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("docker command failed", args=list(args), error=str(exc))
            return
        if result.returncode != 0:
            log.warning("docker command failed", args=list(args), error=result.stderr.strip())

    def stop_set(self, services: Iterable[str]) -> list[str]:
        """The named services plus their on-demand dependencies that no other service
        needs, in definition order."""
        named = [self._entry(name).name for name in services]
        closure = set(dependency_closure(self.services, named))
        by_name = {e.name: e.service for e in self.services}
        stop = set(named)
        for name in closure - stop:
            needed_elsewhere = any(
                name in other.depends_on and other.name not in closure for other in by_name.values()
            )
            if by_name[name].on_demand and not needed_elsewhere:
                stop.add(name)
        return [e.name for e in self.services if e.name in stop]

    def logs(self, service: str, tail: int = 100) -> list[str]:
        """The last ``tail`` log lines of a service and its init containers (redacted)."""
        entry = self._entry(service)
        docker = require_docker()
        self.write()
        targets = [entry.name, *(init.name for init in entry.service.init)]
        result = self._run(
            docker, "logs", "--no-color", "--tail", str(max(tail, 1)), *targets, timeout=60
        )
        if result.returncode != 0:
            detail = self._redact((result.stderr or result.stdout or "").strip())
            raise DeployError(f"docker compose logs failed: {detail[-2000:]}")
        text = (result.stdout or "") + (result.stderr or "")
        return [self._redact(line) for line in text.splitlines()]
