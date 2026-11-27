from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import Project, load_project

from .conftest import FakeLLM, call, say

runner = CliRunner()


def test_ask_streams_answer_and_summarizes_tools(
    project_dir: Path, assistant_project: Project, llm: FakeLLM
) -> None:
    llm.scripts = [call("run_sql", {"sql": "select 7 as n"}, "c1"), say("Seven.")]
    result = runner.invoke(app, ["assistant", "ask", "How many?"])
    assert result.exit_code == 0, result.output
    assert "Seven." in result.stdout
    assert "run_sql" in result.output and "1 row(s)" in result.output

    conversations = list((project_dir / ".platybus" / "assistant" / "conversations").glob("*.json"))
    assert len(conversations) == 1
    cid = conversations[0].stem
    llm.scripts = [say("Still seven.")]
    again = runner.invoke(app, ["assistant", "ask", "Sure?", "--conversation", cid, "--json"])
    assert again.exit_code == 0, again.output
    assert '"event": "done"' in again.stdout
    # The follow-up saw the whole conversation: question, tool round, answer, question.
    assert len(llm.requests[-1].turns) == 5


def test_ask_fails_when_not_configured(project_dir: Path) -> None:
    result = runner.invoke(app, ["assistant", "ask", "hi"])
    assert result.exit_code == 1
    assert "disabled" in result.output


def test_config_command(project_dir: Path, llm: FakeLLM) -> None:
    result = runner.invoke(
        app,
        ["assistant", "config", "--enable", "--provider", "fake", "--dashboard-writes", "--json"],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["enabled"] and data["provider"] == "fake" and data["allow_dashboard_writes"]
    llm.scripts = [say("OK")]
    tested = runner.invoke(app, ["assistant", "config", "--test"])
    assert tested.exit_code == 0, tested.output
    assert "model replied: OK" in tested.output
    project = load_project(project_dir)
    assert project.config.assistant.provider == "fake"


def test_skills_commands(project_dir: Path) -> None:
    market = runner.invoke(app, ["skills", "marketplace", "--json"])
    assert market.exit_code == 0, market.output
    assert "sql-analyst" in {s["name"] for s in json.loads(market.stdout)}

    assert runner.invoke(app, ["skills", "install", "sql-analyst"]).exit_code == 0
    assert (project_dir / "skills" / "sql-analyst" / "SKILL.md").is_file()
    assert runner.invoke(app, ["skills", "install", "data-quality"]).exit_code == 0
    assert runner.invoke(app, ["skills", "disable", "sql-analyst"]).exit_code == 0
    listed = json.loads(runner.invoke(app, ["skills", "--json"]).stdout)
    assert {s["name"]: s["enabled"] for s in listed} == {
        "data-quality": True,
        "sql-analyst": False,
    }
    assert runner.invoke(app, ["skills", "enable", "sql-analyst"]).exit_code == 0
    assert runner.invoke(app, ["skills", "remove", "sql-analyst"]).exit_code == 0
    assert not (project_dir / "skills" / "sql-analyst").exists()
    missing = runner.invoke(app, ["skills", "remove", "sql-analyst"])
    assert missing.exit_code == 1
