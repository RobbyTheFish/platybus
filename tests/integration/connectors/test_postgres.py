from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import load_project
from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.engine import Engine
from platybus.errors import QueryError
from tests.integration.conftest import DbServer, raw_duckdb

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def seeded(postgres_server: DbServer) -> Iterator[DbServer]:
    s = postgres_server
    con = raw_duckdb()
    con.execute("LOAD postgres")
    con.execute(
        f"ATTACH 'host={s.host} port={s.port} user={s.user} password={s.password} "
        f"dbname={s.database}' AS pg (TYPE postgres)"
    )
    con.execute("CREATE SCHEMA IF NOT EXISTS pg.sales")
    con.execute(
        "CREATE OR REPLACE TABLE pg.public.orders AS SELECT * FROM (VALUES "
        "(1, 10.5, TIMESTAMP '2024-01-01 10:00:00', 'new'), "
        "(2, 20.0, TIMESTAMP '2024-01-02 10:00:00', 'it''s paid'), "
        "(3, 30.0, TIMESTAMP '2024-01-03 10:00:00', 'paid')) t(id, amount, updated_at, status)"
    )
    con.execute("CREATE OR REPLACE TABLE pg.sales.targets AS SELECT 1 AS id, 100 AS goal")
    con.close()
    yield s


def test_check_ok_and_bad_password(engine: Engine, seeded: DbServer) -> None:
    good = create_connector("shop", seeded.url("postgres"))
    bad = create_connector("shop", seeded.url("postgres", password="wrong-password"))
    with engine.connection() as con:
        ok = good.test(con)
        failed = bad.test(con)
    assert ok.ok, ok.message
    assert "PostgreSQL" in ok.message
    assert not failed.ok
    assert "wrong-password" not in failed.message


def test_read_table_query_and_cursor(engine: Engine, seeded: DbServer) -> None:
    conn = create_connector("shop", seeded.url("postgres"))
    engine.attach_connector(conn)
    with engine.connection() as con:
        tables = conn.list_objects(con)
        assert {"public.orders", "sales.targets"} <= set(tables)
        assert conn.list_objects(con, "sales.") == ["sales.targets"]
        reader = conn.read(con, ReadRequest(table="orders"))
        assert reader.read_all().num_rows == 3
    incr = engine.execute(
        conn.source_sql(
            ReadRequest(
                query="select id, status, updated_at from public.orders where status <> 'x'",
                cursor=CursorFilter("updated_at", "2024-01-01 12:00:00"),
            )
        ).replace("select *", "select id, status", 1)
        + " order by id"
    )
    assert incr.rows() == [(2, "it's paid"), (3, "paid")]
    by_table = engine.execute(
        conn.source_sql(ReadRequest(table="public.orders", cursor=CursorFilter("id", 2)))
    )
    assert [r[0] for r in by_table.rows()] == [3]
    with pytest.raises(QueryError, match=r"(?i)read.only"):
        engine.run("insert into shop.public.orders values (9, 1, now(), 'x')")


def test_platybus_sql_one_line(
    seeded: DbServer, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PB_TEST_PG_PASSWORD", seeded.password)
    runner = CliRunner()
    url = seeded.url("postgres", password="${PB_TEST_PG_PASSWORD}")
    added = runner.invoke(app, ["connect", "add", "shop", url, "--json"])
    assert added.exit_code == 0, added.output
    data = json.loads(added.stdout)
    assert data["check"]["ok"] is True, data
    assert seeded.password not in added.stdout
    assert "${PB_TEST_PG_PASSWORD}" in (project_dir / "connections.yml").read_text("utf-8")

    result = runner.invoke(
        app, ["sql", "select count(*) as n, sum(amount) as s from shop.public.orders", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["rows"] == [[3, 60.5]]

    with Engine.open(load_project(project_dir)) as engine:
        engine.run("create table raw.pg_orders as select * from shop.public.orders")
        assert engine.execute("select count(*) from raw.pg_orders").scalar() == 3
        remote = engine.execute(
            "select * from postgres_query('shop', 'select count(*) from sales.targets')"
        )
        assert remote.scalar() == 1
