"""HTTP(S) files connector (strategy *attach*, DuckDB ``httpfs``).

URL points to a file or to a base "directory"::

    https://example.com/data/fx_rates.csv
    https://example.com/exports/?format=parquet      # request path: orders.parquet

The ``format`` query parameter (``csv`` | ``parquet`` | ``json``) is consumed by
Platybus; every other query parameter stays part of the HTTP URL (e.g. signed URLs).
Listing is not possible over plain HTTP.
"""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import urlencode, urlsplit, urlunsplit

import duckdb

from platybus.connectors.base import ConnectionCheck, ParsedUrl, ReadRequest
from platybus.connectors.common import (
    ensure_extension,
    infer_format,
    join_location,
    reader_sql,
    run_check,
    select_from_reader,
)
from platybus.connectors.files import FileSourceConnector
from platybus.connectors.registry import register
from platybus.errors import ConfigError


@register
class HttpConnector(FileSourceConnector):
    """CSV / Parquet / JSON files served over HTTP(S)."""

    scheme: ClassVar[tuple[str, ...]] = ("https", "http")

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        if not url.host:
            raise ConfigError(f"{url.masked}: host is missing")
        parts = urlsplit(url.raw)
        self._base = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        rest = [(k, v) for k, v in url.params.items() if k != "format"]
        self._query = urlencode(rest)

    @property
    def base_location(self) -> str:
        return self._base

    def location(self, path: str | None) -> str:
        loc = join_location(self._base, path)
        return f"{loc}?{self._query}" if self._query else loc

    def _format_or_none(self, location: str, explicit: str | None = None) -> str | None:
        try:
            return infer_format(location.split("?", 1)[0], explicit or self.default_format)
        except ConfigError:
            return None

    def source_sql(self, request: ReadRequest) -> str:
        if request.query or request.table:
            raise ConfigError("http(s):// sources take a path (and format), not query or table")
        location = self.location(request.path)
        fmt = infer_format(location.split("?", 1)[0], request.format or self.default_format)
        return select_from_reader(location, fmt, request.cursor, request.options)

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        ensure_extension(con, "httpfs")

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        def probe() -> str:
            self.attach(con)
            location = self.location(None)
            fmt = self._format_or_none(location)
            if fmt is None:
                return "httpfs ready (base URL; files are checked when read)"
            rows = con.execute(f"DESCRIBE SELECT * FROM {reader_sql(location, fmt)}").fetchall()
            return f"readable: {fmt}, {len(rows)} columns"

        return run_check(self.url, probe)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        """HTTP has no listing: the file name when the URL points to a file, else ``[]``."""
        name = self._base.rstrip("/").rsplit("/", 1)[-1]
        if self._format_or_none(self._base) is None or not name.startswith(prefix):
            return []
        return [name]
