from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from platybus.config.env import read_dotenv


def test_list_plugins(client: TestClient) -> None:
    plugins = {p["name"]: p for p in client.get("/api/plugins").json()}
    assert plugins["postgres"]["kind"] == "connector" and plugins["postgres"]["active"]
    assert plugins["native"]["kind"] == "dashboards" and plugins["native"]["active"]
    assert plugins["superset"]["configured"] is False
    assert "url" in plugins["superset"]["settings_schema"]["properties"]


def test_connectors_catalog_has_form_fields(client: TestClient) -> None:
    connectors = {c["key"]: c for c in client.get("/api/connectors").json()}
    pg = connectors["postgres"]
    assert pg["plugin"] == "postgres" and pg["schemes"] == ["postgres", "postgresql"]
    fields = {f["name"]: f for f in pg["fields"]}
    assert fields["host"]["required"] is True
    assert fields["password"]["secret"] is True and fields["password"]["kind"] == "password"
    assert fields["port"]["default"] == "5432"
    assert {"s3", "file", "https", "sqlite", "mysql"} <= set(connectors)
    # Regression: the sandbox preset was dropped, so the form had no "Use sandbox".
    assert pg["sandbox"]["services"] == ["postgres"]
    assert pg["sandbox"]["settings"]["database"] == "shop"
    assert connectors["clickhouse"]["sandbox"]["services"] == ["clickhouse"]
    assert connectors["spark"]["sandbox"]["settings"]["port"] == "18002"
    assert connectors["sqlite"]["sandbox"] is None


def test_bi_plugins_offer_sandbox_settings(client: TestClient) -> None:
    plugins = {p["name"]: p for p in client.get("/api/plugins").json()}
    superset = plugins["superset"]["settings_sandbox"]
    assert superset["services"] == ["superset"]
    assert superset["settings"]["url"] == "http://127.0.0.1:18088"
    assert superset["settings"]["username"] == "platybus"
    assert plugins["redash"]["settings_sandbox"]["settings"] == {
        "url": "http://127.0.0.1:18500",
        "api_key": "platybus-sandbox-redash-api-key",
    }
    assert plugins["native"]["settings_sandbox"] is None


def test_create_connection_from_form(client: TestClient, project_dir: Path) -> None:
    (project_dir / "data").mkdir()
    (project_dir / "data" / "x.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    resp = client.post(
        "/api/connections",
        json={
            "name": "files",
            "connector": "file",
            "values": {"path": "data", "format": "csv"},
            "description": "Local CSVs",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["connection"] == {
        "name": "files",
        "scheme": "file",
        "url": "file://./data?format=csv",
        "description": "Local CSVs",
        "strategy": "attach",
    }
    assert body["check"]["ok"] is True
    assert [c["name"] for c in client.get("/api/connections").json()] == ["files"]
    # duplicate without replace -> 409, with replace -> 201
    again = {"name": "files", "connector": "file", "values": {"path": "data"}}
    assert client.post("/api/connections", json=again).status_code == 409
    assert client.post("/api/connections", json={**again, "replace": True}).status_code == 201


def test_create_connection_keeps_secrets_out_of_yaml(client: TestClient, project_dir: Path) -> None:
    resp = client.post(
        "/api/connections",
        json={
            "name": "shop",
            "connector": "postgres",
            "values": {
                "host": "127.0.0.1",
                "port": "1",
                "database": "shop",
                "username": "bob",
                "password": "hunter2!",
            },
            "test": False,
        },
    )
    assert resp.status_code == 201, resp.text
    assert "hunter2" not in resp.text
    assert resp.json()["connection"]["url"] == "postgres://bob:***@127.0.0.1:1/shop"
    assert resp.json()["check"] is None
    assert "hunter2" not in (project_dir / "connections.yml").read_text(encoding="utf-8")
    assert read_dotenv(project_dir / ".env")["SHOP_PASSWORD"] == "hunter2!"


def test_create_connection_from_url_and_validation(client: TestClient) -> None:
    ok = client.post(
        "/api/connections",
        json={"name": "feed", "url": "https://example.com/rates.csv", "test": False},
    )
    assert ok.status_code == 201
    assert client.post("/api/connections", json={"name": "x"}).status_code == 422
    both = {"name": "x", "url": "https://a/b.csv", "connector": "https", "values": {}}
    assert client.post("/api/connections", json=both).status_code == 422
    bad_name = {"name": "Bad-Name", "url": "https://a/b.csv"}
    assert client.post("/api/connections", json=bad_name).status_code == 422
    unknown = client.post(
        "/api/connections", json={"name": "k", "connector": "kafka", "values": {}}
    )
    assert unknown.status_code == 404
    missing = client.post(
        "/api/connections", json={"name": "pg", "connector": "postgres", "values": {"host": "h"}}
    )
    assert missing.status_code == 400 and "required" in missing.json()["error"]["message"]
    bad_scheme = client.post("/api/connections", json={"name": "k", "url": "kafka://broker"})
    assert bad_scheme.status_code == 400


def test_delete_connection(client: TestClient) -> None:
    client.post(
        "/api/connections",
        json={"name": "feed", "url": "https://example.com/a.csv", "test": False},
    )
    assert client.delete("/api/connections/feed").status_code == 204
    assert client.get("/api/connections").json() == []
    assert client.delete("/api/connections/feed").status_code == 404


def test_dashboard_providers_and_settings(client: TestClient) -> None:
    providers = {p["name"]: p for p in client.get("/api/dashboard-providers").json()}
    assert providers["native"]["mode"] == "native" and providers["native"]["error"] is None
    # not configured yet: listed with an error so the UI can offer the settings form
    assert providers["superset"]["mode"] == "webview" and providers["superset"]["error"]
    native = client.get("/api/dashboard-providers/native/dashboards").json()
    assert [d["id"] for d in native] == ["sales"] and native[0]["url"] is None
    assert client.get("/api/dashboard-providers/superset/dashboards").status_code == 404
    assert client.get("/api/dashboard-providers/nope/dashboards").status_code == 404

    settings = {
        "url": "http://localhost:8088",
        "dashboards": [{"title": "KPIs", "path": "/superset/dashboard/1/"}],
    }
    saved = client.put("/api/plugins/superset/settings", json={"settings": settings})
    assert saved.status_code == 200, saved.text
    assert saved.json()["configured"] is True
    providers = {p["name"]: p for p in client.get("/api/dashboard-providers").json()}
    assert providers["superset"]["home_url"] == "http://localhost:8088"
    entries = client.get("/api/dashboard-providers/superset/dashboards").json()
    assert entries == [
        {
            "id": "static-1",
            "title": "KPIs",
            "description": None,
            "url": "http://localhost:8088/superset/dashboard/1/",
            "widget_count": None,
            "error": None,
        }
    ]
    bad = client.put("/api/plugins/superset/settings", json={"settings": {"url": "nope"}})
    assert bad.status_code == 400
    assert client.put("/api/plugins/postgres/settings", json={"settings": {}}).status_code == 400
    assert client.put("/api/plugins/ghost/settings", json={"settings": {}}).status_code == 404


def test_plugin_selection(client: TestClient, project_dir: Path) -> None:
    current = client.get("/api/plugin-selection").json()
    assert current["transform"] in {"dbt", "sql"}
    assert "native" in current["dashboards"]
    changed = client.put(
        "/api/plugin-selection", json={"transform": "sql", "dashboards": ["native"]}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json() == {"transform": "sql", "dashboards": ["native"]}
    assert [p["name"] for p in client.get("/api/dashboard-providers").json()] == ["native"]
    assert "transform: sql" in (project_dir / "plugins.yml").read_text(encoding="utf-8")
    assert client.put("/api/plugin-selection", json={"transform": "flink"}).status_code == 404


def test_native_dashboards_router_comes_from_the_plugin(client: TestClient) -> None:
    assert [d["id"] for d in client.get("/api/dashboards").json()] == ["sales"]
    paths = client.get("/api/openapi.json").json()["paths"]
    scoped = "/api/projects/{project_id}"
    assert f"{scoped}/dashboards/{{dashboard_id}}" in paths
    assert f"{scoped}/plugins" in paths and "/api/projects" in paths
    # the default-project shortcuts are not part of the documented API
    assert "/api/plugins" not in paths
