"""PLAN M4 "done when": jaffle-shop loads incrementally from Postgres and builds the marts."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from platybus.config import load_project
from platybus.engine import Engine
from platybus.etl.runner import run_pipeline
from platybus.scaffold import create_project
from tests.integration.conftest import DbServer, raw_duckdb

pytestmark = pytest.mark.integration

JAFFLE_DB = "jaffle_shop"
TABLES = {
    "customers": "id INTEGER, first_name VARCHAR, last_name VARCHAR",
    "orders": "id INTEGER, user_id INTEGER, order_date DATE, status VARCHAR",
    "payments": "id INTEGER, order_id INTEGER, payment_method VARCHAR, amount INTEGER",
}


def _attach(con: duckdb.DuckDBPyConnection, s: DbServer, db: str) -> None:
    con.execute("LOAD postgres")
    con.execute(
        f"ATTACH 'host={s.host} port={s.port} user={s.user} password={s.password} "
        f"dbname={db}' AS pg (TYPE postgres)"
    )


@pytest.fixture(scope="module")
def jaffle_db(postgres_server: DbServer, tmp_path_factory: pytest.TempPathFactory) -> DbServer:
    """A Postgres database with the jaffle-shop tables (+ updated_at) from the example seeds."""
    seeds = create_project(tmp_path_factory.mktemp("seeds") / "p", example="jaffle-shop").root
    con = raw_duckdb()
    try:
        _attach(con, postgres_server, JAFFLE_DB)  # database created by the postgres fixture
        for table, columns in TABLES.items():
            con.execute(
                f"CREATE TABLE pg.public.{table} AS SELECT *, "
                f"TIMESTAMP '2026-09-01 00:00:00' AS updated_at "
                f"FROM read_csv('{(seeds / 'seeds' / f'raw_{table}.csv').as_posix()}', "
                f"header = true, columns = {_columns(columns)})"
            )
    finally:
        con.close()
    return DbServer(
        postgres_server.host,
        postgres_server.port,
        postgres_server.user,
        postgres_server.password,
        JAFFLE_DB,
    )


def _columns(spec: str) -> str:
    pairs = [c.strip().split(" ", 1) for c in spec.split(",")]
    return "{" + ", ".join(f"'{n}': '{t}'" for n, t in pairs) + "}"


def _seed_rows(root: Path, table: str) -> int:
    with (root / "seeds" / f"raw_{table}.csv").open(encoding="utf-8") as fh:
        return sum(1 for _ in csv.reader(fh)) - 1


@pytest.fixture
def pg_project(
    jaffle_db: DbServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    root = create_project(tmp_path / "shop", example="jaffle-shop").root
    (root / ".env").write_text(f"PG_PASSWORD={jaffle_db.password}\n", encoding="utf-8")
    (root / "connections.yml").write_text(
        f"shop: {jaffle_db.url('postgres', password='${PG_PASSWORD}')}\n", encoding="utf-8"
    )
    monkeypatch.chdir(root)
    yield root


def test_jaffle_pg_incremental(pg_project: Path, jaffle_db: DbServer) -> None:
    project = load_project(pg_project)
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "jaffle_pg")
        assert first.status == "success", first.error
        rows = {s.name: s.rows for s in first.steps if s.kind == "extract"}
        assert rows["extract raw.orders"] == _seed_rows(pg_project, "orders")
        orders = engine.execute("select count(*) from marts.orders").scalar()
        assert orders == _seed_rows(pg_project, "orders")

        con = raw_duckdb()
        try:
            _attach(con, jaffle_db, JAFFLE_DB)
            con.execute(
                "UPDATE pg.public.orders SET status = 'returned', "
                "updated_at = TIMESTAMP '2026-09-30 10:00:00' WHERE id = 1"
            )
            con.execute(
                "INSERT INTO pg.public.orders VALUES "
                "(100001, 5, DATE '2026-09-30', 'placed', TIMESTAMP '2026-09-30 11:00:00')"
            )
            con.execute(
                "INSERT INTO pg.public.payments VALUES "
                "(100001, 100001, 'credit_card', 1500, TIMESTAMP '2026-09-30 11:00:00')"
            )
        finally:
            con.close()

        second = run_pipeline(engine, project, "jaffle_pg")
        assert second.status == "success", second.error
        rows = {s.name: s.rows for s in second.steps if s.kind == "extract"}
        assert rows == {
            "extract raw.customers": 0,
            "extract raw.orders": 2,
            "extract raw.payments": 1,
        }
        assert engine.execute("select count(*) from marts.orders").scalar() == orders + 1
        status = engine.execute("select status from marts.orders where order_id = 1").scalar()
        assert status == "returned"
        watermark = engine.execute(
            "select value from platybus_meta.watermarks "
            "where pipeline = 'jaffle_pg' and target = 'raw.orders'"
        ).scalar()
        assert str(watermark).startswith("2026-09-30 11:00:00")
