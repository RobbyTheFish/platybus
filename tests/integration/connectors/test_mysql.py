from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from platybus.config import load_project
from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.engine import Engine
from tests.integration.conftest import DbServer, raw_duckdb

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def seeded(mysql_server: DbServer) -> Iterator[DbServer]:
    s = mysql_server
    con = raw_duckdb()
    con.execute("LOAD mysql")
    con.execute(
        f"ATTACH 'host={s.host} port={s.port} user={s.user} password={s.password} "
        f"database={s.database}' AS my (TYPE mysql)"
    )
    con.execute("DROP TABLE IF EXISTS my.crm.customers")
    con.execute("CREATE TABLE my.crm.customers (id INTEGER, name VARCHAR, score DOUBLE)")
    con.execute(
        "INSERT INTO my.crm.customers VALUES (1, 'ann', 1.5), (2, 'bob\\o''neil', 2.5), "
        "(3, 'cy', 3.5)"
    )
    con.close()
    yield s


def test_mysql_check_and_read(engine: Engine, seeded: DbServer) -> None:
    conn = create_connector("crm", seeded.url("mysql"))
    bad = create_connector("crm", seeded.url("mysql", password="nope-password"))
    with engine.connection() as con:
        ok = conn.test(con)
        failed = bad.test(con)
    assert ok.ok, ok.message
    assert not failed.ok and "nope-password" not in failed.message

    engine.attach_connector(conn)
    with engine.connection() as con:
        assert "crm.customers" in conn.list_objects(con)
    rows = engine.execute(
        conn.source_sql(
            ReadRequest(query="select id, name from customers", cursor=CursorFilter("id", 1))
        )
        + " order by id"
    )
    assert rows.rows() == [(2, "bob\\o'neil"), (3, "cy")]
    by_name = engine.execute(
        conn.source_sql(ReadRequest(table="customers", cursor=CursorFilter("name", "bob\\o'neil")))
    )
    assert [r[0] for r in by_name.rows()] == [3]


def test_mysql_through_sql(
    seeded: DbServer, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PB_TEST_MY_PASSWORD", seeded.password)
    url = seeded.url("mysql", password="${PB_TEST_MY_PASSWORD}")
    (project_dir / "connections.yml").write_text(f"crm: {url}\n", encoding="utf-8")
    with Engine.open(load_project(project_dir)) as engine:
        assert engine.execute("select sum(score) from crm.crm.customers").scalar() == 7.5
