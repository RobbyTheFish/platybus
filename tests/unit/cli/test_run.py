from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from platybus import client as client_module
from platybus.cli import app

runner = CliRunner()


def test_run_json_and_history(project_dir: Path) -> None:
    result = runner.invoke(app, ["run", "demo", "--json"])
    assert result.exit_code == 0, result.output
    run = json.loads(result.stdout)
    assert run["status"] == "success"
    assert run["trigger"] == "cli"
    assert [s["kind"] for s in run["steps"]] == [
        "seed",
        "model",
        "model",
        "check",
        "check",
        "check",
    ]
    assert run["started_at"].startswith("20")

    listed = runner.invoke(app, ["runs", "--json"])
    assert listed.exit_code == 0, listed.output
    rows = json.loads(listed.stdout)
    assert [r["run_id"] for r in rows] == [run["run_id"]]
    assert set(rows[0]) == {
        "run_id", "pipeline", "trigger", "status", "started_at", "finished_at",
        "duration_ms", "error",
    }  # fmt: skip

    via_list = runner.invoke(app, ["runs", "list", "--pipeline", "demo", "--json"])
    assert json.loads(via_list.stdout)[0]["run_id"] == run["run_id"]

    shown = runner.invoke(app, ["runs", "show", run["run_id"], "--json"])
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.stdout)["steps"] == run["steps"]


def test_run_human_output(project_dir: Path) -> None:
    result = runner.invoke(app, ["run", "demo", "--select", "stg_orders"])
    assert result.exit_code == 0, result.output
    assert "Running pipeline demo" in result.output
    assert "staging.stg_orders" in result.output
    assert "marts.sales_daily" not in result.output
    assert "success" in result.output

    table = runner.invoke(app, ["runs"])
    assert table.exit_code == 0
    assert "demo" in table.output

    run_id = json.loads(runner.invoke(app, ["runs", "--json"]).stdout)[0]["run_id"]
    shown = runner.invoke(app, ["runs", "show", run_id, "--log"])
    assert shown.exit_code == 0, shown.output
    assert "seed orders" in shown.output
    assert "run finished" in shown.output


def test_failed_run_exit_code(project_dir: Path) -> None:
    (project_dir / "pipelines" / "bad.yml").write_text(
        "name: bad\nseeds: [orders]\nchecks:\n  - {model: raw.orders, unique: [customer]}\n",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "bad"])
    assert result.exit_code == 2
    assert "failed" in result.output
    as_json = runner.invoke(app, ["run", "bad", "--json"])
    assert as_json.exit_code == 2
    assert json.loads(as_json.stdout)["status"] == "failed"


def test_run_unknown_pipeline(project_dir: Path) -> None:
    result = runner.invoke(app, ["run", "nope"])
    assert result.exit_code == 1
    assert "pipeline 'nope' not found" in result.output


def test_runs_show_unknown(project_dir: Path) -> None:
    result = runner.invoke(app, ["runs", "show", "nope"])
    assert result.exit_code == 1
    assert "not found" in result.output


def test_empty_history(project_dir: Path) -> None:
    result = runner.invoke(app, ["runs"])
    assert result.exit_code == 0
    assert "no runs yet" in result.output


def test_pipelines_list(project_dir: Path) -> None:
    result = runner.invoke(app, ["pipelines", "--json"])
    assert result.exit_code == 0, result.output
    [demo] = json.loads(result.stdout)
    assert demo["name"] == "demo"
    assert demo["next_run_at"] is not None  # predicted from cron in local mode
    human = runner.invoke(app, ["pipelines"])
    assert human.exit_code == 0
    assert "demo" in human.output


def test_compile(project_dir: Path) -> None:
    result = runner.invoke(app, ["compile", "sales_daily"])
    assert result.exit_code == 0, result.output
    assert '"lake"."staging"."stg_orders"' in result.stdout
    as_json = runner.invoke(app, ["compile", "marts.sales_daily", "--json"])
    assert json.loads(as_json.stdout)["depends_on"] == ["staging.stg_orders"]
    missing = runner.invoke(app, ["compile", "nope"])
    assert missing.exit_code == 1


class _FakeRemote:
    """Replays a queued → running → success sequence like the HTTP API would."""

    target = "http://127.0.0.1:8801"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        step = {"name": "seed orders", "kind": "seed", "rows": 10, "duration_ms": 5.0,
                "message": None}  # fmt: skip
        self.polls = [
            {"status": "queued", "steps": []},
            {"status": "running", "steps": [{**step, "status": "skipped"}]},
            {"status": "success", "steps": [{**step, "status": "success"}]},
        ]

    def request(self, method: str, path: str, body: Any = None) -> Any:
        self.calls.append((method, path, body))
        if method == "POST":
            return {"run_id": "r1", "pipeline": "demo", "status": "queued"}
        poll = self.polls.pop(0)
        return {
            "run_id": "r1", "pipeline": "demo", "trigger": "cli", "started_at": "x",
            "finished_at": None, "duration_ms": 1.0, "error": None, "log": "", **poll,
        }  # fmt: skip


def test_remote_client_polls_until_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "POLL_INTERVAL", 0.0)
    fake = _FakeRemote()
    remote = client_module.RemoteClient("http://127.0.0.1:8801")
    monkeypatch.setattr(remote, "request", fake.request)
    seen: list[str] = []
    result = remote.run_pipeline(
        "demo", select=["stg_orders"], on_step=lambda s: seen.append(s["status"])
    )
    assert result["status"] == "success"
    assert seen == ["success"]  # reported once, when finished
    method, path, body = fake.calls[0]
    assert (method, path) == ("POST", "/api/pipelines/demo:run")
    assert body == {"full_refresh": False, "trigger": "cli", "select": ["stg_orders"]}
    assert fake.calls[1][1] == "/api/runs/r1"
