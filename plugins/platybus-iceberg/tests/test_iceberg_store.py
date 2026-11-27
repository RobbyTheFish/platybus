"""IcebergStore without a catalog: settings, generated SQL, facts, errors, snapshots."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, ClassVar

import duckdb
import pytest
from pydantic import ValidationError

import platybus_iceberg.store as store_module
from platybus.errors import CatalogError
from platybus.stores.base import StoreBackend, TableWriter
from platybus.stores.manage import is_secret_key
from platybus_iceberg import IcebergSettings, IcebergStore, plugin
from platybus_iceberg.store import CAPABILITIES

SANDBOX = {
    "uri": "http://127.0.0.1:18181",
    "warehouse": "s3://platybus/iceberg/",
    "s3_endpoint": "http://127.0.0.1:18333",
    "s3_access_key_id": "platybus",
    "s3_secret_access_key": "s3-very-secret",
}


def make(**settings: Any) -> IcebergStore:
    return IcebergStore("ice", IcebergSettings.model_validate(settings))


# ---------------------------------------------------------------------- settings
def test_minimal_settings() -> None:
    settings = IcebergSettings(uri="https://catalog.example.com/api")
    assert settings.auth == "none"
    assert settings.warehouse == ""
    assert not settings.has_s3
    assert settings.delegation == "vended_credentials"


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({}, "uri"),
        ({"uri": "http://a b"}, "whitespace"),
        ({"uri": "http://x", "token": "t", "client_id": "c", "client_secret": "s"}, "either"),
        ({"uri": "http://x", "client_id": "c"}, "together"),
        ({"uri": "http://x", "scope": "PRINCIPAL_ROLE:ALL"}, "need client_id"),
        ({"uri": "http://x", "sigv4": True, "token": "t"}, "sigv4"),
        ({"uri": "http://x", "s3_access_key_id": "k"}, "together"),
        ({"uri": "http://x", "s3_session_token": "t"}, "session_token"),
        ({"uri": "http://x", "s3_scope": "bucket/x"}, "s3://"),
        ({"uri": "http://x", "s3_url_style": "virtual"}, "s3_url_style"),
        ({"uri": "http://x", "endpoint": "http://y"}, "extra"),
    ],
)
def test_invalid_settings(settings: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        IcebergSettings.model_validate(settings)


def test_auth_modes() -> None:
    assert IcebergSettings(uri="http://x", token="t").auth == "token"
    oauth = IcebergSettings(uri="http://x", client_id="c", client_secret="s", scope="all")
    assert oauth.auth == "oauth2"
    assert IcebergSettings(uri="http://x", sigv4=True).auth == "sigv4"


def test_secret_settings_go_to_env() -> None:
    """Settings holding secrets are moved to .env by the store manager (by name)."""
    secret = {"token", "client_secret", "s3_secret_access_key", "s3_session_token"}
    for name in IcebergSettings.model_fields:
        assert is_secret_key(name) is (name in secret), name


def test_settings_schema_has_descriptions() -> None:
    schema = IcebergSettings.model_json_schema()
    assert schema["required"] == ["uri"]
    assert schema["additionalProperties"] is False
    for name, prop in schema["properties"].items():
        assert prop.get("description"), name


# ---------------------------------------------------------------------- SQL
def test_attach_sql_for_the_sandbox() -> None:
    sql = make(**SANDBOX).attach_sql()
    assert sql[:4] == ["INSTALL iceberg", "INSTALL httpfs", "LOAD iceberg", "LOAD httpfs"]
    secret, attach = sql[4:]
    assert secret.startswith('CREATE OR REPLACE SECRET "platybus_store_ice" (TYPE s3, ')
    for option in (
        "REGION 'us-east-1'",
        "KEY_ID 'platybus'",
        "SECRET 's3-very-secret'",
        "ENDPOINT '127.0.0.1:18333'",
        "USE_SSL false",
        "URL_STYLE 'path'",
        "SCOPE 's3://platybus/'",
    ):
        assert option in secret, option
    assert attach == (
        "ATTACH IF NOT EXISTS 's3://platybus/iceberg/' AS \"ice\" (TYPE iceberg, "
        "ENDPOINT 'http://127.0.0.1:18181', AUTHORIZATION_TYPE 'none', "
        "ACCESS_DELEGATION_MODE 'none', PURGE_REQUESTED true, READ_ONLY false)"
    )


def test_attach_sql_vended_credentials_has_no_secret() -> None:
    sql = make(uri="https://cat.example.com/api/catalog/", warehouse="prod").attach_sql()
    assert not any(s.startswith("CREATE") for s in sql)
    attach = sql[-1]
    assert "ENDPOINT 'https://cat.example.com/api/catalog'" in attach
    assert "ACCESS_DELEGATION_MODE 'vended_credentials'" in attach


def test_attach_sql_auth_options() -> None:
    token = make(uri="http://x", token="tok-123").attach_statement()
    assert "AUTHORIZATION_TYPE 'oauth2', TOKEN 'tok-123'" in token
    oauth = make(
        uri="http://x",
        client_id="cid",
        client_secret="csecret",
        oauth2_server_uri="https://idp/token",
        scope="PRINCIPAL_ROLE:ALL",
    ).attach_statement()
    for option in (
        "AUTHORIZATION_TYPE 'oauth2'",
        "CLIENT_ID 'cid'",
        "CLIENT_SECRET 'csecret'",
        "OAUTH2_SERVER_URI 'https://idp/token'",
        "OAUTH2_SCOPE 'PRINCIPAL_ROLE:ALL'",
    ):
        assert option in oauth, option
    sigv4 = make(uri="http://x", sigv4=True).attach_statement()
    assert "AUTHORIZATION_TYPE 'sigv4'" in sigv4


def test_attach_sql_read_only_and_quoting() -> None:
    attach = make(uri="http://x", warehouse="it's", read_only=True).attach_statement()
    assert "'it''s'" in attach
    assert "READ_ONLY true" in attach and "PURGE_REQUESTED" not in attach
    kept = make(uri="http://x", purge_dropped_tables=False).attach_statement()
    assert "PURGE_REQUESTED" not in kept


def test_storage_secret_variants() -> None:
    aws = make(
        uri="http://x",
        warehouse="s3://data-lake/wh",
        s3_access_key_id="AKIA",
        s3_secret_access_key="sk",
        s3_session_token="st",
        s3_region="eu-west-1",
    ).storage_secret_sql()
    assert aws is not None
    assert "SESSION_TOKEN 'st'" in aws and "REGION 'eu-west-1'" in aws
    assert "ENDPOINT" not in aws and "URL_STYLE" not in aws
    assert "SCOPE 's3://data-lake/'" in aws
    tls = make(uri="http://x", s3_endpoint="minio.local:9000", s3_url_style="vhost")
    secret = tls.storage_secret_sql()
    assert secret is not None
    assert "USE_SSL true" in secret and "URL_STYLE 'vhost'" in secret
    assert "SCOPE" not in secret  # no s3:// warehouse: every S3 path
    scoped = make(uri="http://x", s3_endpoint="http://m:9000", s3_scope="s3://b/p/")
    assert "SCOPE 's3://b/p/'" in (scoped.storage_secret_sql() or "")
    assert make(uri="http://x").storage_secret_sql() is None


# ---------------------------------------------------------------------- facts
def test_describe_and_secrets() -> None:
    store = make(**SANDBOX, token=None)
    facts = store.describe()
    assert facts["catalog"] == "iceberg-rest"
    assert facts["uri"] == "http://127.0.0.1:18181"
    assert facts["warehouse"] == "s3://platybus/iceberg/"
    assert facts["auth"] == "none" and facts["access_delegation"] == "none"
    assert facts["s3_endpoint"] == "http://127.0.0.1:18333"
    assert "s3-very-secret" not in str(facts)
    assert store.secrets() == ["s3-very-secret"]
    tokened = make(uri="https://u:pw@cat/api", token="tok-123")
    assert tokened.secrets() == ["tok-123"]
    assert "pw" not in tokened.describe()["uri"]


def test_is_a_store_backend_with_table_writer() -> None:
    store = make(uri="http://x")
    assert isinstance(store, StoreBackend)
    assert isinstance(store, TableWriter)
    assert store.capabilities == CAPABILITIES
    assert not CAPABILITIES.replace_table and not CAPABILITIES.views
    assert CAPABILITIES.merge and CAPABILITIES.snapshots


# ---------------------------------------------------------------------- attach errors
class _FailingConnection:
    def __init__(self, message: str) -> None:
        self.message = message
        self.statements: list[str] = []

    def execute(self, sql: str) -> None:
        self.statements.append(sql)
        if sql.startswith("ATTACH"):
            raise duckdb.IOException(self.message)


def test_attach_failure_is_a_redacted_catalog_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "load_extension", lambda con, name: None)
    store = make(uri="http://127.0.0.1:1", token="tok-secret-123")
    con = _FailingConnection("Could not connect (Authorization: Bearer tok-secret-123)")
    with pytest.raises(CatalogError) as info:
        store.attach(con)  # type: ignore[arg-type]
    message = str(info.value)
    assert "cannot attach Iceberg catalog http://127.0.0.1:1" in message
    assert "tok-secret-123" not in message and "***" in message
    assert info.value.__cause__ is None


def test_attach_runs_secret_then_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []
    monkeypatch.setattr(store_module, "load_extension", lambda con, name: loaded.append(name))
    con = _FailingConnection("")
    con.execute = con.statements.append  # type: ignore[method-assign]
    make(**SANDBOX).attach(con)  # type: ignore[arg-type]
    assert loaded == ["iceberg", "httpfs"]
    assert [s.split(" ")[0] for s in con.statements] == ["CREATE", "ATTACH"]


# ---------------------------------------------------------------------- snapshots
class _Result:
    def __init__(self, columns: list[str], rows: list[tuple[Any, ...]]) -> None:
        self.description = [(c,) for c in columns]
        self._rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _SnapshotConnection:
    """Answers the two queries :meth:`IcebergStore.snapshots` runs."""

    COLUMNS: ClassVar[list[str]] = [
        "sequence_number",
        "snapshot_id",
        "timestamp_ms",
        "manifest_list",
    ]

    def __init__(self, tables: dict[str, list[tuple[Any, ...]]]) -> None:
        self.tables = tables

    def execute(self, sql: str, params: list[Any] | None = None) -> _Result:
        if "iceberg_snapshots" in sql:
            for name, rows in self.tables.items():
                schema, table = name.split(".")
                if f'"{schema}"."{table}"' in sql:
                    return _Result(self.COLUMNS, rows)
            raise duckdb.CatalogException("no such table")
        if params and len(params) == 3:  # existence check
            found = f"{params[1]}.{params[2]}" in self.tables
            return _Result(["x"], [(1,)] if found else [])
        names = sorted(self.tables)
        return _Result(["s", "t"], [tuple(n.split(".")) for n in names])


def _t(minute: int) -> datetime:
    return datetime(2026, 11, 1, 12, minute)  # naive, as DuckDB returns it


def test_table_snapshots_newest_first() -> None:
    con = _SnapshotConnection(
        {
            "raw.orders": [
                (1, 111, _t(1), "m1"),
                (2, 222, _t(5), "m2"),
                (3, 9007199254740993, _t(9), "m3"),
            ]
        }
    )
    snaps = make(uri="http://x").snapshots(con, "raw.orders")  # type: ignore[arg-type]
    assert [s.version for s in snaps] == ["9007199254740993", "222", "111"]
    assert snaps[0].snapshot_time == datetime(2026, 11, 1, 12, 9, tzinfo=UTC)
    assert snaps[0].schema_version == 3
    assert snaps[0].changes == {"commit": ["raw.orders"]}


def test_snapshots_of_unknown_table_are_empty() -> None:
    store = make(uri="http://x")
    con = _SnapshotConnection({})
    assert store.snapshots(con, "raw.missing") == []  # type: ignore[arg-type]
    assert store.snapshots(con, "nodot") == []  # type: ignore[arg-type]


def test_snapshot_feed_merges_tables_and_skips_broken_ones() -> None:
    con = _SnapshotConnection(
        {
            "raw.a": [(1, 1, _t(1), "m"), (2, 3, _t(3), "m")],
            "raw.b": [(1, 2, _t(2), "m")],
        }
    )
    real_execute = con.execute

    def execute(sql: str, params: list[Any] | None = None) -> _Result:
        if '"raw"."c"' in sql:
            raise duckdb.IOException("gone")
        return real_execute(sql, params)

    con.execute = execute  # type: ignore[method-assign]
    con.tables["raw.c"] = []
    snaps = make(uri="http://x").snapshots(con)  # type: ignore[arg-type]
    assert [s.version for s in snaps] == ["3", "2", "1"]
    assert snaps[1].changes == {"commit": ["raw.b"]}


# ---------------------------------------------------------------------- plugin
def test_plugin_declares_store_and_sandbox() -> None:
    assert plugin.kind == "store"
    (spec,) = plugin.stores
    assert spec.key == "iceberg" and spec.category == "lakehouse"
    assert spec.transforms == ("sql", "dbt")
    assert spec.settings_model is IcebergSettings
    assert spec.sandbox is not None and spec.sandbox.services == ("s3", "iceberg")
    IcebergSettings.model_validate(dict(spec.sandbox.settings))
    (service,) = plugin.sandbox
    assert service.name == "iceberg" and service.kind == "catalog"
    assert service.image.startswith("apache/iceberg-rest-fixture:")
    assert not service.image.endswith(":latest")
    assert service.ports == {18181: 8181} and service.depends_on == ("s3",)
    backend = spec.factory  # the factory validates settings
    assert callable(backend)


def test_store_plugins_fit_the_plugin_api_model() -> None:
    """Regression: /api/plugins rejected plugins of kind 'store' (HTTP 500)."""
    from platybus.server.schemas.plugins import PluginModel

    model = PluginModel(
        name=plugin.name,
        kind=plugin.kind,
        title=plugin.title,
        description=plugin.description,
        version=None,
        active=False,
        configured=True,
    )
    assert model.kind == "store"
