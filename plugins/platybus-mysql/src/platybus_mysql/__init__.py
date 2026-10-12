"""Platybus plugin: MySQL / MariaDB connector."""

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus_mysql.connector import MySQLConnector

plugin = Plugin(
    name="mysql",
    kind="connector",
    title="MySQL / MariaDB",
    description="Attach MySQL and MariaDB databases read-only (DuckDB mysql extension).",
    connectors=(
        ConnectorSpec(
            cls=MySQLConnector,
            key="mysql",
            title="MySQL / MariaDB",
            description="Tables are queried as <connection>.<database>.<table>.",
            fields=(
                FormField("host", "Host", "host", required=True, placeholder="db.example.com"),
                FormField("port", "Port", "port", kind="number", default="3306"),
                FormField("database", "Database", "path", required=True),
                FormField("username", "User", "username"),
                FormField("password", "Password", "password", kind="password", secret=True),
                FormField(
                    "ssl_mode",
                    "SSL mode",
                    "query:ssl_mode",
                    kind="select",
                    options=("disabled", "preferred", "required", "verify_ca", "verify_identity"),
                ),
            ),
        ),
    ),
)

__all__ = ["MySQLConnector", "plugin"]
