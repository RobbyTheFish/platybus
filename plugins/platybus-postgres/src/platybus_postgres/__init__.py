"""Platybus plugin: PostgreSQL connector."""

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus_postgres.connector import PostgresConnector

plugin = Plugin(
    name="postgres",
    kind="connector",
    title="PostgreSQL",
    description="Attach PostgreSQL databases read-only (DuckDB postgres extension, pushdown).",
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
        ),
    ),
)

__all__ = ["PostgresConnector", "plugin"]
