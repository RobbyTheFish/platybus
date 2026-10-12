"""Platybus plugin: SQLite connector."""

from collections.abc import Mapping

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus_sqlite.connector import SQLiteConnector


def _build_url(values: Mapping[str, str]) -> str:
    # sqlite:///relative/x.db, sqlite:///C:/abs/x.db, sqlite:////abs/x.db
    return "sqlite:///" + values["path"].replace("\\", "/")


plugin = Plugin(
    name="sqlite",
    kind="connector",
    title="SQLite",
    description="Attach a SQLite database file read-only (DuckDB sqlite extension).",
    connectors=(
        ConnectorSpec(
            cls=SQLiteConnector,
            key="sqlite",
            title="SQLite",
            description="Tables are queried as <connection>.main.<table>.",
            fields=(
                FormField(
                    "path",
                    "Database file",
                    "path",
                    required=True,
                    placeholder="data/app.sqlite",
                    help="Absolute, or relative to the project directory.",
                ),
            ),
            build_url=_build_url,
        ),
    ),
)

__all__ = ["SQLiteConnector", "plugin"]
