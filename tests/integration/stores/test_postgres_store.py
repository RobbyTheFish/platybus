"""PostgreSQL as the primary store, with the ``sql`` transform engine (pinned by
tests/conftest.py). The dbt side is in plugins/platybus-dbt/tests/test_dbt_postgres.py.

Every ETL path writes plain Postgres tables through DuckDB: seeds, the four extract
modes, view/table/incremental models, checks, catalog browsing, ``platybus sql``,
federated queries and the hub API.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import load_project
from platybus.engine import Engine
from platybus.engine.introspect import list_schemas, list_tables
from platybus.errors import CatalogError
from platybus.etl import run_pipeline
from platybus.hub import Hub
from platybus.scaffold import create_project
from platybus.server import create_app
from tests.integration.conftest import DbServer
from tests.integration.pgstore import (
    WH,
    assert_no_secret,
    pg_connect,
    pg_query,
    store_settings,
    use_postgres_primary,
    wait_run,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def warehouse(postgres_database: Callable[[str], DbServer]) -> DbServer:
    return postgres_database("pg_store_sql")


@pytest.fixture(scope="module")
def source(postgres_database: Callable[[str], DbServer]) -> DbServer:
    """A second database playing an application database to extract from."""
    server = postgres_database("pg_store_source")
    con = pg_connect(server)
    try:
        con.execute(
            "CREATE TABLE pg.public.items AS SELECT i AS id, 'item ' || i AS name, "
            "TIMESTAMP '2026-09-01' + INTERVAL (i) MINUTE AS updated_at FROM range(1, 6) t(i)"
        )
    finally:
        con.close()
    return server


def fresh_schema(server: DbServer, *schemas: str) -> None:
    con = pg_connect(server)
    try:
        for schema in schemas:
            con.execute(f"CALL postgres_execute('pg', 'DROP SCHEMA IF EXISTS {schema} CASCADE')")
    finally:
        con.close()


def test_default_template_twice(tmp_path: Path, warehouse: DbServer) -> None:
    fresh_schema(warehouse, "raw", "staging", "marts")
    root = create_project(tmp_path / "p").root
    use_postgres_primary(root, warehouse)
    project = load_project(root)
    assert project.default_store == WH
    with Engine.open(project) as engine:
        assert engine.primary.type == "postgres"
        for attempt in (1, 2):
            result = run_pipeline(engine, project, "demo")
            assert result.status == "success", (attempt, result.error)
            steps = {s.name: s for s in result.steps}
            stg = steps["staging.stg_orders"]
            assert stg.message == "table (postgres stores have no views)"
            assert steps["marts.sales_daily"].rows == 5
        # Same row counts after the second run: no duplicates.
        assert engine.execute("select count(*) from raw.orders").scalar() == 10
        assert engine.execute("select count(*) from staging.stg_orders").scalar() == 9

        # Catalog browsing hides the Postgres system schemas.
        schemas = {s.name for s in list_schemas(engine)}
        assert {"raw", "staging", "marts"} <= schemas
        assert not schemas & {"information_schema", "pg_catalog", "pg_toast"}
        assert {t.name for t in list_tables(engine, "marts")} == {"sales_daily"}
        # Run history lives in the private system DuckLake, not in Postgres.
        assert "platybus_meta" not in schemas

    # Plain Postgres tables: any client sees them.
    kinds = pg_query(
        warehouse,
        "select table_schema, table_name, table_type from information_schema.tables "
        "where table_schema in ('raw', 'staging', 'marts') order by 1, 2",
    )
    assert kinds == [
        ("marts", "sales_daily", "BASE TABLE"),
        ("raw", "orders", "BASE TABLE"),
        ("staging", "stg_orders", "BASE TABLE"),
    ]
    assert_no_secret(root, warehouse.password)


def test_jaffle_shop_twice(tmp_path: Path, warehouse: DbServer) -> None:
    fresh_schema(warehouse, "raw", "staging", "marts")
    root = create_project(tmp_path / "shop", example="jaffle-shop").root
    use_postgres_primary(root, warehouse)
    project = load_project(root)
    with Engine.open(project) as engine:
        counts = []
        for attempt in (1, 2):
            result = run_pipeline(engine, project, "jaffle")
            assert result.status == "success", (attempt, result.error)
            failed = [s.name for s in result.steps if s.status not in ("success", "warn")]
            assert failed == []
            counts.append(
                engine.execute(
                    "select (select count(*) from marts.orders), "
                    "(select count(*) from marts.customers)"
                ).rows()[0]
            )
        assert counts[0] == counts[1] and counts[0][0] > 0


def test_four_extract_modes(tmp_path: Path, warehouse: DbServer, source: DbServer) -> None:
    fresh_schema(warehouse, "raw")
    root = create_project(tmp_path / "p").root
    use_postgres_primary(root, warehouse)
    (root / ".env").write_text(
        (root / ".env").read_text(encoding="utf-8") + f"SRC_PASSWORD={source.password}\n",
        encoding="utf-8",
    )
    (root / "connections.yml").write_text(
        f"shop: {source.url('postgres', password='${SRC_PASSWORD}')}\n", encoding="utf-8"
    )
    query = "select id, name, updated_at from public.items"
    (root / "pipelines" / "ingest.yml").write_text(
        "name: ingest\nextract:\n"
        f"  - {{from: shop, query: '{query}', into: raw.items_full, mode: full}}\n"
        f"  - {{from: shop, query: '{query}', into: raw.items_append, mode: append}}\n"
        f"  - {{from: shop, query: '{query}', into: raw.items_incr, mode: incremental, "
        "cursor: updated_at}\n"
        f"  - {{from: shop, query: '{query}', into: raw.items_merge, mode: merge, "
        "cursor: updated_at, key: id}\n",
        encoding="utf-8",
    )
    project = load_project(root)
    with Engine.open(project) as engine:

        def counts() -> dict[str, int]:
            return {
                mode: int(engine.execute(f"select count(*) from raw.items_{mode}").scalar())
                for mode in ("full", "append", "incr", "merge")
            }

        first = run_pipeline(engine, project, "ingest")
        assert first.status == "success", first.error
        assert counts() == {"full": 5, "append": 5, "incr": 5, "merge": 5}

        con = pg_connect(source)
        try:
            con.execute(
                "UPDATE pg.public.items SET name = 'renamed', "
                "updated_at = TIMESTAMP '2026-10-01' WHERE id = 2"
            )
            con.execute("INSERT INTO pg.public.items VALUES (6, 'item 6', TIMESTAMP '2026-10-02')")
        finally:
            con.close()

        second = run_pipeline(engine, project, "ingest")
        assert second.status == "success", second.error
        rows = {s.name: s.rows for s in second.steps}
        assert rows["extract raw.items_incr"] == 2 and rows["extract raw.items_merge"] == 2
        assert counts() == {"full": 6, "append": 11, "incr": 7, "merge": 6}
        name = engine.execute("select name from raw.items_merge where id = 2").scalar()
        assert name == "renamed"
    assert_no_secret(root, source.password)


MODELS = {
    "models/staging/src.sql": "select * from raw.events",
    "models/marts/events_merge.sql": (
        "{{ config(materialized='incremental', unique_key='id') }}\n"
        "select id, v from {{ ref('staging.src') }}\n"
        "{% if is_incremental() %}where v >= 'b'{% endif %}"
    ),
    "models/marts/events_append.sql": (
        "{{ config(materialized='incremental') }}\n"
        "select id, v from {{ ref('staging.src') }}\n"
        "{% if is_incremental() %}where id > (select max(id) from {{ this }}){% endif %}"
    ),
}


def test_incremental_models_and_failures(tmp_path: Path, warehouse: DbServer) -> None:
    fresh_schema(warehouse, "raw", "staging", "marts")
    root = create_project(tmp_path / "p").root
    use_postgres_primary(root, warehouse)
    for rel, text in MODELS.items():
        (root / rel).write_text(text, encoding="utf-8")
    (root / "pipelines" / "events.yml").write_text(
        "name: events\ntransform:\n  select: ['staging.src', 'marts.events_*']\n"
        "checks:\n  - model: marts.events_merge\n    unique: [id]\n",
        encoding="utf-8",
    )
    project = load_project(root)
    with Engine.open(project) as engine:
        engine.run("create table raw.events as select 1 as id, 'a' as v union all select 2, 'b'")
        first = run_pipeline(engine, project, "events")
        assert first.status == "success", first.error
        engine.run("update raw.events set v = 'c' where id = 2")
        engine.run("insert into raw.events values (3, 'd')")
        second = run_pipeline(engine, project, "events")
        assert second.status == "success", second.error
        messages = {s.name: s.message for s in second.steps}
        assert str(messages["marts.events_merge"]).startswith("incremental merge on")
        assert messages["marts.events_append"] == "incremental insert"
        merged = engine.execute("select id, v from marts.events_merge order by id").rows()
        assert merged == [(1, "a"), (2, "c"), (3, "d")]
        assert engine.execute("select count(*) from marts.events_append").scalar() == 3

        refreshed = run_pipeline(engine, project, "events", full_refresh=True)
        assert refreshed.status == "success", refreshed.error
        assert engine.execute("select count(*) from marts.events_append").scalar() == 3

        # A failing model fails the run with Postgres' error, the password masked.
        (root / "models" / "marts" / "broken.sql").write_text(
            "select no_such_column from raw.events", encoding="utf-8"
        )
        project = load_project(root)
        broken = run_pipeline(engine, project, "events", select=["marts.broken"])
        assert broken.status == "failed"
        assert broken.error is not None and "no_such_column" in broken.error
        assert warehouse.password not in broken.error


TYPED_MODELS = {
    "models/marts/typed.sql": (
        "select id, sum(x) as total, max(x)::uhugeint as utotal, "
        "any_value('ok'::enum('ok', 'meh')) as mood, "
        "any_value({'a': id, 'b': 'x'}) as s, any_value(map {'k': id}) as m, "
        "any_value(union_value(n := id)::union(n integer, s varchar)) as u, "
        "any_value([[id], [id, 2]]) as ll, any_value([id, 2]::integer[2]) as arr "
        "from raw.nums group by id"
    ),
    "models/marts/typed_inc.sql": (
        "{{ config(materialized='incremental', unique_key='id') }}\n"
        "select id, sum(x) as total, any_value({'a': id}) as s from raw.nums group by id"
    ),
}


def test_types_postgres_cannot_hold_are_cast(tmp_path: Path, warehouse: DbServer) -> None:
    """HUGEINT keeps its precision (numeric(38,0)); ENUM, STRUCT, MAP, UNION and ragged
    lists, which the extension rejects or writes as display text, are stored."""
    fresh_schema(warehouse, "raw", "marts")
    root = create_project(tmp_path / "p").root
    use_postgres_primary(root, warehouse, with_lake=False)
    for rel, text in TYPED_MODELS.items():
        (root / rel).write_text(text, encoding="utf-8")
    (root / "pipelines" / "typed.yml").write_text(
        "name: typed\ntransform:\n  select: ['marts.typed', 'marts.typed_inc']\n",
        encoding="utf-8",
    )
    big = 9_000_000_000_000_000_000  # sum of two of them overflows BIGINT
    project = load_project(root)
    with Engine.open(project) as engine:
        engine.run(f"create table raw.nums as select 1 as id, {big}::decimal(19,0) as x")
        engine.run(f"insert into raw.nums values (1, {big}), (2, 5)")
        for attempt in (1, 2):
            result = run_pipeline(engine, project, "typed")
            assert result.status == "success", (attempt, result.error)
        rows = engine.execute(
            "select id, total, utotal, mood, s, m, u, ll, arr from marts.typed order by id"
        ).rows()
        assert rows[0][:4] == (1, 2 * big, big, "ok")
        assert [json.loads(v) for v in rows[0][4:8]] == [
            {"a": 1, "b": "x"},
            {"k": 1},
            {"n": 1},
            [[1], [1, 2]],
        ]
        assert rows[0][8] == [1, 2]
        # incremental merge and insert paths cast too
        engine.run("insert into raw.nums values (3, 1)")
        result = run_pipeline(engine, project, "typed")
        assert result.status == "success", result.error
        inc = engine.execute("select id, total, s from marts.typed_inc order by id").rows()
        assert [(r[0], r[1], json.loads(r[2])) for r in inc] == [
            (1, 2 * big, {"a": 1}),
            (2, 5, {"a": 2}),
            (3, 1, {"a": 3}),
        ]

    pg_types = pg_query(
        warehouse,
        "select column_name, format_type(atttypid, atttypmod) from pg_attribute a "
        "join information_schema.columns c on c.column_name = a.attname "
        "and c.table_schema = 'marts' and c.table_name = 'typed' "
        "where a.attrelid = 'marts.typed'::regclass and a.attnum > 0 order by a.attnum",
    )
    assert pg_types == [
        ("id", "integer"),
        ("total", "numeric(38,0)"),
        ("utotal", "numeric(38,0)"),
        ("mood", "character varying"),
        ("s", "json"),
        ("m", "json"),
        ("u", "json"),
        ("ll", "json"),
        ("arr", "integer[]"),
    ]
    # any Postgres client reads the exact value and the JSON
    assert pg_query(warehouse, "select total::text, s->>'b' from marts.typed where id = 1") == [
        (str(2 * big), "x")
    ]


def test_cli_sql_and_federated_query(
    tmp_path: Path, warehouse: DbServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    fresh_schema(warehouse, "raw")
    root = create_project(tmp_path / "p").root
    use_postgres_primary(root, warehouse)
    project = load_project(root)
    with Engine.open(project) as engine:
        engine.run("create table raw.customers as select 1 as id, 'Ada' as name")
        engine.run("create schema if not exists lake.raw")
        engine.run("create table lake.raw.orders as select 1 as customer_id, 30 as amount")
        joined = engine.execute(
            "select c.name, sum(o.amount) from raw.customers c "
            "join lake.raw.orders o on o.customer_id = c.id group by c.name"
        ).rows()
        assert joined == [("Ada", 30)]
    monkeypatch.chdir(root)
    out = CliRunner().invoke(app, ["sql", "select name from raw.customers", "--json", "--local"])
    assert out.exit_code == 0, out.output
    assert json.loads(out.output)["rows"] == [["Ada"]]


def test_unreachable_primary_store_is_a_redacted_error(tmp_path: Path, warehouse: DbServer) -> None:
    root = create_project(tmp_path / "p").root
    bad = DbServer(warehouse.host, warehouse.port, warehouse.user, "wrong-Pa55", "pg_store_sql")
    use_postgres_primary(root, bad, with_lake=False)
    with pytest.raises(CatalogError, match="cannot attach PostgreSQL store 'wh'") as err:
        Engine.open(load_project(root))
    assert "wrong-Pa55" not in err.value.message


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[Hub, TestClient]]:
    hub = Hub.init(tmp_path / "hub")
    with TestClient(create_app(hub, services=[]), base_url="http://127.0.0.1") as client:
        yield hub, client


def test_hub_api_flow(api: tuple[Hub, TestClient], warehouse: DbServer) -> None:
    fresh_schema(warehouse, "raw", "staging", "marts")
    hub, client = api
    settings = {k: v for k, v in store_settings(warehouse).items() if k != "type"}
    resp = client.post(
        "/api/projects",
        json={
            "id": "pgshop",
            "transform": "sql",
            "template": "demo",
            "store": {
                "name": WH,
                "type": "postgres",
                "settings": {**settings, "password": warehouse.password},
            },
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["project"]["store"] == {"name": WH, "type": "postgres"}
    assert created["store_check"]["ok"] is True
    project_dir = hub.root / "projects" / "pgshop"
    assert warehouse.password not in (project_dir / "stores.yml").read_text(encoding="utf-8")

    base = "/api/projects/pgshop"
    store = client.get(f"{base}/stores").json()[0]
    assert store["capabilities"]["views"] is False and store["status"] == "ready"
    assert warehouse.password not in json.dumps(store)
    queued = client.post(f"{base}/pipelines/demo:run")
    assert queued.status_code == 202, queued.text
    detail = wait_run(client, base, queued.json()["run_id"])
    assert detail["status"] == "success", detail["error"]
    tables = client.get(f"{base}/catalog/tables", params={"schema": "marts"}).json()
    assert [t["name"] for t in tables] == ["sales_daily"]
    schemas = {s["name"] for s in client.get(f"{base}/catalog/schemas").json()}
    assert "pg_catalog" not in schemas and "marts" in schemas
    rows = client.post(f"{base}/sql", json={"sql": "select count(*) from marts.sales_daily"})
    assert rows.json()["rows"] == [[5]]
    assert_no_secret(project_dir, warehouse.password)
