"""Iceberg as a project's primary store: a real REST catalog over SeaweedFS (Docker).

The containers are the sandbox's own service specs (image, environment) on a private
network, published on fixed host ports 28xxx. Every test starts from an empty catalog.
"""

from __future__ import annotations

import json
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient
from testcontainers.core.container import DockerContainer
from typer.testing import CliRunner

from platybus.cli import app as cli_app
from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.engine.introspect import get_table, list_columns, list_schemas, list_tables
from platybus.errors import CatalogError, QueryError
from platybus.etl import run_pipeline
from platybus.etl.sql import create_table_as
from platybus.hub import Hub
from platybus.sandbox.base import SANDBOX_PASSWORD
from platybus.scaffold import create_project
from platybus.server import create_app
from platybus_iceberg import IcebergSettings, IcebergStore
from tests.integration.conftest import DbServer, raw_duckdb, wait_until
from tests.integration.icebergstack import (
    CATALOG_PORT,
    HOST,
    attached,
    catalog_ready,
    rest_catalog,
    settings,
    use_iceberg_primary,
    wipe,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------- containers
@pytest.fixture(scope="module")
def catalog() -> Iterator[DockerContainer]:
    """SeaweedFS (alias ``s3``) + the Iceberg REST fixture, as the sandbox runs them."""
    with rest_catalog() as rest:
        yield rest


@pytest.fixture
def ice(catalog: DockerContainer) -> Iterator[None]:
    """An empty catalog before and after the test."""
    wipe()
    yield
    wipe()


def iceberg_project(root: Path, example: str | None = None, template: str = "default") -> Project:
    if example:
        create_project(root, example=example)
    else:
        create_project(root, template=template)
    use_iceberg_primary(root)
    return load_project(root)


def rows(engine: Engine, sql: str) -> list[tuple[Any, ...]]:
    return engine.execute(sql).rows()


# ---------------------------------------------------------------------- capabilities
def test_capability_matrix(ice: None) -> None:
    """What the declared capabilities claim is what DuckDB-Iceberg actually does."""
    caps = IcebergStore.capabilities
    con = attached()
    try:
        con.execute("CREATE SCHEMA ice.cap")
        con.execute("CREATE TABLE ice.cap.t AS SELECT 1 AS id, 'a' AS v")

        def works(sql: str) -> bool:
            try:
                con.execute(sql)
            except duckdb.Error:
                return False
            return True

        assert works("CREATE OR REPLACE TABLE ice.cap.t AS SELECT 2 AS id") is caps.replace_table
        assert works("CREATE VIEW ice.cap.v AS SELECT 1 AS x") is caps.views
        merge = (
            "MERGE INTO ice.cap.t AS t USING (SELECT 1 AS id, 'b' AS v UNION ALL "
            "SELECT 2, 'c') AS s ON t.id = s.id WHEN MATCHED THEN UPDATE SET v = s.v "
            "WHEN NOT MATCHED THEN INSERT (id, v) VALUES (s.id, s.v)"
        )
        assert works(merge) is caps.merge
        assert con.execute("SELECT id, v FROM ice.cap.t ORDER BY id").fetchall() == [
            (1, "b"),
            (2, "c"),
        ]
        snaps = con.execute(
            "SELECT snapshot_id FROM iceberg_snapshots(ice.cap.t) ORDER BY sequence_number"
        ).fetchall()
        assert bool(snaps) is caps.snapshots
        first = int(snaps[0][0])  # snapshot ids are random: order by sequence number
        old = con.execute(f"SELECT v FROM ice.cap.t AT (VERSION => {first})").fetchall()
        assert old == [("a",)]
        # The rest of what ETL relies on.
        for sql in (
            "INSERT INTO ice.cap.t BY NAME SELECT 'd' AS v, 3 AS id",
            "UPDATE ice.cap.t SET v = 'x' WHERE id = 3",
            "DELETE FROM ice.cap.t WHERE id = 3",
            "BEGIN; DELETE FROM ice.cap.t WHERE id = 2; "
            "INSERT INTO ice.cap.t VALUES (2, 'z'); COMMIT",
            "ALTER TABLE ice.cap.t ADD COLUMN n INTEGER",
            "ALTER TABLE ice.cap.t RENAME TO t2",
        ):
            assert works(sql), sql
        assert con.execute("SELECT id, v FROM ice.cap.t2 ORDER BY id").fetchall() == [
            (1, "b"),
            (2, "z"),
        ]
    finally:
        con.close()


def table_metadata(schema: str, table: str) -> dict[str, Any]:
    """The table's metadata as the REST catalog serves it."""
    url = f"{HOST}:{CATALOG_PORT}/v1/namespaces/{schema}/tables/{table}"
    with urllib.request.urlopen(url, timeout=10) as resp:  # noqa: S310
        metadata: dict[str, Any] = json.loads(resp.read())["metadata"]
    return metadata


def current_summary(schema: str, table: str) -> dict[str, str]:
    metadata = table_metadata(schema, table)
    current = metadata["current-snapshot-id"]
    snapshot = next(s for s in metadata["snapshots"] if s["snapshot-id"] == current)
    summary: dict[str, str] = snapshot["summary"]
    return summary


def test_rebuild_is_one_commit_and_keeps_history(ice: None) -> None:
    """Rebuilding an existing table replaces its files in one commit of the same table."""
    store = IcebergStore("ice", IcebergSettings.model_validate(settings()))
    con = raw_duckdb()
    reader = attached()
    try:
        store.attach(con)
        con.execute("CREATE SCHEMA ice.rb")
        create_table_as(
            con, store, "rb", "t", "SELECT range::INTEGER AS id, 'v0' AS v FROM range(1000)"
        )
        first = table_metadata("rb", "t")
        # a MERGE adds a merge-on-read position-delete file (DuckDB writes no other kind)
        con.execute(
            "MERGE INTO ice.rb.t AS t USING (SELECT 1 AS id, 'm' AS v) AS s ON t.id = s.id "
            "WHEN MATCHED THEN UPDATE SET v = s.v"
        )
        assert current_summary("rb", "t")["total-delete-files"] == "1"
        for version in (1, 2, 3):
            create_table_as(
                con,
                store,
                "rb",
                "t",
                f"SELECT range::INTEGER AS id, 'v{version}' AS v FROM range(1000)",
            )
            # another connection sees the new contents at once
            assert reader.execute("SELECT count(*), min(v) FROM ice.rb.t").fetchall() == [
                (1000, f"v{version}")
            ]
        metadata = table_metadata("rb", "t")
        assert metadata["table-uuid"] == first["table-uuid"]  # the same table, not a new one
        # create, merge and three rebuilds: one metadata file each, i.e. one commit each
        assert len(metadata["metadata-log"]) == 4
        summary = current_summary("rb", "t")
        # Old data files leave the current snapshot (no merge-on-read pile-up). The delete
        # file of the MERGE stays referenced: pyiceberg cannot drop delete files, it no
        # longer matches any data file, and it does not multiply with rebuilds.
        assert (summary["total-data-files"], summary["total-delete-files"]) == ("1", "1")
        assert summary["total-records"] == "1000"
        # the history continues: the first version is still readable
        oldest = min(metadata["snapshots"], key=lambda s: s["sequence-number"])["snapshot-id"]
        assert con.execute(
            f"SELECT count(*), min(v) FROM ice.rb.t AT (VERSION => {oldest})"
        ).fetchall() == [(1000, "v0")]
        snapshots = store.snapshots(con, "rb.t")
        assert len(snapshots) == len(metadata["snapshots"]) >= 7

        # a failing query changes nothing: no commit, old contents intact
        with pytest.raises(duckdb.Error, match="boom"):
            create_table_as(con, store, "rb", "t", "SELECT error('boom')::INTEGER AS id")
        assert len(table_metadata("rb", "t")["metadata-log"]) == 4
        assert reader.execute("SELECT count(*), min(v) FROM ice.rb.t").fetchall() == [(1000, "v3")]
    finally:
        reader.close()
        con.close()


def test_rebuild_evolves_the_schema_in_the_same_commit(ice: None) -> None:
    store = IcebergStore("ice", IcebergSettings.model_validate(settings()))
    con = raw_duckdb()
    try:
        store.attach(con)
        con.execute("CREATE SCHEMA ice.ev")

        def rebuild(sql: str) -> list[tuple[str, str]]:
            create_table_as(con, store, "ev", "t", sql)
            return [(str(r[0]), str(r[1])) for r in con.execute("DESCRIBE ice.ev.t").fetchall()]

        rebuild("SELECT 1::INTEGER AS id, 'a' AS name, 1.5::DECIMAL(10,2) AS amt, 'x' AS gone")
        log_size = len(table_metadata("ev", "t")["metadata-log"])
        # promote int -> bigint and decimal(10,2) -> (12,2), drop a column, add one, reorder
        assert rebuild(
            "SELECT 'b' AS name, 2::BIGINT AS id, 2.5::DECIMAL(12,2) AS amt, 7::SMALLINT AS extra"
        ) == [("name", "VARCHAR"), ("id", "BIGINT"), ("amt", "DECIMAL(12,2)"), ("extra", "INTEGER")]
        assert len(table_metadata("ev", "t")["metadata-log"]) == log_size + 1  # one commit
        # incompatible type changes: the columns are replaced
        assert rebuild("SELECT 3 AS name, 'three' AS id, gen_random_uuid() AS u") == [
            ("name", "INTEGER"),
            ("id", "VARCHAR"),
            ("u", "UUID"),
        ]
        assert con.execute("SELECT name, id FROM ice.ev.t").fetchall() == [(3, "three")]
        # an unchanged schema is not touched, and UUIDs stay UUIDs
        schemas = len(table_metadata("ev", "t")["schemas"])
        rebuild("SELECT 4 AS name, 'four' AS id, gen_random_uuid() AS u")
        assert len(table_metadata("ev", "t")["schemas"]) == schemas
        # old snapshots keep their own schema
        oldest = min(table_metadata("ev", "t")["snapshots"], key=lambda s: s["sequence-number"])
        old = con.execute(f"SELECT * FROM ice.ev.t AT (VERSION => {oldest['snapshot-id']})")
        assert [d[0] for d in old.description or []] == ["id", "name", "amt", "gone"]
    finally:
        con.close()


def test_bad_catalog_is_a_redacted_error(tmp_path: Path, catalog: DockerContainer) -> None:
    store = IcebergStore(
        "ice", IcebergSettings(uri="http://127.0.0.1:1", token="tok-never-shown-123")
    )
    con = raw_duckdb()
    try:
        with pytest.raises(CatalogError) as info:
            store.attach(con)
    finally:
        con.close()
    assert "cannot attach Iceberg catalog" in str(info.value)
    assert "tok-never-shown-123" not in str(info.value)


# ---------------------------------------------------------------------- engine
def test_engine_open_browse_and_sql(
    ice: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = iceberg_project(tmp_path / "p", template="empty")
    with Engine.open(project) as engine:
        assert engine.lake == "ice" and engine.meta_catalog != "ice"
        assert engine.primary.type == "iceberg"
        assert {s.name for s in list_schemas(engine)} >= {"raw", "staging", "marts"}
        # schema.table resolves in the store; a bare name in its first data schema.
        engine.execute("CREATE TABLE staging.t AS SELECT 1 AS id, 'a' AS v")
        engine.execute("CREATE TABLE r AS SELECT 7 AS x")
        assert rows(engine, "SELECT x FROM raw.r") == [(7,)]
        assert rows(engine, "SELECT id, v FROM staging.t") == [(1, "a")]
        assert [t.qualified for t in list_tables(engine, "staging")] == ["staging.t"]
        assert [(c.name, c.type) for c in list_columns(engine, "staging", "t")] == [
            ("id", "INTEGER"),
            ("v", "VARCHAR"),
        ]
        # Hand-written SQL is not rewritten: types without an Iceberg equivalent fail
        # (ETL casts them, see test_extract_modes); inserting casts implicitly.
        with pytest.raises(QueryError, match="not a valid Iceberg Type"):
            engine.execute("CREATE TABLE raw.small AS SELECT 1::SMALLINT AS id")
        engine.execute("INSERT INTO staging.t SELECT 2::SMALLINT, 'b'")
        assert rows(engine, "SELECT count(*) FROM staging.t") == [(2,)]
        assert get_table(engine, "staging", "t").kind == "table"
        facts = engine.primary.describe()
        assert facts["catalog"] == "iceberg-rest" and SANDBOX_PASSWORD not in str(facts)

    # platybus sql (in-process)
    monkeypatch.chdir(project.root)
    result = CliRunner().invoke(cli_app, ["sql", "--local", "--json", "select x from raw.r"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["rows"] == [[7]]


# ---------------------------------------------------------------------- pipelines
def test_default_template_runs_twice(ice: None, tmp_path: Path) -> None:
    project = iceberg_project(tmp_path / "p")
    with Engine.open(project) as engine:
        for _ in range(2):
            started = time.monotonic()
            result = run_pipeline(engine, project, "demo")
            assert result.status == "success", result.error
            assert time.monotonic() - started < 120
            steps = {s.name: s for s in result.steps}
            assert steps["seed orders"].rows == 10
            assert steps["staging.stg_orders"].message == "table (iceberg stores have no views)"
            assert rows(engine, "SELECT count(*) FROM raw.orders") == [(10,)]
            assert rows(engine, "SELECT count(*) FROM marts.sales_daily") == [(5,)]
        assert get_table(engine, "staging", "stg_orders").kind == "table"
        # the second run rebuilt the tables in place: their history goes back to the first
        first_load = engine.snapshots("raw.orders")[-1].version
        assert len(engine.snapshots("raw.orders")) >= 3  # append, then delete + append
        assert rows(engine, f"SELECT count(*) FROM raw.orders AT (VERSION => {first_load})") == [
            (10,)
        ]
        history = rows(
            engine,
            # Run history stays in the project's local state catalog, not in Iceberg.
            f"SELECT count(*) FROM {engine.meta_catalog}.platybus_meta.runs "
            "WHERE pipeline = 'demo' AND status = 'success'",
        )
        assert history == [(2,)]


def test_jaffle_shop_on_iceberg(ice: None, tmp_path: Path) -> None:
    project = iceberg_project(tmp_path / "shop", example="jaffle-shop")
    with Engine.open(project) as engine:
        for _ in range(2):
            result = run_pipeline(engine, project, "jaffle")
            assert result.status == "success", result.error
            failed = [s.name for s in result.steps if s.status != "success"]
            assert failed == []
        assert rows(engine, "SELECT count(*) FROM marts.customers") == [(100,)]
        assert rows(engine, "SELECT count(*) FROM marts.orders") == [(1000,)]
        assert rows(engine, "SELECT count(*) FROM raw.payments") == [(1137,)]


# ---------------------------------------------------------------------- extract
SOURCE_DDL = """
CREATE TABLE pg.public.items (
    id INTEGER PRIMARY KEY,
    qty SMALLINT,
    price NUMERIC(10, 2),
    attrs JSON,
    tags TEXT[],
    updated_at TIMESTAMP
)
"""

EXTRACT_PIPELINE = """
name: items
extract:
  - from: shop
    table: public.items
    into: raw.items_full
    mode: full
  - from: shop
    table: public.items
    into: raw.items_append
    mode: append
  - from: shop
    table: public.items
    into: raw.items_incremental
    mode: incremental
    cursor: updated_at
  - from: shop
    table: public.items
    into: raw.items_merge
    mode: merge
    cursor: updated_at
    key: id
"""


def _pg(server: DbServer, sql: str) -> None:
    con = raw_duckdb()
    try:
        con.execute("LOAD postgres")
        con.execute(
            f"ATTACH 'host={server.host} port={server.port} user={server.user} "
            f"password={server.password} dbname={server.database}' AS pg (TYPE postgres)"
        )
        con.execute(sql)
    finally:
        con.close()


def test_extract_modes(ice: None, tmp_path: Path, postgres_server: DbServer) -> None:
    _pg(postgres_server, "DROP TABLE IF EXISTS pg.public.items")
    _pg(postgres_server, SOURCE_DDL)
    _pg(
        postgres_server,
        "INSERT INTO pg.public.items VALUES "
        "(1, 5, 9.99, '{\"color\": \"red\"}', ['a'], TIMESTAMP '2026-10-01 10:00:00'), "
        "(2, 1, 0.50, NULL, [], TIMESTAMP '2026-10-01 11:00:00'), "
        "(3, 2, 12.00, '{}', NULL, TIMESTAMP '2026-10-01 12:00:00')",
    )
    project = iceberg_project(tmp_path / "p", template="empty")
    (project.root / "connections.yml").write_text(
        f"shop: {postgres_server.url('postgres')}\n", encoding="utf-8"
    )
    (project.root / "pipelines" / "items.yml").write_text(EXTRACT_PIPELINE, encoding="utf-8")
    project = load_project(project.root)
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "items")
        assert first.status == "success", first.error
        assert {s.name: s.rows for s in first.steps} == {
            "extract raw.items_full": 3,
            "extract raw.items_append": 3,
            "extract raw.items_incremental": 3,
            "extract raw.items_merge": 3,
        }
        # Types Iceberg has no equivalent for are stored as the nearest one.
        types = {c.name: c.type for c in list_columns(engine, "raw", "items_merge")}
        assert types == {
            "id": "INTEGER",
            "qty": "INTEGER",
            "price": "DECIMAL(10,2)",
            "attrs": "VARCHAR",
            "tags": "VARCHAR[]",
            "updated_at": "TIMESTAMP",
        }

        _pg(
            postgres_server,
            "UPDATE pg.public.items SET qty = 50, updated_at = TIMESTAMP '2026-10-02 09:00:00' "
            "WHERE id = 1",
        )
        _pg(
            postgres_server,
            "INSERT INTO pg.public.items VALUES "
            "(4, 7, 1.00, NULL, NULL, TIMESTAMP '2026-10-02 10:00:00')",
        )
        second = run_pipeline(engine, project, "items")
        assert second.status == "success", second.error
        assert {s.name: s.rows for s in second.steps} == {
            "extract raw.items_full": 4,
            "extract raw.items_append": 4,
            "extract raw.items_incremental": 2,
            "extract raw.items_merge": 2,
        }

        def count(table: str) -> int:
            return int(rows(engine, f"SELECT count(*) FROM raw.{table}")[0][0])

        assert count("items_full") == 4
        assert count("items_append") == 7
        assert count("items_incremental") == 5
        assert count("items_merge") == 4
        merged = rows(engine, "SELECT id, qty FROM raw.items_merge ORDER BY id")
        assert merged == [(1, 50), (2, 1), (3, 2), (4, 7)]
        full = rows(engine, "SELECT qty FROM raw.items_full WHERE id = 1")
        assert full == [(50,)]

        # Each merge run is one Iceberg snapshot; time travel reads the first load.
        snaps = engine.snapshots("raw.items_merge")
        assert len(snaps) >= 2
        oldest = snaps[-1].version
        before = rows(
            engine, f"SELECT id, qty FROM raw.items_merge AT (VERSION => {oldest}) ORDER BY id"
        )
        assert before == [(1, 5), (2, 1), (3, 2)]


# ---------------------------------------------------------------------- models
MODELS = {
    "models/marts/inc_append.sql": (
        "{{ config(materialized='incremental') }}\n"
        "select id, amount from raw.orders\n"
        "{% if is_incremental() %}where id > (select max(id) from {{ this }}){% endif %}\n"
    ),
    "models/marts/inc_merge.sql": (
        "{{ config(materialized='incremental', unique_key='id') }}\n"
        "select id, status from raw.orders\n"
        "{% if is_incremental() %}where id >= (select max(id) - 1 from {{ this }})"
        "{% endif %}\n"
    ),
    "models/marts/a_view.sql": (
        "{{ config(materialized='view') }}\nselect count(*) as n from raw.orders\n"
    ),
    "pipelines/inc.yml": "name: inc\ntransform:\n  select: [marts.inc_append, marts.inc_merge]\n",
}


def test_models_and_time_travel(ice: None, tmp_path: Path) -> None:
    project = iceberg_project(tmp_path / "p")
    for path, text in MODELS.items():
        (project.root / path).write_text(text, encoding="utf-8")
    project = load_project(project.root)
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "demo")
        assert first.status == "success", first.error
        notes = {s.name: s.message for s in first.steps}
        assert notes["marts.a_view"] == "table (iceberg stores have no views)"
        assert rows(engine, "SELECT count(*) FROM marts.inc_append") == [(10,)]
        assert rows(engine, "SELECT count(*) FROM marts.inc_merge") == [(10,)]

        engine.execute(
            "INSERT INTO raw.orders (id, customer, created_at, amount, status) VALUES "
            "(1000, 'zed', TIMESTAMP '2026-11-01 10:00:00', 5.00, 'paid')"
        )
        engine.execute("UPDATE raw.orders SET status = 'refunded' WHERE id = 10")
        result = run_pipeline(engine, project, "inc")  # models only: no seed reload
        assert result.status == "success", result.error
        notes = {s.name: s.message for s in result.steps}
        assert notes["marts.inc_append"] == "incremental insert"
        assert notes["marts.inc_merge"] == "incremental merge on ['id']"
        assert rows(engine, "SELECT count(*) FROM marts.inc_append") == [(11,)]
        assert rows(engine, "SELECT count(*) FROM marts.inc_merge") == [(11,)]
        refunded = rows(engine, "SELECT status FROM marts.inc_merge WHERE id = 10")
        assert refunded == [("refunded",)]

        snaps = engine.snapshots("marts.inc_append")
        assert len(snaps) == 2 and snaps[0].snapshot_time >= snaps[1].snapshot_time
        assert all(s.version == str(s.snapshot_id) for s in snaps)
        old = rows(
            engine, f"SELECT count(*) FROM marts.inc_append AT (VERSION => {snaps[1].version})"
        )
        assert old == [(10,)]
        feed = engine.snapshots()
        assert {t for s in feed for tables in s.changes.values() for t in tables} >= {
            "marts.inc_append",
            "raw.orders",
        }


# ---------------------------------------------------------------------- hub API
def test_hub_api_flow(ice: None, tmp_path: Path) -> None:
    hub = Hub.init(tmp_path / "hub")
    with TestClient(create_app(hub, services=[]), base_url=HOST) as api:
        catalog = {s["key"]: s for s in api.get("/api/services").json()["stores"]}
        assert catalog["iceberg"]["category"] == "lakehouse"
        assert catalog["iceberg"]["capabilities"]["views"] is False
        assert "uri" in catalog["iceberg"]["settings_schema"]["properties"]

        created = api.post(
            "/api/projects",
            json={
                "id": "ice-shop",
                "transform": "sql",
                "template": "demo",
                "store": {"name": "ice", "type": "iceberg", "settings": settings()},
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["store_check"]["ok"] is True
        assert body["project"]["store"] == {"name": "ice", "type": "iceberg"}
        root = hub.root / "projects" / "ice-shop"
        assert SANDBOX_PASSWORD not in (root / "stores.yml").read_text(encoding="utf-8")

        base = "/api/projects/ice-shop"
        stores = api.get(f"{base}/stores").json()
        assert stores[0]["capabilities"]["snapshots"] is True
        assert SANDBOX_PASSWORD not in json.dumps(stores)

        queued = api.post(f"{base}/pipelines/demo:run")
        assert queued.status_code == 202, queued.text
        run_id = queued.json()["run_id"]

        def finished() -> dict[str, Any]:
            run: dict[str, Any] = api.get(f"{base}/runs/{run_id}").json()
            if run["status"] in ("queued", "running"):
                raise RuntimeError(run["status"])
            return run

        run = wait_until(finished, timeout=180, what="pipeline run")
        assert run["status"] == "success", run

        tables = api.get(f"{base}/catalog/tables", params={"schema": "marts"}).json()
        assert [t["name"] for t in tables] == ["sales_daily"]
        detail = api.get(f"{base}/catalog/tables/marts/sales_daily").json()
        assert detail["columns"] and all(c["type"] != "UNKNOWN" for c in detail["columns"])
        assert detail["columns"][0]["name"] == "day"
        snaps = api.get(f"{base}/catalog/snapshots", params={"table": "marts.sales_daily"}).json()
        assert snaps and snaps[0]["version"].isdigit()
        version = snaps[0]["version"]
        travel = api.post(
            f"{base}/sql",
            json={"sql": f"select count(*) from marts.sales_daily at (version => {version})"},
        )
        assert travel.status_code == 200, travel.text
        assert travel.json()["rows"] == [[5]]
        check = api.post(f"{base}/stores/ice:test").json()
        assert check["ok"] is True


# ---------------------------------------------------------------------- persistence
def test_catalog_survives_a_restart(ice: None, catalog: DockerContainer) -> None:
    """The sandbox keeps the catalog in a SQLite file, so a restart loses no tables."""
    con = attached()
    try:
        con.execute("CREATE SCHEMA ice.keep")
        con.execute("CREATE TABLE ice.keep.t AS SELECT 42 AS answer")
    finally:
        con.close()
    catalog.get_wrapped_container().restart(timeout=10)
    wait_until(catalog_ready, timeout=120, what="iceberg rest catalog after restart")
    con = attached()
    try:
        assert con.execute("SELECT answer FROM ice.keep.t").fetchall() == [(42,)]
    finally:
        con.close()
