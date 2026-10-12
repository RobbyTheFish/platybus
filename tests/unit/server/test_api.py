from __future__ import annotations

from pathlib import Path

import pyarrow.parquet as pq
from fastapi.testclient import TestClient

from platybus.config import load_project
from platybus.engine import Engine
from platybus.server import create_app


def test_health(client: TestClient) -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["mode"] == "lite"
    assert body["catalog"] == "sqlite"
    assert body["auth"] is False


def test_sql_json(client: TestClient) -> None:
    resp = client.post("/api/sql", json={"sql": "select 1 as a, 'x' as b", "max_rows": 5})
    assert resp.status_code == 200
    body = resp.json()
    assert body["columns"] == [{"name": "a", "type": "INTEGER"}, {"name": "b", "type": "VARCHAR"}]
    assert body["rows"] == [[1, "x"]]
    assert body["truncated"] is False


def test_sql_params_and_truncation(client: TestClient) -> None:
    body = client.post(
        "/api/sql", json={"sql": "select * from range($n)", "params": {"n": 20}, "max_rows": 3}
    ).json()
    assert body["row_count"] == 3
    assert body["truncated"] is True


def test_sql_csv_and_parquet(client: TestClient, tmp_path: Path) -> None:
    csv = client.post("/api/sql?format=csv", json={"sql": "select 1 as a"})
    assert csv.headers["content-type"].startswith("text/csv")
    assert csv.text.splitlines() == ['"a"', "1"]
    parquet = client.post("/api/sql?format=parquet", json={"sql": "select 1 as a"})
    target = tmp_path / "r.parquet"
    target.write_bytes(parquet.content)
    assert pq.read_table(target).to_pylist() == [{"a": 1}]


def test_sql_errors(client: TestClient) -> None:
    resp = client.post("/api/sql", json={"sql": "select * from raw.nope"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "query_error"
    resp = client.post("/api/sql", json={})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    resp = client.post("/api/sql", json={"sql": "select 1", "max_rows": 0})
    assert resp.status_code == 422


def test_cancel_unknown_query(client: TestClient) -> None:
    body = client.post("/api/queries/abc:cancel").json()
    assert body == {"query_id": "abc", "cancelled": False}


def test_catalog_browse(client: TestClient, engine: Engine) -> None:
    engine.run("create table raw.orders as select 1 as id, 'a' as note")
    schemas = {s["name"]: s for s in client.get("/api/catalog/schemas").json()}
    assert schemas["raw"]["table_count"] == 1
    tables = client.get("/api/catalog/tables", params={"schema": "raw"}).json()
    assert tables == [
        {"schema": "raw", "name": "orders", "kind": "table", "row_count": 1, "comment": None}
    ]
    detail = client.get("/api/catalog/tables/raw/orders").json()
    assert [c["name"] for c in detail["columns"]] == ["id", "note"]
    snaps = client.get("/api/catalog/snapshots", params={"table": "raw.orders"}).json()
    assert len(snaps) == 1
    assert snaps[0]["changes"]["tables_created"] == ["raw.orders"]


def test_catalog_not_found(client: TestClient) -> None:
    assert client.get("/api/catalog/tables/raw/missing").status_code == 404
    resp = client.get("/api/catalog/tables", params={"schema": "nope"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


def test_token_auth(project_dir: Path, engine: Engine) -> None:
    (project_dir / "platybus.yml").write_text(
        "name: demo\nserver: {token: s3cret}\n", encoding="utf-8"
    )
    app = create_app(load_project(project_dir), engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/sql", json={"sql": "select 1"}).status_code == 401
        ok = client.post(
            "/api/sql", json={"sql": "select 1"}, headers={"Authorization": "Bearer s3cret"}
        )
        assert ok.status_code == 200
        # scheme is case-insensitive; a non-ASCII header is a 401, not a crash
        lower = {"Authorization": "bearer s3cret"}
        assert client.post("/api/sql", json={"sql": "select 1"}, headers=lower).status_code == 200
        odd = {"Authorization": b"Bearer \xe9\xe8"}
        assert client.post("/api/sql", json={"sql": "select 1"}, headers=odd).status_code == 401
    # with a token any Host is accepted (the token is the protection)
    with TestClient(app, base_url="http://lake.example.com") as remote:
        assert remote.get("/api/catalog/schemas").status_code == 401


def test_untrusted_host_is_rejected_without_token(project_dir: Path, engine: Engine) -> None:
    """Regression: a token-less API must not answer to arbitrary Host headers (DNS rebinding)."""
    app = create_app(load_project(project_dir), engine=engine, services=[])
    with TestClient(app, base_url="http://evil.example.com:8765") as evil:
        resp = evil.post("/api/sql", json={"sql": "select 1"})
        assert resp.status_code == 421
        assert resp.json()["error"]["code"] == "untrusted_host"
    for host in ("http://localhost:8765", "http://127.0.0.1", "http://[::1]:8765"):
        with TestClient(app, base_url=host) as local:
            assert local.post("/api/sql", json={"sql": "select 1"}).status_code == 200, host

    (project_dir / "platybus.yml").write_text(
        "name: demo\nserver: {allowed_hosts: [lake.internal]}\n", encoding="utf-8"
    )
    app = create_app(load_project(project_dir), engine=engine, services=[])
    with TestClient(app, base_url="http://lake.internal:8765") as lan:
        assert lan.get("/api/catalog/schemas").status_code == 200
    with TestClient(app, base_url="http://other.internal") as other:
        assert other.get("/api/catalog/schemas").status_code == 421
