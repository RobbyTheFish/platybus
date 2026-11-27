from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from platybus.assistant.mcp import build_server, fixed
from platybus.assistant.service import install_skill, tool_context
from platybus.assistant.settings import save_config
from platybus.config import Project
from platybus.engine import Engine
from platybus.server import create_app


def _run(project: Project, engine: Engine, scenario: Any) -> Any:
    server = build_server(fixed(tool_context(project, engine)))

    async def main() -> Any:
        async with Client(server) as client:
            return await scenario(client)

    return asyncio.run(main())


def test_tools_over_mcp(assistant_project: Project, engine: Engine) -> None:
    engine.run("CREATE TABLE raw.items AS SELECT range AS id FROM range(3)")

    async def scenario(client: Client) -> Any:
        tools = await client.list_tools()
        ok = await client.call_tool("run_sql", {"sql": "select count(*) as n from raw.items"})
        refused = await client.call_tool("run_sql", {"sql": "drop table raw.items"})
        gated = await client.call_tool("save_dashboard", {"name": "x", "spec": {"title": "x"}})
        return tools, ok, refused, gated

    tools, ok, refused, gated = _run(assistant_project, engine, scenario)
    by_name = {t.name: t for t in tools.tools}
    assert {"list_schemas", "run_sql", "get_run", "read_server_log", "load_skill"} <= set(by_name)
    assert "save_dashboard" not in by_name
    assert by_name["run_sql"].annotations.read_only_hint is True
    assert by_name["run_sql"].input_schema["required"] == ["sql"]
    assert not ok.is_error and '"rows": [[3]]' in ok.content[0].text
    assert refused.is_error and "DROP" in refused.content[0].text
    assert gated.is_error and "disabled" in gated.content[0].text
    assert engine.execute("select count(*) from raw.items").scalar() == 3


def test_dashboard_writes_listed_when_allowed(assistant_project: Project, engine: Engine) -> None:
    project = save_config(assistant_project, {"allow_dashboard_writes": True})

    async def scenario(client: Client) -> Any:
        return await client.list_tools()

    tools = _run(project, engine, scenario)
    save = next(t for t in tools.tools if t.name == "save_dashboard")
    assert save.annotations.read_only_hint is False


def test_skills_as_prompts_and_resources(assistant_project: Project, engine: Engine) -> None:
    project = install_skill(assistant_project, "sql-analyst")

    async def scenario(client: Client) -> Any:
        prompts = await client.list_prompts()
        prompt = await client.get_prompt("sql-analyst")
        resources = await client.list_resources()
        resource = await client.read_resource("skill://sql-analyst")
        return prompts, prompt, resources, resource

    prompts, prompt, resources, resource = _run(project, engine, scenario)
    assert [p.name for p in prompts.prompts] == ["sql-analyst"]
    assert "SQL analyst" in prompt.messages[0].content.text
    assert [r.uri for r in resources.resources] == ["skill://sql-analyst"]
    assert "describe_table" in resource.contents[0].text


@pytest.fixture
def http(assistant_project: Project, engine: Engine) -> Iterator[TestClient]:
    app = create_app(assistant_project, engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as client:
        yield client


HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _rpc(client: TestClient, path: str, method: str, params: dict[str, Any], **headers: str) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post(path, json=body, headers={**HEADERS, **headers})


def test_streamable_http_endpoint(http: TestClient) -> None:
    init = _rpc(
        http,
        "/mcp/demo",
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert init.status_code == 200, init.text
    assert init.json()["result"]["serverInfo"]["name"] == "platybus"
    listed = _rpc(http, "/mcp/demo", "tools/list", {}, **{"mcp-protocol-version": "2025-06-18"})
    assert listed.status_code == 200, listed.text
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert "run_sql" in names


def test_mcp_endpoint_checks_the_host(http: TestClient) -> None:
    resp = http.post("/mcp/demo", json={}, headers={**HEADERS, "host": "evil.example.com"})
    assert resp.status_code == 421
    assert resp.json()["error"]["code"] == "untrusted_host"


def test_mcp_endpoint_requires_the_token(project_dir: Any, engine: Engine, llm: object) -> None:
    from platybus.config import load_project

    path = project_dir / "platybus.yml"
    path.write_text(
        path.read_text("utf-8") + "\nserver:\n  token: test-token-123\n", encoding="utf-8"
    )
    app = create_app(load_project(project_dir), engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/mcp/demo", json={}, headers=HEADERS).status_code == 401
