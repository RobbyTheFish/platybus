"""Fake connectors and helpers for ETL tests (no external systems)."""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import ClassVar

import duckdb
import pyarrow as pa
import pytest

from platybus.config import Project, load_project
from platybus.connectors import BaseConnector, ConnectionCheck, ReadRequest, register
from platybus.engine import Engine, quote_literal, quote_qualified
from platybus.errors import ConnectorError
from platybus.etl import extract


@register
class FakeDbConnector(BaseConnector):
    """Attach strategy: reads tables of the lake schema ``src`` (stands in for a database)."""

    scheme: ClassVar[tuple[str, ...]] = ("fakedb",)
    strategy = "attach"
    requests: ClassVar[list[ReadRequest]] = []
    attached: ClassVar[int] = 0

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        return ConnectionCheck(ok=True, message="ok")

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        type(self).attached += 1

    def source_sql(self, request: ReadRequest) -> str:
        type(self).requests.append(request)
        if request.query:
            sql = request.query
        else:
            schema, _, table = (request.table or "").rpartition(".")
            sql = f"SELECT * FROM {quote_qualified('lake', schema or 'src', table)}"
        cursor = request.cursor
        if cursor is not None and cursor.value is not None:
            # Push-down like a real connector would (the runner filters again anyway).
            sql = (
                f"SELECT * FROM ({sql}) AS q WHERE CAST({cursor.column} AS VARCHAR) >= "
                f"{quote_literal(str(cursor.value))}"
            )
        return sql


@register
class FakeArrowConnector(BaseConnector):
    """Read strategy: streams rows kept in :attr:`tables` as Arrow batches."""

    scheme: ClassVar[tuple[str, ...]] = ("fakearrow",)
    strategy = "read"
    tables: ClassVar[dict[str, pa.Table]] = {}

    def read(self, con: duckdb.DuckDBPyConnection, request: ReadRequest) -> pa.RecordBatchReader:
        table = self.tables[request.table or ""]
        return pa.RecordBatchReader.from_batches(table.schema, table.to_batches())


@register
class FlakyConnector(BaseConnector):
    """Fails ``failures`` times, then behaves like :class:`FakeDbConnector`."""

    scheme: ClassVar[tuple[str, ...]] = ("flaky",)
    strategy = "attach"
    failures: ClassVar[int] = 0
    calls: ClassVar[int] = 0

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        return None

    def source_sql(self, request: ReadRequest) -> str:
        type(self).calls += 1
        if type(self).calls <= type(self).failures:
            raise ConnectorError("temporary network error (password=hunter2)")
        return f"SELECT * FROM {quote_qualified('lake', 'src', request.table or '')}"


@pytest.fixture(autouse=True)
def _reset_fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    FakeDbConnector.requests = []
    FakeDbConnector.attached = 0
    FakeArrowConnector.tables = {}
    FlakyConnector.failures = 0
    FlakyConnector.calls = 0
    monkeypatch.setattr(extract, "BACKOFF_BASE", 0.0)
    yield


Writer = Callable[[str, str], Path]


@pytest.fixture
def write(project_dir: Path) -> Writer:
    """Write a project file: ``write("pipelines/x.yml", yaml_text)``."""

    def _write(rel: str, text: str) -> Path:
        path = project_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
        return path

    return _write


@pytest.fixture
def reload(project_dir: Path) -> Callable[[], Project]:
    """Reload the project after editing platybus.yml / connections.yml."""
    return lambda: load_project(project_dir)


@pytest.fixture
def src_table(engine: Engine) -> Callable[[str, str], None]:
    """Create/replace ``src.<name>`` in the lake from a SELECT (the fake source DB)."""
    engine.run("CREATE SCHEMA IF NOT EXISTS src")

    def _make(name: str, select: str) -> None:
        engine.run(f"CREATE OR REPLACE TABLE {quote_qualified('src', name)} AS {select}")

    return _make


def rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
    result = engine.execute(sql, max_rows=100_000)
    return [tuple(r.values()) for r in result.table.to_pylist()]
