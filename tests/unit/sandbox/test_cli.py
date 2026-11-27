"""``platybus sandbox`` with a fake Docker."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.cli import sandbox as sandbox_cli
from platybus.sandbox import runner as runner_mod
from platybus.sandbox.runner import SandboxRunner
from tests.unit.sandbox.conftest import FakeDocker, ps_line

cli = CliRunner()


@pytest.fixture
def runner(
    fake_docker: FakeDocker,
    make_runner: Callable[..., SandboxRunner],
    monkeypatch: pytest.MonkeyPatch,
) -> SandboxRunner:
    instance = make_runner()
    monkeypatch.setattr(sandbox_cli, "_runner", lambda: instance)
    return instance


def invoke(*args: str) -> tuple[int, str]:
    result = cli.invoke(app, ["sandbox", *args])
    return result.exit_code, result.output


def test_status_json(runner: SandboxRunner, fake_docker: FakeDocker) -> None:
    fake_docker.ps = ps_line("source", "running")
    code, out = invoke("status", "--json")
    assert code == 0, out
    data = json.loads(out)
    assert data["available"] is True and data["state"] == "partial"
    assert [s["name"] for s in data["services"]] == ["store", "db", "source"]


def test_status_table(runner: SandboxRunner, fake_docker: FakeDocker) -> None:
    code, out = invoke("status")
    assert code == 0, out
    assert "store" in out and "127.0.0.1:18001" in out and "stopped" in out


def test_status_without_docker(runner: SandboxRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_mod.shutil, "which", lambda name: None)
    code, out = invoke("status")
    assert code == 2 and "not available" in out
    code, out = invoke("up")
    assert code == 1 and "Docker is not installed" in out


def test_up_down_logs(runner: SandboxRunner, fake_docker: FakeDocker) -> None:
    code, out = invoke("up", "db", "--no-wait")
    assert code == 0, out
    assert ["up", "--detach", "store", "db", "store-init"] in fake_docker.calls
    fake_docker.ps = "\n".join([ps_line("source", "running", "healthy")])
    code, out = invoke("up", "source")
    assert code == 0, out
    assert "Sandbox is ready" in out
    code, out = invoke("down", "--volumes")
    assert code == 0 and "data volumes deleted" in out
    assert ["down", "--remove-orphans", "--volumes"] in fake_docker.calls
    fake_docker.logs = "db-1 | hello\n"
    code, out = invoke("logs", "db", "-n", "7")
    assert code == 0 and "db-1 | hello" in out
    assert ["logs", "--no-color", "--tail", "7", "db"] in fake_docker.calls
    code, out = invoke("logs", "nope")
    assert code != 0 and "unknown sandbox service" in out


def test_up_unknown_service(runner: SandboxRunner, tmp_path: Path) -> None:
    code, out = invoke("up", "nope")
    assert code != 0 and "unknown sandbox service 'nope'" in out
