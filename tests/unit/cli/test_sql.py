from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from platybus.cli import app

runner = CliRunner()


def test_sql_table_output(project_dir: Path) -> None:
    result = runner.invoke(app, ["sql", "select 42 as answer"])
    assert result.exit_code == 0, result.output
    assert "answer" in result.output
    assert "42" in result.output


def test_sql_json_output_and_persistence(project_dir: Path) -> None:
    create = runner.invoke(app, ["sql", "create table raw.t as select 1 as a"])
    assert create.exit_code == 0, create.output
    result = runner.invoke(app, ["sql", "select * from raw.t", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["columns"] == [{"name": "a", "type": "INTEGER"}]
    assert data["rows"] == [[1]]


def test_sql_csv_and_file(project_dir: Path) -> None:
    (project_dir / "q.sql").write_text("select 1 as a, 'x' as b", encoding="utf-8")
    result = runner.invoke(app, ["sql", "-f", "q.sql", "--format", "csv"])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ["a,b", "1,x"]


def test_sql_error_exit_code(project_dir: Path) -> None:
    result = runner.invoke(app, ["sql", "select * from raw.missing"])
    assert result.exit_code == 1
    assert "does not exist" in result.output


def test_sql_output_with_brackets_is_not_markup(project_dir: Path) -> None:
    """Regression: '[...]' in data or in an error message crashed Rich's markup parser."""
    result = runner.invoke(app, ["sql", "select '[/tmp/data]' as p, '[b]x' as q"])
    assert result.exit_code == 0, result.output
    assert "[/tmp/data]" in result.output and "[b]x" in result.output
    failed = runner.invoke(app, ["sql", "select * from read_csv('[/nope].csv')"])
    assert failed.exit_code == 1
    assert "[/nope]" in failed.output


def test_sql_outside_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["sql", "select 1"])
    assert result.exit_code == 1
    assert "platybus.yml" in result.output


def test_status_not_running(project_dir: Path) -> None:
    result = runner.invoke(app, ["status", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["running"] is False


def test_dev_openapi(tmp_path: Path) -> None:
    result = runner.invoke(app, ["dev", "openapi", "--out", str(tmp_path / "o.json")])
    assert result.exit_code == 0, result.output
    doc = json.loads((tmp_path / "o.json").read_text())
    assert "/api/projects/{project_id}/sql" in doc["paths"]
    assert "/api/projects/{project_id}/catalog/tables/{schema}/{table}" in doc["paths"]
