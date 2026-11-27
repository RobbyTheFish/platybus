from __future__ import annotations

import pytest

from platybus.assistant.sqlguard import check_read_only
from platybus.errors import InvalidRequestError


@pytest.mark.parametrize(
    "sql",
    [
        "select 1",
        "SELECT 1;",
        "with a as (select 1 as x) select * from a",
        "describe raw.orders",
        "show tables",
        "summarize raw.orders",
        "from raw.orders limit 3",
        "explain select 1",
        "select 'a', 'b' from t where x in ('c', 'd')",
        "select * from read_parquet('s3://bucket/x.parquet')",
        "select * from 'https://example.com/data.csv'",
        "select x::int from t",
        "select count(*) filter (where status = 'query') from t",
    ],
)
def test_read_only_statements_pass(sql: str) -> None:
    assert check_read_only(sql) in ("SELECT", "EXPLAIN")


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("insert into t values (1)", "INSERT"),
        ("create table t as select 1", "CREATE"),
        ("drop table raw.orders", "DROP"),
        ("copy (select 1) to 'x.csv'", "COPY"),
        ("attach 'x.db' as x", "ATTACH"),
        ("set threads = 1", "SET"),
        ("install httpfs", "LOAD"),
        ("call duckdb_tables()", "CALL"),
        ("select 1; drop table t", "one statement"),
        ("explain analyze select 1", "EXPLAIN ANALYZE"),
        ("/* hi */ EXPLAIN  ANALYSE delete from t", "EXPLAIN ANALYZE"),
        ("select * from read_text('.env')", "read_text"),
        ("select * from read_csv('/etc/passwd')", "local files"),
        ("select * from read_csv_auto('C:/secrets.csv')", "local files"),
        ("select * from read_parquet(['a.parquet'])", "list of files"),
        ("select * from 'data/secret.csv'", "local files"),
        ("select * from t, '.env'", "local files"),
        ("select * from query('select 1')", "query"),
        ("select current_setting('s3_secret_access_key')", "current_setting"),
        ("select * from duckdb_secrets()", "duckdb_secrets"),
        ("select * from postgres_query('db', 'delete from x')", "postgres_query"),
        ("select nextval('seq')", "nextval"),
        ("select * from ducklake_expire_snapshots('lake')", "ducklake_expire_snapshots"),
        ("select * from \"read_text\"('x')", "read_text"),
        ("", "empty"),
    ],
)
def test_writes_and_escapes_are_refused(sql: str, message: str) -> None:
    with pytest.raises(InvalidRequestError, match=message):
        check_read_only(sql)
