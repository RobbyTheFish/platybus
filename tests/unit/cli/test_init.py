from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from platybus import __version__
from platybus.cli import app
from platybus.config import load_project

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_init_creates_valid_project(tmp_path: Path) -> None:
    target = tmp_path / "my-lake"
    result = runner.invoke(app, ["init", str(target)])
    assert result.exit_code == 0, result.output
    project = load_project(target)
    assert project.name == "my-lake"
    model = (target / "models" / "marts" / "sales_daily.sql").read_text(encoding="utf-8")
    assert "{{ ref('stg_orders') }}" in model


def test_init_json(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", str(tmp_path / "x"), "--name", "lake1", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["name"] == "lake1"
    assert "platybus.yml" in data["files"]


def test_init_refuses_non_empty(tmp_path: Path) -> None:
    (tmp_path / "file.txt").write_text("x")
    result = runner.invoke(app, ["init", str(tmp_path)])
    assert result.exit_code == 1
    assert "not empty" in result.output
    assert runner.invoke(app, ["init", str(tmp_path), "--force"]).exit_code == 0


def test_init_unknown_example(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", str(tmp_path / "x"), "--example", "nope"])
    assert result.exit_code == 1
    assert "unknown example" in result.output


def test_dev_schema_out(tmp_path: Path) -> None:
    result = runner.invoke(app, ["dev", "schema", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    schema = json.loads((tmp_path / "platybus.schema.json").read_text())
    assert schema["$schema"].endswith("2020-12/schema")
