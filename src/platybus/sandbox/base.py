"""Sandbox contract: local containers that emulate storage and source systems.

The sandbox is to Platybus what emulators are to a cloud SDK: one command (or one click)
starts an S3 store, a Postgres warehouse, an Iceberg catalog and sample sources on
``127.0.0.1``, with fixed development credentials. Heavier tools (BI servers such as
Superset and Redash) are *on demand*: they start only when asked for by name. Stores and
connectors offer a *preset* (:class:`platybus.stores.SandboxPreset`) that points at these
services.

Sandbox services are declared here as data; the runner renders them into one docker
compose project. Plugins contribute their own services through ``Plugin.sandbox``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

#: ``bi``: a BI tool to try dashboard providers with (Superset, Redash).
SandboxKind = Literal["storage", "catalog", "warehouse", "source", "bi"]

#: Development credentials shared by every sandbox service. The sandbox only listens on
#: the loopback interface; never reuse these values outside it.
SANDBOX_USER = "platybus"
SANDBOX_PASSWORD = "platybus-sandbox"  # noqa: S105 - well-known emulator credential
SANDBOX_REGION = "us-east-1"
SANDBOX_BUCKET = "platybus"


@dataclass(frozen=True)
class SandboxInit:
    """A one-shot container that runs after its service is healthy (create a bucket, load
    sample rows). It must be idempotent: the sandbox can be started many times."""

    name: str
    image: str
    command: tuple[str, ...]
    environment: dict[str, str] = field(default_factory=dict)
    #: Text files written next to the compose file and mounted read-only at ``/init``:
    #: file name -> content (e.g. a SQL script).
    files: dict[str, str] = field(default_factory=dict)
    #: Overrides the image's ``ENTRYPOINT`` (``None`` keeps it), for images whose
    #: entrypoint does not simply run the given command.
    entrypoint: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SandboxService:
    """One long-running sandbox container."""

    name: str
    title: str
    kind: SandboxKind
    image: str
    #: Host port -> container port. Host ports are bound to 127.0.0.1 only.
    ports: dict[int, int] = field(default_factory=dict)
    environment: dict[str, str] = field(default_factory=dict)
    command: tuple[str, ...] | None = None
    #: ``HEALTHCHECK`` test in exec form, e.g. ``("CMD", "pg_isready", "-U", "platybus")``.
    healthcheck: tuple[str, ...] | None = None
    #: Other sandbox services that must be healthy first.
    depends_on: tuple[str, ...] = ()
    #: Named volume -> mount path inside the container.
    volumes: dict[str, str] = field(default_factory=dict)
    init: tuple[SandboxInit, ...] = ()
    description: str = ""
    #: Connection facts shown in the UI (URL, user, ...); never real secrets.
    endpoints: dict[str, str] = field(default_factory=dict)
    #: Started only when named (``platybus sandbox up superset``, the Start button), never
    #: by a plain ``platybus sandbox up`` / "Start all"; its absence does not make the
    #: sandbox "partly running".
    on_demand: bool = False
    #: Text files written next to the compose file and mounted read-only at ``/sandbox``
    #: in the service container: file name -> content (e.g. a config file).
    files: dict[str, str] = field(default_factory=dict)
    #: Seconds the service may take to become healthy on its first start (migrations,
    #: setup) before failed health checks count.
    start_period: int = 5
