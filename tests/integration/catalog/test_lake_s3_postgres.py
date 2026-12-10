"""The lake itself in full-mode shape: SeaweedFS (S3) data path + Postgres catalog."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from platybus.config import load_project
from platybus.engine import Engine
from platybus.errors import NotFoundError
from platybus.storage import S3Store, parse_s3_url
from tests.integration.conftest import PG_PASSWORD, DbServer, S3Server

pytestmark = pytest.mark.integration


def test_s3_store_roundtrip(s3_server: S3Server) -> None:
    prefix = f"roundtrip-{uuid.uuid4().hex[:8]}"
    store = S3Store(parse_s3_url(s3_server.url(prefix), {}))
    store.ensure()
    store.put("a/b.txt", b"hello")
    store.put("a/c.bin", bytes(range(256)))
    assert store.get("a/b.txt") == b"hello"
    assert store.exists("a/c.bin")
    assert not store.exists("a/missing")
    assert sorted(o.key for o in store.list("a/")) == ["a/b.txt", "a/c.bin"]
    store.delete("a/b.txt")
    with pytest.raises(NotFoundError):
        store.get("a/b.txt")
    assert store.location("lake/") == f"s3://{s3_server.bucket}/{prefix}/lake/"


def test_ducklake_postgres_catalog_on_s3(
    s3_server: S3Server,
    postgres_server: DbServer,
    project_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prefix = f"lake-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("PLATYBUS_MODE", "full")
    monkeypatch.setenv("PLATYBUS_STORAGE_URL", s3_server.url(prefix))
    monkeypatch.setenv("PLATYBUS_CATALOG_URL", postgres_server.url("postgres", db="lake"))
    project = load_project(project_dir)

    with Engine.open(project) as engine:
        assert engine.primary.describe()["catalog"] == "postgres"
        # regression: the catalog password was readable from the ATTACH path
        paths = engine.execute("select string_agg(coalesce(path, ''), ' ') from duckdb_databases()")
        assert PG_PASSWORD not in str(paths.scalar())
        engine.run("create table raw.events as select range as id from range(3)")
        engine.run("insert into raw.events values (100)")
        snaps = engine.snapshots("raw.events")
        assert len(snaps) == 2
        first = snaps[-1].snapshot_id
        assert engine.execute("select count(*) from raw.events").scalar() == 4
        old = engine.execute(f"select count(*) from raw.events at (version => {first})")
        assert old.scalar() == 3

    store = S3Store(parse_s3_url(s3_server.url(prefix), {}))
    parquet = [o.key for o in store.list("lake/") if o.key.endswith(".parquet")]
    assert len(parquet) == 2

    # a second process sees the same lake (catalog in Postgres, data in S3)
    with Engine.open(load_project(project_dir)) as engine:
        assert engine.execute("select max(id) from raw.events").scalar() == 100
