from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from platybus.sandbox.base import SandboxInit, SandboxService
from platybus.sandbox.registry import CORE, RegisteredService
from platybus.sandbox.runner import SandboxRunner

STORE = SandboxService(
    name="store",
    title="Store",
    kind="storage",
    image="example/store:1",
    ports={18001: 9000},
    environment={"SECRET": "pa$$word"},
    healthcheck=("CMD", "probe"),
    volumes={"store-data": "/data"},
    init=(
        SandboxInit(
            name="store-init",
            image="example/store:1",
            command=("sh", "/init/setup.sh"),
            files={"setup.sh": "echo ready\r\necho $HOME\n"},
        ),
    ),
    endpoints={"url": "http://127.0.0.1:18001"},
)
DB = SandboxService(
    name="db",
    title="Database",
    kind="warehouse",
    image="example/db:1",
    ports={18002: 5432},
    healthcheck=("CMD", "ready"),
    depends_on=("store",),
)
SOURCE = SandboxService(name="source", title="Source", kind="source", image="example/src:1")


def entries(*services: SandboxService, plugin: str = CORE) -> list[RegisteredService]:
    return [RegisteredService(s, plugin) for s in services]


def ps_line(service: str, state: str, health: str = "", exit_code: int = 0) -> str:
    return json.dumps({"Service": service, "State": state, "Health": health, "ExitCode": exit_code})


class FakeDocker:
    """Answers ``docker compose`` calls of a runner and records them."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.ps = ""
        self.fail: dict[str, tuple[int, str]] = {}
        self.logs = ""

    def __call__(self, runner: SandboxRunner) -> Callable[..., subprocess.CompletedProcess[str]]:
        def run(
            docker: str, *args: str, capture: bool = True, timeout: float | None = None
        ) -> subprocess.CompletedProcess[str]:
            self.calls.append(list(args))
            argv = runner._argv(docker, *args)
            if args[0] in self.fail:
                code, err = self.fail[args[0]]
                return subprocess.CompletedProcess(argv, code, "", err)
            out = {"ps": self.ps, "logs": self.logs}.get(args[0], "")
            return subprocess.CompletedProcess(argv, 0, out, "")

        return run


@pytest.fixture
def fake_docker(monkeypatch: pytest.MonkeyPatch) -> FakeDocker:
    """Docker 'installed and running'; compose calls go to a :class:`FakeDocker`."""
    from platybus.sandbox import runner as runner_mod

    fake = FakeDocker()
    monkeypatch.setattr(runner_mod.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(runner_mod, "_daemon_problem", lambda docker: None)
    original = SandboxRunner.__init__

    def init(self: SandboxRunner, *args: object, **kwargs: object) -> None:
        original(self, *args, **kwargs)  # type: ignore[arg-type]
        self._run = fake(self)  # type: ignore[method-assign]

    monkeypatch.setattr(SandboxRunner, "__init__", init)
    return fake


@pytest.fixture
def make_runner(tmp_path: Path) -> Callable[..., SandboxRunner]:
    def make(
        services: Sequence[SandboxService] = (STORE, DB, SOURCE), **kwargs: object
    ) -> SandboxRunner:
        return SandboxRunner(entries(*services), state_dir=tmp_path / "state", **kwargs)  # type: ignore[arg-type]

    return make
