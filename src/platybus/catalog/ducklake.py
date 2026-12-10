"""DuckLake table format: Parquet data in the object store, metadata in SQLite/Postgres."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import duckdb

from platybus.catalog.base import Snapshot
from platybus.catalog.meta import DATA_SCHEMAS, META_SCHEMA, ensure_meta, ensure_schemas
from platybus.config.runtime import LAKE_PREFIX
from platybus.config.secrets import mask, redact
from platybus.errors import CatalogError, ConfigError
from platybus.log import get_logger
from platybus.sqlutil import quote_ident, quote_literal
from platybus.storage import ObjectStore

log = get_logger(__name__)

#: Conventional schemas created in every lake.
DEFAULT_SCHEMAS = ("raw", "staging", "marts", META_SCHEMA)

_ext_lock = threading.Lock()


def load_extension(con: duckdb.DuckDBPyConnection, name: str) -> None:
    """LOAD a DuckDB extension, installing it on first use."""
    with _ext_lock:
        try:
            con.execute(f"LOAD {name}")
        except duckdb.Error:
            try:
                con.execute(f"INSTALL {name}")
                con.execute(f"LOAD {name}")
            except duckdb.Error as exc:
                raise CatalogError(
                    f"cannot install DuckDB extension '{name}': {exc}. "
                    "Extensions are downloaded once; check network access."
                ) from exc


def _libpq_value(value: str) -> str:
    if value and all(c.isalnum() or c in "._-/" for c in value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def postgres_url_to_dsn(url: str, *, password: bool = True) -> str:
    """``postgres://u:p@h:5432/db?sslmode=require`` → libpq keyword/value DSN.

    ``password=False`` leaves the password out (it then comes from a DuckDB secret).
    """
    parts = urlsplit(url)
    pairs: list[tuple[str, str]] = []
    if parts.path.strip("/"):
        pairs.append(("dbname", unquote(parts.path.strip("/"))))
    if parts.hostname:
        pairs.append(("host", parts.hostname))
    if parts.port:
        pairs.append(("port", str(parts.port)))
    if parts.username:
        pairs.append(("user", unquote(parts.username)))
    if parts.password and password:
        pairs.append(("password", unquote(parts.password)))
    pairs.extend(parse_qsl(parts.query))
    return " ".join(f"{k}={_libpq_value(v)}" for k, v in pairs)


def sqlite_url_to_path(url: str) -> str:
    """``sqlite:///C:/x/cat.sqlite`` or ``sqlite:////abs/cat.sqlite`` → filesystem path."""
    path = unquote(url.split(":", 1)[1])
    if path.startswith("///"):
        path = path[3:]
    elif path.startswith("//"):
        path = path[2:]
    return path


def enable_sqlite_wal(path: Path) -> None:
    """Put a SQLite catalog in WAL mode (persistent in the file).

    In the default rollback-journal mode a reader (e.g. the UI polling run history)
    blocks DuckLake commits and vice versa ("database is locked"); WAL lets readers and
    the single writer proceed concurrently.
    """
    try:
        con = sqlite3.connect(path)
        try:
            con.execute("PRAGMA journal_mode=WAL")
        finally:
            con.close()
    except sqlite3.Error as exc:  # pragma: no cover - read-only FS and similar
        log.warning("cannot enable WAL on catalog", path=str(path), error=str(exc))


class DuckLakeFormat:
    """Attach a DuckLake catalog with its ``DATA_PATH`` on the object store."""

    def __init__(
        self,
        catalog_url: str,
        store: ObjectStore,
        *,
        name: str = "lake",
        environ: Mapping[str, str] | None = None,
        metadata_schema: str | None = None,
    ) -> None:
        self.catalog_url = catalog_url
        self.store = store
        self.name = name
        self.environ = dict(environ or {})
        #: Postgres schema holding the metadata tables (DuckLake creates it); ``None`` =
        #: the database's default schema. Lets several lakes share one catalog database.
        self.metadata_schema = metadata_schema
        scheme = catalog_url.split(":", 1)[0].lower()
        if scheme == "sqlite":
            self.backend = "sqlite"
        elif scheme in ("postgres", "postgresql"):
            self.backend = "postgres"
        else:
            raise ConfigError(
                f"unsupported catalog URL {mask(catalog_url)!r} (expected sqlite:/// or postgres://)"
            )
        if metadata_schema and self.backend != "postgres":
            raise ConfigError("metadata_schema needs a postgres:// catalog")

    def __repr__(self) -> str:
        return f"DuckLakeFormat({mask(self.catalog_url)!r}, store={self.store.uri!r})"

    @property
    def data_path(self) -> str:
        return self.store.location(LAKE_PREFIX)

    def _metadata_target(self) -> str:
        if self.backend == "sqlite":
            path = Path(sqlite_url_to_path(self.catalog_url))
            path.parent.mkdir(parents=True, exist_ok=True)
            enable_sqlite_wal(path)
            return f"sqlite:{path.as_posix()}"
        # The ATTACH path is visible to every query (duckdb_databases()), so the password
        # goes into a DuckDB secret instead (catalog_secret_sql()).
        return f"postgres:{postgres_url_to_dsn(self.catalog_url, password=False)}"

    @property
    def catalog_secret_name(self) -> str:
        return f"platybus_catalog_{self.name}"

    def catalog_secret_sql(self) -> str | None:
        """``CREATE SECRET`` holding the Postgres catalog password (``None`` without one).

        DuckDB redacts it in ``duckdb_secrets()``; DuckLake reads it through
        ``METADATA_PARAMETERS``.
        """
        password = self._password()
        if self.backend != "postgres" or not password:
            return None
        return (
            f"CREATE OR REPLACE SECRET {quote_ident(self.catalog_secret_name)} "
            f"(TYPE postgres, PASSWORD {quote_literal(password[0])})"
        )

    def storage_secret_sql(self) -> str | None:
        """``CREATE SECRET`` giving DuckDB access to the S3 store (``None`` for local files)."""
        s3 = self.store.s3
        if s3 is None:
            return None
        options = [
            "TYPE s3",
            f"REGION {quote_literal(s3.region)}",
            f"URL_STYLE {quote_literal(s3.url_style)}",
            f"USE_SSL {'true' if s3.use_ssl else 'false'}",
            f"SCOPE {quote_literal(f's3://{s3.bucket}')}",
        ]
        if s3.endpoint_host:
            options.append(f"ENDPOINT {quote_literal(s3.endpoint_host)}")
        if s3.key_id and s3.secret:
            options.append(f"KEY_ID {quote_literal(s3.key_id)}")
            options.append(f"SECRET {quote_literal(s3.secret)}")
            if s3.session_token:
                options.append(f"SESSION_TOKEN {quote_literal(s3.session_token)}")
        secret_name = quote_ident(f"platybus_store_{self.name}")
        return f"CREATE OR REPLACE SECRET {secret_name} ({', '.join(options)})"

    def configure_storage(self, con: duckdb.DuckDBPyConnection) -> None:
        secret = self.storage_secret_sql()
        if secret is None:
            return
        load_extension(con, "httpfs")
        con.execute(secret)

    def attach_statement(self) -> str:
        target = quote_literal("ducklake:" + self._metadata_target())
        # Inlining is disabled so table data always lands as Parquet in the store.
        options = [f"DATA_PATH {quote_literal(self.data_path)}", "DATA_INLINING_ROW_LIMIT 0"]
        if self.metadata_schema:
            options.append(f"METADATA_SCHEMA {quote_literal(self.metadata_schema)}")
        if self.catalog_secret_sql() is not None:
            secret = quote_literal(self.catalog_secret_name)
            options.append(f"METADATA_PARAMETERS MAP {{'SECRET': {secret}}}")
        return f"ATTACH IF NOT EXISTS {target} AS {quote_ident(self.name)} ({', '.join(options)})"

    def attach_sql(self) -> list[str]:
        """Statements equivalent to :meth:`attach` (they contain credentials)."""
        extensions = ["ducklake", self.backend]
        secret = self.storage_secret_sql()
        if secret is not None:
            extensions.append("httpfs")
        statements = [f"INSTALL {ext}" for ext in extensions] + [
            f"LOAD {ext}" for ext in extensions
        ]
        if secret is not None:
            statements.append(secret)
        catalog_secret = self.catalog_secret_sql()
        if catalog_secret is not None:
            statements.append(catalog_secret)
        statements.append(self.attach_statement())
        return statements

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        load_extension(con, "ducklake")
        load_extension(con, self.backend)
        self.configure_storage(con)
        try:
            catalog_secret = self.catalog_secret_sql()
            if catalog_secret is not None:
                con.execute(catalog_secret)
            con.execute(self.attach_statement())
        except duckdb.Error as exc:
            secrets = [v for v in (self.store.s3.secret if self.store.s3 else None,) if v]
            raise CatalogError(
                f"cannot attach lake catalog {mask(self.catalog_url)}: "
                f"{redact(str(exc), [*secrets, *self._password()])}"
            ) from exc
        log.debug("lake attached", catalog=mask(self.catalog_url), data_path=self.data_path)

    def _password(self) -> list[str]:
        pw = urlsplit(self.catalog_url).password
        return [unquote(pw)] if pw else []

    def bootstrap(self, con: duckdb.DuckDBPyConnection) -> None:
        """Create the conventional data schemas and the Platybus service tables."""
        ensure_schemas(con, self.name, DATA_SCHEMAS)
        ensure_meta(con, self.name)

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        rows = con.execute(
            "SELECT snapshot_id, snapshot_time, schema_version, changes, author, commit_message "
            "FROM ducklake_snapshots(?) ORDER BY snapshot_id DESC",
            [self.name],
        ).fetchall()
        result = [
            Snapshot(
                snapshot_id=int(r[0]),
                snapshot_time=r[1],
                schema_version=int(r[2]),
                changes={str(k): [str(x) for x in v] for k, v in (r[3] or {}).items()},
                author=r[4],
                commit_message=r[5],
            )
            for r in rows
        ]
        if table is None:
            return result
        schema, _, name = table.rpartition(".")
        schema = schema or "main"
        # "tables_created" lists qualified names, data changes list numeric table ids.
        wanted = {f"{schema}.{name}", *self._table_ids(con, schema, name)}
        return [s for s in result if any(wanted & set(v) for v in s.changes.values())]

    def _table_ids(self, con: duckdb.DuckDBPyConnection, schema: str, name: str) -> set[str]:
        """All table ids a table has had (ids change when a table is re-created)."""
        meta = quote_ident(f"__ducklake_metadata_{self.name}")
        try:
            rows = con.execute(
                f"SELECT t.table_id FROM {meta}.ducklake_table t "
                f"JOIN {meta}.ducklake_schema s USING (schema_id) "
                "WHERE t.table_name = ? AND s.schema_name = ?",
                [name, schema],
            ).fetchall()
        except duckdb.Error:
            return set()
        return {str(r[0]) for r in rows}
