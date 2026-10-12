"""Fixtures for the dbt plugin tests.

Real dbt is slow to start (seconds), so the end-to-end tests share module-scoped projects
and keep the number of dbt commands small; everything else is tested without dbt.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from platybus_dbt import shutdown_workers
from platybus_dbt.engine import clear_cache


@pytest.fixture(autouse=True)
def _dbt_transform_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI and API tests load the project themselves: select dbt through the environment."""
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "dbt")


@pytest.fixture(scope="session", autouse=True)
def _stop_dbt_workers() -> Iterator[None]:
    yield
    shutdown_workers()
    clear_cache()
