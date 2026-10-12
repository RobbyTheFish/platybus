from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from platybus.config import Project
from platybus.engine import Engine
from platybus.server import app as app_module
from platybus.server import create_app


def test_root_hint_when_ui_not_built(
    project: Project, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "_static_dir", lambda: None)
    with TestClient(
        create_app(project, engine=engine, services=[]), base_url="http://127.0.0.1"
    ) as client:
        resp = client.get("/")
        assert resp.status_code == 200
        assert "web UI is not built" in resp.text
        assert client.get("/api/health").status_code == 200


def test_built_ui_is_served_with_spa_fallback(
    project: Project, engine: Engine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (static / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (static / "logo.png").write_bytes(b"png")
    monkeypatch.setattr(app_module, "_static_dir", lambda: static)
    with TestClient(
        create_app(project, engine=engine, services=[]), base_url="http://127.0.0.1"
    ) as client:
        assert client.get("/").text == "<div id=root></div>"
        assert client.get("/dashboards/sales").text == "<div id=root></div>"
        assert client.get("/assets/app.js").text == "console.log(1)"
        assert client.get("/logo.png").content == b"png"
        assert client.get("/api/nope").status_code == 404
