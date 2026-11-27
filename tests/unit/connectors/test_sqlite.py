"""sqlite:// connector end-to-end against a temp database, incl. lazy attach in SQL."""

from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config import Project
from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.engine import Engine
from platybus.errors import ConfigError, ConnectorError, QueryError
from platybus_sqlite.connector import SQLiteConnector, qualify_tables


def _url(path: Path) -> str:
    # POSIX: sqlite:////abs/x.db, Windows: sqlite:///C:/x.db
    return "sqlite:///" + path.resolve().as_posix()


def test_windows_and_posix_urls() -> None:
    conn = create_connector("a", "sqlite:///C:/data/x.sqlite")
    assert isinstance(conn, SQLiteConnector)
    assert conn.path.as_posix().endswith("C:/data/x.sqlite")
    with pytest.raises(ConfigError):
        create_connector("a", "sqlite://")
    with pytest.raises(ConfigError, match="does not support"):
        create_connector("a", "sqlite:///x.db?mode=ro")


def test_qualify_tables() -> None:
    sql = qualify_tables(
        "with t as (select * from orders) select * from t join main.x on 1=1", "legacy", "main"
    )
    assert 'FROM "legacy".main.orders)' in sql
    assert 'FROM t JOIN "legacy".main.x' in sql


def test_sqlite_end_to_end(engine: Engine, sqlite_db: Path) -> None:
    conn = create_connector("legacy", _url(sqlite_db))
    assert isinstance(conn, SQLiteConnector)
    with engine.connection() as con:
        check = conn.test(con)
        assert check.ok, check.message
        assert "tables" in check.message
    engine.attach_connector(conn)
    with engine.connection() as con:
        assert conn.list_objects(con) == ["main.orders", "main.paid"]
        assert conn.list_objects(con, "main.p") == ["main.paid"]
    request = ReadRequest(table="orders", cursor=CursorFilter("id", 1))
    table = engine.execute(conn.source_sql(request))
    assert [r[0] for r in table.rows()] == [2, 3]
    query = engine.execute(
        conn.source_sql(
            ReadRequest(
                query="select id, amount from orders where status <> 'x'",
                cursor=CursorFilter("amount", 8),
            )
        )
        + " order by id"
    )
    assert query.rows() == [(1, 10.5), (2, 20.0)]
    assert query.columns[1].type == "DOUBLE"


def test_missing_sqlite_file(engine: Engine, tmp_path: Path) -> None:
    conn = create_connector("gone", _url(tmp_path / "missing.sqlite"))
    with engine.connection() as con:
        check = conn.test(con)
    assert not check.ok and "not found" in check.message


def test_platybus_sql_lazy_attach(project_dir: Path, sqlite_db: Path) -> None:
    (project_dir / "connections.yml").write_text(
        "# comment\nlegacy: sqlite:///data/legacy.sqlite\nbroken: sqlite:///data/nope.sqlite\n",
        encoding="utf-8",
    )
    from platybus.config import load_project

    project: Project = load_project(project_dir)
    with Engine.open(project) as engine:
        assert engine.execute("select 1").scalar() == 1  # no connection touched
        result = engine.execute("select count(*) from legacy.main.orders")
        assert result.scalar() == 3
        joined = engine.execute(
            "create table raw.orders as select * from legacy.orders; "
            "select sum(amount) from raw.orders"
        )
        assert joined.scalar() == pytest.approx(37.75)
        with pytest.raises(ConnectorError, match="broken"):
            engine.execute("select * from broken.main.orders")
        assert engine.execute("select count(*) from raw.orders").scalar() == 3
        with pytest.raises(QueryError):
            engine.execute("select * from nothere.main.orders")


def test_changed_connection_url_reattaches(project: Project, engine: Engine) -> None:
    """Regression: after a connection's URL changed, the engine kept the previous
    attachment (switching back to an earlier URL was skipped) until a restart."""
    import sqlite3

    from platybus.connectors import manage

    urls = {}
    for label in ("a", "b"):
        path = project.root / "data" / f"{label}.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(path)
        db.execute("create table t (v text)")
        db.execute("insert into t values (?)", (label,))
        db.commit()
        db.close()
        urls[label] = _url(path)

    seen = []
    for label in ("a", "b", "a", "b"):
        manage.add_connection(project, "src", urls[label], force=True)
        seen.append(engine.execute("select v from src.t").rows()[0][0])
    assert seen == ["a", "b", "a", "b"]

    manage.remove_connection(project, "src")
    with pytest.raises((ConnectorError, QueryError)):
        engine.execute("select v from src.t")
