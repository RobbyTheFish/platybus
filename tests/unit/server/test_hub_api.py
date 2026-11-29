from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from platybus.hub import Hub
from platybus.server import create_app

HOST = "http://127.0.0.1"


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    return Hub.init(tmp_path / "hub")


@pytest.fixture
def api(hub: Hub) -> Iterator[TestClient]:
    """A hub server without background services (no scheduler threads)."""
    with TestClient(create_app(hub, services=[]), base_url=HOST) as client:
        yield client


def create(api: TestClient, project_id: str, **body: object) -> dict[str, object]:
    resp = api.post("/api/projects", json={"id": project_id, "transform": "sql", **body})
    assert resp.status_code == 201, resp.text
    data: dict[str, object] = resp.json()
    return data


# ---------------------------------------------------------------------- hub + projects
def test_empty_hub(api: TestClient) -> None:
    info = api.get("/api/hub").json()
    assert info["single"] is False and info["projects"] == 0 and info["default_project"] is None
    assert api.get("/api/projects").json() == []
    health = api.get("/api/health").json()
    assert health["status"] == "ok" and health["projects"] == [] and health["project"] == ""


def test_create_project_and_use_its_scoped_api(api: TestClient, hub: Hub) -> None:
    created = create(api, "shop", title="Shop analytics", labels={"env": "dev"}, template="demo")
    project = created["project"]
    assert isinstance(project, dict)
    assert project["id"] == "shop" and project["title"] == "Shop analytics"
    assert project["status"] == "ready" and project["store"] == {"name": "lake", "type": "ducklake"}
    assert project["transform"] == "sql" and project["labels"] == {"env": "dev"}
    assert project["counts"] == {"sources": 0, "pipelines": 1, "models": 2, "stores": 1}
    assert created["store_check"]["ok"] is True  # type: ignore[index]
    assert (hub.root / "projects" / "shop" / "platybus.yml").is_file()

    base = "/api/projects/shop"
    run = api.post(f"{base}/sql", json={"sql": "create table raw.t as select 42 as answer"})
    assert run.status_code == 200, run.text
    rows = api.post(f"{base}/sql", json={"sql": "select answer from raw.t"}).json()["rows"]
    assert rows == [[42]]
    tables = api.get(f"{base}/catalog/tables", params={"schema": "raw"}).json()
    assert [t["name"] for t in tables] == ["t"]
    assert [p["name"] for p in api.get(f"{base}/pipelines").json()] == ["demo"]
    # with one project the un-scoped shortcuts address it
    assert api.post("/api/sql", json={"sql": "select answer from raw.t"}).json()["rows"] == [[42]]


def test_projects_are_isolated(api: TestClient) -> None:
    create(api, "alpha")
    create(api, "beta")
    api.post("/api/projects/alpha/sql", json={"sql": "create table raw.only_alpha as select 1 a"})
    assert [t["name"] for t in api.get("/api/projects/alpha/catalog/tables").json()] == [
        "runs",
        "watermarks",
        "only_alpha",
    ]
    beta = api.post("/api/projects/beta/sql", json={"sql": "select * from raw.only_alpha"})
    assert beta.status_code == 400
    listed = {p["id"]: p["status"] for p in api.get("/api/projects").json()}
    assert listed == {"alpha": "ready", "beta": "ready"}
    # two projects: the shortcut is ambiguous
    ambiguous = api.post("/api/sql", json={"sql": "select 1"})
    assert ambiguous.status_code == 400
    assert "several projects" in ambiguous.json()["error"]["message"]


def test_create_project_validation_and_conflicts(api: TestClient, hub: Hub) -> None:
    assert api.post("/api/projects", json={"id": "Bad Id"}).status_code == 422
    assert api.post("/api/projects", json={"id": "ok", "template": "nope"}).status_code == 422
    unknown_store = api.post("/api/projects", json={"id": "shop", "store": {"type": "oracle"}})
    assert unknown_store.status_code == 404
    unknown_engine = api.post("/api/projects", json={"id": "shop", "transform": "flink"})
    assert unknown_engine.status_code == 404
    assert hub.refs() == []
    create(api, "shop")
    assert api.post("/api/projects", json={"id": "shop"}).status_code == 409
    assert api.get("/api/projects/ghost").status_code == 404
    assert api.get("/api/projects/ghost/pipelines").status_code == 404


def test_create_project_with_warehouse_and_source(api: TestClient, tmp_path: Path) -> None:
    feeds = tmp_path / "feeds"
    feeds.mkdir()
    (feeds / "a.csv").write_text("x\n1\n2\n", encoding="utf-8")
    created = create(
        api,
        "wh-project",
        store={"name": "wh", "type": "duckdb"},
        sources=[{"name": "feeds", "connector": "file", "values": {"path": feeds.as_posix()}}],
    )
    project = created["project"]
    assert isinstance(project, dict)
    assert project["store"] == {"name": "wh", "type": "duckdb"}
    store = project["stores"][0]
    assert store["primary"] and store["category"] == "warehouse" and store["status"] == "ready"
    assert store["capabilities"]["snapshots"] is False
    assert [c["ok"] for c in created["source_checks"]] == [True]  # type: ignore[union-attr]
    base = "/api/projects/wh-project"
    assert [c["name"] for c in api.get(f"{base}/connections").json()] == ["feeds"]
    count = api.post(
        f"{base}/sql", json={"sql": f"select count(*) from read_csv('{feeds.as_posix()}/a.csv')"}
    )
    assert count.json()["rows"] == [[2]]


def test_failed_store_leaves_no_project(api: TestClient, hub: Hub) -> None:
    resp = api.post(
        "/api/projects",
        json={
            "id": "broken",
            "transform": "sql",
            "store": {"name": "wh", "type": "duckdb", "settings": {"path": "platybus.yml/x/y.db"}},
        },
    )
    assert resp.status_code == 500 or resp.status_code == 400
    assert "cannot attach store" in resp.json()["error"]["message"]
    assert hub.refs() == [] and api.get("/api/projects").json() == []


def test_deleting_a_project_releases_plugin_resources(api: TestClient, hub: Hub) -> None:
    """Regression: on Windows a running dbt worker kept its log open and purge failed (500)."""
    from platybus.plugins import Plugin
    from platybus.plugins.registry import register_plugin, unregister_plugin

    released: list[Path] = []

    def release(root: Path) -> None:
        released.append(root)

    register_plugin(Plugin(name="holder", kind="transform", title="Holder", release=release))
    try:
        create(api, "shop")
        assert api.get("/api/projects/shop/models").status_code == 200  # opens the project
        assert api.delete("/api/projects/shop", params={"purge": True}).status_code == 204
    finally:
        unregister_plugin("holder")
    assert [p.name for p in released] == ["shop"]


def test_update_and_delete_project(api: TestClient, hub: Hub) -> None:
    create(api, "shop")
    updated = api.patch(
        "/api/projects/shop", json={"title": "Shop v2", "description": "Orders and payments"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["title"] == "Shop v2"
    assert api.get("/api/projects/shop").json()["description"] == "Orders and payments"
    assert api.delete("/api/projects/shop").status_code == 400  # purge is required
    assert api.delete("/api/projects/shop", params={"purge": True}).status_code == 204
    assert api.get("/api/projects").json() == []
    assert not (hub.root / "projects" / "shop").exists()
    assert api.delete("/api/projects/shop", params={"purge": True}).status_code == 404


def test_service_catalog(api: TestClient) -> None:
    catalog = api.get("/api/services").json()
    stores = {s["key"]: s for s in catalog["stores"]}
    assert stores["ducklake"]["zero_config"] and stores["ducklake"]["category"] == "lakehouse"
    assert "path" in stores["duckdb"]["settings_schema"]["properties"]
    assert {t["name"] for t in catalog["transforms"]} >= {"sql"}
    assert {"postgres", "file"} <= {c["key"] for c in catalog["connectors"]}
    assert {d["name"] for d in catalog["dashboards"]} >= {"native"}
    assert [t["key"] for t in catalog["templates"]] == ["empty", "demo"]
    assert "jaffle-shop" in catalog["examples"]
    assert isinstance(catalog["datasets"], list)


# ---------------------------------------------------------------------- stores
def test_stores_api(api: TestClient, hub: Hub) -> None:
    create(api, "shop")
    base = "/api/projects/shop/stores"
    assert [(s["name"], s["primary"]) for s in api.get(base).json()] == [("lake", True)]
    added = api.post(base, json={"name": "wh", "type": "duckdb"})
    assert added.status_code == 201, added.text
    assert added.json()["status"] == "ready" and added.json()["primary"] is False
    assert api.post(base, json={"name": "wh", "type": "duckdb"}).status_code == 409
    assert api.post(base, json={"name": "x", "type": "oracle"}).status_code == 404
    assert api.post(base, json={"name": "x", "type": "duckdb", "sandbox": True}).status_code == 400

    sql = "/api/projects/shop/sql"
    api.post(sql, json={"sql": "create schema wh.dim; create table wh.dim.d as select 1 as id"})
    assert api.post(sql, json={"sql": "select id from wh.dim.d"}).json()["rows"] == [[1]]
    browse = api.get("/api/projects/shop/catalog/tables", params={"store": "wh"}).json()
    assert [(t["schema"], t["name"]) for t in browse] == [("dim", "d")]
    assert api.get("/api/projects/shop/catalog/snapshots", params={"store": "wh"}).json() == []
    check = api.post(f"{base}/wh:test").json()
    assert check["ok"] is True and "duckdb store reachable" in check["message"]
    assert api.post(f"{base}/ghost:test").status_code == 404

    assert api.delete(f"{base}/lake").status_code == 400  # primary
    switched = api.post(f"{base}/wh:set-default")
    assert switched.status_code == 200, switched.text
    assert [(s["name"], s["primary"]) for s in switched.json()] == [("wh", True), ("lake", False)]
    # un-qualified names now go to the warehouse
    assert api.post(sql, json={"sql": "select id from dim.d"}).json()["rows"] == [[1]]
    assert api.delete(f"{base}/lake").status_code == 204
    assert [s["name"] for s in api.get(base).json()] == ["wh"]
    text = (hub.root / "projects" / "shop" / "stores.yml").read_text(encoding="utf-8")
    assert "default: wh" in text and "lake" not in text


def test_add_store_that_cannot_attach_is_not_saved(api: TestClient, hub: Hub) -> None:
    create(api, "shop")
    bad = api.post(
        "/api/projects/shop/stores",
        json={"name": "wh", "type": "duckdb", "settings": {"path": "platybus.yml/x/y.db"}},
    )
    assert bad.status_code >= 400 and "cannot attach store" in bad.json()["error"]["message"]
    assert [s["name"] for s in api.get("/api/projects/shop/stores").json()] == ["lake"]
    assert not (hub.root / "projects" / "shop" / "stores.yml").exists()


# ---------------------------------------------------------------------- files + pipelines
def test_files_api(api: TestClient, hub: Hub) -> None:
    create(api, "shop", template="demo")
    base = "/api/projects/shop/files"
    root = {e["path"]: e["kind"] for e in api.get(base).json()}
    assert root["models"] == "dir" and root["platybus.yml"] == "file"
    assert ".platybus" not in root and ".env" not in root and ".gitignore" not in root
    tree = [e["path"] for e in api.get(base, params={"recursive": True}).json()]
    assert "models/marts/sales_daily.sql" in tree and "pipelines/demo.yml" in tree

    model = api.get(f"{base}/content", params={"path": "models/marts/sales_daily.sql"}).json()
    assert "ref('stg_orders')" in model["content"] and model["problems"] == []
    saved = api.put(
        f"{base}/content",
        json={"path": "models/marts/top.sql", "content": "select 1 as one\n"},
    )
    assert saved.status_code == 200, saved.text
    assert (hub.root / "projects/shop/models/marts/top.sql").read_text() == "select 1 as one\n"
    models = api.get("/api/projects/shop/models").json()
    assert "top" in [m["name"] for m in models]

    # an invalid pipeline is saved but its problems are reported
    bad = api.put(
        f"{base}/content", json={"path": "pipelines/x.yml", "content": "name: x\nnope: 1\n"}
    )
    assert bad.status_code == 200 and "nope" in bad.json()["problems"][0]
    # config files must stay valid
    broken = api.put(f"{base}/content", json={"path": "platybus.yml", "content": "name: [\n"})
    assert broken.status_code == 400
    assert api.get(f"{base}/content", params={"path": "platybus.yml"}).status_code == 200

    for path in (".env", "../hub.yml", ".platybus/server.json", "secrets/x.yml", "models/../.env"):
        assert api.get(f"{base}/content", params={"path": path}).status_code == 400, path
        put = api.put(f"{base}/content", json={"path": path, "content": "x"})
        assert put.status_code == 400, path
    assert (
        api.put(f"{base}/content", json={"path": "models/x.exe", "content": ""}).status_code == 400
    )
    assert api.get(f"{base}/content", params={"path": "models/none.sql"}).status_code == 404

    assert api.delete(f"{base}/content", params={"path": "models/marts/top.sql"}).status_code == 204
    assert api.delete(f"{base}/content", params={"path": "platybus.yml"}).status_code == 400
    assert api.delete(f"{base}/content", params={"path": "models/marts"}).status_code == 400


def test_pipeline_write_api(api: TestClient, hub: Hub) -> None:
    create(api, "shop", template="demo")
    base = "/api/projects/shop/pipelines"
    spec = {
        "description": "Nightly demo",
        "schedule": "0 3 * * *",
        "seeds": ["orders"],
        "transform": {"select": ["staging.*"]},
    }
    saved = api.put(f"{base}/nightly", json={"spec": spec})
    assert saved.status_code == 200, saved.text
    assert saved.json()["schedule"] == "0 3 * * *" and saved.json()["steps"]["seeds"] == 1
    text = (hub.root / "projects/shop/pipelines/nightly.yml").read_text(encoding="utf-8")
    assert text.startswith("# Pipeline saved") and "name: nightly" in text
    assert {p["name"] for p in api.get(base).json()} == {"demo", "nightly"}
    assert api.put(f"{base}/nightly", json={"spec": {"schedule": "not cron"}}).status_code == 400
    assert api.put(f"{base}/Bad-Name", json={"spec": {}}).status_code == 400
    assert api.put(f"{base}/other", json={"spec": {"name": "different"}}).status_code == 400
    run = api.post(f"{base}/nightly:run")
    assert run.status_code == 202
    assert api.delete(f"{base}/nightly").status_code == 204
    assert api.delete(f"{base}/nightly").status_code == 404
    assert not (hub.root / "projects/shop/pipelines/nightly.yml").exists()


# ---------------------------------------------------------------------- single project
def test_single_project_server_is_an_ephemeral_hub(client: TestClient) -> None:
    info = client.get("/api/hub").json()
    assert info["single"] is True and info["default_project"] == "demo"
    assert [p["id"] for p in client.get("/api/projects").json()] == ["demo"]
    health = client.get("/api/health").json()
    assert health["projects"] == ["demo"] and health["project"] == "demo"
    assert health["catalog"] == "sqlite" and health["storage"].startswith("file:///")
    # both the scoped path and the shortcut work
    assert client.post("/api/projects/demo/sql", json={"sql": "select 1"}).status_code == 200
    assert client.post("/api/sql", json={"sql": "select 1"}).status_code == 200
    assert client.post("/api/projects", json={"id": "another"}).status_code == 400
    assert client.delete("/api/projects/demo", params={"purge": True}).status_code == 400
