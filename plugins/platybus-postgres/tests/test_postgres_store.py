"""PostgreSQL warehouse store without a server (the server tests are integration tests:
tests/integration/stores/test_postgres_store.py)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from platybus.config import load_project
from platybus.errors import CatalogError, ConfigError
from platybus.etl.sql import storable_select
from platybus.plugins import get_plugin
from platybus.sandbox.base import SANDBOX_PASSWORD, SANDBOX_USER
from platybus.sandbox.builtin import POSTGRES_PORT, POSTGRES_SOURCE_DB
from platybus.stores import (
    StoreCapabilities,
    TableWriter,
    TypeMapper,
    create_store,
    manage,
    store_spec,
)
from platybus_postgres.connector import explain_error, pg_target
from platybus_postgres.store import SYSTEM_SCHEMAS, PostgresSettings, PostgresStore, secret_name
from platybus_postgres.types import storable_type

PASSWORD = "Pg-s3cret'word"


def make_store(**settings: object) -> PostgresStore:
    values: dict[str, object] = {
        "host": "db.internal",
        "database": "dwh",
        "user": "builder",
        "password": PASSWORD,
        **settings,
    }
    return PostgresStore("wh", PostgresSettings.model_validate(values))


def test_store_type_is_registered_with_its_sandbox_preset() -> None:
    spec = store_spec("postgres")
    assert spec.category == "warehouse"
    assert spec.capabilities == StoreCapabilities(
        replace_table=True, views=False, merge=True, snapshots=False
    )
    assert spec.transforms == ("sql", "dbt")
    assert spec.sandbox is not None and spec.sandbox.services == ("postgres",)
    # one database per project, created on first use
    assert spec.sandbox.settings_for("jaffle-shop") == {
        "host": "127.0.0.1",
        "port": POSTGRES_PORT,
        "database": "wh_jaffle_shop",
        "user": SANDBOX_USER,
        "password": SANDBOX_PASSWORD,
        "create_database": True,
    }
    assert spec.sandbox.settings_for("other")["database"] == "wh_other"
    PostgresSettings.model_validate(spec.sandbox.settings_for("p"))  # a valid configuration
    (connector,) = get_plugin("postgres", "connector").connectors
    assert connector.sandbox is not None
    # the sample source is shared on purpose: it is read-only
    assert connector.sandbox.settings_for("p")["database"] == POSTGRES_SOURCE_DB


def test_ensure_database_statements() -> None:
    """``create_database`` creates the database through the maintenance database, outside a
    transaction (the server side is tested in tests/integration/sandbox)."""
    store = make_store(database='new"db', create_database=True)
    statements: list[str] = []

    class Recorder:
        def execute(self, sql: str) -> Recorder:
            statements.append(sql)
            return self

        def fetchall(self) -> list[tuple[int]]:
            return []

    assert store.ensure_database(Recorder()) is True  # type: ignore[arg-type]
    secret, attach, probe, create, detach, drop = statements
    assert "DATABASE 'postgres'" in secret and '"platybus_admin_wh"' in secret
    assert attach.startswith("ATTACH 'connect_timeout=10'") and PASSWORD not in attach
    assert probe.endswith("'select 1 from pg_database where datname = ''new\"db''')")
    assert create == (
        "CALL postgres_execute('platybus_admin_wh', 'CREATE DATABASE \"new\"\"db\"', "
        "use_transaction := false)"
    )
    assert detach.startswith("DETACH") and drop.startswith("DROP SECRET")


def test_attach_sql_keeps_the_password_in_a_secret() -> None:
    store = make_store(sslmode="require")
    install, load, secret, attach = store.attach_sql()
    assert (install, load) == ("INSTALL postgres", "LOAD postgres")
    assert secret.startswith(f'CREATE OR REPLACE SECRET "{secret_name("wh")}" (TYPE postgres')
    assert "PASSWORD 'Pg-s3cret''word'" in secret  # quoted as a SQL literal
    assert "HOST 'db.internal'" in secret and "PORT 5432" in secret
    # the ATTACH path is visible in duckdb_databases(): no credentials in it
    assert PASSWORD not in attach and "builder" not in attach
    assert attach == (
        "ATTACH IF NOT EXISTS 'connect_timeout=10 sslmode=require' AS \"wh\" "
        f'(TYPE postgres, SECRET "{secret_name("wh")}")'
    )
    assert "PERSISTENT" not in secret  # an in-memory secret, never written to disk


def test_describe_and_secrets() -> None:
    store = make_store()
    assert store.describe() == {
        "catalog": "postgres",
        "location": "postgres://db.internal:5432/dwh",
        "user": "builder",
    }
    assert PASSWORD not in repr(store.describe())
    assert store.secrets() == [PASSWORD]
    assert make_store(password=None).secrets() == []
    assert make_store(host="::1").location == "postgres://[::1]:5432/dwh"
    assert store.hidden_schemas == SYSTEM_SCHEMAS
    assert {"information_schema", "pg_catalog", "pg_toast"} == SYSTEM_SCHEMAS


def test_settings_validation() -> None:
    with pytest.raises(ValueError, match="database"):
        PostgresSettings.model_validate({"host": "h"})
    with pytest.raises(ValueError, match="sslmode"):
        PostgresSettings.model_validate({"host": "h", "database": "d", "sslmode": "sometimes"})
    with pytest.raises(ValueError, match="port"):
        PostgresSettings.model_validate({"host": "h", "database": "d", "port": 70000})
    assert PostgresSettings.model_validate({"host": "h", "database": "d"}).port == 5432


def test_attach_failure_is_a_redacted_catalog_error() -> None:
    # Nothing listens on port 1: the attach fails fast with the driver's message.
    store = make_store(host="127.0.0.1", port=1, connect_timeout=2)
    con = duckdb.connect()
    try:
        with pytest.raises(CatalogError, match="cannot attach PostgreSQL store 'wh'") as err:
            store.attach(con)
    finally:
        con.close()
    assert PASSWORD not in err.value.message
    assert "postgres://127.0.0.1:1/dwh" in err.value.message
    # Regression: the driver's text named only the libpq options of the ATTACH path.
    assert "Unable to connect to Postgres at 127.0.0.1:1/dwh" in err.value.message
    assert '"connect_timeout=' not in err.value.message


@pytest.mark.parametrize(
    ("message", "explained"),
    [
        (
            'IO Error: Unable to connect to Postgres at "connect_timeout=10": timeout expired',
            "IO Error: Unable to connect to Postgres at db.internal:5432/dwh: timeout expired",
        ),
        (
            'IO Error: Unable to connect to Postgres at "connect_timeout=10 sslmode=require '
            "sslrootcert='C:/a b/ca.pem'\": could not translate host name",
            "IO Error: Unable to connect to Postgres at db.internal:5432/dwh: "
            "could not translate host name",
        ),
        ("Catalog Error: Table x does not exist", "Catalog Error: Table x does not exist"),
    ],
)
def test_explain_error_names_the_server(message: str, explained: str) -> None:
    assert explain_error(message, pg_target("db.internal", None, "dwh")) == explained
    assert pg_target("::1", 6543, "d") == "[::1]:6543/d"


def test_add_store_moves_the_password_to_dotenv(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "platybus.yml").write_text("name: demo\n", encoding="utf-8")
    project = load_project(root)
    manage.add_store(
        project, "wh", "postgres", {"host": "db", "database": "dwh", "password": PASSWORD}
    )
    text = (root / "stores.yml").read_text(encoding="utf-8")
    assert PASSWORD not in text and "${WH_PASSWORD}" in text
    reloaded = load_project(root)
    backend = create_store(reloaded, "wh")
    assert isinstance(backend, PostgresStore) and backend.settings.password == PASSWORD
    with pytest.raises(ConfigError, match=r"store bad: invalid configuration"):
        manage.add_store(reloaded, "bad", "postgres", {"host": "db"})


@pytest.mark.parametrize(
    ("duckdb_type", "stored"),
    [
        ("HUGEINT", "DECIMAL(38,0)"),
        ("UHUGEINT", "DECIMAL(38,0)"),
        ("HUGEINT[]", "DECIMAL(38,0)[]"),
        ("ENUM('a', 'b')", "VARCHAR"),
        ("ENUM('it''s', 'b')[]", "VARCHAR[]"),
        ("STRUCT(a INTEGER, b VARCHAR)", "JSON"),
        ("STRUCT(a INTEGER)[]", "JSON"),
        ("MAP(VARCHAR, INTEGER)", "JSON"),
        ("UNION(n INTEGER, s VARCHAR)", "JSON"),
        ("INTEGER[][]", "JSON"),
        ("INTEGER[3]", "INTEGER[]"),
        # unchanged: the extension maps these itself
        ("BIGINT", "BIGINT"),
        ("DECIMAL(18,3)", "DECIMAL(18,3)"),
        ("VARCHAR[]", "VARCHAR[]"),
        ("TIMESTAMP WITH TIME ZONE", "TIMESTAMP WITH TIME ZONE"),
        ("JSON", "JSON"),
    ],
)
def test_storable_type(duckdb_type: str, stored: str) -> None:
    assert storable_type(duckdb_type) == stored


def test_store_casts_columns_postgres_cannot_hold() -> None:
    store = make_store()
    assert isinstance(store, TypeMapper)
    assert not isinstance(store, TableWriter)  # CREATE OR REPLACE TABLE stays atomic
    con = duckdb.connect()
    con.execute("CREATE TYPE mood AS ENUM ('ok', 'meh')")
    sql = (
        "SELECT sum(x) AS total, 'ok'::mood AS mood, {'a': 1} AS s, MAP {'k': 1} AS m, "
        "42 AS n FROM (SELECT 1::BIGINT AS x)"
    )
    cast = storable_select(con, store, sql)
    described = con.execute(f"DESCRIBE {cast}").fetchall()
    assert [(r[0], r[1]) for r in described] == [
        ("total", "DECIMAL(38,0)"),
        ("mood", "VARCHAR"),
        ("s", "JSON"),
        ("m", "JSON"),
        ("n", "INTEGER"),
    ]
    assert con.execute(f"SELECT s, m FROM ({cast})").fetchone() == ('{"a":1}', '{"k":1}')
