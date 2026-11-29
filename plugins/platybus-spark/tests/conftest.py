"""Fixtures for the Spark plugin tests: a scaffolded project and a fake Spark Connect session."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pytest
from pyspark.sql import Row
from pyspark.sql.pandas.types import from_arrow_schema

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.scaffold import create_project
from platybus_spark import connector as connector_module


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


_FROM = re.compile(r"FROM `([^`]+)`")


class FakeFrame:
    """A Spark Connect DataFrame answered from an in-memory Arrow table."""

    def __init__(self, session: FakeSession, sql: str, args: dict[str, Any] | None) -> None:
        self.session = session
        self.sql = sql
        self.args = args or {}
        self.table = session.spark.respond(sql, self.args)
        self._plan = None  # no streaming fetch: the connector falls back to toArrow()

    @property
    def schema(self) -> Any:
        return from_arrow_schema(self.table.schema)

    def toArrow(self) -> pa.Table:  # noqa: N802 - pyspark API
        return self.table

    def collect(self) -> list[Any]:
        return [Row(**row) for row in self.table.to_pylist()]


class FakeSession:
    def __init__(self, spark: FakeSpark, url: str) -> None:
        self.spark = spark
        self.url = url
        self.confs: dict[str, str] = {}
        self.current: dict[str, str] = {"catalog": "spark_catalog", "database": "default"}
        self.stopped = False
        self.version = "4.3.0"
        self.conf = SimpleNamespace(set=self._set)
        self.catalog = SimpleNamespace(
            setCurrentCatalog=lambda name: self.current.__setitem__("catalog", name),
            setCurrentDatabase=lambda name: self.current.__setitem__("database", name),
            currentCatalog=lambda: self.current["catalog"],
            currentDatabase=lambda: self.current["database"],
        )

    def _set(self, key: str, value: str) -> None:
        self.confs[key] = value

    def sql(self, sql: str, args: dict[str, Any] | None = None) -> FakeFrame:
        self.spark.queries.append((sql, dict(args or {})))
        if self.spark.fail_on and self.spark.fail_on in sql:
            raise RuntimeError(f"[TABLE_OR_VIEW_NOT_FOUND] boom token={self.spark.secret}")
        return FakeFrame(self, sql, args)

    def stop(self) -> None:
        self.stopped = True


class FakeSpark:
    """Replacement for ``SparkSession`` with a ``builder.remote(url).create()`` chain."""

    def __init__(self) -> None:
        self.sessions: list[FakeSession] = []
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.tables: dict[str, pa.Table] = {}
        self.databases: dict[str, list[str]] = {"default": [], "demo": ["orders", "events"]}
        self.fail_on: str | None = None
        self.secret = ""
        self.builder = SimpleNamespace(remote=self._remote)

    def _remote(self, url: str) -> Any:
        return SimpleNamespace(create=lambda: self._create(url))

    def _create(self, url: str) -> FakeSession:
        session = FakeSession(self, url)
        self.sessions.append(session)
        return session

    def respond(self, sql: str, args: dict[str, Any]) -> pa.Table:
        if sql == "SHOW DATABASES":
            return pa.table({"namespace": sorted(self.databases)})
        if sql.startswith("SHOW TABLES IN"):
            database = _FROM.sub("", sql).split("`")[1]
            names = self.databases.get(database, [])
            return pa.table(
                {
                    "namespace": [database] * len(names),
                    "tableName": names,
                    "isTemporary": [False] * len(names),
                }
            )
        match = _FROM.search(sql)
        if match is None:
            raise AssertionError(f"unexpected query: {sql}")
        table = self.tables[match.group(1)]
        if "platybus_cursor" in args:
            column = re.search(r"WHERE `([^`]+)` >", sql)
            assert column is not None
            values = table[column.group(1)]
            table = table.filter(pc.greater(values, pa.scalar(int(args["platybus_cursor"]))))
        return table

    @property
    def last(self) -> FakeSession:
        return self.sessions[-1]


@pytest.fixture
def spark(monkeypatch: pytest.MonkeyPatch) -> FakeSpark:
    fake = FakeSpark()
    fake.tables["orders"] = pa.table(
        {
            "order_id": pa.array([1, 2, 3, 4], pa.int64()),
            "status": ["placed", "shipped", "placed", "returned"],
            "amount": pa.array([10, 20, 30, 40], pa.int32()),
        }
    )
    monkeypatch.setattr(connector_module, "load_session_class", lambda: fake)
    return fake
