from __future__ import annotations

from fastapi.testclient import TestClient

from platybus.config import Project
from platybus.engine import Engine


def setup_tables(engine: Engine) -> None:
    engine.run(
        "create table marts.sales_daily as "
        "select d::date as day, 3::bigint as orders, 2.0 as revenue "
        "from range(date '2024-01-01', date '2024-01-05', interval 1 day) t(d)"
    )
    engine.run(
        "create table staging.stg_orders as "
        "select * from (values (1, 'ann', 10.0)) t(id, customer, amount)"
    )


def test_list_and_detail(client: TestClient, project: Project) -> None:
    (project.dashboards_dir / "broken.yml").write_text("title: [x\n", encoding="utf-8")
    body = client.get("/api/dashboards").json()
    assert body[0]["id"] == "broken"
    assert "invalid YAML" in body[0]["error"]
    assert body[1] == {
        "id": "sales",
        "title": "Sales",
        "description": "Demo dashboard built from marts.sales_daily.",
        "widget_count": 4,
        "error": None,
    }
    detail = client.get("/api/dashboards/sales").json()
    assert detail["refresh"] == "5m"
    assert detail["refresh_seconds"] == 300
    assert detail["filters"][0]["name"] == "period"
    kpi = detail["widgets"][0]
    assert kpi["id"] == "revenue"
    assert kpi["type"] == "kpi"
    assert kpi["width"] == 3
    assert kpi["queryable"] is True
    assert kpi["sql"].startswith("select sum(revenue)")
    assert kpi["spec"]["type"] == "kpi"
    assert kpi["spec"]["format"] == "number"
    assert client.get("/api/dashboards/broken").status_code == 400


def test_query_widget(client: TestClient, engine: Engine) -> None:
    setup_tables(engine)
    url = "/api/dashboards/sales/widgets/orders:query"
    resp = client.post(url, json={})
    assert resp.status_code == 200
    body = resp.json()
    assert body["widget_id"] == "orders"
    assert body["rows"] == [[12]]
    assert body["columns"] == [{"name": "value", "type": "HUGEINT"}]
    assert body["cached"] is False
    assert isinstance(body["snapshot_id"], int)
    assert body["params"] == {"period_from": "1900-01-01", "period_to": "2999-12-31"}
    assert client.post(url, json={}).json()["cached"] is True
    assert client.post(url, json={"force": True}).json()["cached"] is False
    ranged = client.post(
        url, json={"filters": {"period": {"from": "2024-01-02", "to": "2024-01-03"}}}
    ).json()
    assert ranged["rows"] == [[6]]


def test_query_widget_errors(client: TestClient, project: Project) -> None:
    (project.dashboards_dir / "md.yml").write_text(
        "title: M\nfilters: [{name: s, type: select, options: [a]}]\n"
        "widgets:\n  - {type: markdown, id: note, content: hi}\n"
        "  - {type: kpi, id: k, sql: 'select :s'}\n",
        encoding="utf-8",
    )
    assert client.post("/api/dashboards/nope/widgets/x:query", json={}).status_code == 404
    assert client.post("/api/dashboards/md/widgets/x:query", json={}).status_code == 404
    resp = client.post("/api/dashboards/md/widgets/note:query", json={})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"
    resp = client.post("/api/dashboards/md/widgets/k:query", json={"filters": {"s": "zzz"}})
    assert resp.status_code == 400
    resp = client.post("/api/dashboards/md/widgets/k:query", json={"force": "maybe"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    resp = client.post(
        "/api/dashboards/md/widgets/k:query",
        json={"filters": {"s": {"from": "2024-01-01", "to": "nope"}}},
    )
    assert resp.status_code == 422
    ok = client.post("/api/dashboards/md/widgets/k:query", json={"filters": {"s": "a"}})
    assert ok.json()["rows"] == [["a"]]


def test_filter_options(client: TestClient, engine: Engine, project: Project) -> None:
    setup_tables(engine)
    (project.dashboards_dir / "f.yml").write_text(
        "title: F\nfilters:\n"
        "  - {name: c, type: select, options_sql: 'select distinct customer from "
        "staging.stg_orders'}\n"
        "  - {name: t, type: text}\n",
        encoding="utf-8",
    )
    body = client.get("/api/dashboards/f/filters/c/options").json()
    assert body == {"name": "c", "options": ["ann"]}
    assert client.get("/api/dashboards/f/filters/t/options").status_code == 400
    assert client.get("/api/dashboards/f/filters/x/options").status_code == 404


def test_openapi_lists_dashboard_routes(client: TestClient) -> None:
    paths = client.get("/api/openapi.json").json()["paths"]
    assert "/api/projects/{project_id}/dashboards/{dashboard_id}/widgets/{widget_id}:query" in paths
    assert "/api/projects/{project_id}/dashboards/{dashboard_id}/filters/{name}/options" in paths
