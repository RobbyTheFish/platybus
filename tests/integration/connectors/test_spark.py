"""Spark connector against a real Spark Connect server (the sandbox image and startup)."""

from __future__ import annotations

import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from testcontainers.core.container import DockerContainer

from platybus.config import load_project
from platybus.connectors import ReadRequest, create_connector, manage
from platybus.engine import Engine
from platybus.etl import run_pipeline
from platybus.etl.watermarks import get_watermark
from tests.integration.conftest import wait_until

pytest.importorskip("pyspark.sql.connect.session")

from platybus_spark.sandbox import ORDERS_ROWS, SPARK_IMAGE, SPARK_SERVICE

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def spark_url() -> Iterator[str]:
    container = (
        DockerContainer(SPARK_IMAGE)
        .with_env("SPARK_NO_DAEMONIZE", "1")
        .with_command(list(SPARK_SERVICE.command or ()))
        .with_exposed_ports(15002)
    )
    with container:
        url = (
            f"sc://{container.get_container_host_ip()}:"
            f"{container.get_exposed_port(15002)}?database=demo"
        )
        connector = create_connector("probe", url)

        def ready() -> None:
            check = connector.test(duckdb.connect())
            if not check.ok:
                raise RuntimeError(check.message)
            if "demo.orders" not in connector.list_objects(duckdb.connect()):
                raise RuntimeError("seed table not ready")

        wait_until(ready, timeout=240, what="Spark Connect")
        yield url


def spark_sql(url: str, sql: str) -> None:
    """Run a statement in the container's Spark (to change the source between runs)."""
    from pyspark.sql.connect.session import SparkSession

    session: Any = SparkSession.builder.remote(url.split("?")[0]).create()
    try:
        session.sql(sql).collect()
    finally:
        session.stop()


def test_check_and_list(spark_url: str) -> None:
    connector = create_connector("sp", spark_url)
    check = connector.test(duckdb.connect())
    assert check.ok, check.message
    assert check.details["version"].startswith("4.")
    assert check.details["database"] == "demo"
    assert "demo.orders" in connector.list_objects(duckdb.connect(), "demo.")


def test_types_reach_duckdb(spark_url: str) -> None:
    connector = create_connector("sp", spark_url)
    reader = connector.read(
        duckdb.connect(),
        ReadRequest(
            query=(
                "SELECT 1 AS id, parse_json('{\"a\": [1, 2]}') AS v, INTERVAL 3 DAYS AS iv, "
                "CAST(NULL AS STRING) AS n, named_struct('k', 1, 'v', parse_json('2')) AS s, "
                "map('a', 1) AS m, TIMESTAMP_NTZ'2024-01-01 10:00:00' AS ntz, "
                "CAST(12.5 AS DECIMAL(38, 10)) AS d"
            )
        ),
    )
    con = duckdb.connect()
    con.register("r", reader)
    types = {row[0]: row[1] for row in con.execute("describe select * from r").fetchall()}
    assert types["v"] == "VARCHAR" and types["iv"] == "VARCHAR" and types["s"] == "VARCHAR"
    assert types["m"].startswith("MAP") and types["ntz"] == "TIMESTAMP"
    assert types["d"] == "DECIMAL(38,10)"
    row = con.execute("select v, iv, s from r").fetchone()
    assert row == ('{"a":[1,2]}', "INTERVAL '3' DAY", '{"k":1,"v":2}')


def write(project_dir: Path, rel: str, text: str) -> None:
    path = project_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def test_full_and_incremental_extract(spark_url: str, project_dir: Path) -> None:
    write(project_dir, "connections.yml", f"sp: {spark_url}\n")
    write(
        project_dir,
        "pipelines/spark.yml",
        """
        name: spark
        extract:
          - from: sp
            table: orders
            into: raw.orders
            mode: incremental
            cursor: ordered_at
            key: order_id
            retries: 0
        """,
    )
    project = load_project(project_dir)
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "spark")
        assert first.ok, first.error
        assert [s.rows for s in first.steps] == [ORDERS_ROWS]
        described = {r[0]: r[1] for r in engine.execute("describe raw.orders").rows()}
        assert described["ordered_at"] == "TIMESTAMP WITH TIME ZONE"
        assert described["shipping"].startswith("STRUCT(city VARCHAR")
        assert described["items"] == "VARCHAR[]"
        mark = get_watermark(engine, "spark", "raw.orders")
        assert mark is not None and mark.value_type == "TIMESTAMP WITH TIME ZONE"

        again = run_pipeline(engine, project, "spark")
        assert [s.rows for s in again.steps] == [0]

        # two new orders after the watermark, one update of an old order (not picked up:
        # its timestamp is older) — the cursor is a pushed-down UTC instant
        spark_sql(
            spark_url,
            "INSERT INTO demo.orders SELECT order_id + 100000, customer_id, 'placed', amount, "
            "ordered_at + INTERVAL 30 DAYS, shipping, items FROM demo.orders "
            "WHERE order_id IN (1, 2)",
        )
        third = run_pipeline(engine, project, "spark")
        assert third.ok, third.error
        assert [s.rows for s in third.steps] == [2]
        assert engine.execute("select count(*) from raw.orders").scalar() == ORDERS_ROWS + 2

        assert "demo.orders" in manage.list_objects(project, engine, "sp")
