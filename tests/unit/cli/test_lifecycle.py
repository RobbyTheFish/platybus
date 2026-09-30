"""CLI ``up/down/status/logs`` with the deploy layer mocked (no Docker)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import Project, load_project
from platybus.deploy import full
from platybus.deploy.lite import log_path
from platybus.deploy.state import ServerState, write_state
from platybus.errors import DeployError

runner = CliRunner()


@pytest.fixture
def full_state(project: Project, monkeypatch: pytest.MonkeyPatch) -> ServerState:
    """Pretend a full-mode stack is running for the fixture project."""
    state = ServerState(mode="full", host="127.0.0.1", port=8803, compose_file="c.yml")
    write_state(project, state)
    full.write_compose(project, "name: x\n")
    monkeypatch.setattr("platybus.cli.lifecycle.running_server", lambda _: state)
    return state


def test_up_full_calls_deploy(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_up(project: Project, **kwargs: Any) -> ServerState:
        seen.update(kwargs)
        return ServerState(mode="full", host=kwargs["host"], port=kwargs["port"])

    monkeypatch.setattr(full, "up", fake_up)
    result = runner.invoke(app, ["up", "--port", "8803", "--image", "platybus:test", "--build"])
    assert result.exit_code == 0, result.output
    assert "http://127.0.0.1:8803" in result.output
    assert seen == {"host": "127.0.0.1", "port": 8803, "image": "platybus:test", "build": True}


def test_up_full_docker_missing(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full.shutil, "which", lambda _: None)
    result = runner.invoke(app, ["up"])
    assert result.exit_code == 2
    assert "Docker is not installed" in result.output


def test_up_lite_rejects_full_options(project_dir: Path) -> None:
    result = runner.invoke(app, ["up", "--lite", "--image", "x"])
    assert result.exit_code == 1
    assert "full mode only" in result.output


def test_down_full(
    project: Project, full_state: ServerState, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(full, "down", lambda p, volumes: seen.update(volumes=volumes))
    result = runner.invoke(app, ["down", "--volumes"])
    assert result.exit_code == 0, result.output
    assert seen == {"volumes": True}
    assert "volumes deleted" in result.output


def test_down_not_running(project_dir: Path) -> None:
    result = runner.invoke(app, ["down"])
    assert result.exit_code == 0
    assert "not running" in result.output


def test_status_full_table_and_json(
    full_state: ServerState, monkeypatch: pytest.MonkeyPatch
) -> None:
    services = full.parse_ps_output(
        json.dumps(
            [
                {"Service": "platybus", "State": "running", "Health": "healthy", "ExitCode": 0},
                {"Service": "seaweedfs-init", "State": "exited", "ExitCode": 0},
            ]
        )
    )
    monkeypatch.setattr(full, "services_status", lambda _: services)
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert "running (full)" in result.output
    assert "running (healthy)" in result.output
    assert "completed" in result.output

    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["mode"] == "full"
    assert data["url"] == "http://127.0.0.1:8803"
    assert [s["service"] for s in data["services"]] == ["platybus", "seaweedfs-init"]
    assert all(s["ok"] for s in data["services"])


def test_status_services_error_is_reported(
    full_state: ServerState, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_: Project) -> list[full.ServiceStatus]:
        raise DeployError("the Docker daemon is not running")

    monkeypatch.setattr(full, "services_status", boom)
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "services unavailable" in result.output


def test_status_not_running(project_dir: Path) -> None:
    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["running"] is False
    assert data["services"] == []


def test_logs_full(full_state: ServerState, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_logs(project: Project, **kwargs: Any) -> Iterator[str]:
        seen.update(kwargs)
        yield "platybus-1 | hello"

    monkeypatch.setattr(full, "logs", fake_logs)
    result = runner.invoke(app, ["logs", "platybus", "--tail", "5", "-f"])
    assert result.exit_code == 0, result.output
    assert "platybus-1 | hello" in result.stdout
    assert seen == {"service": "platybus", "tail": 5, "follow": True}


def test_logs_lite(project_dir: Path) -> None:
    project = load_project(project_dir)
    path = log_path(project)
    path.parent.mkdir(parents=True)
    path.write_text("one\ntwo\nthree\n", encoding="utf-8")
    result = runner.invoke(app, ["logs", "--tail", "2"])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ["two", "three"]


def test_logs_lite_rejects_service(project_dir: Path) -> None:
    result = runner.invoke(app, ["logs", "postgres"])
    assert result.exit_code == 1
    assert "single service" in result.output


def test_logs_lite_missing_file(project_dir: Path) -> None:
    result = runner.invoke(app, ["logs"])
    assert result.exit_code == 1
    assert "no server log" in result.output
