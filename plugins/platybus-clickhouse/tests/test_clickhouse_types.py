from __future__ import annotations

import pytest

from platybus_clickhouse.types import (
    arrow_safe_type,
    base_type,
    parse_type,
    split_args,
    split_element,
)


@pytest.mark.parametrize(
    "source",
    [
        "UInt64",
        "String",
        "Nullable(String)",
        "LowCardinality(String)",
        "LowCardinality(Nullable(String))",
        "Date32",
        "DateTime64(3)",
        "DateTime64(6, 'Asia/Tokyo')",
        "Decimal(18, 4)",
        "Decimal(38, 10)",
        "Array(Int32)",
        "Array(LowCardinality(String))",
        "Map(String, UInt32)",
        "Tuple(a Int32, b String)",
        "FixedString(4)",
        "Bool",
        "Float32",
        "SimpleAggregateFunction(max, UInt32)",
        "AggregateFunction(uniq, UInt64)",
    ],
)
def test_types_exported_as_is(source: str) -> None:
    assert arrow_safe_type(source) is None


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("UUID", "String"),
        ("Nullable(UUID)", "Nullable(String)"),
        ("Enum8('new' = 1, 'it\\'s (paid), really' = 2)", "String"),
        ("Enum16('a' = 1000)", "String"),
        ("Date", "Date32"),
        ("Nullable(Date)", "Nullable(Date32)"),
        ("LowCardinality(Date)", "Date32"),
        ("DateTime", "DateTime64(0)"),
        ("DateTime('Europe/Moscow')", "DateTime64(0, 'Europe/Moscow')"),
        ("Decimal(76, 10)", "String"),
        ("IPv4", "String"),
        ("IPv6", "String"),
        ("Int128", "String"),
        ("UInt256", "String"),
        ("JSON", "String"),
        ("JSON(max_dynamic_paths = 10)", "String"),
        ("Variant(String, UInt8)", "String"),
        ("Dynamic", "String"),
        ("Time", "String"),
        ("IntervalDay", "Int64"),
        ("Nullable(Nothing)", "Nullable(String)"),
        ("Array(UUID)", "Array(String)"),
        ("Array(Nullable(UUID))", "Array(Nullable(String))"),
        ("Map(String, DateTime)", "Map(String, DateTime64(0))"),
        (
            "Map(LowCardinality(String), Array(Enum8('a' = 1)))",
            "Map(LowCardinality(String), Array(String))",
        ),
        ("Tuple(Int32, UUID)", "Tuple(Int32, String)"),
        ("Tuple(\n    a Int32,\n    b UUID)", "Tuple(a Int32, b String)"),
        (
            "Array(Tuple(\n    x Int8,\n    y Nullable(Date)))",
            "Array(Tuple(x Int8, y Nullable(Date32)))",
        ),
        ("Nested(x Int8, d Date)", "Array(Tuple(x Int8, d Date32))"),
        ("SimpleAggregateFunction(max, DateTime)", "DateTime64(0)"),
    ],
)
def test_awkward_types_are_cast(source: str, target: str) -> None:
    assert arrow_safe_type(source) == target


def test_parsing_respects_quotes_and_nesting() -> None:
    assert split_args("String, Array(Tuple(a Int8, b String)), 'x, y)'") == (
        "String",
        "Array(Tuple(a Int8, b String))",
        "'x, y)'",
    )
    assert split_args("") == ()
    enum = parse_type("Enum8('a(' = 1, 'b\\')' = 2)")
    assert enum.name == "Enum8" and enum.args == ("'a(' = 1", "'b\\')' = 2")
    assert parse_type("  DateTime64(3, 'UTC') ").render() == "DateTime64(3, 'UTC')"
    assert split_element("`my col` Nullable(String)") == ("`my col`", "Nullable(String)")
    assert split_element("DateTime64(3, 'UTC')") == (None, "DateTime64(3, 'UTC')")


def test_base_type_unwraps_wrappers() -> None:
    assert base_type("LowCardinality(Nullable(String))").name == "String"
    assert base_type("Nullable(DateTime64(3, 'UTC'))").name == "DateTime64"
    assert base_type("SimpleAggregateFunction(max, Nullable(DateTime))").name == "DateTime"
    assert base_type("Array(Nullable(String))").name == "Array"
