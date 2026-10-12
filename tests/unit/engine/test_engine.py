from __future__ import annotations

import threading
import time
from datetime import date, datetime
from decimal import Decimal

import pyarrow as pa
import pytest

from platybus.engine import Engine, quote_ident, quote_literal, quote_qualified, statement_types
from platybus.engine.serialize import json_value, to_csv_bytes, to_json_rows, to_parquet_bytes
from platybus.errors import (
    InvalidRequestError,
    QueryCancelledError,
    QueryError,
    QueryTimeoutError,
)

SLOW_SQL = "select count(*) from range(100000000000) a"


def test_quote_helpers() -> None:
    assert quote_ident('we"ird') == '"we""ird"'
    assert quote_qualified("raw", "orders") == '"raw"."orders"'
    assert quote_literal("it's") == "'it''s'"
    with pytest.raises(ValueError):
        quote_ident("")


def test_statement_types() -> None:
    assert statement_types("select 1; insert into t values (1)") == ["SELECT", "INSERT"]
    with pytest.raises(QueryError):
        statement_types("selec 1")


def test_execute_returns_columns_and_rows(engine: Engine) -> None:
    result = engine.execute("select 1 as a, 'x' as b")
    assert [(c.name, c.type) for c in result.columns] == [("a", "INTEGER"), ("b", "VARCHAR")]
    assert result.rows() == [(1, "x")]
    assert result.statement_type == "SELECT"
    assert not result.truncated


def test_row_limit(engine: Engine) -> None:
    result = engine.execute("select * from range(1000)", max_rows=10)
    assert result.row_count == 10
    assert result.truncated
    assert not engine.execute("select * from range(10)", max_rows=10).truncated


def test_params(engine: Engine) -> None:
    assert engine.execute("select ? + 1", [41]).scalar() == 42
    assert engine.execute("select $x || 'b'", {"x": "a"}).scalar() == "ab"


def test_ddl_has_no_columns(engine: Engine) -> None:
    result = engine.execute("create table raw.e (id int)")
    assert result.statement_type == "CREATE"


def test_timeout(engine: Engine) -> None:
    started = time.monotonic()
    with pytest.raises(QueryTimeoutError):
        engine.execute(SLOW_SQL, timeout=0.3)
    assert time.monotonic() - started < 10
    assert engine.execute("select 1").scalar() == 1  # connection still usable


def test_cancel(engine: Engine) -> None:
    errors: list[BaseException] = []

    def run() -> None:
        try:
            engine.execute(SLOW_SQL, query_id="q1", timeout=30)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    for _ in range(100):
        if "q1" in engine.running_queries():
            break
        time.sleep(0.02)
    assert engine.cancel("q1")
    thread.join(timeout=10)
    assert errors and isinstance(errors[0], QueryCancelledError)
    assert not engine.cancel("q1")


def test_read_only_mode(engine: Engine) -> None:
    assert engine.execute("select 1", read_only=True).scalar() == 1
    with pytest.raises(InvalidRequestError, match="only SELECT"):
        engine.execute("create table raw.x (a int)", read_only=True)


def test_read_only_mode_rejects_explain_analyze(engine: Engine) -> None:
    """Regression: EXPLAIN ANALYZE executes the wrapped statement, so it is not read-only."""
    engine.run("create table raw.ro (a int)")
    with pytest.raises(InvalidRequestError, match="only SELECT"):
        engine.execute("explain analyze insert into raw.ro values (1)", read_only=True)
    with pytest.raises(InvalidRequestError, match="only SELECT"):
        engine.execute("explain select 1", read_only=True)
    assert engine.execute("select count(*) from raw.ro").scalar() == 0


def test_query_error(engine: Engine) -> None:
    with pytest.raises(QueryError, match="does not exist"):
        engine.execute("select * from raw.nope")
    with pytest.raises(InvalidRequestError):
        engine.execute("   ")


def test_concurrent_queries(engine: Engine) -> None:
    results: list[object] = []

    def run(i: int) -> None:
        results.append(engine.execute(f"select {i} * 2").scalar())

    threads = [threading.Thread(target=run, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [i * 2 for i in range(12)]  # type: ignore[type-var]


def test_session_state_reset_between_borrows(engine: Engine) -> None:
    engine.run("use memory")
    assert engine.execute("select current_database()").scalar() == "lake"


def test_serialization() -> None:
    table = pa.table(
        {
            "d": [Decimal("1.50")],
            "day": [date(2026, 9, 1)],
            "ts": [datetime(2026, 9, 1, 10, 0)],
            "f": [float("nan")],
        }
    )
    assert to_json_rows(table) == [[1.5, "2026-09-01", "2026-09-01T10:00:00", None]]
    assert to_csv_bytes(table).startswith(b'"d","day","ts","f"')
    assert to_parquet_bytes(table)[:4] == b"PAR1"
    assert json_value(b"\x00\x01") == "AAE="
    assert json_value({"k": [1, Decimal("2")]}) == {"k": [1, 2.0]}
