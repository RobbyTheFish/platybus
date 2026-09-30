"""Shared base for file-like sources read with DuckDB table functions.

``read_parquet`` / ``read_csv_auto`` / ``read_json_auto`` over a location (object
store URL, local directory or HTTP URL). Used by the ``s3``/``gs``, ``file`` and
``https`` connectors.
"""

from __future__ import annotations

import duckdb

from platybus.connectors.base import BaseConnector, ReadRequest
from platybus.connectors.common import (
    filter_prefix,
    infer_format,
    join_location,
    select_from_reader,
)
from platybus.errors import ConfigError
from platybus.sqlutil import quote_literal

#: Upper bound of objects returned by ``list_objects``.
LIST_LIMIT = 10_000


class FileSourceConnector(BaseConnector):
    """Files under a base location; ``ReadRequest.path`` is relative to it (globs allowed)."""

    @property
    def base_location(self) -> str:
        """Location that request paths are relative to (no trailing slash)."""
        raise NotImplementedError

    @property
    def default_format(self) -> str | None:
        return self.url.option("format")

    def location(self, path: str | None) -> str:
        return join_location(self.base_location, path)

    def source_sql(self, request: ReadRequest) -> str:
        if request.query or request.table:
            raise ConfigError(
                f"{self.url.scheme}:// sources take a path (and format), not query or table"
            )
        location = self.location(request.path)
        fmt = infer_format(location, request.format or self.default_format)
        return select_from_reader(location, fmt, request.cursor, request.options)

    def glob_keys(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        """Keys (relative to the base location) found by DuckDB ``glob()``."""
        base = self.base_location.rstrip("/")
        rows = con.execute(
            f"SELECT file FROM glob({quote_literal(base + '/**')}) LIMIT {LIST_LIMIT * 2}"
        ).fetchall()
        keys = []
        for (file,) in rows:
            text = str(file).replace("\\", "/")
            keys.append(text[len(base) + 1 :] if text.startswith(base + "/") else text)
        return filter_prefix(keys, prefix, LIST_LIMIT)
