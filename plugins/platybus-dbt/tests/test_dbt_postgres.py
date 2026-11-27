"""Real dbt with PostgreSQL as the primary store (needs Docker: ``-m integration``).

The dbt worker attaches the store by replaying ``PostgresStore.attach_sql()``; the
native dbt project is mirrored under ``.platybus/dbt/project`` together with the store
macros that build ``view`` models as tables (Postgres has no views through DuckDB).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from dbt_testkit import load_dbt_project, write
from fastapi.testclient import TestClient
from tests.integration.conftest import (  # noqa: F401 - fixtures used by this module
    DbServer,
    _postgres,
    postgres_database,
    postgres_server,
)
from tests.integration.pgstore import (
    WH,
    assert_no_secret,
    pg_query,
    store_settings,
    use_postgres_primary,
    wait_run,
)

from platybus.config import Project
from platybus.engine import Engine
from platybus.engine.introspect import list_tables
from platybus.etl import run_pipeline
from platybus.etl.history import RunResult, StepResult
from platybus.hub import Hub
from platybus.scaffold import create_project
from platybus.server import create_app
from platybus_dbt import shutdown_workers
from platybus_dbt.overrides import OVERRIDES_FILE

pytestmark = pytest.mark.integration


def steps(run: RunResult) -> dict[str, StepResult]:
    return {s.name: s for s in run.steps}


@pytest.fixture(scope="module")
def warehouse(postgres_database: Callable[[str], DbServer]) -> DbServer:  # noqa: F811
    return postgres_database("pg_store_dbt")


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory, warehouse: DbServer) -> Iterator[Project]:
    root = tmp_path_factory.mktemp("dbtpg") / "demo"
    create_project(root)
    use_postgres_primary(root, warehouse)
    write(
        root,
        "models/staging/schema.yml",
        "version: 2\nmodels:\n  - name: stg_orders\n    columns:\n      - name: id\n"
        "        data_tests: [not_null, unique]\n",
    )
    # incremental models: delete+insert by unique_key, and plain appends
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
    # a failing dbt test and a model that cannot be built
    write(
        root,
        "tests/assert_nothing_placed.sql",
        "select * from {{ ref('flagged') }}\n",
    )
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


def test_default_template_twice(project: Project, engine: Engine, warehouse: DbServer) -> None:
    for attempt in (1, 2):
        run = run_pipeline(engine, project, "demo")
        assert run.status == "success", (attempt, run.error, run.log)
        by_name = steps(run)
        stg = by_name["staging.stg_orders"]
        # a view model, built as a table: the step says so and counts its rows
        assert stg.message == "table (postgres stores have no views) (OK)"
        assert stg.rows == 9
        assert by_name["marts.sales_daily"].rows == 5
        assert by_name["unique_stg_orders_id"].status == "success"

    # The engine opened before dbt started sees the tables dbt created.
    assert count(engine, "staging.stg_orders") == 9
    assert {t.name for t in list_tables(engine, "marts")} >= {"sales_daily"}
    # Plain Postgres tables, no leftovers of dbt's build-and-swap.
    tables = pg_query(
        warehouse,
        "select table_schema || '.' || table_name || ':' || table_type "
        "from information_schema.tables where table_schema in ('staging', 'marts') order by 1",
    )
    assert ("marts.sales_daily:BASE TABLE",) in tables
    assert ("staging.stg_orders:BASE TABLE",) in tables
    assert not [t for (t,) in tables if "__dbt" in t]

    # The user's dbt files are untouched; dbt ran on the mirror with the store macros.
    root = project.root
    assert not (root / "macros" / OVERRIDES_FILE).exists()
    assert (project.state_dir / "dbt" / "project" / "macros" / OVERRIDES_FILE).is_file()
    assert not (root / "target").exists() and not (root / "logs").exists()
    assert_no_secret(root, warehouse.password)


def test_incremental_select_and_full_refresh(
    project: Project, engine: Engine, warehouse: DbServer
) -> None:
    first = run_pipeline(engine, project, "inc")
    assert first.status == "success", first.log
    assert count(engine, "work.orders_upsert") == 9
    assert count(engine, "work.orders_log") == 9

    second = run_pipeline(engine, project, "inc", select=["orders_upsert", "orders_log"])
    assert second.status == "success", second.log
    assert sorted(s.name for s in second.steps if s.kind == "model") == [
        "work.orders_log",
        "work.orders_upsert",
    ]
    # unique_key: the completed orders were replaced, not duplicated; no key: appended
    assert count(engine, "work.orders_upsert") == 9
    assert count(engine, "work.orders_log") == 18

    refreshed = run_pipeline(engine, project, "inc", select=["orders_log"], full_refresh=True)
    assert refreshed.status == "success", refreshed.log
    assert count(engine, "work.orders_log") == 9
    assert_no_secret(project.root, warehouse.password)


def test_failing_test_and_model(project: Project, engine: Engine, warehouse: DbServer) -> None:
    quality = run_pipeline(engine, project, "quality")
    assert quality.status == "failed"
    failed = steps(quality)["assert_nothing_placed"]
    assert (failed.kind, failed.status) == ("check", "failed")
    assert quality.error == "1 check(s) failed: assert_nothing_placed"

    broken = run_pipeline(engine, project, "broken")
    assert broken.status == "failed"
    message = steps(broken)["scratch.broken"].message or ""
    assert "no_such_column" in message
    assert warehouse.password not in message and warehouse.password not in (broken.log or "")
    # the worker and the engine survive
    assert run_pipeline(engine, project, "demo", select=["stg_orders"]).status == "success"


def test_jaffle_shop_twice(
    tmp_path: Path,
    postgres_database: Callable[[str], DbServer],  # noqa: F811
) -> None:
    warehouse = postgres_database("pg_store_dbt_jaffle")
    root = tmp_path / "shop"
    create_project(root, example="jaffle-shop")
    use_postgres_primary(root, warehouse)
    project = load_dbt_project(root)
    try:
        with Engine.open(project) as engine:
            for attempt in (1, 2):
                run = run_pipeline(engine, project, "jaffle")
                assert run.status == "success", (attempt, run.error, run.log)
                assert all(s.status == "success" for s in run.steps), run.log
                by_name = steps(run)
                assert by_name["marts.orders"].rows == 1000
                assert by_name["staging.stg_payments"].message == (
                    "table (postgres stores have no views) (OK)"
                )
            assert engine.execute("select count(*) from marts.customers").scalar() == 100
    finally:
        shutdown_workers(root)
    assert_no_secret(root, warehouse.password)


def test_hub_api_flow_with_dbt(
    tmp_path: Path,
    postgres_database: Callable[[str], DbServer],  # noqa: F811
) -> None:
    warehouse = postgres_database("pg_store_dbt_hub")
    hub = Hub.init(tmp_path / "hub")
    settings = {k: v for k, v in store_settings(warehouse).items() if k != "type"}
    project_dir = hub.root / "projects" / "pgdbt"
    try:
        with TestClient(create_app(hub, services=[]), base_url="http://127.0.0.1") as api:
            resp = api.post(
                "/api/projects",
                json={
                    "id": "pgdbt",
                    "transform": "dbt",
                    "template": "demo",
                    "store": {
                        "name": WH,
                        "type": "postgres",
                        "settings": {**settings, "password": warehouse.password},
                    },
                },
            )
            assert resp.status_code == 201, resp.text
            assert resp.json()["project"]["transform"] == "dbt"
            base = "/api/projects/pgdbt"
            models = api.get(f"{base}/models").json()
            ids = {f"{m['schema']}.{m['name']}" for m in models}
            assert ids >= {"staging.stg_orders", "marts.sales_daily"}
            queued = api.post(f"{base}/pipelines/demo:run")
            assert queued.status_code == 202, queued.text
            detail = wait_run(api, base, queued.json()["run_id"])
            assert detail["status"] == "success", detail["log"]
            assert warehouse.password not in json.dumps(detail)
            rows = api.post(f"{base}/sql", json={"sql": "select count(*) from marts.sales_daily"})
            assert rows.json()["rows"] == [[5]]
            tables = api.get(f"{base}/catalog/tables", params={"schema": "staging"}).json()
            assert [t["name"] for t in tables] == ["stg_orders"]
    finally:
        shutdown_workers(project_dir)
    assert_no_secret(project_dir, warehouse.password)
