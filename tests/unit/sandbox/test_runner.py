from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from platybus.errors import DeployError
from platybus.sandbox import runner as runner_mod
from platybus.sandbox.base import SANDBOX_PASSWORD
from platybus.sandbox.registry import sandbox_services
from platybus.sandbox.runner import (
    DIR_ENV,
    SandboxRunner,
    SandboxUnavailableError,
    default_state_dir,
)
from tests.unit.sandbox.conftest import FakeDocker, ps_line

MakeRunner = Callable[..., SandboxRunner]


# ---------------------------------------------------------------------- rendering
def test_compose_renders_valid_yaml(make_runner: MakeRunner) -> None:
    runner = make_runner()
    doc = yaml.safe_load(runner.render())
    assert doc["name"] == "platybus-sandbox"
    services = doc["services"]
    assert set(services) == {"store", "store-init", "db", "source"}
    store = services["store"]
    assert store["ports"] == ["127.0.0.1:18001:9000"]
    assert store["volumes"] == ["store-data:/data"]
    assert store["environment"] == {"SECRET": "pa$$$$word"}  # `$` escaped for compose
    assert store["healthcheck"]["test"] == ["CMD", "probe"]
    assert store["restart"] == "unless-stopped"
    assert doc["volumes"] == {"store-data": None}
    init = services["store-init"]
    assert init["depends_on"] == {"store": {"condition": "service_healthy"}}
    assert init["volumes"] == ["./init/store-init:/init:ro"]
    assert init["restart"] == "no"
    # a dependent waits for the dependency to be healthy *and* initialised
    assert services["db"]["depends_on"] == {
        "store": {"condition": "service_healthy"},
        "store-init": {"condition": "service_completed_successfully"},
    }
    assert "ports" not in services["source"] and "healthcheck" not in services["source"]


def test_every_port_is_bound_to_loopback() -> None:
    doc = SandboxRunner(sandbox_services()).compose()
    published = [p for s in doc["services"].values() for p in s.get("ports", [])]
    assert published and all(p.startswith("127.0.0.1:") for p in published)
    for name in ("s3", "postgres", "clickhouse"):
        assert "healthcheck" in doc["services"][name], name


def test_project_name_and_port_overrides(make_runner: MakeRunner) -> None:
    runner = make_runner(project_name="sandbox-test", port_map={18001: 29001})
    doc = runner.compose()
    assert doc["name"] == "sandbox-test"
    assert doc["services"]["store"]["ports"] == ["127.0.0.1:29001:9000"]
    assert doc["services"]["db"]["ports"] == ["127.0.0.1:18002:5432"]


def test_write_creates_compose_and_init_files(make_runner: MakeRunner) -> None:
    runner = make_runner()
    path = runner.write()
    assert path == runner.compose_path and path.is_file()
    script = runner.state_dir / "init" / "store-init" / "setup.sh"
    assert script.read_bytes() == b"echo ready\r\necho $HOME\n"  # written as given
    assert b"\r\n" not in path.read_bytes()
    runner.write()  # idempotent


def test_init_file_names_are_checked(make_runner: MakeRunner) -> None:
    from dataclasses import replace

    from tests.unit.sandbox.conftest import STORE

    bad = replace(STORE, init=(replace(STORE.init[0], files={"../evil.sh": "x"}),))
    with pytest.raises(DeployError, match="invalid file name"):
        make_runner((bad,)).write()


def test_state_dir_is_per_user(tmp_path: Path) -> None:
    assert default_state_dir({}) == Path.home() / ".platybus" / "sandbox"
    assert default_state_dir({DIR_ENV: str(tmp_path)}) == tmp_path


# ---------------------------------------------------------------------- status
def test_status_parses_compose_ps(make_runner: MakeRunner, fake_docker: FakeDocker) -> None:
    runner = make_runner()
    fake_docker.ps = "\n".join(
        [
            ps_line("store", "running", "healthy"),
            ps_line("store-init", "exited", exit_code=0),
            ps_line("db", "running", "starting"),
        ]
    )
    status = runner.status()
    assert status.available and status.reason is None
    by_name = {s.name: s for s in status.services}
    assert by_name["store"].state == "running" and by_name["store"].healthy
    assert by_name["store"].ports == [18001]
    assert by_name["store"].endpoints == {"url": "http://127.0.0.1:18001"}
    assert by_name["db"].state == "starting" and not by_name["db"].healthy
    assert by_name["db"].depends_on == ["store"]
    assert by_name["source"].state == "missing"
    assert status.state == "starting"
    assert ["ps", "--all", "--format", "json"] in fake_docker.calls


@pytest.mark.parametrize(
    ("lines", "state", "error"),
    [
        ([], "stopped", None),
        (
            [
                ps_line("store", "running", "healthy"),
                ps_line("store-init", "exited"),
                ps_line("db", "running", "healthy"),
                ps_line("source", "running"),
            ],
            "running",
            None,
        ),
        ([ps_line("source", "running")], "partial", None),
        ([ps_line("store", "running", "healthy")], "starting", None),  # init not run yet
        (
            [ps_line("store", "running", "healthy"), ps_line("store-init", "exited", exit_code=3)],
            "error",
            "init container 'store-init' failed (exit code 3)",
        ),
        ([ps_line("db", "running", "unhealthy")], "error", "service 'db' is unhealthy"),
        ([ps_line("source", "exited", exit_code=1)], "stopped", None),
    ],
)
def test_overall_state(
    make_runner: MakeRunner,
    fake_docker: FakeDocker,
    lines: list[str],
    state: str,
    error: str | None,
) -> None:
    fake_docker.ps = "\n".join(lines)
    status = make_runner().status()
    assert status.state == state
    assert status.error == error


def test_status_accepts_json_array(make_runner: MakeRunner, fake_docker: FakeDocker) -> None:
    fake_docker.ps = '[{"Service": "source", "State": "running", "Health": ""}]'
    assert make_runner().status().state == "partial"


def test_status_reports_compose_failures(make_runner: MakeRunner, fake_docker: FakeDocker) -> None:
    fake_docker.fail["ps"] = (1, f"boom password={SANDBOX_PASSWORD}")
    status = make_runner().status()
    assert status.available and status.state == "error"
    assert status.error is not None and "boom" in status.error
    assert SANDBOX_PASSWORD not in status.error


# ---------------------------------------------------------------------- docker missing
def test_docker_missing(make_runner: MakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner_mod.shutil, "which", lambda name: None)
    runner = make_runner()
    status = runner.status()
    assert status.available is False and status.state == "stopped"
    assert status.reason is not None and "Docker is not installed" in status.reason
    assert [s.state for s in status.services] == ["missing"] * 3
    with pytest.raises(SandboxUnavailableError, match="Docker is not installed"):
        runner.start()
    with pytest.raises(SandboxUnavailableError):
        runner.stop()
    with pytest.raises(SandboxUnavailableError):
        runner.logs("store")


def test_docker_daemon_down(
    make_runner: MakeRunner, fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_mod, "_daemon_problem", lambda docker: "the daemon is down")
    fake_docker.fail["ps"] = (1, "cannot connect")
    runner = make_runner()
    status = runner.status()
    assert status.available is False and status.reason == "the daemon is down"
    with pytest.raises(SandboxUnavailableError, match="the daemon is down") as info:
        runner.start()
    assert info.value.status_code == 400


# ---------------------------------------------------------------------- lifecycle
def test_start_selects_dependencies_and_init_containers(
    make_runner: MakeRunner, fake_docker: FakeDocker
) -> None:
    runner = make_runner()
    runner.start(["db"], wait=None)
    up = next(call for call in fake_docker.calls if call[0] == "up")
    assert up == ["up", "--detach", "store", "db", "store-init"]


def test_start_waits_until_healthy(
    make_runner: MakeRunner, fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = make_runner()
    answers = iter(
        [
            ps_line("source", "running", "starting"),
            ps_line("source", "running", "healthy"),
        ]
    )

    def status_ps() -> None:
        fake_docker.ps = next(answers)

    monkeypatch.setattr(runner_mod.time, "sleep", lambda seconds: status_ps())
    fake_docker.ps = ps_line("source", "created")
    status = runner.start(["source"], wait=30)
    by_name = {s.name: s for s in status.services}
    assert by_name["source"].healthy


def test_start_times_out(
    make_runner: MakeRunner, fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner_mod.time, "sleep", lambda seconds: None)
    fake_docker.ps = ps_line("source", "created")
    with pytest.raises(DeployError, match="did not become healthy within 0s: source"):
        make_runner().start(["source"], wait=0)


def test_start_reports_a_failed_init(make_runner: MakeRunner, fake_docker: FakeDocker) -> None:
    fake_docker.ps = "\n".join(
        [ps_line("store", "running", "healthy"), ps_line("store-init", "exited", exit_code=2)]
    )
    with pytest.raises(DeployError, match="init container 'store-init' failed"):
        make_runner().start(["store"], wait=10)


def test_failed_up_is_redacted_with_a_port_hint(
    make_runner: MakeRunner, fake_docker: FakeDocker
) -> None:
    fake_docker.fail["up"] = (
        1,
        f"Bind for 127.0.0.1:18001: port is already allocated {SANDBOX_PASSWORD}",
    )
    with pytest.raises(DeployError) as info:
        make_runner().start(wait=None)
    assert "used by another program" in info.value.message
    assert SANDBOX_PASSWORD not in info.value.message


def test_stop_and_logs(make_runner: MakeRunner, fake_docker: FakeDocker) -> None:
    runner = make_runner()
    runner.stop()
    runner.stop(volumes=True)
    downs = [call for call in fake_docker.calls if call[0] == "down"]
    assert downs == [["down", "--remove-orphans"], ["down", "--remove-orphans", "--volumes"]]
    fake_docker.logs = f"store-1 | started\nstore-init-1 | password {SANDBOX_PASSWORD}\n"
    lines = runner.logs("store", tail=5)
    assert lines[0] == "store-1 | started" and SANDBOX_PASSWORD not in lines[1]
    assert ["logs", "--no-color", "--tail", "5", "store", "store-init"] in fake_docker.calls
    from platybus.errors import NotFoundError

    with pytest.raises(NotFoundError):
        runner.logs("nope")
