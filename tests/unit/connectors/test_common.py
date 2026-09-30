from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from platybus.connectors.base import CursorFilter
from platybus.connectors.common import (
    absolutize_local_url,
    cursor_predicate,
    file_url_path,
    infer_format,
    reader_sql,
    sql_literal,
    sqlite_url_path,
    wrap_with_filter,
)
from platybus.errors import ConfigError


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "NULL"),
        (True, "TRUE"),
        (42, "42"),
        (1.5, "1.5"),
        (Decimal("10.25"), "10.25"),
        ("it's", "'it''s'"),
        (date(2024, 1, 2), "'2024-01-02'"),
        (datetime(2024, 1, 2, 3, 4, 5), "'2024-01-02 03:04:05'"),
        (datetime(2024, 1, 2, 5, 0, tzinfo=timezone(timedelta(hours=2))), "'2024-01-02 03:00:00'"),
        (datetime(2024, 1, 2, tzinfo=UTC), "'2024-01-02 00:00:00'"),
    ],
)
def test_sql_literal(value: object, expected: str) -> None:
    assert sql_literal(value) == expected


def test_sql_literal_mysql_escapes_backslash() -> None:
    assert sql_literal("a\\b'c", "mysql") == "'a\\\\b''c'"


def test_sql_literal_rejects_nan_and_objects() -> None:
    with pytest.raises(ConfigError):
        sql_literal(float("nan"))
    with pytest.raises(ConfigError):
        sql_literal(object())


def test_cursor_predicate_quotes_identifiers() -> None:
    assert cursor_predicate(None) is None
    assert cursor_predicate(CursorFilter("updated_at", None)) is None
    assert cursor_predicate(CursorFilter('we"ird', 5)) == '"we""ird" > 5'
    assert cursor_predicate(CursorFilter("id", 5), "mysql") == "`id` > 5"


def test_wrap_with_filter_strips_semicolon() -> None:
    sql = wrap_with_filter("select * from t;  ", CursorFilter("id", 3), "postgres")
    assert sql == 'select * from (select * from t) as platybus_src where "id" > 3'
    assert wrap_with_filter("select 1;", None, "postgres") == "select 1"
    with pytest.raises(ConfigError):
        wrap_with_filter(" ; ", None, "postgres")


@pytest.mark.parametrize(
    ("path", "fmt"),
    [
        ("a/b.parquet", "parquet"),
        ("x.CSV", "csv"),
        ("x.csv.gz", "csv"),
        ("events.ndjson", "json"),
        ("*.pq", "parquet"),
        ("https://h/x.json?sig=1", "json"),
    ],
)
def test_infer_format(path: str, fmt: str) -> None:
    assert infer_format(path) == fmt


def test_infer_format_explicit_and_errors() -> None:
    assert infer_format("data.bin", "PARQUET") == "parquet"
    assert infer_format("x", "jsonl") == "json"
    with pytest.raises(ConfigError, match="cannot infer"):
        infer_format("data.bin")
    with pytest.raises(ConfigError, match="unsupported format"):
        infer_format("x.csv", "xlsx")


def test_reader_sql_options_are_quoted() -> None:
    sql = reader_sql("s3://b/it's.csv", "csv", {"header": True, "delim": ";", "skip": 2})
    assert sql == "read_csv_auto('s3://b/it''s.csv', header = true, delim = ';', skip = 2)"
    with pytest.raises(ConfigError):
        reader_sql("x.csv", "csv", {"bad key); drop": 1})


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("file:///abs/dir", "/abs/dir"),
        ("file:///C:/data/x", "C:/data/x"),
        ("file://C:/data/x", "C:/data/x"),
        ("file://./rel/dir", "./rel/dir"),
        ("file://rel/dir?format=csv", "rel/dir"),
        ("file:///with%20space", "/with space"),
    ],
)
def test_file_url_path(url: str, path: str) -> None:
    assert file_url_path(url) == path


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("sqlite:///rel/x.db", "rel/x.db"),
        ("sqlite:////abs/x.db", "/abs/x.db"),
        ("sqlite:///C:/data/x.sqlite", "C:/data/x.sqlite"),
    ],
)
def test_sqlite_url_path(url: str, path: str) -> None:
    assert sqlite_url_path(url) == path


def test_absolutize_local_url(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    abs_file = absolutize_local_url("file://./exports?format=csv", root)
    assert abs_file.startswith("file://") and abs_file.endswith("/proj/exports?format=csv")
    assert Path(file_url_path(abs_file)) == (root / "exports").resolve()
    abs_sqlite = absolutize_local_url("sqlite:///data/x.db", root)
    assert Path(sqlite_url_path(abs_sqlite)) == (root / "data" / "x.db").resolve()
    for url in ("file:///abs", "file:///C:/x", "sqlite:////abs.db", "sqlite:///C:/x.db"):
        assert absolutize_local_url(url, root) == url
    assert absolutize_local_url("postgres://h/db", root) == "postgres://h/db"
