from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from platybus.config import Project, load_project
from platybus.config.stores import StoreConfig, StoresFile, dump_stores
from platybus.engine import Engine
from platybus.engine.introspect import list_schemas, list_tables
from platybus.errors import (
    AlreadyExistsError,
    CatalogError,
    ConfigError,
    InvalidRequestError,
    NotFoundError,
)
from platybus.etl import run_pipeline
from platybus.etl.sql import create_table_as, create_view, insert_into, storable_select, upsert
from platybus.stores import (
    BaseStore,
    StoreCapabilities,
    StoreContext,
    StoreSpec,
    TableWriter,
    TypeMapper,
    create_store,
    manage,
    register_store,
    sandbox_key,
    store_spec,
    store_specs,
)
from platybus.stores.builtin import DuckDBStore, DuckLakeStore
from platybus.stores.registry import _REGISTRY


class LimitedStore(DuckDBStore):
    """A DuckDB file that pretends to lack REPLACE, views and MERGE (like Iceberg)."""

    type = "limited"
    capabilities = StoreCapabilities(replace_table=False, views=False, merge=False)
    hidden_schemas = frozenset({"internal_stuff"})


def _limited(context: StoreContext) -> BaseStore:
    return LimitedStore(context.name, context.state_dir / "limited.duckdb")


@pytest.fixture
def limited_type() -> Iterator[None]:
    register_store(
        StoreSpec(
            key="limited",
            title="Limited",
            category="lakehouse",
            factory=_limited,
            capabilities=LimitedStore.capabilities,
            zero_config=True,
            transforms=("sql",),
        )
    )
    yield
    _REGISTRY.pop("limited", None)


def write_stores(root: Path, default: str, **stores: dict[str, object]) -> Project:
    configs = {name: StoreConfig.model_validate(cfg) for name, cfg in stores.items()}
    dump_stores(root / "stores.yml", StoresFile(default=default, stores=configs))
    return load_project(root)


# ---------------------------------------------------------------------- config
def test_implicit_default_store(project: Project) -> None:
    assert list(project.stores) == ["lake"]
    assert project.stores["lake"].type == "ducklake"
    assert project.default_store == "lake"


def test_stores_file_roundtrip(project_dir: Path) -> None:
    project = write_stores(
        project_dir,
        "wh",
        lake={"type": "ducklake"},
        wh={"type": "duckdb", "path": "data/wh.duckdb"},
    )
    assert project.default_store == "wh"
    assert project.stores["wh"].settings == {"path": "data/wh.duckdb"}
    text = (project_dir / "stores.yml").read_text(encoding="utf-8")
    assert text.startswith("# Stores of this project")


def test_stores_file_validation(project_dir: Path) -> None:
    (project_dir / "stores.yml").write_text(
        "default: nope\nstores:\n  lake: {type: ducklake}\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="default store 'nope' is not defined"):
        load_project(project_dir)
    (project_dir / "stores.yml").write_text("stores:\n  memory: {type: duckdb}\n", "utf-8")
    with pytest.raises(ConfigError, match="reserved store name"):
        load_project(project_dir)


def test_builtin_store_types() -> None:
    keys = [s.key for s in store_specs()]
    assert keys[:2] == ["ducklake", "duckdb"]
    assert store_spec("duckdb").category == "warehouse"
    assert store_spec("ducklake").capabilities.snapshots is True
    with pytest.raises(NotFoundError, match="unknown store type 'oracle'"):
        store_spec("oracle")


def test_sandbox_key() -> None:
    assert sandbox_key("shop") == "shop"
    assert sandbox_key("jaffle-shop") == "jaffle_shop"
    # lossy or long names get a hash: distinct names, distinct keys
    assert sandbox_key("My Shop") != sandbox_key("my shop")
    assert sandbox_key("My Shop").startswith("my_shop_")
    long = sandbox_key("x" * 80)
    assert len(long) <= 40 and long != sandbox_key("x" * 81)
    assert sandbox_key("--").startswith("project_")


def test_ducklake_sandbox_preset_is_per_project(project_dir: Path) -> None:
    """Regression: every project on the sandbox DuckLake preset shared one lake."""
    preset = store_spec("ducklake").sandbox
    assert preset is not None
    one, two = preset.settings_for("shop"), preset.settings_for("jaffle-shop")
    assert one["storage"].startswith("s3://platybus/ducklake/shop/?endpoint=")
    assert two["storage"].startswith("s3://platybus/ducklake/jaffle_shop/?endpoint=")
    assert one["catalog"] == two["catalog"]  # one catalog database ...
    assert (one["metadata_schema"], two["metadata_schema"]) == ("lake_shop", "lake_jaffle_shop")
    assert "{project}" not in repr(one)

    project = write_stores(project_dir, "lake", lake={"type": "ducklake", **one})
    backend = create_store(project, "lake")
    assert isinstance(backend, DuckLakeStore)
    attach = backend.attach_sql()[-1]
    assert "METADATA_SCHEMA 'lake_shop'" in attach
    assert "DATA_PATH 's3://platybus/ducklake/shop/" in attach
    assert backend.describe()["metadata_schema"] == "lake_shop"


def test_metadata_schema_needs_a_postgres_catalog(project_dir: Path) -> None:
    project = write_stores(
        project_dir, "lake", lake={"type": "ducklake", "metadata_schema": "lake_x"}
    )
    with pytest.raises(ConfigError, match="postgres"):
        create_store(project, "lake")
    bad = write_stores(project_dir, "lake", lake={"type": "ducklake", "metadata_schema": "x;y"})
    with pytest.raises(ConfigError):
        create_store(bad, "lake")


def test_create_store_validates_settings(project_dir: Path) -> None:
    project = write_stores(project_dir, "wh", wh={"type": "duckdb", "pth": "x"})
    with pytest.raises(ConfigError, match=r"stores\.yml: wh"):
        create_store(project, "wh")
    with pytest.raises(NotFoundError):
        create_store(project, "missing")


def test_store_settings_resolve_env_lazily(project_dir: Path) -> None:
    project = write_stores(
        project_dir,
        "lake",
        lake={"type": "ducklake"},
        wh={"type": "duckdb", "path": "${WH_PATH}"},
    )
    # the missing variable only breaks the store that uses it
    with Engine.open(project) as engine:
        assert list(engine.stores) == ["lake"]
        assert "WH_PATH" in engine.store_errors["wh"]
        assert engine.execute("select 1").scalar() == 1


# ---------------------------------------------------------------------- engine
def test_duckdb_store_as_primary(project_dir: Path) -> None:
    project = write_stores(project_dir, "wh", wh={"type": "duckdb"})
    with Engine.open(project) as engine:
        assert engine.lake == "wh" and engine.primary.type == "duckdb"
        # service tables live in the private state store, not in the warehouse
        assert engine.meta_catalog == "platybus_system"
        engine.run("create table raw.t as select 1 as a")
        assert engine.execute("select a from raw.t").scalar() == 1
        assert {s.name for s in list_schemas(engine)} >= {"raw", "staging", "marts"}
        assert "platybus_meta" not in {s.name for s in list_schemas(engine)}
        assert engine.snapshots() == []
    assert (project_dir / ".platybus" / "stores" / "wh.duckdb").is_file()
    assert (project_dir / ".platybus" / "system" / "catalog.sqlite").is_file()


def test_two_stores_federated_query(project_dir: Path) -> None:
    project = write_stores(project_dir, "lake", lake={"type": "ducklake"}, wh={"type": "duckdb"})
    with Engine.open(project) as engine:
        assert engine.meta_catalog == "lake"
        engine.run("create table raw.a as select 1 as id")
        engine.run("create schema if not exists wh.dim")
        engine.run("create table wh.dim.b as select 1 as id, 'x' as label")
        joined = engine.execute("select label from raw.a join wh.dim.b using (id)")
        assert joined.scalar() == "x"
        assert [t.qualified for t in list_tables(engine, store="wh")] == ["dim.b"]
        with pytest.raises(NotFoundError):
            list_tables(engine, store="nope")


def test_attach_and_detach_store_at_runtime(project_dir: Path, project: Project) -> None:
    with Engine.open(project) as engine:
        extra = DuckDBStore("extra", project_dir / ".platybus" / "extra.duckdb")
        engine.attach_store(extra)
        engine.run("create table extra.main.t as select 7 as v")
        assert engine.execute("select v from extra.main.t").scalar() == 7
        with pytest.raises(AlreadyExistsError):
            engine.attach_store(extra)
        engine.detach_store("extra")
        assert "extra" not in engine.stores
        with pytest.raises(InvalidRequestError, match="primary store"):
            engine.detach_store("lake")


def test_primary_store_failure_is_fatal(project_dir: Path) -> None:
    (project_dir / "blocked").write_text("not a directory", encoding="utf-8")
    project = write_stores(
        project_dir, "wh", wh={"type": "duckdb", "path": "blocked/sub/wh.duckdb"}
    )
    with pytest.raises(CatalogError, match="cannot attach store 'wh'"):
        Engine.open(project)


# ---------------------------------------------------------------------- capabilities
def test_fallbacks_for_limited_store(tmp_path: Path) -> None:
    store = LimitedStore("lim", tmp_path / "lim.duckdb")
    con = duckdb.connect()
    store.attach(con)
    con.execute("create schema lim.s")
    create_table_as(con, store, "s", "t", "select 1 as id, 'a' as v")
    create_table_as(con, store, "s", "t", "select 1 as id, 'b' as v union all select 2, 'c'")
    assert con.execute("select count(*) from lim.s.t").fetchone() == (2,)
    assert create_view(con, store, "s", "v", "select 1") is False
    upsert(con, store, "s", "t", "select 2 as id, 'z' as v union all select 3, 'n'", ["id"])
    rows = con.execute("select id, v from lim.s.t order by id").fetchall()
    assert rows == [(1, "b"), (2, "z"), (3, "n")]
    con.close()


class WritingStore(LimitedStore):
    """A store with its own table writer (like Iceberg's cast-and-swap)."""

    def __init__(self, name: str, path: Path) -> None:
        super().__init__(name, path)
        self.calls: list[tuple[str, str]] = []

    def create_table_as(
        self, con: duckdb.DuckDBPyConnection, schema: str, name: str, select_sql: str
    ) -> None:
        self.calls.append((f"{schema}.{name}", select_sql))
        con.execute(f'CREATE OR REPLACE TABLE "{self.name}"."{schema}"."{name}" AS {select_sql}')


def test_create_table_as_delegates_to_a_table_writer(tmp_path: Path) -> None:
    store = WritingStore("lim", tmp_path / "lim.duckdb")
    assert isinstance(store, TableWriter)
    assert not isinstance(LimitedStore("x", tmp_path / "x.duckdb"), TableWriter)
    con = duckdb.connect()
    store.attach(con)
    con.execute("create schema lim.s")
    create_table_as(con, store, "s", "t", "select 1 as id")
    create_table_as(con, store, "s", "t", "select 2 as id")
    assert store.calls == [("s.t", "select 1 as id"), ("s.t", "select 2 as id")]
    assert con.execute("select id from lim.s.t").fetchall() == [(2,)]
    con.close()


class MappingStore(LimitedStore):
    """A store that cannot hold HUGEINT (like Postgres) and maps it to DECIMAL(38,0)."""

    def storable_type(self, duckdb_type: str) -> str:
        return "DECIMAL(38,0)" if duckdb_type == "HUGEINT" else duckdb_type


def test_type_mapper_casts_columns_on_every_write(tmp_path: Path) -> None:
    store = MappingStore("lim", tmp_path / "lim.duckdb")
    assert isinstance(store, TypeMapper)
    assert not isinstance(LimitedStore("x", tmp_path / "x.duckdb"), TypeMapper)
    con = duckdb.connect()
    store.attach(con)
    con.execute("create schema lim.s")
    total = "select 1 as id, sum(v) as total from (select 7::bigint as v)"
    assert storable_select(con, LimitedStore("x", tmp_path / "x.duckdb"), total) == total
    assert storable_select(con, store, "select 'no hugeint' as v") == "select 'no hugeint' as v"
    assert 'CAST("total" AS DECIMAL(38,0)) AS "total"' in storable_select(con, store, total)
    # an unparsable query is passed through: the statement itself reports the error
    assert storable_select(con, store, "select nope") == "select nope"

    create_table_as(con, store, "s", "t", total)
    types = "select column_name, data_type from duckdb_columns() where table_name = 't'"
    assert con.execute(types).fetchall() == [("id", "INTEGER"), ("total", "DECIMAL(38,0)")]
    insert_into(con, store, "s", "t", "select 9::hugeint as total, 2 as id")
    upsert(con, store, "s", "t", "select 2 as id, 10::hugeint as total", ["id"])
    rows = con.execute("select id, total from lim.s.t order by id").fetchall()
    assert rows == [(1, 7), (2, 10)]
    con.close()


def test_upsert_fallback_rolls_back_on_error(tmp_path: Path) -> None:
    store = LimitedStore("lim", tmp_path / "lim.duckdb")
    con = duckdb.connect()
    store.attach(con)
    con.execute("create schema lim.s; create table lim.s.t as select 1 as id, 'a' as v")
    with pytest.raises(duckdb.Error):
        # the INSERT fails (unknown column) after the DELETE succeeded
        upsert(con, store, "s", "t", "select 1 as id, 'x' as nope", ["id"])
    assert con.execute("select v from lim.s.t").fetchone() == ("a",)
    con.close()


def test_demo_pipeline_on_limited_store(
    project_dir: Path, limited_type: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default template runs on a store without REPLACE, views and MERGE."""
    project = write_stores(project_dir, "lim", lim={"type": "limited"})
    with Engine.open(project) as engine:
        first = run_pipeline(engine, project, "demo")
        assert first.status == "success", first.error
        steps = {s.name: s for s in first.steps}
        # the view model was materialized as a table and says so
        assert "no views" in (steps["staging.stg_orders"].message or "")
        assert steps["staging.stg_orders"].rows == 9
        again = run_pipeline(engine, project, "demo")
        assert again.status == "success", again.error
        assert engine.execute("select count(*) from marts.sales_daily").scalar() == 5
        kinds = {t.qualified: t.kind for t in list_tables(engine)}
        assert kinds["staging.stg_orders"] == "table"
        # run history went to the private state store
        assert (
            engine.execute("select count(*) from platybus_system.platybus_meta.runs").scalar() == 2
        )


def test_hidden_schemas_are_not_listed(project_dir: Path, limited_type: None) -> None:
    project = write_stores(project_dir, "lim", lim={"type": "limited"})
    with Engine.open(project) as engine:
        engine.run("create schema internal_stuff; create table internal_stuff.t as select 1 a")
        assert "internal_stuff" not in {s.name for s in list_schemas(engine)}
        assert all(t.schema != "internal_stuff" for t in list_tables(engine))


# ---------------------------------------------------------------------- management
def test_add_store_moves_secrets_to_dotenv(project_dir: Path, project: Project) -> None:
    def factory(context: StoreContext) -> BaseStore:
        return DuckDBStore(context.name, context.state_dir / "s.duckdb")

    from pydantic import BaseModel

    class Settings(BaseModel):
        host: str
        password: str | None = None

    register_store(
        StoreSpec(
            key="secretive",
            title="Secretive",
            category="warehouse",
            factory=factory,
            settings_model=Settings,
        )
    )
    try:
        manage.add_store(project, "wh", "secretive", {"host": "db", "password": "hunter2"})
        text = (project_dir / "stores.yml").read_text(encoding="utf-8")
        assert "hunter2" not in text and "${WH_PASSWORD}" in text
        assert "WH_PASSWORD=hunter2" in (project_dir / ".env").read_text(encoding="utf-8")
        reloaded = load_project(project_dir)
        # the implicit default store was written out next to the new one
        assert list(reloaded.stores) == ["lake", "wh"] and reloaded.default_store == "lake"
        with Engine.open(reloaded) as engine:
            info = {i.name: i for i in manage.store_infos(reloaded, engine)}
            assert info["wh"].settings == {"host": "db", "password": "***"}
            assert info["lake"].primary and info["wh"].status == "ready"
            assert manage.check_store(engine, "wh").ok
        with pytest.raises(AlreadyExistsError):
            manage.add_store(reloaded, "wh", "secretive", {"host": "x"})
        with pytest.raises(ConfigError, match="store bad"):
            manage.add_store(reloaded, "bad", "secretive", {})
    finally:
        _REGISTRY.pop("secretive", None)


def test_add_store_name_rules(project: Project) -> None:
    with pytest.raises(InvalidRequestError, match="invalid store name"):
        manage.add_store(project, "Bad-Name", "duckdb")
    with pytest.raises(InvalidRequestError, match="reserved"):
        manage.add_store(project, "memory", "duckdb")
    with pytest.raises(NotFoundError, match="unknown store type"):
        manage.add_store(project, "x", "oracle")


def test_remove_and_default_store(project_dir: Path, project: Project) -> None:
    manage.add_store(project, "wh", "duckdb")
    project = load_project(project_dir)
    with pytest.raises(InvalidRequestError, match="primary store"):
        manage.remove_store(project, "lake")
    manage.set_default_store(project, "wh")
    project = load_project(project_dir)
    assert project.default_store == "wh"
    manage.remove_store(project, "lake")
    assert list(load_project(project_dir).stores) == ["wh"]
    with pytest.raises(NotFoundError):
        manage.remove_store(load_project(project_dir), "lake")


def test_masked_settings() -> None:
    assert manage.masked_settings(
        {"url": "postgres://u:pw@h/db", "token": "abc", "port": 5432, "secret": ""}
    ) == {"url": "postgres://u:***@h/db", "token": "***", "port": 5432, "secret": ""}


def test_attach_sql_lets_another_process_attach_the_store(project_dir: Path) -> None:
    """The dbt worker replays these statements in its own DuckDB process."""
    project = write_stores(project_dir, "lake", lake={"type": "ducklake"}, wh={"type": "duckdb"})
    with Engine.open(project) as engine:
        engine.run("create table raw.t as select 5 as v")
        statements = engine.stores["lake"].attach_sql()
    assert statements[-1].startswith("ATTACH IF NOT EXISTS 'ducklake:sqlite:")
    con = duckdb.connect()
    for statement in statements:
        con.execute(statement)
    assert con.execute("select v from lake.raw.t").fetchone() == (5,)
    con.close()
    wh = create_store(project, "wh")
    assert wh.attach_sql()[0].startswith("ATTACH IF NOT EXISTS '")


def test_secret_setting_names() -> None:
    for key in ("password", "s3_secret_access_key", "TOKEN", "client_secret", "api_key"):
        assert manage.is_secret_key(key), key
    for key in ("host", "access_key_id", "warehouse", "uri", "unique_key_column"):
        assert not manage.is_secret_key(key), key


def test_snapshot_version_is_exact(engine: Engine) -> None:
    engine.run("create table raw.s as select 1 as a")
    snapshot = engine.snapshots("raw.s")[0]
    assert snapshot.version == str(snapshot.snapshot_id)
