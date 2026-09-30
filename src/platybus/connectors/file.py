"""Local files connector (strategy *attach*: DuckDB reads the files directly).

URL::

    file:///abs/dir            # absolute POSIX directory
    file:///C:/data/exports    # absolute Windows directory
    file://./exports           # relative to the project root

Request paths are relative to the directory; globs (``orders/*.parquet``) are allowed.
Query option ``format`` sets the default format (``csv`` | ``parquet`` | ``json``).
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

import duckdb

from platybus.connectors.base import ConnectionCheck, ParsedUrl
from platybus.connectors.common import file_url_path, filter_prefix, local_path, run_check
from platybus.connectors.files import LIST_LIMIT, FileSourceConnector
from platybus.connectors.registry import register
from platybus.errors import ConfigError


@register
class FileConnector(FileSourceConnector):
    """CSV / Parquet / JSON files in a local directory (or a single local file)."""

    scheme: ClassVar[tuple[str, ...]] = ("file",)

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options({"format"})
        self.path: Path = local_path(file_url_path(url.raw))

    @property
    def base_location(self) -> str:
        return self.path.as_posix().rstrip("/") or "/"

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        """Nothing to attach: DuckDB reads local files natively."""

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        def probe() -> str:
            if self.path.is_file():
                return f"file exists: {self.path.name}"
            if not self.path.is_dir():
                raise ConfigError(f"directory not found: {self.path}")
            count = sum(1 for _ in self.path.iterdir())
            return f"directory exists: {self.path} ({count} entries)"

        return run_check(self.url, probe)

    def location(self, path: str | None) -> str:
        if not path and self.path.is_dir():
            raise ConfigError(f"file:// connection '{self.name}' points to a directory; set path")
        return super().location(path)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        if self.path.is_file():
            return filter_prefix([self.path.name], prefix, LIST_LIMIT)
        if not self.path.is_dir():
            raise ConfigError(f"directory not found: {self.path}")
        keys = (p.relative_to(self.path).as_posix() for p in self.path.rglob("*") if p.is_file())
        return filter_prefix(keys, prefix, LIST_LIMIT)
