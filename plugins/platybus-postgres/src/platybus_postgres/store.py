"""PostgreSQL as a warehouse store (DuckDB ``postgres`` extension, read-write attach).

DuckDB stays the engine: it reads sources, runs the transformations and writes the
result into Postgres tables through the attached catalog. ``stores.yml``::

    default: wh
    stores:
      wh:
        type: postgres
        host: db.example.com
        database: warehouse
        user: platybus
        password: ${WH_PASSWORD}

The password lives in a DuckDB secret, never in the ATTACH path (which is visible in
``duckdb_databases()``). See docs/stores/postgres.md for the type mapping and limits.
"""

from __future__ import annotations

import contextlib
from typing import Annotated, Literal

import duckdb
from pydantic import Field

from platybus.catalog.ducklake import load_extension
from platybus.config.base import StrictModel
from platybus.config.secrets import redact
from platybus.errors import CatalogError
from platybus.log import get_logger
from platybus.sqlutil import quote_ident, quote_literal
from platybus.stores import BaseStore, StoreBackend, StoreCapabilities, StoreContext
from platybus_postgres.connector import (
    DEFAULT_CONNECT_TIMEOUT,
    explain_error,
    libpq_value,
    pg_target,
)
from platybus_postgres.types import storable_type

log = get_logger(__name__)

EXTENSION = "postgres"
#: Postgres system schemas: listed by ``duckdb_tables()`` but not user data.
SYSTEM_SCHEMAS = frozenset({"information_schema", "pg_catalog", "pg_toast"})

SslMode = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]


class PostgresSettings(StrictModel):
    """Settings of a ``postgres`` store."""

    host: str = Field(..., min_length=1, description="Server host name or IP address.")
    port: Annotated[int, Field(ge=1, le=65535)] = Field(5432, description="Server port.")
    database: str = Field(
        ...,
        min_length=1,
        description="Database that holds the tables (it must exist, see create_database).",
    )
    user: str | None = Field(
        None, description="Role to connect as; it needs CREATE on the database."
    )
    password: str | None = Field(
        None, description="Password. Stored in .env and referenced as ${VAR}."
    )
    sslmode: SslMode | None = Field(
        None, description="libpq sslmode (default: prefer). Use require or stricter off-host."
    )
    connect_timeout: Annotated[int, Field(ge=1, le=600)] = Field(
        int(DEFAULT_CONNECT_TIMEOUT), description="Seconds to wait for a connection."
    )
    create_database: bool = Field(
        False,
        description="Create the database when it does not exist (the user needs CREATEDB). "
        "The sandbox preset uses it to give every project its own database.",
    )


def secret_name(store: str) -> str:
    """Name of the DuckDB secret holding the credentials of store ``store``."""
    return f"platybus_store_{store}"


#: Database every Postgres server has; used to create the store's database.
MAINTENANCE_DB = "postgres"


def pg_ident(name: str) -> str:
    """A Postgres identifier in double quotes (for SQL run inside Postgres)."""
    return '"' + name.replace('"', '""') + '"'


class PostgresStore(BaseStore):
    """A PostgreSQL database attached read-write as a DuckDB catalog.

    Tables are plain Postgres tables, usable by any other Postgres client. Views cannot
    be created through DuckDB (the statement would carry DuckDB's catalog-qualified
    names), so ``view`` models are materialized as tables.
    """

    type = "postgres"
    capabilities = StoreCapabilities(replace_table=True, views=False, merge=True, snapshots=False)
    hidden_schemas = SYSTEM_SCHEMAS

    def __init__(self, name: str, settings: PostgresSettings) -> None:
        super().__init__(name)
        self.settings = settings

    # ------------------------------------------------------------------ statements
    def dsn_options(self) -> str:
        """Non-secret libpq options for the ATTACH path (visible in ``duckdb_databases()``)."""
        options = {"connect_timeout": str(self.settings.connect_timeout)}
        if self.settings.sslmode:
            options["sslmode"] = self.settings.sslmode
        return " ".join(f"{k}={libpq_value(v)}" for k, v in sorted(options.items()))

    def secret_sql(self, *, database: str | None = None, secret: str | None = None) -> str:
        s = self.settings
        options = [
            "TYPE postgres",
            f"HOST {quote_literal(s.host)}",
            f"PORT {int(s.port)}",
            f"DATABASE {quote_literal(database or s.database)}",
        ]
        if s.user:
            options.append(f"USER {quote_literal(s.user)}")
        if s.password:
            options.append(f"PASSWORD {quote_literal(s.password)}")
        name = quote_ident(secret or secret_name(self.name))
        return f"CREATE OR REPLACE SECRET {name} ({', '.join(options)})"

    def attach_statement(self) -> str:
        return (
            f"ATTACH IF NOT EXISTS {quote_literal(self.dsn_options())} AS {quote_ident(self.name)} "
            f"(TYPE postgres, SECRET {quote_ident(secret_name(self.name))})"
        )

    def attach_sql(self) -> list[str]:
        return [
            f"INSTALL {EXTENSION}",
            f"LOAD {EXTENSION}",
            self.secret_sql(),
            self.attach_statement(),
        ]

    def ensure_database(self, con: duckdb.DuckDBPyConnection) -> bool:
        """Create the database if it does not exist; ``True`` if it was created.

        Connects to the server's maintenance database under a throwaway alias.
        ``CREATE DATABASE`` cannot run in a transaction, hence ``use_transaction``.
        """
        database = self.settings.database
        alias = f"platybus_admin_{self.name}"
        con.execute(self.secret_sql(database=MAINTENANCE_DB, secret=alias))
        try:
            con.execute(
                f"ATTACH {quote_literal(self.dsn_options())} AS {quote_ident(alias)} "
                f"(TYPE postgres, SECRET {quote_ident(alias)})"
            )
            probe = f"select 1 from pg_database where datname = {quote_literal(database)}"
            found = con.execute(
                f"SELECT * FROM postgres_query({quote_literal(alias)}, {quote_literal(probe)})"
            ).fetchall()
            if found:
                return False
            create = f"CREATE DATABASE {pg_ident(database)}"
            try:
                con.execute(
                    f"CALL postgres_execute({quote_literal(alias)}, {quote_literal(create)}, "
                    "use_transaction := false)"
                )
            except duckdb.Error as exc:
                if "already exists" in str(exc):  # created concurrently: fine
                    return False
                raise
            log.info("postgres database created", store=self.name, database=database)
            return True
        finally:
            with contextlib.suppress(duckdb.Error):
                con.execute(f"DETACH DATABASE IF EXISTS {quote_ident(alias)}")
            with contextlib.suppress(duckdb.Error):
                con.execute(f"DROP SECRET IF EXISTS {quote_ident(alias)}")

    # ------------------------------------------------------------------ StoreBackend
    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        load_extension(con, EXTENSION)
        try:
            if self.settings.create_database:
                self.ensure_database(con)
            con.execute(self.secret_sql())
            con.execute(self.attach_statement())
        except duckdb.Error as exc:
            message = redact(explain_error(str(exc), self.target), self.secrets())
            raise CatalogError(
                f"cannot attach PostgreSQL store '{self.name}' ({self.location}): {message}"
            ) from None

    def refresh(self, con: duckdb.DuckDBPyConnection) -> None:
        """Forget cached schema and table lists, e.g. after another process (the dbt
        worker, any Postgres client) changed the database."""
        con.execute("CALL pg_clear_cache()")

    @property
    def target(self) -> str:
        """``host:port/database``, for messages."""
        return pg_target(self.settings.host, self.settings.port, self.settings.database)

    @property
    def location(self) -> str:
        s = self.settings
        host = f"[{s.host}]" if ":" in s.host else s.host
        return f"postgres://{host}:{s.port}/{s.database}"

    def describe(self) -> dict[str, str]:
        facts = {"catalog": "postgres", "location": self.location}
        if self.settings.user:
            facts["user"] = self.settings.user
        return facts

    def secrets(self) -> list[str]:
        return [self.settings.password] if self.settings.password else []

    def storable_type(self, duckdb_type: str) -> str:
        """Cast for columns Postgres cannot hold as they are (:class:`TypeMapper`)."""
        return storable_type(duckdb_type)


def postgres_store(context: StoreContext) -> StoreBackend:
    settings = PostgresSettings.model_validate(dict(context.settings))
    return PostgresStore(context.name, settings)
