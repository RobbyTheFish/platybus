"""Server discovery must never mistake a busy or foreign process for "no server"."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from platybus.client import connect, find_server
from platybus.config import Project
from platybus.deploy import lite
from platybus.deploy import state as state_mod
from platybus.deploy.state import ServerState, pid_alive, read_state, server_status, write_state
from platybus.errors import DeployError
from platybus.hub import Hub


def _refuse(*_: object, **__: object) -> dict[str, object]:
    raise OSError("connection refused")


def test_pid_alive() -> None:
    assert pid_alive(os.getpid())
    assert not pid_alive(None)
    assert not pid_alive(0)
    assert not pid_alive(2**22 + 12345)  # far above any live pid here


def test_stale_state_means_stopped(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state_mod, "check_health", _refuse)
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=2**22 + 12345))
    assert server_status(project) == ("stopped", None)
    assert find_server(project) is None
    # falling back to an in-process engine is safe: no server owns the lake
    with connect(project) as client:
        assert client.target == "local"


def test_busy_server_is_not_bypassed(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: a server that did not answer within the timeout was treated as absent
    and the CLI opened the lake itself, behind the server's back."""
    monkeypatch.setattr(state_mod, "check_health", _refuse)
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=os.getpid()))
    assert server_status(project)[0] == "unresponsive"
    with pytest.raises(DeployError, match="not responding"), connect(project):
        pass
    with connect(project, local=True) as client:  # the explicit escape hatch still works
        assert client.target == "local"


def test_full_mode_state_is_never_bypassed(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state_mod, "check_health", _refuse)
    write_state(project, ServerState(mode="full", host="127.0.0.1", port=1))
    assert server_status(project)[0] == "unresponsive"
    with pytest.raises(DeployError, match="not responding"):
        find_server(project)


def test_server_of_another_project_is_not_ours(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        state_mod, "check_health", lambda *a, **k: {"status": "ok", "projects": ["other"]}
    )
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=2**22 + 12345))
    assert server_status(project) == ("stopped", None)


def test_project_inside_a_hub_uses_the_hub_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub.init(tmp_path / "hub")
    project = hub.create_project("shop", transform="sql")
    write_state(hub, ServerState(mode="lite", host="127.0.0.1", port=8765, pid=os.getpid()))
    monkeypatch.setattr(
        state_mod,
        "check_health",
        lambda *a, **k: {"status": "ok", "hub": "hub", "projects": ["shop"]},
    )
    found = find_server(project)
    assert found is not None and found[0].port == 8765
    monkeypatch.setattr(state_mod, "check_health", _refuse)
    with pytest.raises(DeployError, match="hub 'hub'"):
        find_server(project)


def test_down_never_kills_an_unverified_process(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: `platybus down` signalled whatever process had the recorded PID."""
    killed: list[int] = []
    real_kill = os.kill

    def kill(pid: int, sig: int) -> None:
        if sig == 0:  # POSIX liveness probe in pid_alive(): sends nothing
            real_kill(pid, sig)
        else:
            killed.append(pid)

    monkeypatch.setattr(lite.os, "kill", kill)
    monkeypatch.setattr(state_mod, "check_health", _refuse)

    # alive but not answering as Platybus (e.g. the PID was reused): refuse
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=os.getpid()))
    with pytest.raises(DeployError, match="unrelated process"):
        lite.stop_lite(project)
    assert killed == [] and read_state(project) is not None

    # the process is gone: only the stale file is removed
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=2**22 + 12345))
    assert lite.stop_lite(project) is not None
    assert killed == [] and read_state(project) is None


def test_down_stops_a_verified_server(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    killed: list[int] = []
    calls = {"n": 0}

    def health(*_: object, **__: object) -> dict[str, object]:
        calls["n"] += 1
        if killed:
            raise OSError("gone")
        return {"status": "ok", "projects": [project.name]}

    monkeypatch.setattr(lite.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(state_mod, "check_health", health)
    monkeypatch.setattr(lite, "check_health", health)
    write_state(project, ServerState(mode="lite", host="127.0.0.1", port=1, pid=424242))
    assert lite.stop_lite(project) is not None
    assert killed == [424242] and read_state(project) is None
