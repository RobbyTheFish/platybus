"""dbt-duckdb plugin: attach the project's stores inside the dbt worker process.

Loaded by dbt-duckdb inside the dbt worker (``plugins: [{module: platybus_dbt_attach}]``
in the generated profile; the worker registers this file under that name), never by
Platybus itself. It imports nothing from Platybus. When dbt-duckdb opens its DuckDB
database it calls :meth:`Plugin.configure_connection`, which replays the attach
statements of the stores (``StoreBackend.attach_sql()``) that Platybus put into the
process environment.

The statements and any error text derived from them may contain credentials: nothing
here logs them, and errors are redacted before they are raised.
"""

from __future__ import annotations

import json
import os
from typing import Any

from dbt.adapters.duckdb.plugins import BasePlugin

#: Same name as :data:`platybus_dbt.profile.ENV_ATTACH` (this module must not import
#: Platybus: it runs inside dbt).
ENV_ATTACH = "PLATYBUS_DBT_ATTACH"
MASK = "***"


def _redact(text: str, secrets: list[str]) -> str:
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, MASK)
    return text


def attach_stores(conn: Any, raw: str | None) -> list[str]:
    """Run the attach statements in ``raw`` (JSON) on ``conn``; returns the attached names."""
    if not raw:
        raise RuntimeError(
            "Platybus did not pass the store attachments to dbt "
            f"({ENV_ATTACH} is not set); run dbt through `platybus run`"
        )
    document = json.loads(raw)
    secrets = [str(s) for s in document.get("redact") or []]
    attached: list[str] = []
    for store in document.get("stores") or []:
        name = str(store.get("name"))
        try:
            for statement in store.get("statements") or []:
                conn.execute(statement)
        except Exception as exc:
            if store.get("required"):
                detail = _redact(str(exc), secrets)
                raise RuntimeError(f"cannot attach store '{name}': {detail}") from None
            continue  # a secondary store that is down must not block the build
        attached.append(name)
    return attached


class Plugin(BasePlugin):
    """Attaches the Platybus stores before dbt-duckdb uses the connection."""

    def configure_connection(self, conn: Any) -> None:
        attach_stores(conn, os.environ.get(ENV_ATTACH))
