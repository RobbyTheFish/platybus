from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from platybus.connectors.base import CursorFilter, ReadRequest
from platybus.errors import ConfigError
from platybus_spark.query import (
    Column,
    base_query,
    cursor_param,
    filtered_query,
    projected_query,
    quote_ident,
    read_query,
    split_name,
    table_ref,
    utc_timestamp_text,
)
from platybus_spark.types import conversion, is_kept, sql_type

STRUCT_OK = {"type": "struct", "fields": [{"name": "a", "type": "integer"}]}
STRUCT_VARIANT = {"type": "struct", "fields": [{"name": "v", "type": "variant"}]}


@pytest.mark.parametrize(
    ("spark_type", "expected"),
    [
        ("integer", None),
        ("decimal(38,10)", None),
        ("timestamp_ntz", None),
        ("varchar(10)", None),
        ({"type": "array", "elementType": "string", "containsNull": True}, None),
        ({"type": "map", "keyType": "string", "valueType": STRUCT_OK}, None),
        (STRUCT_OK, None),
        ("variant", "json"),
        (STRUCT_VARIANT, "json"),
        ({"type": "array", "elementType": "interval day", "containsNull": True}, "json"),
        ("interval day to second", "string"),
        ("void", "string"),
        ("some_future_type", "string"),
    ],
)
def test_type_conversions(spark_type: object, expected: str | None) -> None:
    assert conversion(spark_type) == expected
    assert is_kept(spark_type) == (expected is None)


def test_sql_type_names() -> None:
    assert sql_type("long") == "BIGINT"
    assert sql_type("timestamp_ntz") == "TIMESTAMP_NTZ"
    assert sql_type("decimal(10,2)") == "DECIMAL(10,2)"


def test_identifiers_and_table_names() -> None:
    assert quote_ident("we`ird") == "`we``ird`"
    assert split_name("cat.db.t") == ["cat", "db", "t"]
    assert split_name("`my.db`.`t``x`") == ["my.db", "t`x"]
    assert table_ref("db.orders") == "`db`.`orders`"
    for bad in ("", "a..b", "a.b.c.d", "`open"):
        with pytest.raises(ConfigError):
            split_name(bad)


def test_base_query() -> None:
    assert base_query(ReadRequest(table="demo.orders")) == "SELECT * FROM `demo`.`orders`"
    assert base_query(ReadRequest(query="select 1;  ")) == "select 1"
    with pytest.raises(ConfigError, match="either"):
        base_query(ReadRequest(query="select 1", table="t"))
    with pytest.raises(ConfigError, match="not path"):
        base_query(ReadRequest(path="x.csv"))
    with pytest.raises(ConfigError, match="needs"):
        base_query(ReadRequest())


def test_timestamp_watermarks_become_utc_text() -> None:
    assert utc_timestamp_text("2024-01-03 10:00:00.5+03") == "2024-01-03 07:00:00.500000"
    assert utc_timestamp_text("2024-01-03T07:00:00Z") == "2024-01-03 07:00:00"
    assert utc_timestamp_text("2024-01-03") == "2024-01-03 00:00:00"
    with pytest.raises(ConfigError):
        utc_timestamp_text("yesterday")


def test_cursor_params_by_type() -> None:
    assert cursor_param("2024-01-03 10:00:00+03", "timestamp") == "2024-01-03 07:00:00"
    assert cursor_param("2024-01-03 10:00:00", "timestamp_ntz") == "2024-01-03 10:00:00"
    assert cursor_param("2024-01-03 10:00:00+00", "date") == "2024-01-03"
    assert cursor_param(datetime(2024, 1, 3, 10, tzinfo=UTC), "timestamp") == "2024-01-03 10:00:00"
    assert cursor_param(date(2024, 1, 3), "date") == "2024-01-03"
    assert cursor_param(Decimal("1.50"), "decimal(10,2)") == "1.50"
    assert cursor_param(42, "long") == "42"
    with pytest.raises(ConfigError):
        cursor_param(float("nan"), "double")


def test_cursor_is_a_bound_parameter_cast_to_the_column_type() -> None:
    columns = [Column("ID", "long"), Column("name", "string")]
    sql, args = filtered_query("SELECT * FROM t", CursorFilter("id", "5'; drop"), columns)
    assert "WHERE `ID` > CAST(:platybus_cursor AS BIGINT)" in sql
    assert "drop" not in sql
    assert args == {"platybus_cursor": "5'; drop"}
    assert filtered_query("SELECT 1", CursorFilter("id", None), columns) == ("SELECT 1", {})
    with pytest.raises(ConfigError, match="not in the source result"):
        filtered_query("SELECT 1", CursorFilter("missing", 1), columns)
    with pytest.raises(ConfigError, match="nested"):
        filtered_query("SELECT 1", CursorFilter("s", 1), [Column("s", STRUCT_OK)])


def test_projection_converts_only_what_needs_it() -> None:
    plain = [Column("a", "integer")]
    assert projected_query("SELECT 1", plain) == "SELECT 1"
    sql = projected_query(
        "SELECT x", [Column("a", "integer"), Column("v", "variant"), Column("i", "interval day")]
    )
    assert sql.startswith("SELECT `a`, to_json(`v`) AS `v`, CAST(`i` AS STRING) AS `i` FROM (")


def test_read_query_combines_both() -> None:
    sql, args = read_query(
        ReadRequest(table="orders", cursor=CursorFilter("v_id", 3)),
        [Column("v_id", "integer"), Column("v", "variant")],
    )
    assert "to_json(`v`)" in sql and "CAST(:platybus_cursor AS INT)" in sql
    assert args == {"platybus_cursor": "3"}
