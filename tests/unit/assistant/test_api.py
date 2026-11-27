from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from platybus.config import Project
from platybus.engine import Engine
from platybus.server import create_app
from platybus.server.routers.assistant import stream_events

from .conftest import FakeLLM, call, say


@pytest.fixture
def client(assistant_project: Project, engine: Engine) -> Iterator[TestClient]:
    app = create_app(assistant_project, engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for chunk in text.strip().split("\n\n"):
        lines = chunk.splitlines()
        if not lines or lines[0].startswith(":"):
            continue
        name = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append((name, data))
    return events


def test_providers_and_config(client: TestClient) -> None:
    providers = {p["key"]: p for p in client.get("/api/assistant/providers").json()}
    assert providers["fake"]["default_model"] == "fake-model"
    assert providers["anthropic"]["default_model"] == "claude-sonnet-5-5"
    assert "claude-opus-5-5" in providers["anthropic"]["models"]
    assert providers["anthropic"]["requires_key"] is True
    assert providers["ollama"]["requires_key"] is False

    config = client.get("/api/projects/demo/assistant/config").json()
    assert config["enabled"] is True and config["provider"] == "fake"
    assert config["configured"] is True and config["problems"] == []

    body = {
        "enabled": True,
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "settings": {"api_key": "sk-ant-secret-value-1"},
        "allow_dashboard_writes": True,
        "max_steps": 5,
        "row_limit": 50,
        "skills_enabled": [],
        "marketplace_url": None,
    }
    saved = client.put("/api/projects/demo/assistant/config", json=body)
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert data["settings"] == {"api_key": "********"}
    assert "sk-ant-secret-value-1" not in saved.text
    assert data["model"] == "claude-opus-5-5" and data["max_steps"] == 5
    assert data["configured"] is True

    # The UI sends the masked value back: the key is kept.
    again = client.put(
        "/api/projects/demo/assistant/config", json={**body, "settings": {"api_key": "********"}}
    )
    assert again.json()["settings"] == {"api_key": "********"}

    bad = client.put("/api/projects/demo/assistant/config", json={"max_steps": 0})
    assert bad.status_code == 422


def test_config_test_endpoint(client: TestClient, llm: FakeLLM) -> None:
    llm.scripts = [say("OK")]
    result = client.post("/api/projects/demo/assistant/config:test").json()
    assert result == {"ok": True, "message": "model replied: OK", "model": "fake-model"}
    llm.scripts = []
    failed = client.post("/api/projects/demo/assistant/config:test").json()
    assert failed["ok"] is False and "no script" in failed["message"]


def test_conversation_crud(client: TestClient) -> None:
    base = "/api/projects/demo/assistant/conversations"
    created = client.post(base, json={"title": "Revenue questions"})
    assert created.status_code == 201
    conv = created.json()
    assert conv["title"] == "Revenue questions" and conv["message_count"] == 0
    untitled = client.post(base).json()
    assert untitled["title"] == "New conversation"

    listed = client.get(base).json()
    assert {c["id"] for c in listed} == {conv["id"], untitled["id"]}
    renamed = client.patch(f"{base}/{conv['id']}", json={"title": "Renamed"}).json()
    assert renamed["title"] == "Renamed"
    detail = client.get(f"{base}/{conv['id']}").json()
    assert detail["messages"] == [] and detail["title"] == "Renamed"

    assert client.delete(f"{base}/{conv['id']}").status_code == 204
    missing = client.get(f"{base}/{conv['id']}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"
    assert client.get(f"{base}/..%2F..%2Fplatybus").status_code == 404


def test_send_message_streams_events(client: TestClient, llm: FakeLLM) -> None:
    llm.scripts = [
        call("run_sql", {"sql": "select 1 as one"}, "c1", text="Checking."),
        say("One."),
    ]
    base = "/api/projects/demo/assistant/conversations"
    cid = client.post(base).json()["id"]
    resp = client.post(f"{base}/{cid}/messages", json={"content": "How much is one?"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    names = [n for n, _ in events]
    assert names == ["message", "text", "tool_call", "tool_result", "text", "done"]
    assert events[0][1]["role"] == "user"
    assert events[2][1] == {"id": "c1", "name": "run_sql", "input": {"sql": "select 1 as one"}}
    result = events[3][1]
    assert result["ok"] is True and result["data"]["kind"] == "table"
    assert result["data"]["rows"] == [[1]]
    assert events[-1][1]["stop_reason"] == "end_turn"

    detail = client.get(f"{base}/{cid}").json()
    assert detail["title"] == "How much is one?"
    user, assistant = detail["messages"]
    assert user["role"] == "user" and assistant["role"] == "assistant"
    assert "meta" not in assistant
    assert [b["type"] for b in assistant["content"]] == ["text", "tool_call", "tool_result", "text"]
    summary = client.get(base).json()[0]
    assert summary["message_count"] == 2


def test_send_message_errors_before_streaming(
    client: TestClient, assistant_project: Project, llm: FakeLLM
) -> None:
    base = "/api/projects/demo/assistant/conversations"
    missing = client.post(f"{base}/0123456789abcdef/messages", json={"content": "hi"})
    assert missing.status_code == 404
    cid = client.post(base).json()["id"]
    client.put("/api/projects/demo/assistant/config", json={"enabled": False})
    resp = client.post(f"{base}/{cid}/messages", json={"content": "hi"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "assistant_not_configured"


def test_stream_error_event(client: TestClient, llm: FakeLLM) -> None:
    base = "/api/projects/demo/assistant/conversations"
    cid = client.post(base).json()["id"]
    llm.scripts = []  # the fake provider fails
    events = parse_sse(client.post(f"{base}/{cid}/messages", json={"content": "hi"}).text)
    assert [n for n, _ in events] == ["message", "error"]
    assert events[1][1]["code"] == "assistant_error"


def test_stream_bridge_sets_cancel_when_the_client_goes_away() -> None:
    cancel = threading.Event()
    stopped = threading.Event()

    def events() -> Iterator[tuple[str, dict[str, Any]]]:
        yield "text", {"delta": "a"}
        while not cancel.is_set():  # the agent loop checks the flag between steps
            time.sleep(0.01)
        stopped.set()

    async def consume() -> bytes:
        stream = stream_events(events(), cancel)
        first = await stream.__anext__()
        await stream.aclose()  # what Starlette does when the client disconnects
        return first

    first = asyncio.run(consume())
    assert first.startswith(b"event: text")
    assert stopped.wait(5)


def test_skills_endpoints(client: TestClient, project_dir: Path) -> None:
    market = client.get("/api/skills/marketplace", params={"project": "demo"}).json()
    by_name = {s["name"]: s for s in market}
    assert by_name["sql-analyst"]["source"] == "bundled"
    assert by_name["sql-analyst"]["installed"] is False

    created = client.post("/api/projects/demo/skills", json={"name": "sql-analyst"})
    assert created.status_code == 201, created.text
    skill = created.json()
    assert skill["enabled"] is True and skill["content"].startswith("---\n")
    assert client.post("/api/projects/demo/skills", json={"name": "sql-analyst"}).status_code == 409
    assert {s["name"]: s for s in client.get("/api/skills/marketplace").json()}["sql-analyst"][
        "installed"
    ]

    custom = (
        "---\nname: my-skill\ntitle: Mine\ndescription: Custom.\nversion: 0.1.0\ntags: []\n---\n\n"
        "Do things.\n"
    )
    assert (
        client.post(
            "/api/projects/demo/skills", json={"name": "my-skill", "content": custom}
        ).status_code
        == 201
    )
    bad = client.post("/api/projects/demo/skills", json={"name": "other", "content": custom})
    assert bad.status_code == 400

    listed = client.get("/api/projects/demo/skills").json()
    assert [s["name"] for s in listed] == ["my-skill", "sql-analyst"]

    disabled = client.patch("/api/projects/demo/skills/sql-analyst", json={"enabled": False})
    assert disabled.json()["enabled"] is False
    config = client.get("/api/projects/demo/assistant/config").json()
    assert config["skills_enabled"] == ["my-skill"]

    edited = client.patch(
        "/api/projects/demo/skills/my-skill",
        json={"content": custom.replace("Do things.", "Do other things.")},
    ).json()
    assert "Do other things." in edited["content"]
    detail = client.get("/api/projects/demo/skills/my-skill").json()
    assert detail["content"] == edited["content"]

    assert client.delete("/api/projects/demo/skills/my-skill").status_code == 204
    assert client.get("/api/projects/demo/skills/my-skill").status_code == 404
    assert not (project_dir / "skills" / "my-skill").exists()


def test_mcp_info(client: TestClient, project_dir: Path) -> None:
    info = client.get("/api/projects/demo/assistant/mcp").json()
    assert info["http_url"] == "http://127.0.0.1/mcp/demo"
    assert info["stdio"] == {"command": "platybus", "args": ["mcp", "--project", str(project_dir)]}
    tools = {t["name"]: t for t in info["tools"]}
    assert tools["run_sql"]["read_only"] is True
    assert "save_dashboard" not in tools
    desktop = json.loads(info["client_snippets"]["claude_desktop"])
    assert desktop["mcpServers"]["platybus-demo"]["command"] == "platybus"
    cursor = json.loads(info["client_snippets"]["cursor"])
    assert cursor["mcpServers"]["platybus-demo"]["url"] == info["http_url"]
