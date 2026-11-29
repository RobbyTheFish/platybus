"""The sandbox API with a fake runner (no Docker)."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from platybus.errors import DeployError
from platybus.hub import Hub
from platybus.sandbox import manager as manager_mod
from platybus.sandbox.manager import SandboxManager, get_manager
from platybus.sandbox.runner import SandboxRunner, SandboxStatus, SandboxUnavailableError
from platybus.server import create_app
from tests.unit.sandbox.conftest import DB, SOURCE, STORE, entries

HOST = "http://127.0.0.1"


class FakeRunner(SandboxRunner):
    """Keeps the service states in memory; ``start`` blocks until released."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(entries(STORE, DB, SOURCE), state_dir=tmp)
        self.running: set[str] = set()
        self.release = threading.Event()
        self.fail_with: str | None = None
        self.available = True
        self.started: list[list[str]] = []
        self.stopped: list[tuple[Any, bool]] = []

    def status(self) -> SandboxStatus:
        status = self._definitions({})
        if not self.available:
            return SandboxStatus(
                available=False, reason="Docker is not installed", state="stopped",
                error=None, services=status.services,
            )  # fmt: skip
        services = [
            replace(s, state="running", healthy=True) if s.name in self.running else s
            for s in status.services
        ]
        state = "running" if len(self.running) == 3 else "partial" if self.running else "stopped"
        return replace(status, services=services, state=state)  # type: ignore[arg-type]

    def start(
        self,
        services: Iterable[str] | None = None,
        *,
        wait: float | None = 300,
        capture: bool = True,
    ) -> SandboxStatus:
        names = self.select(services)
        self.started.append(names)
        assert self.release.wait(10)
        if self.fail_with:
            raise DeployError(self.fail_with)
        self.running.update(names)
        return self.status()

    def stop(self, services: Any = None, *, volumes: bool = False) -> SandboxStatus:
        self.stopped.append((services, volumes))
        if services is None:
            self.running.clear()
        else:
            self.running.difference_update(services)
        return self.status()

    def logs(self, service: str, tail: int = 100) -> list[str]:
        self._entry(service)
        return [f"{service} line {i}" for i in range(tail)]


@pytest.fixture
def runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    fake = FakeRunner(tmp_path / "sandbox")

    def require_docker() -> str:
        if not fake.available:
            raise SandboxUnavailableError("Docker is not installed")
        return "docker"

    monkeypatch.setattr(manager_mod, "require_docker", require_docker)
    return fake


@pytest.fixture
def manager(runner: FakeRunner) -> SandboxManager:
    return SandboxManager(runner)


@pytest.fixture
def api(tmp_path: Path, manager: SandboxManager) -> Iterator[TestClient]:
    app = create_app(Hub.init(tmp_path / "hub"), services=[])
    app.dependency_overrides[get_manager] = lambda: manager
    with TestClient(app, base_url=HOST) as client:
        yield client
    manager.runner.release.set()  # type: ignore[attr-defined]
    manager.join(5)


def test_status_shape(api: TestClient) -> None:
    resp = api.get("/api/sandbox")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True and body["reason"] is None
    assert body["state"] == "stopped" and body["error"] is None
    store = body["services"][0]
    assert store == {
        "name": "store",
        "title": "Store",
        "kind": "storage",
        "description": "",
        "image": "example/store:1",
        "plugin": "core",
        "state": "missing",
        "healthy": False,
        "ports": [18001],
        "endpoints": {"url": "http://127.0.0.1:18001"},
        "depends_on": [],
        "on_demand": False,
    }
    assert body["services"][1]["depends_on"] == ["store"]


def test_start_is_asynchronous(
    api: TestClient, runner: FakeRunner, manager: SandboxManager
) -> None:
    resp = api.post("/api/sandbox:start", json={"services": ["db"]})
    assert resp.status_code == 202, resp.text
    assert resp.json()["state"] == "starting"
    assert api.get("/api/sandbox").json()["state"] == "starting"
    # a second start while the first runs is accepted and does not start twice
    assert api.post("/api/sandbox:start").status_code == 202
    runner.release.set()
    manager.join(5)
    body = api.get("/api/sandbox").json()
    assert body["state"] == "partial" and body["error"] is None
    healthy = {s["name"] for s in body["services"] if s["healthy"]}
    assert healthy == {"store", "db"}
    assert runner.started == [["store", "db"]]


def test_start_everything_without_a_body(
    api: TestClient, runner: FakeRunner, manager: SandboxManager
) -> None:
    runner.release.set()
    assert api.post("/api/sandbox:start").status_code == 202
    manager.join(5)
    assert api.get("/api/sandbox").json()["state"] == "running"
    assert runner.started == [["store", "db", "source"]]


def test_failed_start_shows_as_error(
    api: TestClient, runner: FakeRunner, manager: SandboxManager
) -> None:
    runner.fail_with = "docker compose up failed: no space left"
    runner.release.set()
    assert api.post("/api/sandbox:start", json={"services": ["source"]}).status_code == 202
    manager.join(5)
    body = api.get("/api/sandbox").json()
    assert body["state"] == "error" and "no space left" in body["error"]
    # stopping clears the error
    assert api.post("/api/sandbox:stop", json={}).status_code == 200
    assert api.get("/api/sandbox").json()["state"] == "stopped"


def test_unknown_service_is_404(api: TestClient) -> None:
    resp = api.post("/api/sandbox:start", json={"services": ["nope"]})
    assert resp.status_code == 404
    assert "unknown sandbox service 'nope'" in resp.json()["error"]["message"]
    assert api.get("/api/sandbox/logs", params={"service": "nope"}).status_code == 404


def test_docker_unavailable(api: TestClient, runner: FakeRunner) -> None:
    runner.available = False
    body = api.get("/api/sandbox").json()
    assert body["available"] is False and body["reason"] == "Docker is not installed"
    resp = api.post("/api/sandbox:start", json={})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "sandbox_unavailable"


def test_stop_while_starting_is_rejected(
    api: TestClient, runner: FakeRunner, manager: SandboxManager
) -> None:
    api.post("/api/sandbox:start", json={"services": ["source"]})
    resp = api.post("/api/sandbox:stop", json={"volumes": True})
    assert resp.status_code == 400
    runner.release.set()
    manager.join(5)
    assert api.post("/api/sandbox:stop", json={"volumes": True}).status_code == 200


def test_stop_single_services(api: TestClient, runner: FakeRunner) -> None:
    resp = api.post("/api/sandbox:stop", json={"services": ["source"]})
    assert resp.status_code == 200, resp.text
    assert runner.stopped == [(["source"], False)]
    api.post("/api/sandbox:stop")
    assert runner.stopped[-1] == (None, False)


def test_logs(api: TestClient) -> None:
    resp = api.get("/api/sandbox/logs", params={"service": "db", "tail": 3})
    assert resp.status_code == 200
    assert resp.json() == {"service": "db", "lines": ["db line 0", "db line 1", "db line 2"]}
    assert api.get("/api/sandbox/logs", params={"service": "db", "tail": 0}).status_code in (
        400,
        422,
    )


def test_sandbox_routes_are_in_openapi(api: TestClient) -> None:
    paths = api.get("/api/openapi.json").json()["paths"]
    assert {"/api/sandbox", "/api/sandbox:start", "/api/sandbox:stop", "/api/sandbox/logs"} <= set(
        paths
    )
