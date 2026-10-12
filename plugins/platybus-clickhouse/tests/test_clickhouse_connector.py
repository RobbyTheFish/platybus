from __future__ import annotations

import importlib
import time
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from platybus.config.env import interpolate_url
from platybus.connectors import (
    ConnectorDependencyError,
    CursorFilter,
    ParsedUrl,
    ReadRequest,
    create_connector,
)
from platybus.connectors.registry import connector_class, registered_schemes
from platybus.errors import ConfigError, ConnectorError, InvalidRequestError
from platybus.plugins import connector_spec, get_plugin, load_plugins
from platybus.plugins.forms import build_url, clean_values
from platybus_clickhouse import ClickHouseConnector, plugin
from platybus_clickhouse import connector as connector_module

URL = "clickhouse://reader:s3cr3t-pass@ch.internal:8123/shop"


def make(url: str = URL, name: str = "ch") -> ClickHouseConnector:
    connector = create_connector(name, url)
    assert isinstance(connector, ClickHouseConnector)
    return connector


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect()


# ---------------------------------------------------------------------- plugin
def test_plugin_is_discovered_and_registers_schemes() -> None:
    loaded = load_plugins()["clickhouse"]
    assert loaded.ok, loaded.error
    assert loaded.package == "platybus-clickhouse"
    assert get_plugin("clickhouse", "connector") is plugin
    spec = connector_spec("clickhouse")
    assert spec.cls is ClickHouseConnector and spec.title == "ClickHouse"
    assert connector_spec("clickhouses").key == "clickhouse"  # lookup by scheme alias
    schemes = {"clickhouse", "clickhouses", "clickhouse+http", "clickhouse+https"}
    assert schemes <= set(registered_schemes())
    for scheme in schemes:
        assert connector_class(scheme) is ClickHouseConnector
    assert ClickHouseConnector.strategy == "read"


# ---------------------------------------------------------------------- URL
def test_url_defaults() -> None:
    connector = make("clickhouse://ch.internal")
    assert (connector.host, connector.port, connector.database) == ("ch.internal", 8123, "default")
    assert connector.username == "default"
    assert connector.secure is False and connector.verify is True
    assert connector.client_options() == {
        "host": "ch.internal",
        "port": 8123,
        "username": "default",
        "password": "",
        "database": "default",
        "secure": False,
        "verify": True,
        "connect_timeout": 10,
        "send_receive_timeout": 300,
        "compress": True,
        "client_name": "platybus",
    }


def test_url_all_options() -> None:
    connector = make(
        "clickhouse://reader:p%40ss@ch.internal:9443/shop?secure=true&verify=false"
        "&connect_timeout=3&send_receive_timeout=60&compress=lz4"
        "&ca_cert=/etc/ssl/ch.pem&server_host_name=ch.example.com"
    )
    options = connector.client_options()
    assert options["password"] == "p@ss"
    assert (options["port"], options["database"], options["username"]) == (9443, "shop", "reader")
    assert options["secure"] is True and options["verify"] is False
    assert (options["connect_timeout"], options["send_receive_timeout"]) == (3, 60)
    assert options["compress"] == "lz4"
    assert options["ca_cert"] == "/etc/ssl/ch.pem"
    assert options["server_host_name"] == "ch.example.com"


@pytest.mark.parametrize(
    ("url", "secure", "port"),
    [
        ("clickhouse://h", False, 8123),
        ("clickhouse+http://h", False, 8123),
        ("clickhouse://h?secure=1", True, 8443),
        ("clickhouses://h", True, 8443),
        ("clickhouse+https://h/db", True, 8443),
        ("clickhouses://h:8124?secure=true", True, 8124),
        ("CLICKHOUSE://h?compress=false", False, 8123),
    ],
)
def test_tls_and_default_port(url: str, secure: bool, port: int) -> None:
    connector = make(url)
    assert (connector.secure, connector.port) == (secure, port)


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("clickhouse://h/db?sslmode=require", r"does not support option\(s\): sslmode"),
        ("clickhouse://h/db?password=x", r"does not support option\(s\): password"),
        ("clickhouse:///db", "host is missing"),
        ("clickhouse://h/db/table", "single database name"),
        ("clickhouse://h?secure=maybe", "option secure must be true or false"),
        ("clickhouses://h?secure=false", "always TLS"),
        ("clickhouse://h?verify=2", "option verify must be true or false"),
        ("clickhouse://h?connect_timeout=0", "positive number of seconds"),
        ("clickhouse://h?send_receive_timeout=fast", "positive number of seconds"),
        ("clickhouse://h?compress=snappy", "option compress must be"),
        ("clickhouse://h:port/db", "invalid port"),
    ],
)
def test_invalid_urls(url: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        create_connector("ch", url)


def test_secrets_are_masked() -> None:
    connector = make()
    assert "s3cr3t-pass" not in repr(connector)
    assert "reader:***@ch.internal" in repr(connector)
    assert connector.url.secrets() == ["s3cr3t-pass"]
    with pytest.raises(ConfigError) as info:
        create_connector("ch", URL + "/extra")
    assert "s3cr3t-pass" not in str(info.value)


# ---------------------------------------------------------------------- form
def test_form_builds_a_url_the_connector_parses() -> None:
    spec = connector_spec("clickhouse")
    values = clean_values(
        spec,
        {
            "host": "ch.internal",
            "port": "8443",
            "database": "shop",
            "username": "reader",
            "password": "${CH_PASSWORD}",
            "secure": True,
            "verify": "false",
        },
    )
    url = build_url(spec, values)
    assert url == (
        "clickhouse://reader:${CH_PASSWORD}@ch.internal:8443/shop?secure=true&verify=false"
    )
    connector = make(interpolate_url(url, {"CH_PASSWORD": "p@ss/w0rd"}))
    assert connector.secure is True and connector.verify is False
    assert connector.client_options()["password"] == "p@ss/w0rd"
    assert (connector.port, connector.database) == (8443, "shop")


def test_form_minimal_values_use_defaults() -> None:
    spec = connector_spec("clickhouse")
    url = build_url(spec, clean_values(spec, {"host": "ch.internal", "secure": False}))
    assert url == "clickhouse://default@ch.internal/default"
    connector = make(url)
    assert (connector.port, connector.secure, connector.database) == (8123, False, "default")
    secure = make(build_url(spec, clean_values(spec, {"host": "ch.internal", "secure": True})))
    assert (secure.port, secure.secure) == (8443, True)
    fields = {f.name: f for f in spec.fields}
    assert fields["password"].secret and fields["secure"].kind == "checkbox"
    with pytest.raises(InvalidRequestError, match="'Host' is required"):
        clean_values(spec, {"database": "shop"})


# ---------------------------------------------------------------------- driver
def test_missing_driver_reports_how_to_install(
    monkeypatch: pytest.MonkeyPatch, con: duckdb.DuckDBPyConnection
) -> None:
    def no_driver(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "clickhouse_connect":
            raise ImportError("No module named 'clickhouse_connect'")
        return real_import(name, *args, **kwargs)

    real_import = importlib.import_module
    monkeypatch.setattr(importlib, "import_module", no_driver)
    with pytest.raises(ConnectorDependencyError, match=r"pip install 'platybus\[clickhouse\]'"):
        connector_module.load_driver()
    with pytest.raises(ConnectorDependencyError, match="clickhouse-connect"):
        make().read(con, ReadRequest(table="events"))
    check = make().test(con)  # test() never raises
    assert not check.ok and "clickhouse-connect" in check.message


def test_check_unreachable_host_fails_fast(con: duckdb.DuckDBPyConnection) -> None:
    connector = make("clickhouse://reader:s3cr3t-pass@127.0.0.1:1/shop?connect_timeout=2")
    started = time.perf_counter()
    check = connector.test(con)
    assert time.perf_counter() - started < 20
    assert check.ok is False
    assert check.message and "s3cr3t-pass" not in check.message
    assert "clickhouse://reader:***@127.0.0.1:1/shop" in check.message


def test_check_ok_reports_version_and_database(driver: Any, con: duckdb.DuckDBPyConnection) -> None:
    check = make(URL + "?connect_timeout=60").test(con)
    assert check.ok and check.message == "connected: ClickHouse 25.8.1.1"
    assert check.details == {
        "version": "25.8.1.1",
        "database": "shop",
        "user": "reader",
        "endpoint": "http://ch.internal:8123",
    }
    client = driver.clients[0]
    assert client.closed
    # the probe never waits as long as a long-running extract may
    assert client.options["connect_timeout"] == 5
    assert client.options["send_receive_timeout"] == 15


def test_driver_errors_are_redacted(driver: Any, con: duckdb.DuckDBPyConnection) -> None:
    def boom(**options: Any) -> Any:
        raise RuntimeError(f"auth failed for reader with password {options['password']}")

    driver.get_client = boom
    check = make().test(con)
    assert not check.ok
    assert "s3cr3t-pass" not in check.message and "auth failed" in check.message
    with pytest.raises(ConnectorError) as info:
        make().read(con, ReadRequest(table="events"))
    assert "s3cr3t-pass" not in str(info.value)
    with pytest.raises(ConnectorError, match="port 9000 is the native protocol"):
        make("clickhouse://reader:s3cr3t-pass@ch.internal:9000/shop").list_objects(con)


# ---------------------------------------------------------------------- read
def test_read_streams_batches_and_closes_the_client(
    driver: Any, con: duckdb.DuckDBPyConnection
) -> None:
    driver.columns = [("id", "UInt64"), ("uid", "UUID"), ("day", "Date")]
    driver.respond = lambda sql: pa.table({"id": [1, 2, 3, 4, 5], "uid": list("abcde")})
    reader = make().read(con, ReadRequest(table="events", options={"max_threads": 2, "x": True}))
    assert isinstance(reader, pa.RecordBatchReader)
    client = driver.clients[0]
    assert not client.closed  # streaming: nothing is consumed yet
    assert driver.queries == [
        "DESCRIBE (SELECT * FROM `shop`.`events`)",
        "SELECT platybus_out.`id` AS `id`, CAST(platybus_out.`uid` AS String) AS `uid`, "
        "CAST(platybus_out.`day` AS Date32) AS `day` "
        "FROM (SELECT * FROM `shop`.`events`) AS platybus_out",
    ]
    assert driver.settings == [{"max_threads": 2, "x": 1}]
    batches = list(reader)
    assert [b.num_rows for b in batches] == [2, 2, 1]
    assert client.closed and client.source.closed


def test_read_query_with_cursor(driver: Any, con: duckdb.DuckDBPyConnection) -> None:
    driver.columns = [("id", "UInt64"), ("updated_at", "DateTime")]
    request = ReadRequest(
        query="select id, updated_at from events where id % 2 = 0;",
        cursor=CursorFilter("updated_at", "2024-01-03 10:00:00+00"),
    )
    make().read(con, request).read_all()
    assert driver.queries[0] == "DESCRIBE (select id, updated_at from events where id % 2 = 0)"
    assert driver.queries[1] == (
        "SELECT platybus_out.`id` AS `id`, "
        "CAST(platybus_out.`updated_at` AS DateTime64(0)) AS `updated_at` FROM ("
        "SELECT * FROM (select id, updated_at from events where id % 2 = 0) AS platybus_src "
        "WHERE `updated_at` > toDateTime('2024-01-03 10:00:00', 'UTC')) AS platybus_out"
    )
    assert driver.settings == [None]


def test_read_closes_the_client_on_errors(driver: Any, con: duckdb.DuckDBPyConnection) -> None:
    driver.columns = [("id", "UInt64")]
    with pytest.raises(ConfigError, match="cursor column 'nope'"):
        make().read(con, ReadRequest(table="events", cursor=CursorFilter("nope", "1")))
    assert driver.clients[-1].closed

    def fail(sql: str) -> pa.Table:
        raise RuntimeError("Code: 60. Unknown table (password=s3cr3t-pass)")

    driver.respond = fail
    with pytest.raises(ConnectorError, match="query failed") as info:
        make().read(con, ReadRequest(table="events"))
    assert "s3cr3t-pass" not in str(info.value)
    assert driver.clients[-1].closed
    # invalid requests never reach the server
    count = len(driver.clients)
    with pytest.raises(ConfigError, match="either query or table"):
        make().read(con, ReadRequest(table="t", query="select 1"))
    with pytest.raises(ConfigError, match="invalid ClickHouse setting name"):
        make().read(con, ReadRequest(table="t", options={"max threads": 1}))
    with pytest.raises(ConfigError, match="unsupported value for ClickHouse setting"):
        make().read(con, ReadRequest(table="t", options={"max_threads": [1]}))
    assert len(driver.clients) == count


def test_dropping_an_unread_reader_closes_the_client(
    driver: Any, con: duckdb.DuckDBPyConnection
) -> None:
    reader = make().read(con, ReadRequest(table="events"))
    client = driver.clients[0]
    assert not client.closed
    del reader
    assert client.closed


def test_source_sql_is_not_available(con: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(ConnectorError, match="read-strategy connector"):
        make().source_sql(ReadRequest(table="events"))


# ---------------------------------------------------------------------- objects / attach
def test_list_objects(driver: Any, con: duckdb.DuckDBPyConnection) -> None:
    driver.tables = ["shop.orders", "shop.events", "analytics.daily"]
    assert make().list_objects(con) == ["analytics.daily", "shop.events", "shop.orders"]
    assert (
        "database NOT IN ('system', 'INFORMATION_SCHEMA', 'information_schema')"
        in (driver.queries[-1])
    )
    assert "LIMIT 10000" in driver.queries[-1]
    assert make().list_objects(con, "shop.o'") == []
    assert "startsWith(concat(database, '.', name), 'shop.o\\'')" in driver.queries[-1]
    assert all(c.closed for c in driver.clients)
    # a system database is listed when the URL points at it
    make("clickhouse://h/system").list_objects(con)
    assert "database NOT IN ('INFORMATION_SCHEMA', 'information_schema')" in driver.queries[-1]


def test_attach_explains_that_clickhouse_is_not_a_catalog(con: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(ConnectorError, match=r"cannot be queried as ch\.<database>\.<table>"):
        make().attach(con)
    con.execute("CREATE SCHEMA ch")  # the user's own schema with the same name
    make().attach(con)


def test_parsed_url_is_not_mutated() -> None:
    parsed = ParsedUrl.parse(URL)
    ClickHouseConnector("ch", parsed)
    assert parsed.params == {}
