from __future__ import annotations

from pathlib import Path

import pytest

from platybus.catalog import DEFAULT_SCHEMAS, DuckLakeFormat
from platybus.catalog.ducklake import postgres_url_to_dsn, sqlite_url_to_path
from platybus.config import Project, load_project
from platybus.config.runtime import resolve_runtime
from platybus.engine import Engine
from platybus.engine.introspect import list_schemas
from platybus.errors import ConfigError
from platybus.storage import LocalStore


def test_postgres_url_to_dsn() -> None:
    dsn = postgres_url_to_dsn("postgres://lake:p%40ss%20w@db:5433/meta?sslmode=require")
    assert dsn == "dbname=meta host=db port=5433 user=lake password='p@ss w' sslmode=require"


def test_postgres_catalog_password_in_secret(tmp_path: Path) -> None:
    lake = DuckLakeFormat("postgres://lake:p'w@db:5432/meta", LocalStore(tmp_path))
    statements = lake.attach_sql()
    attach = statements[-1]
    assert "p'w" not in attach and "password=" not in attach
    assert "METADATA_PARAMETERS MAP {'SECRET': 'platybus_catalog_lake'}" in attach
    assert statements[-2] == (
        """CREATE OR REPLACE SECRET "platybus_catalog_lake" (TYPE postgres, PASSWORD 'p''w')"""
    )


def test_postgres_catalog_without_password(tmp_path: Path) -> None:
    lake = DuckLakeFormat("postgres://lake@db/meta", LocalStore(tmp_path))
    assert lake.catalog_secret_sql() is None
    assert "METADATA_PARAMETERS" not in lake.attach_statement()


@pytest.mark.parametrize(
    ("url", "path"),
    [
        ("sqlite:///C:/x/cat.sqlite", "C:/x/cat.sqlite"),
        ("sqlite:////abs/cat.sqlite", "/abs/cat.sqlite"),
        ("sqlite:///rel/cat.sqlite", "rel/cat.sqlite"),
    ],
)
def test_sqlite_url_to_path(url: str, path: str) -> None:
    assert sqlite_url_to_path(url) == path


def test_unsupported_catalog(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        DuckLakeFormat("mysql://x/y", LocalStore(tmp_path))


def test_lite_runtime_defaults(project: Project) -> None:
    runtime = resolve_runtime(project)
    assert runtime.mode == "lite"
    assert runtime.storage_url.startswith("file:///")
    assert runtime.catalog_url.startswith("sqlite:///")
    assert runtime.catalog_url.endswith(".platybus/catalog.sqlite")


def test_full_runtime_requires_env(project: Project) -> None:
    with pytest.raises(ConfigError, match="PLATYBUS_STORAGE_URL"):
        resolve_runtime(project, "full")


def test_env_overrides_runtime(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATYBUS_STORAGE_URL", "s3://b/p?endpoint=http://h:1")
    monkeypatch.setenv("PLATYBUS_CATALOG_URL", "postgres://u:p@h/db")
    monkeypatch.setenv("PLATYBUS_MODE", "full")
    runtime = resolve_runtime(load_project(project_dir))
    assert (runtime.mode, runtime.storage_url) == ("full", "s3://b/p?endpoint=http://h:1")


def test_bootstrap_creates_schemas_and_meta(engine: Engine) -> None:
    names = {s.name for s in list_schemas(engine)}
    assert set(DEFAULT_SCHEMAS) <= names
    cols = engine.execute(
        "select column_name from duckdb_columns() where database_name = 'lake' "
        "and schema_name = 'platybus_meta' and table_name = 'runs' order by column_index"
    )
    assert [r[0] for r in cols.rows()][:4] == ["run_id", "pipeline", "trigger", "status"]


def test_data_lands_as_parquet_and_time_travel(engine: Engine, project: Project) -> None:
    engine.run("create table raw.t as select 1 as a")
    engine.run("insert into raw.t values (2)")
    parquet = list((project.state_dir / "data" / "lake").rglob("*.parquet"))
    assert len(parquet) == 2
    snaps = engine.snapshots("raw.t")
    assert len(snaps) == 2
    first = snaps[-1].snapshot_id
    assert engine.execute(f"select count(*) from raw.t at (version => {first})").scalar() == 1
    assert engine.execute("select count(*) from raw.t").scalar() == 2


def test_reopen_is_idempotent(project: Project) -> None:
    with Engine.open(project) as eng:
        eng.run("create table raw.keep as select 42 as v")
    with Engine.open(project) as eng:
        assert eng.execute("select v from raw.keep").scalar() == 42
