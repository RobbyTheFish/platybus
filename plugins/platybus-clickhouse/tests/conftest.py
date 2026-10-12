"""Fixtures for the ClickHouse plugin tests: a scaffolded project and a fake driver."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pytest

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.scaffold import create_project
from platybus_clickhouse import connector as connector_module


@pytest.fixture
def project_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "demo"
    create_project(root)
    monkeypatch.chdir(root)
    yield root


@pytest.fixture
def project(project_dir: Path) -> Project:
    return load_project(project_dir)


@pytest.fixture
def engine(project: Project) -> Iterator[Engine]:
    with Engine.open(project) as eng:
        yield eng


class FakeSource:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeClient:
    """Stands in for ``clickhouse_connect`` clients: answers from in-memory Arrow tables."""

    def __init__(self, driver: FakeDriver, options: dict[str, Any]) -> None:
        self.driver = driver
        self.options = options
        self.closed = False
        self.source = FakeSource()

    def query(self, sql: str) -> SimpleNamespace:
        self.driver.queries.append(sql)
        if sql.startswith("DESCRIBE"):
            return SimpleNamespace(result_rows=[(n, t, "", "") for n, t in self.driver.columns])
        if "system.tables" in sql:
            return SimpleNamespace(result_rows=[(name,) for name in self.driver.tables])
        if "version()" in sql:
            return SimpleNamespace(result_rows=[("25.8.1.1", self.options["database"])])
        raise AssertionError(f"unexpected query: {sql}")

    def query_arrow_stream(self, sql: str, settings: dict[str, Any] | None = None) -> Any:
        self.driver.queries.append(sql)
        self.driver.settings.append(settings)
        table = self.driver.respond(sql)
        return SimpleNamespace(gen=table.to_reader(max_chunksize=2), source=self.source)

    def close(self) -> None:
        self.closed = True


class FakeDriver:
    """Replacement for the ``clickhouse_connect`` module."""

    def __init__(self) -> None:
        self.clients: list[FakeClient] = []
        self.queries: list[str] = []
        self.settings: list[dict[str, Any] | None] = []
        self.columns: list[tuple[str, str]] = []
        self.tables: list[str] = []
        self.rows = 0
        self.respond: Callable[[str], pa.Table] = lambda sql: pa.table({"x": [1]})

    def get_client(self, **options: Any) -> FakeClient:
        client = FakeClient(self, options)
        self.clients.append(client)
        return client


@pytest.fixture
def driver(monkeypatch: pytest.MonkeyPatch) -> FakeDriver:
    fake = FakeDriver()
    monkeypatch.setattr(connector_module, "load_driver", lambda: fake)
    return fake
