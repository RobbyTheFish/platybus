"""Platybus plugin: ClickHouse connector."""

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus_clickhouse.connector import ClickHouseConnector

plugin = Plugin(
    name="clickhouse",
    kind="connector",
    title="ClickHouse",
    description="Extract from ClickHouse over HTTP(S): queries run remotely, rows stream as Arrow.",
    connectors=(
        ConnectorSpec(
            cls=ClickHouseConnector,
            key="clickhouse",
            title="ClickHouse",
            description=(
                "Source for pipeline extracts (table: database.table or query: in ClickHouse "
                "SQL). Not queryable as a catalog: load the data into the lake first."
            ),
            fields=(
                FormField("host", "Host", "host", required=True, placeholder="ch.example.com"),
                FormField(
                    "port",
                    "HTTP port",
                    "port",
                    kind="number",
                    placeholder="8123",
                    help="HTTP interface port: 8123 by default, 8443 with TLS (not 9000).",
                ),
                FormField("database", "Database", "path", default="default"),
                FormField("username", "User", "username", default="default"),
                FormField("password", "Password", "password", kind="password", secret=True),
                FormField(
                    "secure",
                    "Use TLS (HTTPS)",
                    "query:secure",
                    kind="checkbox",
                    help="Connect over HTTPS; the default port becomes 8443.",
                ),
                FormField(
                    "verify",
                    "Verify TLS certificate",
                    "query:verify",
                    kind="select",
                    options=("true", "false"),
                    help="Set to false only for self-signed certificates.",
                ),
            ),
        ),
    ),
)

__all__ = ["ClickHouseConnector", "plugin"]
