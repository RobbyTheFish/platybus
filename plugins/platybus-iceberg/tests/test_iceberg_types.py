"""Casting DuckDB column types to what an Iceberg table can hold."""

from __future__ import annotations

import duckdb
import pytest

from platybus_iceberg.types import storable_select, storable_type


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("TINYINT", "INTEGER"),
        ("SMALLINT", "INTEGER"),
        ("UTINYINT", "INTEGER"),
        ("USMALLINT", "INTEGER"),
        ("UINTEGER", "BIGINT"),
        ("UBIGINT", "DECIMAL(20,0)"),
        ("UHUGEINT", "DECIMAL(38,0)"),
        ("JSON", "VARCHAR"),
        ("INTERVAL", "VARCHAR"),
        ("BIT", "VARCHAR"),
        ("TIMESTAMP_NS", "TIMESTAMP"),
        ("TIMESTAMP_MS", "TIMESTAMP"),
        ("TIMESTAMP_S", "TIMESTAMP"),
        ("TIME WITH TIME ZONE", "VARCHAR"),
        ("BIGNUM", "VARCHAR"),
        ("VARINT", "VARCHAR"),
        ("UNION(a INTEGER, b VARCHAR)", "VARCHAR"),
        ("STRUCT(u UNION(a INTEGER, b VARCHAR))", "VARCHAR"),
        ('STRUCT("union(" INTEGER)', 'STRUCT("union(" INTEGER)'),
        ("ENUM('a', 'b''c')", "VARCHAR"),
        ("INTEGER[3]", "INTEGER[]"),
        ("SMALLINT[]", "INTEGER[]"),
        ("STRUCT(a UTINYINT, b JSON[])", "STRUCT(a INTEGER, b VARCHAR[])"),
        ("MAP(VARCHAR, SMALLINT)", "MAP(VARCHAR, INTEGER)"),
        ('STRUCT("smallint" SMALLINT)', 'STRUCT("smallint" INTEGER)'),
    ],
)
def test_unsupported_types_are_mapped(source: str, target: str) -> None:
    assert storable_type(source) == target


@pytest.mark.parametrize(
    "kept",
    [
        "INTEGER",
        "BIGINT",
        "HUGEINT",
        "DECIMAL(12,2)",
        "DOUBLE",
        "FLOAT",
        "VARCHAR",
        "BOOLEAN",
        "DATE",
        "TIME",
        "TIMESTAMP",
        "TIMESTAMP WITH TIME ZONE",
        "UUID",
        "BLOB",
        "VARCHAR[]",
        "STRUCT(json_payload VARCHAR, interval_days INTEGER)",
    ],
)
def test_supported_types_are_kept(kept: str) -> None:
    assert storable_type(kept) == kept


def test_storable_select_casts_only_what_is_needed() -> None:
    con = duckdb.connect()
    try:
        query = (
            "SELECT 1::SMALLINT AS small, 2 AS plain, '{\"a\": 1}'::JSON AS doc, "
            "'x' AS \"Odd Name\""
        )
        select = storable_select(con, query)
        assert select.startswith('SELECT CAST("small" AS INTEGER) AS "small", "plain", ')
        types = con.execute(f"DESCRIBE {select}").fetchall()
        assert [(r[0], r[1]) for r in types] == [
            ("small", "INTEGER"),
            ("plain", "INTEGER"),
            ("doc", "VARCHAR"),
            ("Odd Name", "VARCHAR"),
        ]
        assert con.execute(select).fetchall() == [(1, 2, '{"a": 1}', "x")]
    finally:
        con.close()


def test_storable_select_leaves_good_or_broken_queries_alone() -> None:
    con = duckdb.connect()
    try:
        assert storable_select(con, "SELECT 1 AS a") == "SELECT 1 AS a"
        broken = "SELECT * FROM missing_table"
        assert storable_select(con, broken) == broken
    finally:
        con.close()
