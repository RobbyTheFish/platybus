from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from platybus.assistant.service import tool_context
from platybus.assistant.settings import save_config
from platybus.assistant.tools import ToolContext, available_tools, run_tool
from platybus.config import Project
from platybus.engine import Engine
from platybus.log import _remember

SECRET = "sk-test-0123456789abcdef"


@pytest.fixture
def ctx(assistant_project: Project, engine: Engine) -> ToolContext:
    engine.run("CREATE TABLE raw.orders AS SELECT range AS id, range * 10 AS amount FROM range(50)")
    return tool_context(assistant_project, engine)


def test_catalog_tools(ctx: ToolContext) -> None:
    schemas = run_tool(ctx, "list_schemas", {})
    assert schemas.ok
    names = {s["name"] for s in schemas.data["value"]["stores"][0]["schemas"]}  # type: ignore[index]
    assert {"raw", "staging", "marts"} <= names

    tables = run_tool(ctx, "list_tables", {"schema": "raw"})
    assert tables.ok and "raw.orders" in tables.content

    described = run_tool(ctx, "describe_table", {"table": "orders"})
    assert described.ok, described.content
    value = described.data["value"]  # type: ignore[index]
    assert [c["name"] for c in value["columns"]] == ["id", "amount"]
    assert len(value["sample"]["rows"]) == 5

    missing = run_tool(ctx, "describe_table", {"table": "raw.nope"})
    assert not missing.ok and "does not exist" in missing.summary


def test_run_sql_returns_a_table_capped_by_row_limit(
    assistant_project: Project, engine: Engine
) -> None:
    project = save_config(assistant_project, {"row_limit": 7})
    ctx = tool_context(project, engine)
    result = run_tool(ctx, "run_sql", {"sql": "select * from range(100)", "limit": 50})
    assert result.ok
    assert result.data is not None and result.data["kind"] == "table"
    assert result.data["row_count"] == 7 and result.data["truncated"] is True
    assert result.data["sql"] == "select * from range(100)"
    assert "only the first 7" in result.content

    smaller = run_tool(ctx, "run_sql", {"sql": "select * from range(100)", "limit": 3})
    assert smaller.data is not None and smaller.data["row_count"] == 3


@pytest.mark.parametrize(
    "sql",
    [
        "drop table raw.orders",
        "insert into raw.orders values (1, 2)",
        "create table raw.x as select 1",
        "select * from read_text('.env')",
    ],
)
def test_run_sql_refuses_non_select(ctx: ToolContext, engine: Engine, sql: str) -> None:
    result = run_tool(ctx, "run_sql", {"sql": sql})
    assert not result.ok
    assert engine.execute("select count(*) from raw.orders").scalar() == 50


def test_run_sql_query_error_is_a_failed_result(ctx: ToolContext) -> None:
    result = run_tool(ctx, "run_sql", {"sql": "select * from raw.nope"})
    assert not result.ok and "nope" in result.content


def test_secrets_are_masked_in_tool_output(
    project_dir: Path, assistant_project: Project, engine: Engine
) -> None:
    (project_dir / ".env").write_text(f"SHOP_API_TOKEN={SECRET}\n", encoding="utf-8")
    from platybus.config import load_project

    ctx = tool_context(load_project(project_dir), engine)
    result = run_tool(ctx, "run_sql", {"sql": f"select '{SECRET}' as leaked, 'ok' as fine"})
    assert result.ok
    assert SECRET not in result.content
    assert SECRET not in str(result.data)
    assert "***" in result.content and "ok" in result.content

    _remember(f"connecting with token {SECRET} to postgres://bob:hunter22@db/shop\n")
    log = run_tool(ctx, "read_server_log", {"tail": 50, "grep": "connecting"})
    assert log.ok and log.data is not None and log.data["kind"] == "log"
    joined = "\n".join(log.data["lines"])
    assert "connecting" in joined
    assert SECRET not in joined and "hunter22" not in joined


def test_invalid_input_and_unknown_tool(ctx: ToolContext) -> None:
    bad = run_tool(ctx, "run_sql", {"query": "select 1"})
    assert not bad.ok and bad.summary == "invalid input"
    unknown = run_tool(ctx, "drop_everything", {})
    assert not unknown.ok and "unknown tool" in unknown.summary


def test_tool_output_is_size_limited(assistant_project: Project, engine: Engine) -> None:
    project = save_config(assistant_project, {"tool_output_chars": 1000})
    ctx = tool_context(project, engine)
    result = run_tool(ctx, "run_sql", {"sql": "select repeat('x', 5000) as big"})
    assert result.ok
    assert len(result.content) < 1200 and "truncated" in result.content


DASHBOARD = {
    "title": "Orders",
    "widgets": [
        {"type": "kpi", "title": "Orders", "sql": "select count(*) from raw.orders"},
        {
            "type": "line",
            "title": "Amount",
            "sql": "select id, amount::int as amount from raw.orders where id > :min_id",
        },
    ],
}


def test_dashboard_writes_are_gated(ctx: ToolContext, project_dir: Path) -> None:
    assert "save_dashboard" not in {t.spec.name for t in available_tools(ctx.config)}
    refused = run_tool(ctx, "save_dashboard", {"name": "orders", "spec": DASHBOARD})
    assert not refused.ok and "disabled" in refused.summary
    assert not (project_dir / "dashboards" / "orders.yml").exists()


def test_save_dashboard_validates_and_writes(
    assistant_project: Project, engine: Engine, project_dir: Path
) -> None:
    project = save_config(assistant_project, {"allow_dashboard_writes": True})
    ctx = tool_context(project, engine)
    assert "save_dashboard" in {t.spec.name for t in available_tools(ctx.config)}

    invalid = run_tool(ctx, "save_dashboard", {"name": "bad", "spec": {"widgets": []}})
    assert not invalid.ok and "title" in invalid.content
    writes = run_tool(
        ctx,
        "save_dashboard",
        {
            "name": "bad",
            "spec": {"title": "x", "widgets": [{"type": "kpi", "sql": "drop table t"}]},
        },
    )
    assert not writes.ok and "read-only" in writes.content

    saved = run_tool(ctx, "save_dashboard", {"name": "orders", "spec": DASHBOARD})
    assert saved.ok, saved.content
    assert saved.data == {
        "kind": "dashboard",
        "name": "orders",
        "title": "Orders",
        "path": "dashboards/orders.yml",
        "url": f"/p/{project.name}/dashboards/orders",
    }
    written = yaml.safe_load((project_dir / "dashboards" / "orders.yml").read_text("utf-8"))
    assert written == DASHBOARD

    again = run_tool(ctx, "save_dashboard", {"name": "orders", "spec": yaml.safe_dump(DASHBOARD)})
    assert again.ok and "updated" in again.summary

    listed = run_tool(ctx, "list_dashboards", {})
    names = [d["name"] for d in listed.data["value"]["dashboards"]]  # type: ignore[index]
    assert "orders" in names
    got = run_tool(ctx, "get_dashboard", {"name": "orders"})
    assert got.ok and got.data is not None and got.data["kind"] == "dashboard"
    assert "Amount" in got.content


def test_pipeline_and_run_tools(ctx: ToolContext) -> None:
    pipelines = run_tool(ctx, "list_pipelines", {})
    assert pipelines.ok
    runs = run_tool(ctx, "list_runs", {"limit": 5})
    assert runs.ok and runs.data == {"kind": "json", "value": {"runs": []}}
    missing = run_tool(ctx, "get_run", {"run_id": "nope"})
    assert not missing.ok and "not found" in missing.summary
