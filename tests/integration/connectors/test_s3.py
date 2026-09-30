from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.connectors import CursorFilter, ReadRequest, create_connector
from platybus.engine import Engine
from platybus.storage import S3Store, parse_s3_url
from tests.integration.conftest import S3Server

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def seeded(s3_server: S3Server) -> Iterator[S3Server]:
    store = S3Store(parse_s3_url(s3_server.url("partner"), {}))
    buf = io.BytesIO()
    pq.write_table(pa.table({"id": [1, 2, 3], "amount": [1.0, 2.0, 3.0]}), buf)
    store.put("exports/orders/part-0.parquet", buf.getvalue())
    store.put("exports/rates.csv", b"ccy,rate\nEUR,1.1\nGBP,1.3\n")
    store.put("exports/events.jsonl", b'{"e": "a"}\n{"e": "b"}\n')
    yield s3_server


def test_s3_check_list_and_read(engine: Engine, seeded: S3Server) -> None:
    conn = create_connector("partner", seeded.url("partner/exports"))
    bad = create_connector("partner_bad", seeded.url("partner", secret="wrong-secret"))
    with engine.connection() as con:
        ok = conn.test(con)
        failed = bad.test(con)
    assert ok.ok, ok.message
    assert not failed.ok
    assert "wrong-secret" not in failed.message

    engine.attach_connector(conn)
    with engine.connection() as con:
        assert conn.list_objects(con) == ["events.jsonl", "orders/part-0.parquet", "rates.csv"]
        assert conn.list_objects(con, "orders/") == ["orders/part-0.parquet"]
    parquet = engine.execute(
        conn.source_sql(ReadRequest(path="orders/*.parquet", cursor=CursorFilter("id", 1)))
    )
    assert parquet.row_count == 2
    assert engine.execute(conn.source_sql(ReadRequest(path="rates.csv"))).row_count == 2
    assert engine.execute(conn.source_sql(ReadRequest(path="events.jsonl"))).row_count == 2


def test_s3_one_line_and_platybus_sql(
    seeded: S3Server, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PB_TEST_S3_SECRET", seeded.secret)
    url = seeded.url("partner/exports", secret="${PB_TEST_S3_SECRET}")
    runner = CliRunner()
    added = runner.invoke(app, ["connect", "add", "partner", url])
    assert added.exit_code == 0, added.output
    assert "OK" in added.output
    location = f"s3://{seeded.bucket}/partner/exports/orders/*.parquet"
    result = runner.invoke(app, ["sql", f"select sum(amount) from read_parquet('{location}')"])
    assert result.exit_code == 0, result.output
    assert "6.0" in result.output
