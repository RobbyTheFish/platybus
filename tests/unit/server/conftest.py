from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from platybus.config import Project
from platybus.engine import Engine
from platybus.server import create_app


@pytest.fixture
def client(project: Project, engine: Engine) -> Iterator[TestClient]:
    app = create_app(project, engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client
