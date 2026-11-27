"""The real sandbox: start the containers and prove that the presets work end to end.

Runs under its own compose project name with shifted host ports (29xxx), so a developer's
running sandbox is not disturbed; preset values are rewritten to those ports and are
otherwise used exactly as the UI would send them.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from platybus.connectors import ReadRequest, create_connector
from platybus.engine import Engine
from platybus.etl.runner import run_pipeline
from platybus.hub import Hub
from platybus.hub import service as hub_service
from platybus.plugins.forms import build_url, clean_values
from platybus.plugins.registry import connector_spec
from platybus.sandbox.base import SANDBOX_PASSWORD, SANDBOX_USER
from platybus.sandbox.builtin import (
    POSTGRES_CATALOG_DB,
    POSTGRES_PORT,
    POSTGRES_SOURCE_DB,
    POSTGRES_WAREHOUSE_DB,
)
from platybus.sandbox.registry import sandbox_services
from platybus.sandbox.runner import SandboxRunner, SandboxStatus
from platybus.scaffold import create_project
from platybus.server.context import HubContext
from platybus.stores import SandboxPreset, store_spec

pytestmark = pytest.mark.integration

PROJECT_NAME = "platybus-sandbox-test"
#: Services whose presets are exercised here (plugins may contribute more).
SERVICES = ("s3", "postgres", "clickhouse")
FIRST_TEST_PORT = 29300


class Sandbox:
    def __init__(self, runner: SandboxRunner, status: SandboxStatus, cold_start: float) -> None:
        self.runner = runner
        self.status = status
        self.cold_start = cold_start

    def remap(self, value: Any) -> Any:
        """Rewrite declared host ports in a preset value to this test's ports."""
        if isinstance(value, int) and not isinstance(value, bool):
            return self.runner.port_map.get(value, value)
        if not isinstance(value, str):
            return value
        for declared, actual in self.runner.port_map.items():
            value = value.replace(str(declared), str(actual))
        return value

    def settings(self, preset: SandboxPreset | None, project: str = "test") -> dict[str, Any]:
        """The preset's settings for ``project``, as the hub would apply them."""
        assert preset is not None, "no sandbox preset"
        assert set(preset.services) <= set(SERVICES)
        return {key: self.remap(value) for key, value in preset.settings_for(project).items()}


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Sandbox]:
    if shutil.which("docker") is None:
        pytest.skip("docker is not on PATH")
    entries = sandbox_services()
    declared = sorted(port for entry in entries for port in entry.service.ports)
    runner = SandboxRunner(
        entries,
        state_dir=tmp_path_factory.mktemp("sandbox-state"),
        project_name=PROJECT_NAME,
        port_map={port: FIRST_TEST_PORT + i for i, port in enumerate(declared)},
    )
    runner.stop(volumes=True)  # leftovers of an interrupted run
    started = time.monotonic()
    try:
        status = runner.start(SERVICES, wait=300)
        yield Sandbox(runner, status, time.monotonic() - started)
    finally:
        runner.stop(volumes=True)


def _docker(*args: str) -> str:
    docker = shutil.which("docker")
    assert docker is not None
    return subprocess.run(
        [docker, *args], capture_output=True, text=True, check=True, timeout=60
    ).stdout


def test_services_are_healthy_and_bound_to_loopback(sandbox: Sandbox) -> None:
    by_name = {s.name: s for s in sandbox.status.services}
    for name in SERVICES:
        assert by_name[name].state == "running" and by_name[name].healthy, by_name[name]
    assert sandbox.status.error is None
    assert sandbox.status.state in ("running", "partial")  # partial: other plugins' services
    ports = _docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={PROJECT_NAME}",
        "--format",
        "{{.Ports}}",
    )
    assert "127.0.0.1:" in ports and "0.0.0.0" not in ports  # noqa: S104 and "[::]" not in ports
    logs = sandbox.runner.logs("s3", tail=50)
    assert any("bucket platybus ready" in line for line in logs)
    assert all(SANDBOX_PASSWORD not in line for line in logs)


def test_ducklake_preset_on_sandbox_s3_and_postgres(sandbox: Sandbox, tmp_path: Path) -> None:
    hub = Hub.init(tmp_path / "hub")
    runtime = HubContext(hub)
    try:
        result = hub_service.provision_project(
            runtime,
            hub_service.ProjectRequest(
                id="lakehouse",
                transform="sql",
                template="demo",
                store=hub_service.StoreRequest(
                    type="ducklake",
                    name="lake",
                    settings=sandbox.settings(store_spec("ducklake").sandbox, "lakehouse"),
                ),
            ),
        )
        assert result.store_check is not None and result.store_check.ok, result.store_check
        ctx = runtime.get("lakehouse")
        facts = ctx.engine.primary.describe()
        assert facts["catalog"] == "postgres"
        assert facts["location"] == "s3://platybus/ducklake/lakehouse/"
        assert facts["metadata_schema"] == "lake_lakehouse"
        assert SANDBOX_PASSWORD not in str(facts)
        run = run_pipeline(ctx.engine, ctx.project, "demo")
        assert run.status == "success", run.error
        assert ctx.engine.execute("select count(*) from marts.sales_daily").scalar() == 5
        files = ctx.engine.execute(
            "select count(*) from glob('s3://platybus/ducklake/**/*.parquet')"
        ).scalar()
        assert isinstance(files, int) and files > 0
    finally:
        runtime.close_all()


@pytest.mark.parametrize("store_type", ["ducklake", "postgres"])
def test_projects_on_the_same_preset_are_isolated(
    sandbox: Sandbox, engine: Engine, tmp_path: Path, store_type: str
) -> None:
    """Regression: every project on the sandbox DuckLake preset shared one lake (same
    catalog database and S3 prefix). Now each gets its own metadata schema and prefix
    (DuckLake) or its own database (Postgres), created on first use."""
    hub = Hub.init(tmp_path / "hub")
    runtime = HubContext(hub)
    ids = (f"{store_type}-one", f"{store_type}-two")
    try:
        for project_id in ids:
            settings = sandbox.settings(store_spec(store_type).sandbox, project_id)
            result = hub_service.provision_project(
                runtime,
                hub_service.ProjectRequest(
                    id=project_id,
                    transform="sql",
                    store=hub_service.StoreRequest(type=store_type, name="wh", settings=settings),
                ),
            )
            assert result.store_check is not None and result.store_check.ok, result.store_check
            project_engine = runtime.get(project_id).engine
            project_engine.run("drop table if exists raw.items")
            project_engine.run(f"create table raw.items as select '{project_id}' as owner")
        for project_id in ids:
            project_engine = runtime.get(project_id).engine
            assert project_engine.execute("select owner from raw.items").rows() == [(project_id,)]
            if store_type == "ducklake":
                key = project_id.replace("-", "_")
                files = project_engine.execute(
                    f"select count(*) from glob('s3://platybus/ducklake/{key}/**/*.parquet')"
                ).scalar()
                assert isinstance(files, int) and files > 0
        # Opening a project again finds its lake / database as it was left.
        for project_id in ids:
            ctx = runtime.reopen(project_id)
            assert ctx.engine.execute("select owner from raw.items").rows() == [(project_id,)]
    finally:
        runtime.close_all()
    # What the sandbox Postgres holds now: one metadata schema / database per project.
    if store_type == "ducklake":
        database, expected = POSTGRES_CATALOG_DB, {"lake_ducklake_one", "lake_ducklake_two"}
        listing = "select nspname from pg_namespace where nspname like ''lake_%''"
    else:
        database, expected = POSTGRES_WAREHOUSE_DB, {"wh_postgres_one", "wh_postgres_two"}
        listing = "select datname from pg_database where datname like ''wh_%''"
    engine.attach_connector(create_connector("pg", _postgres_url(sandbox, database)))
    rows = engine.execute(f"select * from postgres_query('pg', '{listing}')").rows()
    assert expected <= {r[0] for r in rows}


def _postgres_url(sandbox: Sandbox, database: str) -> str:
    spec = connector_spec("postgres")
    if spec.sandbox is not None:
        values = sandbox.settings(spec.sandbox)
        if database != POSTGRES_SOURCE_DB:
            values["database"] = database
        return build_url(spec, clean_values(spec, values))
    port = sandbox.runner.host_port(POSTGRES_PORT)
    return f"postgres://{SANDBOX_USER}:{SANDBOX_PASSWORD}@127.0.0.1:{port}/{database}"


def _counts(engine: Engine, catalog: str, tables: Mapping[str, str]) -> dict[str, object]:
    return {
        name: engine.execute(f"select count(*) from {catalog}.{qualified}").scalar()
        for name, qualified in tables.items()
    }


def test_postgres_source_is_seeded_and_warehouse_is_empty(sandbox: Sandbox, engine: Engine) -> None:
    engine.attach_connector(create_connector("shop", _postgres_url(sandbox, POSTGRES_SOURCE_DB)))
    tables = {t: f"public.{t}" for t in ("customers", "orders", "payments")}
    assert _counts(engine, "shop", tables) == {"customers": 100, "orders": 1000, "payments": 1200}
    assert engine.execute("select count(updated_at) from shop.public.orders").scalar() == 1000
    orphans = engine.execute(
        "select count(*) from shop.public.payments p "
        "anti join shop.public.orders o on o.id = p.order_id"
    ).scalar()
    assert orphans == 0

    engine.attach_connector(create_connector("wh", _postgres_url(sandbox, POSTGRES_WAREHOUSE_DB)))
    with engine.connection() as con:
        user_tables = con.execute(
            "select count(*) from duckdb_tables() where database_name = 'wh' "
            "and schema_name not in ('information_schema', 'pg_catalog')"
        ).fetchone()
    assert user_tables == (0,)


def test_jaffle_pg_example_runs_on_the_sandbox_source(sandbox: Sandbox, tmp_path: Path) -> None:
    """The example's optional Postgres pipeline works against the seeded tables as is."""
    project = create_project(tmp_path / "shop", example="jaffle-shop")
    (project.root / "connections.yml").write_text(
        f"shop: {_postgres_url(sandbox, POSTGRES_SOURCE_DB)}\n", encoding="utf-8"
    )
    from platybus.config import load_project

    project = load_project(project.root)
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "jaffle_pg")
        assert first.status == "success", first.error
        rows = {s.name: s.rows for s in first.steps if s.kind == "extract"}
        assert rows == {
            "extract raw.customers": 100,
            "extract raw.orders": 1000,
            "extract raw.payments": 1200,
        }
        assert engine.execute("select count(*) from marts.orders").scalar() == 1000
        again = run_pipeline(engine, project, "jaffle_pg")
        assert again.status == "success", again.error
        assert {s.rows for s in again.steps if s.kind == "extract"} == {0}


def test_clickhouse_events_through_the_connector_preset(sandbox: Sandbox, engine: Engine) -> None:
    spec = connector_spec("clickhouse")
    url = build_url(spec, clean_values(spec, sandbox.settings(spec.sandbox)))
    connector = create_connector("ch", url)
    with engine.connection() as con:
        check = connector.test(con)
        assert check.ok, check.message
        assert "analytics.events" in connector.list_objects(con)
        table = connector.read(
            con,
            ReadRequest(
                query="select event_type, count() as n, sum(revenue) as revenue "
                "from analytics.events group by event_type"
            ),
        ).read_all()
    by_type = dict(zip(table["event_type"].to_pylist(), table["n"].to_pylist(), strict=True))
    assert sum(by_type.values()) == 5000 and by_type["page_view"] == 2501
    assert sum(table["revenue"].to_pylist()) > 0


def test_restart_is_idempotent_and_volumes_are_removed(sandbox: Sandbox, engine: Engine) -> None:
    started = time.monotonic()
    status = sandbox.runner.start(SERVICES, wait=120)  # init containers run again
    warm = time.monotonic() - started
    assert all(s.healthy for s in status.services if s.name in SERVICES)
    engine.attach_connector(create_connector("shop", _postgres_url(sandbox, POSTGRES_SOURCE_DB)))
    assert engine.execute("select count(*) from shop.public.orders").scalar() == 1000
    # reported with `pytest -s` / `-rP`
    print(f"sandbox cold start {sandbox.cold_start:.1f}s, warm restart {warm:.1f}s")  # noqa: T201

    stopped = sandbox.runner.stop(volumes=True)
    assert stopped.state == "stopped"
    assert all(s.state == "missing" for s in stopped.services)
    leftovers = _docker(
        "volume", "ls", "--filter", f"label=com.docker.compose.project={PROJECT_NAME}", "-q"
    )
    assert leftovers.strip() == ""
