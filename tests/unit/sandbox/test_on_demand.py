"""On-demand sandbox services (BI tools), service files, and stopping single services."""

from __future__ import annotations

from collections.abc import Callable

import pytest
import yaml

from platybus.sandbox import runner as runner_mod
from platybus.sandbox.base import SandboxService
from platybus.sandbox.registry import dependency_closure, sandbox_services
from platybus.sandbox.runner import SandboxRunner
from tests.unit.sandbox.conftest import DB, SOURCE, STORE, FakeDocker, entries, ps_line

MakeRunner = Callable[..., SandboxRunner]

CACHE = SandboxService(
    name="bi-cache", title="Cache", kind="bi", image="example/cache:1", on_demand=True
)
BI = SandboxService(
    name="bi",
    title="BI tool",
    kind="bi",
    image="example/bi:1",
    ports={18050: 80},
    healthcheck=("CMD", "ok"),
    depends_on=("db", "bi-cache"),
    files={"config.py": "SECRET = 'x'\r\n"},
    on_demand=True,
    start_period=600,
)
SERVICES = (STORE, DB, SOURCE, CACHE, BI)


def test_default_selection_skips_on_demand_services() -> None:
    registered = entries(*SERVICES)
    assert dependency_closure(registered, None) == ["store", "db", "source"]
    # named: the service and its dependencies, on-demand ones included
    assert dependency_closure(registered, ["bi"]) == ["store", "db", "bi-cache", "bi"]


def test_files_are_mounted_and_start_period_rendered(make_runner: MakeRunner) -> None:
    runner = make_runner(SERVICES)
    runner.write()
    doc = yaml.safe_load(runner.render())
    bi = doc["services"]["bi"]
    assert bi["volumes"] == ["./files/bi:/sandbox:ro"]
    assert bi["healthcheck"]["start_period"] == "600s"
    assert doc["services"]["store"]["healthcheck"]["start_period"] == "5s"
    config = runner.state_dir / "files" / "bi" / "config.py"
    assert config.read_bytes() == b"SECRET = 'x'\r\n"


def test_missing_on_demand_services_do_not_make_the_sandbox_partial(
    make_runner: MakeRunner, fake_docker: FakeDocker
) -> None:
    runner = make_runner(SERVICES)
    fake_docker.ps = "\n".join(
        [
            ps_line("store", "running", "healthy"),
            ps_line("store-init", "exited"),
            ps_line("db", "running", "healthy"),
            ps_line("source", "running"),
        ]
    )
    status = runner.status()
    assert status.state == "running"
    by_name = {s.name: s for s in status.services}
    assert by_name["bi"].on_demand and by_name["bi"].state == "missing"
    # once started, an on-demand service counts like any other
    fake_docker.ps += "\n" + ps_line("bi", "running", "starting")
    assert runner.status().state == "starting"


def test_start_all_leaves_on_demand_services_alone(
    make_runner: MakeRunner, fake_docker: FakeDocker
) -> None:
    make_runner(SERVICES).start(wait=None)
    up = next(call for call in fake_docker.calls if call[0] == "up")
    assert "bi" not in up and "bi-cache" not in up


def test_slow_services_extend_the_wait(
    make_runner: MakeRunner, fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(runner_mod.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(runner_mod.time, "sleep", lambda seconds: None)
    fake_docker.ps = ps_line("bi", "running", "starting")
    with pytest.raises(Exception, match="within 660s: bi"):
        make_runner(SERVICES).wait_ready(["bi"], timeout=30)


def test_stop_single_services_with_their_exclusive_on_demand_dependencies(
    make_runner: MakeRunner, fake_docker: FakeDocker
) -> None:
    runner = make_runner(SERVICES)
    assert runner.stop_set(["bi"]) == ["bi-cache", "bi"]  # not db: it is not on demand
    assert runner.stop_set(["db"]) == ["db"]
    runner.stop(["bi"])
    assert ["rm", "--stop", "--force", "bi-cache", "bi"] in fake_docker.calls
    assert not any(call[0] == "down" for call in fake_docker.calls)
    other = SandboxService(
        name="other", title="Other", kind="bi", image="x", depends_on=("bi-cache",)
    )
    shared = make_runner((*SERVICES, other))
    assert shared.stop_set(["bi"]) == ["bi"]  # the cache is still needed by `other`


def test_bundled_bi_services_are_on_demand() -> None:
    by_name = {e.name: e for e in sandbox_services()}
    for name in ("superset", "redash", "redash-redis"):
        assert by_name[name].service.on_demand, name
        assert by_name[name].service.kind == "bi"
    assert by_name["superset"].plugin == "superset" and by_name["redash"].plugin == "redash"
    assert "superset" not in dependency_closure(list(by_name.values()), None)
    ports = {p for e in by_name.values() for p in e.service.ports}
    assert {18088, 18500} <= ports
