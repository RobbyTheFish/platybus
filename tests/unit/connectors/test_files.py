"""file://, s3://, gs:// and https:// connectors (SQL generation; file:// end-to-end)."""

from __future__ import annotations

from pathlib import Path

import pytest

from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.connectors.file import FileConnector
from platybus.connectors.http import HttpConnector
from platybus.connectors.s3 import GCSConnector, S3Connector
from platybus.engine import Engine
from platybus.errors import ConfigError

S3 = (
    "s3://partner/exports?endpoint=http://localhost:8333&region=eu-1"
    "&key_id=AKIA123&secret=sup3rsecret&url_style=path"
)


def test_s3_secret_and_masking() -> None:
    conn = create_connector("partner", S3)
    assert isinstance(conn, S3Connector)
    assert conn.base_location == "s3://partner/exports"
    assert "sup3rsecret" not in repr(conn)
    assert conn.url.secrets() == ["sup3rsecret"]
    sql = conn.secret_sql()
    assert 'SECRET "platybus_conn_partner"' in sql
    assert "SCOPE 's3://partner/exports'" in sql
    assert "ENDPOINT 'localhost:8333'" in sql and "USE_SSL false" in sql
    assert "KEY_ID 'AKIA123'" in sql and "URL_STYLE 'path'" in sql


def test_s3_validation() -> None:
    with pytest.raises(ConfigError, match="unknown S3 URL option"):
        create_connector("x", "s3://b/p?regoin=eu")
    with pytest.raises(ConfigError, match="both key_id and secret"):
        create_connector("x", "s3://b/p?key_id=abc")
    anon = create_connector("x", "s3://b?format=parquet")
    assert isinstance(anon, S3Connector)
    assert "KEY_ID" not in anon.secret_sql()


def test_s3_source_sql() -> None:
    conn = create_connector("partner", S3)
    sql = conn.source_sql(
        ReadRequest(path="orders/*.parquet", cursor=CursorFilter("ts", "2024-01-01"))
    )
    assert sql == (
        "select * from read_parquet('s3://partner/exports/orders/*.parquet') "
        "where \"ts\" > '2024-01-01'"
    )
    csv = conn.source_sql(ReadRequest(path="/x.txt", format="csv", options={"header": True}))
    assert csv == "select * from read_csv_auto('s3://partner/exports/x.txt', header = true)"
    with pytest.raises(ConfigError):
        conn.source_sql(ReadRequest(query="select 1"))


def test_gcs_connector() -> None:
    conn = create_connector("lake", "gs://bucket/pre?key_id=GOOG1&secret=hmacsecret")
    assert isinstance(conn, GCSConnector)
    sql = conn.secret_sql()
    assert sql is not None
    assert "TYPE gcs" in sql and "SCOPE 'gs://bucket/pre'" in sql
    assert "hmacsecret" not in repr(conn)
    assert create_connector("x", "gs://bucket").secret_sql() is None  # type: ignore[attr-defined]
    with pytest.raises(ConfigError, match="does not support"):
        create_connector("x", "gs://bucket?endpoint=x")
    json_sql = conn.source_sql(ReadRequest(path="e.jsonl"))
    assert json_sql == "select * from read_json_auto('gs://bucket/pre/e.jsonl')"


def test_http_connector_keeps_query_params() -> None:
    conn = create_connector("fx", "https://example.com/data/fx.csv?sig=abc123&format=csv")
    assert isinstance(conn, HttpConnector)
    assert conn.source_sql(ReadRequest()) == (
        "select * from read_csv_auto('https://example.com/data/fx.csv?sig=abc123')"
    )
    assert "abc123" not in repr(conn)
    base = create_connector("ex", "https://example.com/exports/")
    assert base.source_sql(ReadRequest(path="o.parquet")) == (
        "select * from read_parquet('https://example.com/exports/o.parquet')"
    )
    with pytest.raises(ConfigError, match="cannot infer"):
        base.source_sql(ReadRequest())
    assert base.list_objects(None) == []  # type: ignore[arg-type]
    assert conn.list_objects(None) == ["fx.csv"]  # type: ignore[arg-type]


@pytest.fixture
def files_dir(tmp_path: Path, engine: Engine) -> Path:
    root = tmp_path / "files dir"  # a space on purpose
    (root / "orders").mkdir(parents=True)
    (root / "orders" / "a.csv").write_text("id,amount\n1,10\n2,20\n", encoding="utf-8")
    (root / "orders" / "b.csv").write_text("id,amount\n3,30\n", encoding="utf-8")
    parquet = (root / "customers.parquet").as_posix()
    engine.run(f"copy (select 1 as id, 'ann' as name) to '{parquet}' (format parquet)")
    return root


def test_file_connector_end_to_end(engine: Engine, files_dir: Path) -> None:
    url = "file:///" + files_dir.as_posix().lstrip("/")
    conn = create_connector("files", url)
    assert isinstance(conn, FileConnector)
    with engine.connection() as con:
        check = conn.test(con)
        assert check.ok, check.message
        conn.attach(con)
        assert conn.list_objects(con) == ["customers.parquet", "orders/a.csv", "orders/b.csv"]
        assert conn.list_objects(con, "orders/") == ["orders/a.csv", "orders/b.csv"]
    all_rows = engine.execute(conn.source_sql(ReadRequest(path="orders/*.csv")))
    assert all_rows.row_count == 3
    incr = engine.execute(
        conn.source_sql(ReadRequest(path="orders/*.csv", cursor=CursorFilter("id", 1)))
        + " order by id"
    )
    assert [r[0] for r in incr.rows()] == [2, 3]
    with engine.connection() as con:
        reader = conn.read(con, ReadRequest(path="customers.parquet"))
        assert reader.read_all().to_pylist() == [{"id": 1, "name": "ann"}]


def test_file_connector_missing_dir(engine: Engine, tmp_path: Path) -> None:
    conn = create_connector("gone", (tmp_path / "nope").as_uri())
    with engine.connection() as con:
        check = conn.test(con)
    assert not check.ok and "not found" in check.message
    with pytest.raises(ConfigError):
        create_connector("x", "file:///tmp?bad=1")
