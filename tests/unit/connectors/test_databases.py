"""postgres:// and mysql:// connectors without a server (parsing, SQL, failure paths)."""

from __future__ import annotations

import pytest

from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.engine import Engine
from platybus.errors import ConfigError, ConnectorError
from platybus_mysql.connector import MySQLConnector
from platybus_postgres.connector import PostgresConnector

PG = "postgres://bob:s3cr%40t@db.example:5433/shop?sslmode=require"


def pg(url: str = PG, name: str = "shop") -> PostgresConnector:
    conn = create_connector(name, url)
    assert isinstance(conn, PostgresConnector)
    return conn


def my(url: str = "mysql://reader:pw123@crm:3306/crm", name: str = "crm") -> MySQLConnector:
    conn = create_connector(name, url)
    assert isinstance(conn, MySQLConnector)
    return conn


def test_postgres_parsing_and_masking() -> None:
    conn = pg()
    assert conn.database == "shop"
    assert conn.url.password == "s3cr@t"
    assert "s3cr" not in repr(conn)
    assert conn.url.secrets() == ["s3cr@t"]
    assert pg("postgresql://h/db").url.scheme == "postgresql"


def test_postgres_secret_holds_credentials_not_attach_path() -> None:
    conn = pg()
    secret = conn.secret_sql("shop")
    assert "PASSWORD 's3cr@t'" in secret and "PORT 5433" in secret
    attach = conn.attach_sql("shop")
    assert "s3cr" not in attach
    assert "sslmode=require" in attach and "connect_timeout=10" in attach
    assert "READ_ONLY" in attach and 'AS "shop"' in attach


@pytest.mark.parametrize(
    ("url", "match"),
    [
        ("postgres://h/db?sslmod=require", "does not support"),
        ("postgres://h/", "database name"),
        ("postgres://h/db/extra", "single database"),
    ],
)
def test_postgres_invalid_urls(url: str, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        pg(url)


def test_postgres_source_sql_query_pushdown() -> None:
    conn = pg(name="shop")
    sql = conn.source_sql(
        ReadRequest(
            query="select * from public.orders where note = 'x';",
            cursor=CursorFilter("updated_at", "2024-01-01 00:00:00"),
        )
    )
    assert sql == (
        "select * from postgres_query('shop', 'select * from (select * from public.orders "
        "where note = ''x'') as platybus_src where \"updated_at\" > ''2024-01-01 00:00:00''')"
    )


def test_postgres_source_sql_table() -> None:
    conn = pg(PG + "&schema=sales")
    assert conn.source_sql(ReadRequest(table="orders")) == 'select * from "shop"."sales"."orders"'
    sql = conn.source_sql(ReadRequest(table="public.orders", cursor=CursorFilter("id", 10)))
    assert sql == 'select * from "shop"."public"."orders" where "id" > 10'
    with pytest.raises(ConfigError):
        conn.source_sql(ReadRequest())
    with pytest.raises(ConfigError):
        conn.source_sql(ReadRequest(query="select 1", table="t"))
    with pytest.raises(ConfigError):
        conn.source_sql(ReadRequest(path="x.csv"))


def test_mysql_sql_generation() -> None:
    conn = my()
    assert "pw123" not in conn.attach_sql("crm")
    assert "PASSWORD 'pw123'" in conn.secret_sql("crm")
    sql = conn.source_sql(
        ReadRequest(query="select * from orders", cursor=CursorFilter("note", "a\\b"))
    )
    assert sql == (
        "select * from mysql_query('crm', 'select * from (select * from orders) as "
        "platybus_src where `note` > ''a\\\\b''')"
    )
    assert conn.source_sql(ReadRequest(table="orders")) == 'select * from "crm"."crm"."orders"'
    with pytest.raises(ConfigError, match="does not support"):
        my("mysql://h/db?sslmode=x")
    assert "ssl_mode=required" in my("mysql://h/db?ssl_mode=required").attach_sql("x")


@pytest.mark.parametrize(
    "url",
    [
        "postgres://bob:topsecret@127.0.0.1:1/shop?connect_timeout=2",
        "mysql://bob:topsecret@127.0.0.1:1/shop",
    ],
)
def test_unreachable_database_reports_failure(engine: Engine, url: str) -> None:
    conn = create_connector("down", url)
    with engine.connection() as con:
        check = conn.test(con)
        dbs = con.execute("select database_name from duckdb_databases()").fetchall()
        attached = [r[0] for r in dbs]
        secrets = [r[0] for r in con.execute("select name from duckdb_secrets()").fetchall()]
    assert check.ok is False
    assert "topsecret" not in check.message
    assert check.message
    assert not any(a.startswith("platybus_test_") for a in attached)
    assert not any(s.startswith("platybus_conn_platybus_test") for s in secrets)


def test_unreachable_postgres_names_host_port_and_database(engine: Engine) -> None:
    """Regression: the check said ``Unable to connect to Postgres at "connect_timeout=10"``."""
    conn = create_connector("down", "postgres://bob:topsecret@127.0.0.1:1/shop?connect_timeout=2")
    with engine.connection() as con:
        check = conn.test(con)
    assert check.ok is False
    assert "Unable to connect to Postgres at 127.0.0.1:1/shop" in check.message
    assert "connect_timeout" not in check.message and "topsecret" not in check.message
    with pytest.raises(ConnectorError, match=r"at 127\.0\.0\.1:1/shop") as err:
        engine.attach_connector(conn)
    assert "topsecret" not in err.value.message
