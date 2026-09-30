"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.scaffold import create_project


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
