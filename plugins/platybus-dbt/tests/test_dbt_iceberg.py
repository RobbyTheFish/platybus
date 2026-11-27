"""Real dbt with Apache Iceberg as the primary store (needs Docker: ``-m integration``).

A throwaway ``apache/iceberg-rest-fixture`` over SeaweedFS (the sandbox's service specs).
The dbt worker attaches the catalog by replaying ``IcebergStore.attach_sql()``; the dbt
project is mirrored with the store macros that build ``view`` models as tables and
rebuild tables in place (Iceberg has no views and no table swap by rename in DuckDB).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from dbt_testkit import load_dbt_project, write
from fastapi.testclient import TestClient
from testcontainers.core.container import DockerContainer
from tests.integration.icebergstack import rest_catalog, settings, use_iceberg_primary, wipe
from tests.integration.pgstore import assert_no_secret, wait_run

from platybus.config import Project
from platybus.engine import Engine
from platybus.engine.introspect import list_tables
from platybus.etl import run_pipeline
from platybus.etl.history import RunResult, StepResult
from platybus.hub import Hub
from platybus.sandbox.base import SANDBOX_PASSWORD
from platybus.scaffold import create_project
from platybus.server import create_app
from platybus_dbt import shutdown_workers
from platybus_dbt.overrides import OVERRIDES_FILE

pytestmark = pytest.mark.integration

NO_VIEWS = "table (iceberg stores have no views) (OK)"


def steps(run: RunResult) -> dict[str, StepResult]:
    return {s.name: s for s in run.steps}


@pytest.fixture(scope="module")
def catalog() -> Iterator[DockerContainer]:
    with rest_catalog() as rest:
        wipe()
        yield rest


@pytest.fixture(scope="module")
def project(
    tmp_path_factory: pytest.TempPathFactory, catalog: DockerContainer
) -> Iterator[Project]:
    root = tmp_path_factory.mktemp("dbtice") / "demo"
    create_project(root)
    use_iceberg_primary(root)
    write(
        root,
        "models/staging/schema.yml",
        "version: 2\nmodels:\n  - name: stg_orders\n    columns:\n      - name: id\n"
        "        data_tests: [not_null, unique]\n",
    )
    write(
        root,
        "models/work/orders_upsert.sql",
        "{{ config(materialized='incremental', unique_key='id') }}\n"
        "select id, status, amount from {{ ref('stg_orders') }}\n"
        "{% if is_incremental() %}where status = 'completed'{% endif %}\n",
    )
    write(
        root,
        "models/work/orders_log.sql",
        "{{ config(materialized='incremental') }}\n"
        "select id, amount from {{ ref('stg_orders') }}\n",
    )
    write(
        root,
        "pipelines/inc.yml",
        "name: inc\ntransform:\n  select: ['+orders_upsert', 'orders_log']\n",
    )
    write(root, "tests/assert_nothing_placed.sql", "select * from {{ ref('flagged') }}\n")
    write(
        root,
        "models/scratch/flagged.sql",
        "{{ config(materialized='table') }}\n"
        "select id from {{ ref('stg_orders') }} where status = 'placed'\n",
    )
    write(root, "pipelines/quality.yml", "name: quality\ntransform:\n  select: ['flagged']\n")
    write(root, "models/scratch/broken.sql", "select no_such_column from {{ ref('stg_orders') }}\n")
    write(root, "pipelines/broken.yml", "name: broken\ntransform:\n  select: ['scratch.broken']\n")
    yield load_dbt_project(root)
    shutdown_workers(root)


@pytest.fixture(scope="module")
def engine(project: Project) -> Iterator[Engine]:
    """Opened before dbt runs and kept open, like the engine of a running server."""
    with Engine.open(project) as eng:
        yield eng


def count(engine: Engine, relation: str) -> object:
    return engine.execute(f"select count(*) from {relation}").scalar()


def assert_dbt_files_clean(project: Project) -> None:
    """dbt's profile, mirror, artifacts and logs hold no S3 secret.

    (The test projects keep the secret in ``stores.yml`` itself, so only what dbt and
    Platybus generated is scanned; the hub test checks a whole project.)
    """
    assert_no_secret(project.state_dir / "dbt", SANDBOX_PASSWORD)


def test_default_template_twice(project: Project, engine: Engine) -> None:
    for attempt in (1, 2):
        run = run_pipeline(engine, project, "demo")
        assert run.status == "success", (attempt, run.error, run.log)
        by_name = steps(run)
        stg = by_name["staging.stg_orders"]
        assert stg.message == NO_VIEWS
        assert stg.rows == 9
        assert by_name["marts.sales_daily"].rows == 5
        assert by_name["unique_stg_orders_id"].status == "success"

    # the engine opened before dbt started sees what dbt built, in the Iceberg catalog
    assert count(engine, "staging.stg_orders") == 9
    assert {t.name for t in list_tables(engine, "marts")} == {"sales_daily"}
    assert get_kind(engine, "staging", "stg_orders") == "table"
    # no leftovers of dbt's build-and-swap
    tables = engine.execute(
        "select schema_name || '.' || table_name from duckdb_tables() "
        "where database_name = 'ice' order by 1"
    ).rows()
    assert not [t for (t,) in tables if "__dbt" in t]
    assert engine.snapshots("marts.sales_daily")  # Iceberg snapshots of a dbt table

    root = project.root
    assert not (root / "macros" / OVERRIDES_FILE).exists()
    assert (project.state_dir / "dbt" / "project" / "macros" / OVERRIDES_FILE).is_file()
    assert_dbt_files_clean(project)


def get_kind(engine: Engine, schema: str, name: str) -> str:
    return str(
        engine.execute(
            "select 'table' from duckdb_tables() where database_name = 'ice' "
            f"and schema_name = '{schema}' and table_name = '{name}'"
        ).scalar()
    )


def test_incremental_select_and_full_refresh(project: Project, engine: Engine) -> None:
    first = run_pipeline(engine, project, "inc")
    assert first.status == "success", first.log
    assert count(engine, "work.orders_upsert") == 9
    assert count(engine, "work.orders_log") == 9

    second = run_pipeline(engine, project, "inc", select=["orders_upsert", "orders_log"])
    assert second.status == "success", second.log
    # unique_key: the completed orders were replaced (delete+insert), not duplicated
    assert count(engine, "work.orders_upsert") == 9
    assert count(engine, "work.orders_log") == 18
    # incremental runs are Iceberg commits on the same table: history grows
    assert len(engine.snapshots("work.orders_log")) >= 2

    refreshed = run_pipeline(engine, project, "inc", select=["orders_log"], full_refresh=True)
    assert refreshed.status == "success", refreshed.log
    assert count(engine, "work.orders_log") == 9
    assert_dbt_files_clean(project)


def test_failing_test_and_model(project: Project, engine: Engine) -> None:
    quality = run_pipeline(engine, project, "quality")
    assert quality.status == "failed"
    failed = steps(quality)["assert_nothing_placed"]
    assert (failed.kind, failed.status) == ("check", "failed")

    broken = run_pipeline(engine, project, "broken")
    assert broken.status == "failed"
    message = steps(broken)["scratch.broken"].message or ""
    assert "no_such_column" in message
    assert SANDBOX_PASSWORD not in message and SANDBOX_PASSWORD not in (broken.log or "")
    assert run_pipeline(engine, project, "demo", select=["stg_orders"]).status == "success"


def test_jaffle_shop_twice(tmp_path: Path, catalog: DockerContainer) -> None:
    wipe()
    root = tmp_path / "shop"
    create_project(root, example="jaffle-shop")
    use_iceberg_primary(root)
    project = load_dbt_project(root)
    try:
        with Engine.open(project) as engine:
            for attempt in (1, 2):
                run = run_pipeline(engine, project, "jaffle")
                assert run.status == "success", (attempt, run.error, run.log)
                assert all(s.status == "success" for s in run.steps), run.log
                by_name = steps(run)
                assert by_name["marts.orders"].rows == 1000
                assert by_name["staging.stg_payments"].message == NO_VIEWS
            assert engine.execute("select count(*) from marts.customers").scalar() == 100
    finally:
        shutdown_workers(root)
    assert_dbt_files_clean(project)


def test_hub_api_flow_with_dbt(tmp_path: Path, catalog: DockerContainer) -> None:
    wipe()
    hub = Hub.init(tmp_path / "hub")
    project_dir = hub.root / "projects" / "icedbt"
    try:
        with TestClient(create_app(hub, services=[]), base_url="http://127.0.0.1") as api:
            catalog_types = {s["key"]: s for s in api.get("/api/services").json()["stores"]}
            assert catalog_types["iceberg"]["transforms"] == ["sql", "dbt"]
            resp = api.post(
                "/api/projects",
                json={
                    "id": "icedbt",
                    "transform": "dbt",
                    "template": "demo",
                    "store": {"name": "ice", "type": "iceberg", "settings": settings()},
                },
            )
            assert resp.status_code == 201, resp.text
            assert resp.json()["project"]["transform"] == "dbt"
            base = "/api/projects/icedbt"
            queued = api.post(f"{base}/pipelines/demo:run")
            assert queued.status_code == 202, queued.text
            detail = wait_run(api, base, queued.json()["run_id"])
            assert detail["status"] == "success", detail["log"]
            assert SANDBOX_PASSWORD not in json.dumps(detail)
            rows = api.post(f"{base}/sql", json={"sql": "select count(*) from marts.sales_daily"})
            assert rows.json()["rows"] == [[5]]
    finally:
        shutdown_workers(project_dir)
    assert_no_secret(project_dir, SANDBOX_PASSWORD)
