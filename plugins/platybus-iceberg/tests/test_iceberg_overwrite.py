"""Atomic rebuilds without a catalog: pyiceberg settings, type rules, Arrow export."""

from __future__ import annotations

from typing import Any

import duckdb
import pyarrow as pa
import pytest
from pyiceberg.types import (
    DecimalType,
    DoubleType,
    FloatType,
    IntegerType,
    ListType,
    LongType,
    MapType,
    NestedField,
    StringType,
    StructType,
    UUIDType,
)

from platybus_iceberg import IcebergSettings, IcebergStore
from platybus_iceberg.overwrite import (
    DEFAULT_OAUTH2_SCOPE,
    TableOverwriter,
    _compatible,
    _lossless_arrow,
    _same,
    catalog_properties,
    file_io_properties,
    supported,
    writable_schema,
)

SANDBOX: dict[str, Any] = {
    "uri": "http://127.0.0.1:18181/",
    "warehouse": "s3://platybus/iceberg/",
    "s3_endpoint": "http://127.0.0.1:18333",
    "s3_access_key_id": "platybus",
    "s3_secret_access_key": "s3-very-secret",
}


def settings(**values: Any) -> IcebergSettings:
    return IcebergSettings.model_validate(values)


# ---------------------------------------------------------------------- properties
def test_catalog_properties_for_the_sandbox() -> None:
    props = catalog_properties(settings(**SANDBOX))
    assert props == {
        "uri": "http://127.0.0.1:18181",
        "py-io-impl": "pyiceberg.io.pyarrow.PyArrowFileIO",
        "warehouse": "s3://platybus/iceberg/",
        "header.X-Iceberg-Access-Delegation": "",
        "s3.region": "us-east-1",
        "s3.endpoint": "http://127.0.0.1:18333",
        "s3.access-key-id": "platybus",
        "s3.secret-access-key": "s3-very-secret",
        "s3.force-virtual-addressing": "false",
    }


def test_catalog_properties_oauth2_default_scope_and_token_endpoint() -> None:
    props = catalog_properties(
        settings(uri="https://cat/api/catalog", warehouse="wh", client_id="id", client_secret="sec")
    )
    assert props["credential"] == "id:sec"
    assert props["scope"] == DEFAULT_OAUTH2_SCOPE == "PRINCIPAL_ROLE:ALL"
    assert props["oauth2-server-uri"] == "https://cat/api/catalog/v1/oauth/tokens"
    # no S3 settings: credentials are vended, so the delegation header stays pyiceberg's
    assert "header.X-Iceberg-Access-Delegation" not in props
    assert not any(key.startswith("s3.") for key in props)

    custom = catalog_properties(
        settings(
            uri="https://cat",
            client_id="id",
            client_secret="sec",
            scope="catalog",
            oauth2_server_uri="https://idp/token",
        )
    )
    assert (custom["scope"], custom["oauth2-server-uri"]) == ("catalog", "https://idp/token")


def test_catalog_properties_token_and_aws_style_s3() -> None:
    props = catalog_properties(
        settings(
            uri="https://cat",
            token="tok",
            s3_access_key_id="k",
            s3_secret_access_key="s",
            s3_session_token="st",
            s3_region="eu-west-1",
        )
    )
    assert props["token"] == "tok"
    assert "credential" not in props
    assert props["s3.session-token"] == "st"
    assert props["s3.region"] == "eu-west-1"
    assert props["s3.force-virtual-addressing"] == "true"  # no endpoint: AWS, vhost style
    assert "s3.endpoint" not in props


def test_file_io_endpoint_without_scheme_is_https() -> None:
    props = file_io_properties(settings(uri="http://x", s3_endpoint="s3.example.com/"))
    assert props["s3.endpoint"] == "https://s3.example.com"
    assert file_io_properties(settings(uri="http://x")) == {}


def test_overwrite_is_used_unless_sigv4_or_read_only() -> None:
    assert supported(settings(**SANDBOX))
    assert not supported(settings(uri="https://glue", sigv4=True))
    assert not supported(settings(**SANDBOX, read_only=True))
    assert isinstance(IcebergStore("ice", settings(**SANDBOX)).overwriter, TableOverwriter)
    assert IcebergStore("ice", settings(uri="https://glue", sigv4=True)).overwriter is None


# ---------------------------------------------------------------------- type rules
def _struct(*fields: tuple[str, Any]) -> StructType:
    return StructType(
        *(NestedField(i + 1, name, kind, required=False) for i, (name, kind) in enumerate(fields))
    )


@pytest.mark.parametrize(
    ("old", "new", "compatible"),
    [
        (IntegerType(), IntegerType(), True),
        (IntegerType(), LongType(), True),
        (LongType(), IntegerType(), False),
        (FloatType(), DoubleType(), True),
        (DecimalType(10, 2), DecimalType(12, 2), True),
        (DecimalType(10, 2), DecimalType(12, 3), False),
        (DecimalType(12, 2), DecimalType(10, 2), False),
        (StringType(), IntegerType(), False),
        (UUIDType(), StringType(), False),
        (ListType(1, IntegerType()), ListType(9, LongType()), True),
        (ListType(1, StringType()), ListType(9, IntegerType()), False),
        (MapType(1, StringType(), 2, IntegerType()), MapType(7, StringType(), 8, LongType()), True),
        (MapType(1, StringType(), 2, IntegerType()), MapType(7, LongType(), 8, LongType()), False),
        (_struct(("a", IntegerType())), _struct(("a", LongType())), True),
        (_struct(("a", IntegerType())), _struct(("b", IntegerType())), False),
        (_struct(("a", IntegerType())), _struct(("a", IntegerType()), ("b", StringType())), False),
        (_struct(("a", IntegerType())), IntegerType(), False),
    ],
)
def test_compatible_types(old: Any, new: Any, compatible: bool) -> None:
    assert _compatible(old, new) is compatible


def test_same_ignores_field_ids_only() -> None:
    assert _same(ListType(1, IntegerType()), ListType(5, IntegerType()))
    assert not _same(ListType(1, IntegerType()), ListType(5, LongType()))
    assert _same(_struct(("a", StringType())), _struct(("a", StringType())))


# ---------------------------------------------------------------------- arrow export
def test_writable_schema_of_duckdb_types() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone = 'Asia/Tbilisi'")
    with _lossless_arrow(con):
        schema = (
            con.execute(
                "SELECT gen_random_uuid() AS u, true AS b, "
                "TIMESTAMPTZ '2026-01-01 00:00:00+00' AS tz, [true] AS l, "
                "{'x': TIMESTAMPTZ '2026-01-01 00:00:00+00'} AS s, 1 AS i"
            )
            .to_arrow_reader(10)
            .schema
        )
    # the setting is restored
    assert con.execute("SELECT current_setting('arrow_lossless_conversion')").fetchone() == (False,)
    out = writable_schema(schema)
    assert out.field("u").type.extension_name == "arrow.uuid"
    assert out.field("b").type == pa.bool_()
    assert out.field("tz").type == pa.timestamp("us", tz="UTC")
    assert out.field("l").type == pa.list_(pa.field("l", pa.bool_()))
    assert out.field("s").type == pa.struct([pa.field("x", pa.timestamp("us", tz="UTC"))])
    assert out.field("i").type == pa.int32()


def test_lossless_arrow_keeps_an_enabled_setting() -> None:
    con = duckdb.connect()
    con.execute("SET arrow_lossless_conversion = true")
    with _lossless_arrow(con):
        pass
    assert con.execute("SELECT current_setting('arrow_lossless_conversion')").fetchone() == (True,)


def test_overwrite_failure_is_a_redacted_duckdb_error() -> None:
    """Errors outside DuckDB (catalog unreachable) become duckdb.Error, secrets masked."""
    writer = TableOverwriter(
        settings(uri="http://127.0.0.1:1", token="tok-never-shown-123"), ["tok-never-shown-123"]
    )
    con = duckdb.connect()
    with pytest.raises(duckdb.IOException, match=r"cannot replace Iceberg table raw\.t") as info:
        writer.overwrite(con, "raw", "t", "SELECT 1 AS id")
    assert "tok-never-shown-123" not in str(info.value)
    # a failing query is DuckDB's own error, and the catalog is not even contacted
    with pytest.raises(duckdb.BinderException):
        writer.overwrite(con, "raw", "t", "SELECT no_such_column")
