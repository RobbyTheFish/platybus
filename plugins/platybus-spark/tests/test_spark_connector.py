"""The Spark connector: URLs, sessions, reading, listing, and extracts into the lake."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from platybus.config import load_project
from platybus.connectors import manage
from platybus.connectors.base import (
    ConnectorDependencyError,
    CursorFilter,
    ParsedUrl,
    ReadRequest,
)
from platybus.engine import Engine
from platybus.errors import ConfigError, ConnectorError
from platybus.etl import run_pipeline
from platybus.etl.watermarks import get_watermark
from platybus_spark import plugin
from platybus_spark.connector import SparkConnector, load_session_class
from platybus_spark.sandbox import SPARK_SERVICE


def connector(url: str) -> SparkConnector:
    return SparkConnector("sp", ParsedUrl.parse(url))


# ---------------------------------------------------------------------- URLs
def test_options_after_semicolons_and_in_the_query_are_merged() -> None:
    c = connector("sc://spark.internal:15003/;use_ssl=true;token=t0ps3cret?database=sales")
    assert (c.host, c.port, c.use_ssl, c.database) == ("spark.internal", 15003, True, "sales")
    assert c.url.secrets() == ["t0ps3cret"]
    assert "t0ps3cret" not in c.url.masked
    assert c.channel_url() == (
        "sc://spark.internal:15003/;user_agent=platybus;use_ssl=true;token=t0ps3cret"
    )
    plain = connector("sc://spark.internal?catalog=lake&user_id=etl")
    assert (plain.port, plain.use_ssl, plain.catalog) == (15002, False, "lake")
    assert plain.channel_url() == "sc://spark.internal:15002/;user_agent=platybus;user_id=etl"


def test_a_token_implies_tls_like_the_spark_client() -> None:
    assert connector("sc://spark.internal/;token=abc").use_ssl
    assert not connector("sc://localhost/;token=abc").use_ssl


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("spark://master:7077", "Spark master URL"),
        ("sc://master:7077", "Spark master"),
        ("sc://h:15002/demo", "no path"),
        ("sc:///", "host is missing"),
        ("sc://h?warehouse=x", "does not support option"),
        ("sc://h/;use_ssl=maybe", "true or false"),
        ("sc://h/;broken", "key=value"),
        ("sc://h/;database=a?database=b", "set twice"),
        ("sc://h?session_conf.not-spark=1", "invalid Spark conf"),
    ],
)
def test_invalid_urls(url: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        connector(url)


def test_missing_client_names_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    def fail(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", fail)
    with pytest.raises(ConnectorDependencyError, match=r"platybus\[spark\]"):
        load_session_class()


# ---------------------------------------------------------------------- sessions
def test_check_reports_version_and_defaults(spark: Any) -> None:
    c = connector(
        "sc://h:15002?catalog=lake&database=sales&session_conf.spark.sql.ansi.enabled=true"
    )
    check = c.test(duckdb.connect())
    assert check.ok and check.message == "connected: Spark 4.3.0"
    assert check.details["catalog"] == "lake" and check.details["database"] == "sales"
    session = spark.last
    assert session.confs == {
        "spark.sql.session.timeZone": "UTC",
        "spark.sql.ansi.enabled": "true",
    }
    assert session.stopped


def test_read_streams_batches_and_binds_the_cursor(spark: Any) -> None:
    c = connector("sc://h")
    reader = c.read(
        duckdb.connect(),
        ReadRequest(
            table="orders",
            cursor=CursorFilter("ORDER_ID", "2"),
            options={"spark.sql.shuffle.partitions": 4},
        ),
    )
    table = reader.read_all()
    assert table["order_id"].to_pylist() == [3, 4]
    describe, final = spark.queries
    assert describe == ("SELECT * FROM `orders`", {})
    assert "WHERE `order_id` > CAST(:platybus_cursor AS BIGINT)" in final[0]
    assert final[1] == {"platybus_cursor": "2"}
    assert spark.last.confs["spark.sql.shuffle.partitions"] == "4"
    assert spark.last.stopped


def test_errors_are_redacted_and_close_the_session(spark: Any) -> None:
    c = connector("sc://h/;token=t0ps3cret")
    spark.secret, spark.fail_on = "t0ps3cret", "missing"
    with pytest.raises(ConnectorError, match="TABLE_OR_VIEW_NOT_FOUND") as info:
        c.read(duckdb.connect(), ReadRequest(table="missing"))
    assert "t0ps3cret" not in str(info.value)
    assert spark.last.stopped
    check = c.test(duckdb.connect())  # the probe itself works
    assert check.ok


def test_invalid_options_fail_before_connecting(spark: Any) -> None:
    c = connector("sc://h")
    with pytest.raises(ConfigError, match="invalid Spark conf"):
        c.read(duckdb.connect(), ReadRequest(table="orders", options={"bad": 1}))
    with pytest.raises(ConfigError, match="not path"):
        c.read(duckdb.connect(), ReadRequest(path="x.csv"))
    assert spark.sessions == []


def test_list_objects(spark: Any) -> None:
    c = connector("sc://h")
    con = duckdb.connect()
    assert c.list_objects(con) == ["demo.events", "demo.orders"]
    assert c.list_objects(con, "demo.o") == ["demo.orders"]
    assert all(s.stopped for s in spark.sessions)


def test_sql_on_the_connection_explains_what_to_do() -> None:
    con = duckdb.connect()
    with pytest.raises(ConnectorError, match=r"cannot be queried as sp\.<database>\.<table>"):
        connector("sc://h").attach(con)
    con.execute("create schema sp")
    connector("sc://h").attach(con)  # a user schema with that name is left alone
    with pytest.raises(ConnectorError, match="read-strategy"):
        connector("sc://h").source_sql(ReadRequest(table="t"))


# ---------------------------------------------------------------------- in the platform
def write(project_dir: Path, rel: str, text: str) -> None:
    path = project_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def test_full_and_incremental_extract(spark: Any, project_dir: Path, engine: Engine) -> None:
    write(project_dir, "connections.yml", "sp: sc://spark.internal:15002?database=demo\n")
    write(
        project_dir,
        "pipelines/sp.yml",
        """
        name: sp
        extract:
          - from: sp
            table: orders
            into: raw.orders
            mode: incremental
            cursor: order_id
            key: order_id
            retries: 0
        """,
    )
    project = load_project(project_dir)
    first = run_pipeline(engine, project, "sp")
    assert first.ok, first.error
    assert [s.rows for s in first.steps] == [4]
    mark = get_watermark(engine, "sp", "raw.orders")
    assert mark is not None and mark.value == "4"

    again = run_pipeline(engine, project, "sp")
    assert [s.rows for s in again.steps] == [0]

    spark.tables["orders"] = pa.concat_tables(
        [
            spark.tables["orders"],
            pa.table(
                {
                    "order_id": pa.array([5], pa.int64()),
                    "status": ["placed"],
                    "amount": pa.array([50], pa.int32()),
                }
            ),
        ]
    )
    third = run_pipeline(engine, project, "sp")
    assert [s.rows for s in third.steps] == [1]
    assert engine.execute("select count(*), max(order_id) from raw.orders").rows() == [(5, 5)]
    assert all(s.stopped for s in spark.sessions)

    assert manage.list_objects(project, engine, "sp") == ["demo.events", "demo.orders"]
    info = manage.get_connection(project, "sp")
    assert info.strategy == "read"


def test_plugin_offers_a_form_and_a_sandbox_service() -> None:
    (spec,) = plugin.connectors
    assert spec.key == "spark" and spec.cls is SparkConnector
    assert {f.name for f in spec.fields} >= {"host", "port", "database", "token"}
    assert next(f for f in spec.fields if f.name == "token").secret
    assert spec.sandbox is not None and spec.sandbox.services == ("spark",)
    assert plugin.sandbox == (SPARK_SERVICE,)
    assert SPARK_SERVICE.ports == {18002: 15002}
    assert "start-connect-server.sh" in " ".join(SPARK_SERVICE.command or ())
