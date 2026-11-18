"""Fixtures for the sample dataset tests: projects on different store types."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from samples_testkit import LimitedStore, limited_store

from platybus.config import Project, load_project
from platybus.config.stores import StoreConfig, StoresFile, dump_stores
from platybus.engine import Engine
from platybus.scaffold import create_project
from platybus.stores import StoreSpec, register_store
from platybus.stores.registry import _REGISTRY


@pytest.fixture(autouse=True)
def _sql_transform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "sql")


@pytest.fixture
def limited_type() -> Iterator[None]:
    register_store(
        StoreSpec(
            key="limited",
            title="Limited",
            category="lakehouse",
            factory=limited_store,
            capabilities=LimitedStore.capabilities,
            zero_config=True,
        )
    )
    yield
    _REGISTRY.pop("limited", None)


@pytest.fixture
def project_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "demo"
    create_project(root)
    monkeypatch.chdir(root)
    yield root


@pytest.fixture(params=["ducklake", "duckdb", "limited"])
def store_project(request: pytest.FixtureRequest, project_dir: Path, limited_type: None) -> Project:
    """The fixture project with its primary store of each kind."""
    store_type = str(request.param)
    if store_type != "ducklake":
        stores = {"wh": StoreConfig.model_validate({"type": store_type})}
        dump_stores(project_dir / "stores.yml", StoresFile(default="wh", stores=stores))
    return load_project(project_dir)


@pytest.fixture
def store_engine(store_project: Project) -> Iterator[Engine]:
    with Engine.open(store_project) as eng:
        yield eng


@pytest.fixture
def project(project_dir: Path) -> Project:
    return load_project(project_dir)


@pytest.fixture
def engine(project: Project) -> Iterator[Engine]:
    with Engine.open(project) as eng:
        yield eng
