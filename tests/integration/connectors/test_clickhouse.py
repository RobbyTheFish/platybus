from __future__ import annotations

import json
import textwrap
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from testcontainers.core.container import DockerContainer
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import Project, load_project
from platybus.connectors import CursorFilter, ReadRequest, create_connector, manage
from platybus.engine import Engine
from platybus.etl import run_pipeline
from platybus.etl.watermarks import get_watermark
from platybus.server import create_app
from tests.integration.conftest import DbServer, wait_until

pytestmark = pytest.mark.integration

IMAGE = "clickhouse/clickhouse-server:25.8"
CH_USER, CH_PASSWORD, CH_DB = "platybus", "pb-ch-secret", "shop"
UID = "123e4567-e89b-12d3-a456-426614174000"

AWKWARD_DDL = """
CREATE TABLE shop.awkward (
  id UInt64,
  lc LowCardinality(String),
  lcn LowCardinality(Nullable(String)),
  ns Nullable(String),
  d Date,
  d32 Date32,
  dt DateTime,
  dt_tz DateTime('Europe/Moscow'),
  dt64 DateTime64(3),
  dt64_tz DateTime64(6, 'Asia/Tokyo'),
  dt64_ns DateTime64(9, 'UTC'),
  dec Decimal(18, 4),
  dec38 Decimal(38, 10),
  dec76 Decimal(76, 10),
  u UUID,
  nu Nullable(UUID),
  e8 Enum8('new' = 1, 'it\\'s (paid)' = 2),
  e16 Enum16('big' = 1000),
  arr Array(Int32),
  arr_u Array(UUID),
  arr_lc Array(LowCardinality(String)),
  m Map(String, UInt32),
  m_dt Map(String, DateTime),
  t Tuple(a Int32, b String),
  t_un Tuple(Int32, UUID),
  nested Array(Tuple(x Int8, y Nullable(Date))),
  ip4 IPv4,
  ip6 IPv6,
  i128 Int128,
  u256 UInt256,
  fs FixedString(4),
  b Bool,
  f32 Float32,
  j JSON,
  iv IntervalDay,
  saf SimpleAggregateFunction(max, UInt32)
) ENGINE = MergeTree ORDER BY id
"""

AWKWARD_INSERT = f"""
INSERT INTO shop.awkward SELECT
  number + 1, 'lc', if(number = 1, NULL, 'x'), if(number = 1, NULL, 'ns'),
  toDate('2024-01-01') + number, toDate32('1950-01-01'),
  toDateTime('2024-01-01 10:00:00', 'UTC') + number * 3600,
  toDateTime('2024-01-01 10:00:00', 'Europe/Moscow'),
  toDateTime64('2024-01-01 10:00:00.123', 3, 'UTC'),
  toDateTime64('2024-01-01 10:00:00.123456', 6, 'Asia/Tokyo'),
  toDateTime64('2024-01-01 10:00:00.123456789', 9, 'UTC') + number,
  toDecimal64('12.3456', 4) + number, toDecimal128('1234567890.0123456789', 10),
  toDecimal256('1.5', 10),
  toUUID('{UID}'), if(number = 1, NULL, toUUID('{UID}')),
  'it\\'s (paid)', 'big', [1, 2, 3], [toUUID('{UID}')], ['q'],
  map('k', 1), map('k', toDateTime('2024-01-01 10:00:00', 'UTC')),
  (1, 'b'), (1, toUUID('{UID}')), [(1, toDate('2024-01-01')), (2, NULL)],
  toIPv4('10.0.0.1'), toIPv6('::1'),
  toInt128('170141183460469231731687303715884105727'), toUInt256(5),
  'ab', true, 1.5, '{{"a": {{"b": 1}}}}', toIntervalDay(3), 7
FROM numbers(3)
"""


def _client(server: DbServer) -> Any:
    import clickhouse_connect

    return clickhouse_connect.get_client(
        host=server.host,
        port=server.port,
        username=server.user,
        password=server.password,
        database=server.database,
    )


def _events(first: int, last: int) -> str:
    """Rows ``first..last``: ``updated_at`` grows by one hour per id (stored in Moscow time)."""
    return (
        "INSERT INTO shop.events SELECT number AS id, "
        "toUUID(concat('00000000-0000-0000-0000-', leftPad(toString(number), 12, '0'))), "
        "if(number % 2 = 0, 'paid', 'new'), toDecimal64(number * 10.5, 2), "
        "toDateTime('2024-01-01 00:00:00', 'UTC') + number * 3600 "
        f"FROM numbers({first}, {last - first + 1})"
    )


@pytest.fixture(scope="module")
def clickhouse_server() -> Iterator[DbServer]:
    container = (
        DockerContainer(IMAGE)
        .with_env("CLICKHOUSE_USER", CH_USER)
        .with_env("CLICKHOUSE_PASSWORD", CH_PASSWORD)
        .with_env("CLICKHOUSE_DB", CH_DB)
        .with_exposed_ports(8123)
    )
    try:
        container.start()
    except Exception as exc:  # pragma: no cover - environment problem
        pytest.skip(f"cannot start {IMAGE}: {exc}")
    try:
        server = DbServer(
            container.get_container_host_ip(),
            int(container.get_exposed_port(8123)),
            CH_USER,
            CH_PASSWORD,
            CH_DB,
        )

        def ready() -> None:
            client = _client(server)
            try:
                client.command("SELECT 1")
            finally:
                client.close()

        wait_until(ready, timeout=120, what="clickhouse")
        client = _client(server)
        try:
            client.command(AWKWARD_DDL)
            client.command(AWKWARD_INSERT)
            client.command(
                "CREATE TABLE shop.events (id UInt64, uid UUID, "
                "status Enum8('new' = 1, 'paid' = 2), amount Decimal(12, 2), "
                "updated_at DateTime('Europe/Moscow')) ENGINE = MergeTree ORDER BY id"
            )
            client.command(_events(1, 5))
            client.command("CREATE DATABASE analytics")
            client.command("CREATE VIEW analytics.paid AS SELECT * FROM shop.events WHERE id > 2")
        finally:
            client.close()
        yield server
    finally:
        container.stop()


@pytest.fixture
def url(clickhouse_server: DbServer) -> str:
    return clickhouse_server.url("clickhouse")


def test_check_ok_and_failures(engine: Engine, clickhouse_server: DbServer, url: str) -> None:
    good = create_connector("ch", url)
    bad = create_connector("ch", clickhouse_server.url("clickhouse", password="wrong-password"))
    closed = create_connector("ch", f"clickhouse://{CH_USER}:{CH_PASSWORD}@127.0.0.1:1/shop")
    with engine.connection() as con:
        ok = good.test(con)
        failed = bad.test(con)
        unreachable = closed.test(con)
    assert ok.ok, ok.message
    assert ok.message.startswith("connected: ClickHouse 25.8")
    assert ok.details["database"] == "shop" and ok.details["version"].startswith("25.8")
    assert not failed.ok and "wrong-password" not in failed.message
    assert "AUTHENTICATION_FAILED" in failed.message
    assert not unreachable.ok and CH_PASSWORD not in unreachable.message


def test_list_objects(engine: Engine, url: str) -> None:
    conn = create_connector("ch", url)
    with engine.connection() as con:
        assert conn.list_objects(con) == ["analytics.paid", "shop.awkward", "shop.events"]
        assert conn.list_objects(con, "shop.e") == ["shop.events"]
        assert conn.list_objects(con, "nope") == []


def test_awkward_types_load_into_duckdb(engine: Engine, url: str) -> None:
    conn = create_connector("ch", url)
    with engine.connection() as con:
        reader = conn.read(con, ReadRequest(table="awkward"))
        con.register("ch_awkward", reader)
        try:
            con.execute("CREATE TEMP TABLE awkward AS SELECT * FROM ch_awkward")
        finally:
            con.unregister("ch_awkward")
        types = {r[0]: r[1] for r in con.execute("DESCRIBE awkward").fetchall()}
        cols = [d[0] for d in con.execute("SELECT * FROM awkward LIMIT 0").description]
        rows = con.execute("SELECT * FROM awkward ORDER BY id").fetchall()
        con.execute("DROP TABLE awkward")
    assert types == {
        "id": "UBIGINT",
        "lc": "VARCHAR",
        "lcn": "VARCHAR",
        "ns": "VARCHAR",
        "d": "DATE",
        "d32": "DATE",
        "dt": "TIMESTAMP WITH TIME ZONE",
        "dt_tz": "TIMESTAMP WITH TIME ZONE",
        "dt64": "TIMESTAMP WITH TIME ZONE",
        "dt64_tz": "TIMESTAMP WITH TIME ZONE",
        "dt64_ns": "TIMESTAMP WITH TIME ZONE",
        "dec": "DECIMAL(18,4)",
        "dec38": "DECIMAL(38,10)",
        "dec76": "VARCHAR",
        "u": "VARCHAR",
        "nu": "VARCHAR",
        "e8": "VARCHAR",
        "e16": "VARCHAR",
        "arr": "INTEGER[]",
        "arr_u": "VARCHAR[]",
        "arr_lc": "VARCHAR[]",
        "m": "MAP(VARCHAR, UINTEGER)",
        "m_dt": "MAP(VARCHAR, TIMESTAMP WITH TIME ZONE)",
        "t": "STRUCT(a INTEGER, b VARCHAR)",
        "t_un": 'STRUCT("1" INTEGER, "2" VARCHAR)',
        "nested": "STRUCT(x TINYINT, y DATE)[]",
        "ip4": "VARCHAR",
        "ip6": "VARCHAR",
        "i128": "VARCHAR",
        "u256": "VARCHAR",
        "fs": "BLOB",
        "b": "BOOLEAN",
        "f32": "FLOAT",
        "j": "VARCHAR",
        "iv": "BIGINT",
        "saf": "UINTEGER",
    }
    assert len(rows) == 3
    first, second = dict(zip(cols, rows[0], strict=True)), dict(zip(cols, rows[1], strict=True))
    ten_utc = datetime(2024, 1, 1, 10, 0, tzinfo=UTC)
    assert first["d"] == date(2024, 1, 1) and first["d32"] == date(1950, 1, 1)
    assert first["dt"] == ten_utc
    assert first["dt_tz"] == datetime(2024, 1, 1, 7, 0, tzinfo=UTC)  # 10:00 Moscow
    assert first["dt64"] == ten_utc.replace(microsecond=123000)
    assert first["dt64_tz"] == datetime(2024, 1, 1, 1, 0, 0, 123456, tzinfo=UTC)  # 10:00 Tokyo
    assert first["dt64_ns"] == ten_utc.replace(microsecond=123456)  # nanoseconds truncated
    assert first["dec"] == Decimal("12.3456")
    assert first["dec38"] == Decimal("1234567890.0123456789")
    assert first["dec76"] == "1.5"
    assert first["u"] == UID and first["nu"] == UID and second["nu"] is None
    assert second["lcn"] is None and second["ns"] is None
    assert (first["e8"], first["e16"]) == ("it's (paid)", "big")
    assert first["arr"] == [1, 2, 3] and first["arr_u"] == [UID] and first["arr_lc"] == ["q"]
    assert first["m"] == {"k": 1} and first["m_dt"] == {"k": ten_utc}
    assert first["t"] == {"a": 1, "b": "b"} and first["t_un"] == {"1": 1, "2": UID}
    assert first["nested"] == [{"x": 1, "y": date(2024, 1, 1)}, {"x": 2, "y": None}]
    assert (first["ip4"], first["ip6"]) == ("10.0.0.1", "::1")
    assert first["i128"] == "170141183460469231731687303715884105727" and first["u256"] == "5"
    assert first["fs"] == b"ab\x00\x00"
    assert first["b"] is True and first["f32"] == 1.5
    assert json.loads(first["j"]) == {"a": {"b": 1}}
    assert (first["iv"], first["saf"]) == (3, 7)


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("id", "1", [2, 3]),
        ("id", 2, [3]),
        ("dt", "2024-01-01 10:00:00+00", [2, 3]),
        ("dt", "2024-01-01 14:00:00.5+03", [3]),
        ("dt", datetime(2024, 1, 1, 12, 0, tzinfo=UTC), []),
        ("d", "2024-01-02", [3]),
        ("dt_tz", "2024-01-01 06:59:59+00", [1, 2, 3]),
        ("dt_tz", "2024-01-01 07:00:00+00", []),
        ("dt64_ns", "2024-01-01 10:00:00.123456+00", [1, 2, 3]),
        ("dt64_ns", "2024-01-01 10:00:00.123456789", [2, 3]),
        ("dec", "13.3456", [3]),
        ("u", UID, []),
        ("u", "023e4567-e89b-12d3-a456-426614174000", [1, 2, 3]),
        ("lc", "a'b\\", [1, 2, 3]),
        ("e8", "new", [1, 2, 3]),
    ],
)
def test_cursor_pushdown(
    engine: Engine, url: str, column: str, value: Any, expected: list[int]
) -> None:
    conn = create_connector("ch", url)
    request = ReadRequest(
        query="select * from shop.awkward where id > 0 order by id;",
        cursor=CursorFilter(column, value),
    )
    with engine.connection() as con:
        table = conn.read(con, request).read_all()
    assert sorted(table["id"].to_pylist()) == expected
    assert table.schema.names[:2] == ["id", "lc"]  # the schema is known even when empty


def test_query_errors_are_clear(engine: Engine, url: str) -> None:
    from platybus.errors import ConfigError, ConnectorError

    conn = create_connector("ch", url)
    with engine.connection() as con:
        with pytest.raises(ConnectorError, match="UNKNOWN_TABLE") as info:
            conn.read(con, ReadRequest(table="shop.missing"))
        assert CH_PASSWORD not in str(info.value)
        with pytest.raises(ConfigError, match="cursor column 'nope'"):
            conn.read(con, ReadRequest(table="events", cursor=CursorFilter("nope", 1)))
        limited = conn.read(
            con, ReadRequest(query="select * from system.numbers", options={"limit": 7})
        )
        assert limited.read_all().num_rows == 7  # options are ClickHouse query settings


def _write(project_dir: Path, rel: str, text: str) -> None:
    path = project_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def test_full_and_incremental_extract(
    clickhouse_server: DbServer, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PB_TEST_CH_PASSWORD", clickhouse_server.password)
    _write(
        project_dir,
        "connections.yml",
        f"ch: {clickhouse_server.url('clickhouse', password='${PB_TEST_CH_PASSWORD}')}\n",
    )
    _write(
        project_dir,
        "pipelines/ch.yml",
        """
        name: ch
        extract:
          - {from: ch, table: events, into: raw.ch_events, mode: full, retries: 0}
          - from: ch
            query: select id, uid, status, amount, updated_at from shop.events
            into: raw.ch_events_inc
            mode: incremental
            cursor: updated_at
            retries: 0
          - from: ch
            table: analytics.paid
            into: raw.ch_paid
            mode: incremental
            cursor: id
            key: id
            retries: 0
        """,
    )
    project: Project = load_project(project_dir)
    client = _client(clickhouse_server)
    try:
        with Engine.open(project) as engine:
            first = run_pipeline(engine, project, "ch")
            assert first.ok, first.error
            assert [s.rows for s in first.steps] == [5, 5, 3]
            assert engine.execute(
                "select count(*), sum(amount), min(uid), max(status) from raw.ch_events"
            ).rows() == [(5, Decimal("157.50"), "00000000-0000-0000-0000-000000000001", "paid")]
            mark = get_watermark(engine, "ch", "raw.ch_events_inc")
            assert mark is not None
            assert mark.value == "2024-01-01 05:00:00+00"
            assert mark.value_type == "TIMESTAMP WITH TIME ZONE"
            by_id = get_watermark(engine, "ch", "raw.ch_paid")
            assert by_id is not None and (by_id.value, by_id.value_type) == ("5", "UBIGINT")

            again = run_pipeline(engine, project, "ch")
            assert again.ok, again.error
            assert [s.rows for s in again.steps] == [5, 0, 0]

            client.command(_events(6, 8))
            third = run_pipeline(engine, project, "ch")
            assert third.ok, third.error
            assert [s.rows for s in third.steps] == [8, 3, 3]
            message = third.steps[1].message or ""
            assert "cursor > 2024-01-01 05:00:00+00" in message
            assert engine.execute(
                "select count(*), count(distinct id), max(id) from raw.ch_events_inc"
            ).rows() == [(8, 8, 8)]
            assert engine.execute("select count(*), max(id) from raw.ch_paid").rows() == [(6, 8)]
            mark = get_watermark(engine, "ch", "raw.ch_events_inc")
            assert mark is not None and mark.value == "2024-01-01 08:00:00+00"

            refreshed = run_pipeline(engine, project, "ch", full_refresh=True)
            assert refreshed.ok, refreshed.error
            assert [s.rows for s in refreshed.steps] == [8, 8, 6]
    finally:
        client.command("ALTER TABLE shop.events DELETE WHERE id > 5 SETTINGS mutations_sync = 2")
        client.close()


def test_connection_added_through_the_api_form(
    clickhouse_server: DbServer, project: Project, engine: Engine, project_dir: Path
) -> None:
    web = create_app(project, engine=engine, services=[])
    with TestClient(web, base_url="http://127.0.0.1") as http:
        catalog = {c["key"]: c for c in http.get("/api/connectors").json()}
        assert catalog["clickhouse"]["strategy"] == "read"
        assert "clickhouses" in catalog["clickhouse"]["schemes"]
        created = http.post(
            "/api/connections",
            json={
                "name": "chform",
                "connector": "clickhouse",
                "values": {
                    "host": clickhouse_server.host,
                    "port": str(clickhouse_server.port),
                    "database": CH_DB,
                    "username": CH_USER,
                    "password": CH_PASSWORD,
                    "secure": False,
                },
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["check"]["ok"] is True, body
        assert body["check"]["details"]["database"] == CH_DB
        assert body["connection"]["strategy"] == "read"
        assert CH_PASSWORD not in created.text
        yml = (project_dir / "connections.yml").read_text("utf-8")
        assert "${CHFORM_PASSWORD}" in yml and CH_PASSWORD not in yml
        assert f"CHFORM_PASSWORD={CH_PASSWORD}" in (project_dir / ".env").read_text("utf-8")

        objects = http.get("/api/connections/chform/objects", params={"prefix": "shop."})
        assert objects.status_code == 200, objects.text
        assert objects.json()["objects"] == ["shop.awkward", "shop.events"]
        tested = http.post("/api/connections/chform:test")
        assert tested.status_code == 200 and tested.json()["ok"] is True
    # The server works on its own copy of the project: reload to see the new .env value.
    reloaded = load_project(project_dir)
    assert manage.list_objects(reloaded, engine, "chform", "analytics") == ["analytics.paid"]


def test_cli_connect_add_test_and_sql(
    clickhouse_server: DbServer, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PB_TEST_CH_PASSWORD", clickhouse_server.password)
    runner = CliRunner()
    url = clickhouse_server.url("clickhouse", password="${PB_TEST_CH_PASSWORD}")
    added = runner.invoke(app, ["connect", "add", "ch", url, "--json"])
    assert added.exit_code == 0, added.output
    data = json.loads(added.stdout)
    assert data["check"]["ok"] is True, data
    assert clickhouse_server.password not in added.stdout
    assert "${PB_TEST_CH_PASSWORD}" in (project_dir / "connections.yml").read_text("utf-8")

    tested = runner.invoke(app, ["connect", "test", "ch", "--json"])
    assert tested.exit_code == 0, tested.output
    check = json.loads(tested.stdout)[0]
    assert check["ok"] is True and check["details"]["version"].startswith("25.8")

    # ClickHouse is a source for extracts, not a DuckDB catalog: the error says so.
    result = runner.invoke(app, ["sql", "select count(*) from ch.shop.events"])
    assert result.exit_code != 0
    assert "cannot be queried as" in " ".join(result.output.split())
    assert clickhouse_server.password not in result.output
