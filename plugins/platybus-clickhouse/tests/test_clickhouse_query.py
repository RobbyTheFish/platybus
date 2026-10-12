from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from platybus.connectors import CursorFilter, ReadRequest
from platybus.errors import ConfigError
from platybus_clickhouse.query import (
    Column,
    base_query,
    cursor_literal,
    export_query,
    filtered_query,
    quote_ident,
    quote_string,
    read_query,
    table_ref,
    utc_timestamp,
)

COLUMNS = [
    Column("id", "UInt64"),
    Column("updated_at", "DateTime('Europe/Moscow')"),
    Column("uid", "Nullable(UUID)"),
    Column("status", "LowCardinality(String)"),
]


def test_identifier_and_string_quoting() -> None:
    assert quote_ident("orders") == "`orders`"
    assert quote_ident("we`ird\\name") == "`we\\`ird\\\\name`"
    assert quote_string("it's a \\ path") == "'it\\'s a \\\\ path'"
    assert table_ref("events", "shop") == "`shop`.`events`"
    assert table_ref("analytics.page views", "shop") == "`analytics`.`page views`"
    for bad in ("", "a\x00b"):
        with pytest.raises(ConfigError, match="invalid ClickHouse identifier"):
            quote_ident(bad)
    with pytest.raises(ConfigError, match="invalid table name"):
        table_ref(".events", "shop")


def test_base_query_validation() -> None:
    assert base_query(ReadRequest(table="events"), "shop") == "SELECT * FROM `shop`.`events`"
    assert base_query(ReadRequest(query=" select 1 ;; "), "shop") == "select 1"
    with pytest.raises(ConfigError, match="either query or table"):
        base_query(ReadRequest(query="select 1", table="t"), "shop")
    with pytest.raises(ConfigError, match="not path"):
        base_query(ReadRequest(path="x.csv"), "shop")
    with pytest.raises(ConfigError, match="needs query or table"):
        base_query(ReadRequest(), "shop")
    with pytest.raises(ConfigError, match="empty source query"):
        base_query(ReadRequest(query=" ; "), "shop")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024-01-03", ("2024-01-03", "00:00:00", "")),
        ("2024-01-03 10:00:00", ("2024-01-03", "10:00:00", "")),
        ("2024-01-03T10:00:00Z", ("2024-01-03", "10:00:00", "")),
        ("2024-01-03 10:00:00+00", ("2024-01-03", "10:00:00", "")),
        ("2024-01-03 10:00:00.120+00:00", ("2024-01-03", "10:00:00", "12")),
        ("2024-01-03 10:00:00.123456789", ("2024-01-03", "10:00:00", "123456789")),
        ("2024-01-03 01:30:00.5+03", ("2024-01-02", "22:30:00", "5")),
        ("2024-01-03 20:00:00-0530", ("2024-01-04", "01:30:00", "")),
    ],
)
def test_utc_timestamp(text: str, expected: tuple[str, str, str]) -> None:
    assert utc_timestamp(text) == expected


@pytest.mark.parametrize("text", ["yesterday", "2024-13-45 10:00:00+03", "10:00:00", "42"])
def test_utc_timestamp_rejects_garbage(text: str) -> None:
    with pytest.raises(ConfigError, match="cursor value"):
        utc_timestamp(text)


@pytest.mark.parametrize(
    ("value", "column_type", "literal"),
    [
        ("42", "UInt64", "42"),
        (42, "Nullable(Int32)", "42"),
        ("-1.5e3", "Float64", "-1.5e3"),
        (1.5, "Float32", "1.5"),
        ("1; DROP TABLE t", "UInt64", "'1; DROP TABLE t'"),
        ("12.50", "Decimal(18, 4)", "'12.50'"),
        (Decimal("12.50"), "Decimal(18, 4)", "'12.50'"),
        ("o'neil\\", "String", "'o\\'neil\\\\'"),
        ("b", "LowCardinality(String)", "'b'"),
        ("123e4567-e89b-12d3-a456-426614174000", "UUID", "'123e4567-e89b-12d3-a456-426614174000'"),
        ("true", "Bool", "true"),
        (True, "Bool", "true"),
        ("2024-01-03", "Date", "'2024-01-03'"),
        (date(2024, 1, 3), "Date32", "'2024-01-03'"),
        ("2024-01-03 01:00:00+03", "Nullable(Date)", "'2024-01-02'"),
        ("2024-01-03 10:00:00+00", "DateTime", "toDateTime('2024-01-03 10:00:00', 'UTC')"),
        (
            "2024-01-03 10:00:00+00",
            "DateTime('Europe/Moscow')",
            "toDateTime('2024-01-03 10:00:00', 'UTC')",
        ),
        (
            "2024-01-03 10:00:00.5+00",
            "DateTime",
            "toDateTime64('2024-01-03 10:00:00.5', 1, 'UTC')",
        ),
        (
            "2024-01-03 10:00:00+00",
            "DateTime64(3)",
            "toDateTime64('2024-01-03 10:00:00', 0, 'UTC')",
        ),
        (
            "2024-01-03 10:00:00.123456+00",
            "Nullable(DateTime64(9, 'UTC'))",
            "toDateTime64('2024-01-03 10:00:00.123456', 6, 'UTC')",
        ),
        (
            datetime(2024, 1, 3, 13, 0, 0, 250000, tzinfo=timezone(timedelta(hours=3))),
            "DateTime64(6)",
            "toDateTime64('2024-01-03 10:00:00.25', 2, 'UTC')",
        ),
        (
            datetime(2024, 1, 3, 10, 0, tzinfo=UTC),
            "DateTime",
            "toDateTime('2024-01-03 10:00:00', 'UTC')",
        ),
        (datetime(2024, 1, 3, 10, 0), "DateTime", "toDateTime('2024-01-03 10:00:00', 'UTC')"),
    ],
)
def test_cursor_literal(value: Any, column_type: str, literal: str) -> None:
    assert cursor_literal(value, column_type) == literal


def test_cursor_literal_rejects_unsupported_values() -> None:
    with pytest.raises(ConfigError, match="not a finite number"):
        cursor_literal(float("nan"), "Float64")
    with pytest.raises(ConfigError, match="not a finite number"):
        cursor_literal(Decimal("Infinity"), "Decimal(10, 2)")
    with pytest.raises(ConfigError, match="unsupported cursor value type"):
        cursor_literal(b"x", "String")
    with pytest.raises(ConfigError, match="not a date or timestamp"):
        cursor_literal("soon", "DateTime")


def test_filtered_query_pushes_the_cursor_down() -> None:
    base = "select * from shop.events"
    assert filtered_query(base, None, COLUMNS) == base
    assert filtered_query(base, CursorFilter("id", None), COLUMNS) == base
    assert filtered_query(base, CursorFilter("id", "7"), COLUMNS) == (
        "SELECT * FROM (select * from shop.events) AS platybus_src WHERE `id` > 7"
    )
    assert filtered_query(base, CursorFilter("updated_at", "2024-01-03 10:00:00+00"), COLUMNS) == (
        "SELECT * FROM (select * from shop.events) AS platybus_src "
        "WHERE `updated_at` > toDateTime('2024-01-03 10:00:00', 'UTC')"
    )
    with pytest.raises(ConfigError, match=r"cursor column 'nope' is not in the source columns"):
        filtered_query(base, CursorFilter("nope", "1"), COLUMNS)


def test_export_query_casts_only_when_needed() -> None:
    plain = [Column("id", "UInt64"), Column("name", "String")]
    assert export_query("select 1", plain) == "select 1"
    assert export_query("select 1", COLUMNS) == (
        "SELECT platybus_out.`id` AS `id`, "
        "CAST(platybus_out.`updated_at` AS DateTime64(0, 'Europe/Moscow')) AS `updated_at`, "
        "CAST(platybus_out.`uid` AS Nullable(String)) AS `uid`, "
        "platybus_out.`status` AS `status` FROM (select 1) AS platybus_out"
    )


def test_read_query_combines_table_cursor_and_casts() -> None:
    request = ReadRequest(table="events", cursor=CursorFilter("uid", "a'b"))
    assert read_query(request, [Column("uid", "UUID")], "shop") == (
        "SELECT CAST(platybus_out.`uid` AS String) AS `uid` FROM ("
        "SELECT * FROM (SELECT * FROM `shop`.`events`) AS platybus_src WHERE `uid` > 'a\\'b'"
        ") AS platybus_out"
    )
