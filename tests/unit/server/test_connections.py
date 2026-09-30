from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def with_connections(project_dir: Path) -> Path:
    db = project_dir / "data" / "legacy.sqlite"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("create table orders (id integer)")
    con.commit()
    con.close()
    (project_dir / "exports").mkdir()
    (project_dir / "exports" / "a.csv").write_text("x\n1\n", encoding="utf-8")
    (project_dir / "connections.yml").write_text(
        "legacy: sqlite:///data/legacy.sqlite\n"
        "shop:\n"
        "  url: postgres://bob:hunter2@127.0.0.1:1/shop?connect_timeout=1\n"
        "  description: Shop\n"
        "files: file://./exports\n",
        encoding="utf-8",
    )
    return project_dir


def test_list_and_get_mask_secrets(client: TestClient, with_connections: Path) -> None:
    resp = client.get("/api/connections")
    assert resp.status_code == 200
    body = resp.json()
    assert [c["name"] for c in body] == ["files", "legacy", "shop"]
    assert "hunter2" not in resp.text
    shop = client.get("/api/connections/shop").json()
    assert shop == {
        "name": "shop",
        "scheme": "postgres",
        "url": "postgres://bob:***@127.0.0.1:1/shop?connect_timeout=1",
        "description": "Shop",
        "strategy": "attach",
    }
    missing = client.get("/api/connections/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_test_endpoint(client: TestClient, with_connections: Path) -> None:
    ok = client.post("/api/connections/legacy:test")
    assert ok.status_code == 200, ok.text
    assert ok.json()["ok"] is True
    down = client.post("/api/connections/shop:test")
    assert down.status_code == 200
    assert down.json()["ok"] is False
    assert "hunter2" not in down.text
    assert client.post("/api/connections/nope:test").status_code == 404


def test_objects_endpoint(client: TestClient, with_connections: Path) -> None:
    tables = client.get("/api/connections/legacy/objects")
    assert tables.status_code == 200, tables.text
    assert tables.json() == {"name": "legacy", "prefix": "", "objects": ["main.orders"]}
    files = client.get("/api/connections/files/objects", params={"prefix": "a"})
    assert files.json()["objects"] == ["a.csv"]
    down = client.get("/api/connections/shop/objects")
    assert down.status_code == 502
    assert "hunter2" not in down.text


def test_new_connection_visible_without_restart(client: TestClient, project_dir: Path) -> None:
    assert client.get("/api/connections").json() == []
    (project_dir / "connections.yml").write_text("fx: https://example.com/fx.csv\n", "utf-8")
    assert [c["name"] for c in client.get("/api/connections").json()] == ["fx"]
