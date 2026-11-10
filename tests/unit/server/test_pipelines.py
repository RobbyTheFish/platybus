from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from platybus.scheduler import PipelineService

RUN_SUMMARY_KEYS = {
    "run_id",
    "pipeline",
    "trigger",
    "status",
    "started_at",
    "finished_at",
    "duration_ms",
    "error",
}
MODEL_KEYS = {"name", "schema", "materialized", "depends_on", "path", "tags"}


def _wait(client: TestClient, run_id: str, timeout: float = 60) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body: dict[str, Any] = client.get(f"/api/runs/{run_id}").json()
        if body["status"] in ("success", "failed"):
            return body
        time.sleep(0.1)
    raise AssertionError(f"run {run_id} did not finish")


def test_list_pipelines_shape(client: TestClient) -> None:
    resp = client.get("/api/pipelines")
    assert resp.status_code == 200
    [demo] = resp.json()
    assert demo["name"] == "demo"
    assert demo["schedule"] == "0 * * * *"
    assert demo["last_run"] is None
    assert demo["steps"] == {"seeds": 1, "extract": 0, "models": 2, "checks": 3}
    assert "next_run_at" in demo  # null: scheduler not started in this fixture
    assert demo["error"] is None


def test_run_pipeline_flow(client: TestClient) -> None:
    resp = client.post("/api/pipelines/demo:run", json={})
    assert resp.status_code == 202
    queued = resp.json()
    assert queued["pipeline"] == "demo"
    assert queued["status"] == "queued"
    detail = _wait(client, queued["run_id"])
    assert detail["status"] == "success", detail["error"]
    assert set(detail) >= RUN_SUMMARY_KEYS
    assert detail["trigger"] == "manual"
    assert isinstance(detail["duration_ms"], float)
    assert detail["steps"][0] == {
        "name": "seed orders",
        "kind": "seed",
        "status": "success",
        "rows": 10,
        "duration_ms": detail["steps"][0]["duration_ms"],
        "message": "seeds/orders.csv -> raw.orders",
    }
    assert {s["kind"] for s in detail["steps"]} == {"seed", "model", "check"}
    assert "run finished: success" in detail["log"]

    runs = client.get("/api/runs", params={"pipeline": "demo"}).json()
    assert [r["run_id"] for r in runs] == [queued["run_id"]]
    assert set(runs[0]) == RUN_SUMMARY_KEYS
    assert client.get("/api/runs", params={"status": "failed"}).json() == []

    [pipeline] = client.get("/api/pipelines").json()
    assert pipeline["last_run"]["run_id"] == queued["run_id"]


def test_run_with_select_and_no_body(client: TestClient) -> None:
    resp = client.post("/api/pipelines/demo:run")
    assert resp.status_code == 202
    _wait(client, resp.json()["run_id"])
    resp = client.post(
        "/api/pipelines/demo:run",
        json={"select": ["stg_orders"], "full_refresh": True, "trigger": "cli"},
    )
    assert resp.status_code == 202
    detail = _wait(client, resp.json()["run_id"])
    assert detail["trigger"] == "cli"
    assert detail["select"] == ["stg_orders"]
    assert [s["name"] for s in detail["steps"] if s["kind"] == "model"] == ["staging.stg_orders"]


def test_run_errors(client: TestClient) -> None:
    missing = client.post("/api/pipelines/nope:run", json={})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    bad = client.post("/api/pipelines/demo:run", json={"select": "not-a-list"})
    assert bad.status_code == 422
    extra = client.post("/api/pipelines/demo:run", json={"unknown": 1})
    assert extra.status_code == 422
    assert client.get("/api/runs", params={"status": "weird"}).status_code == 422
    assert client.get("/api/runs", params={"limit": 0}).status_code == 422
    assert client.get("/api/runs/unknown").status_code == 404
    assert client.get("/api/pipelines/unknown").status_code == 404


def test_run_conflict(client: TestClient) -> None:
    from platybus.etl import LOCKS

    assert LOCKS.reserve("demo")
    try:
        resp = client.post("/api/pipelines/demo:run", json={})
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "already_exists"
    finally:
        LOCKS.release("demo")


def test_failed_run_reports_error(client: TestClient, project_dir: Path) -> None:
    (project_dir / "pipelines" / "bad.yml").write_text(
        "name: bad\nseeds: [missing]\n", encoding="utf-8"
    )
    resp = client.post("/api/pipelines/bad:run", json={})
    detail = _wait(client, resp.json()["run_id"])
    assert detail["status"] == "failed"
    assert "seeds/missing.csv" in detail["error"]
    assert detail["steps"][0]["status"] == "failed"


def test_invalid_pipeline_listed_with_error(client: TestClient, project_dir: Path) -> None:
    (project_dir / "pipelines" / "broken.yml").write_text(
        "name: broken\nfoo: 1\n", encoding="utf-8"
    )
    rows = {p["name"]: p for p in client.get("/api/pipelines").json()}
    assert rows["broken"]["error"] is not None
    assert rows["broken"]["steps"] == {"seeds": 0, "extract": 0, "models": 0, "checks": 0}
    resp = client.post("/api/pipelines/broken:run", json={})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "config_error"


def test_pipeline_detail(client: TestClient) -> None:
    body = client.get("/api/pipelines/demo").json()
    assert body["name"] == "demo"
    assert body["spec"]["seeds"] == [{"name": "orders"}]
    assert body["spec"]["transform"]["select"] == ["staging.*", "marts.*"]
    assert [m["name"] for m in body["models"]] == ["stg_orders", "sales_daily"]
    assert set(body["models"][0]) >= MODEL_KEYS


def test_models_endpoints(client: TestClient) -> None:
    models = client.get("/api/models").json()
    assert [(m["schema"], m["name"]) for m in models] == [
        ("staging", "stg_orders"),
        ("marts", "sales_daily"),
    ]
    daily = models[1]
    assert daily["materialized"] == "table"
    assert daily["depends_on"] == ["staging.stg_orders"]
    assert daily["path"] == "models/marts/sales_daily.sql"
    assert daily["tags"] == []
    detail = client.get("/api/models/marts/sales_daily").json()
    assert "{{ ref('stg_orders') }}" in detail["sql"]
    assert '"lake"."staging"."stg_orders"' in detail["compiled_sql"]
    assert client.get("/api/models/marts/nope").status_code == 404


def test_service_started_with_app(project_dir: Path) -> None:
    from platybus.config import load_project
    from platybus.server import create_app

    project = load_project(project_dir)
    app = create_app(project)
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        svc = app.state.ctx.services["scheduler"]
        assert isinstance(svc, PipelineService)
        [demo] = test_client.get("/api/pipelines").json()
        assert demo["next_run_at"] is not None


def test_openapi_lists_pipeline_routes(client: TestClient) -> None:
    paths = client.get("/api/openapi.json").json()["paths"]
    for path in (
        "/api/projects/{project_id}/pipelines",
        "/api/projects/{project_id}/pipelines/{name}",
        "/api/projects/{project_id}/pipelines/{name}:run",
        "/api/projects/{project_id}/runs",
        "/api/projects/{project_id}/runs/{run_id}",
        "/api/projects/{project_id}/models",
        "/api/projects/{project_id}/models/{schema}/{name}",
    ):
        assert path in paths
    assert "202" in paths["/api/projects/{project_id}/pipelines/{name}:run"]["post"]["responses"]
