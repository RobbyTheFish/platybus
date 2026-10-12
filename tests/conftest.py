"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.scaffold import create_project


@pytest.fixture(autouse=True)
def _sql_transform_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the lightweight ``sql`` transform engine for the core test suite.

    These tests assert the ``sql`` engine's semantics (incremental models, exact step
    messages) and must not pay dbt's start-up time; the dbt engine has its own tests in
    ``plugins/platybus-dbt/tests``. ``plugins.transform`` in a project's YAML still wins.
    """
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "sql")


@pytest.fixture
def project_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A freshly scaffolded default project; cwd is set to it."""
    root = tmp_path / "demo"
    create_project(root)
    monkeypatch.chdir(root)
    yield root


@pytest.fixture
def project(project_dir: Path) -> Project:
    return load_project(project_dir)


@pytest.fixture
def engine(project: Project) -> Iterator[Engine]:
    """Lite-mode engine on the fixture project's lake."""
    with Engine.open(project) as eng:
        yield eng
