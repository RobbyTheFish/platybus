"""Platybus plugin: PostgreSQL as a source (connector) and as a warehouse (store)."""

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus.sandbox.base import SANDBOX_PASSWORD, SANDBOX_USER
from platybus.sandbox.builtin import POSTGRES_PORT, POSTGRES_PROJECT_DB, POSTGRES_SOURCE_DB
from platybus.stores import SandboxPreset, StoreSpec
from platybus_postgres.connector import PostgresConnector
from platybus_postgres.store import PostgresSettings, PostgresStore, postgres_store

SANDBOX_HOST = "127.0.0.1"

plugin = Plugin(
    name="postgres",
    kind="connector",
    title="PostgreSQL",
    description="PostgreSQL through the DuckDB postgres extension: a read-only source "
    "(connector, with pushdown) and a read-write warehouse (store).",
    connectors=(
        ConnectorSpec(
            cls=PostgresConnector,
            key="postgres",
            title="PostgreSQL",
            description="Tables are queried as <connection>.<schema>.<table>.",
            fields=(
                FormField("host", "Host", "host", required=True, placeholder="db.example.com"),
                FormField("port", "Port", "port", kind="number", default="5432"),
                FormField("database", "Database", "path", required=True),
                FormField("username", "User", "username"),
                FormField("password", "Password", "password", kind="password", secret=True),
                FormField(
                    "sslmode",
                    "SSL mode",
                    "query:sslmode",
                    kind="select",
                    options=("disable", "allow", "prefer", "require", "verify-ca", "verify-full"),
                ),
                FormField(
                    "schema",
                    "Default schema",
                    "query:schema",
                    placeholder="public",
                    help="Schema used for unqualified table names in extracts.",
                ),
            ),
            sandbox=SandboxPreset(
                services=("postgres",),
                settings={
                    "host": SANDBOX_HOST,
                    "port": str(POSTGRES_PORT),
                    "database": POSTGRES_SOURCE_DB,
                    "username": SANDBOX_USER,
                    "password": SANDBOX_PASSWORD,
                },
            ),
        ),
    ),
    stores=(
        StoreSpec(
            key="postgres",
            title="PostgreSQL",
            category="warehouse",
            factory=postgres_store,
            description="Tables in a PostgreSQL database, written by DuckDB: any Postgres "
            "client can read them. No views through DuckDB (view models become tables), "
            "no snapshots.",
            settings_model=PostgresSettings,
            capabilities=PostgresStore.capabilities,
            # Both transform engines are verified on this store (integration tests).
            transforms=("sql", "dbt"),
            # One database per project (wh_<project>), created on first attach.
            sandbox=SandboxPreset(
                services=("postgres",),
                settings={
                    "host": SANDBOX_HOST,
                    "port": POSTGRES_PORT,
                    "database": POSTGRES_PROJECT_DB,
                    "user": SANDBOX_USER,
                    "password": SANDBOX_PASSWORD,
                    "create_database": True,
                },
            ),
        ),
    ),
)

__all__ = ["PostgresConnector", "PostgresSettings", "PostgresStore", "plugin"]
