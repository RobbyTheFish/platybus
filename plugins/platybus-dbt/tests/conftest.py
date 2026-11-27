"""Fixtures for the dbt plugin tests.

Real dbt is slow to start (seconds), so the end-to-end tests share module-scoped projects
and keep the number of dbt commands small; everything else is tested without dbt.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from platybus_dbt import shutdown_workers
from platybus_dbt.engine import clear_cache

#: The repository root, so the Postgres integration tests can share the Docker fixtures
#: of ``tests/integration`` (pytest only puts it on sys.path when ``tests/`` is collected).
_REPO = Path(__file__).resolve().parents[3]
if (_REPO / "tests" / "integration" / "conftest.py").is_file() and str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


@pytest.fixture(autouse=True)
def _dbt_transform_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI and API tests load the project themselves: select dbt through the environment."""
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "dbt")


@pytest.fixture(scope="session", autouse=True)
def _stop_dbt_workers() -> Iterator[None]:
    yield
    shutdown_workers()
    clear_cache()
