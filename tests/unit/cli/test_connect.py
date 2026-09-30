from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from platybus.cli import app

runner = CliRunner()


def _make_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("create table t (a integer)")
    con.execute("insert into t values (1), (2)")
    con.commit()
    con.close()


def test_connect_add_list_test_rm(project_dir: Path) -> None:
    _make_db(project_dir / "data" / "legacy.sqlite")
    original = (project_dir / "connections.yml").read_text(encoding="utf-8")

    added = runner.invoke(
        app, ["connect", "add", "legacy", "sqlite:///data/legacy.sqlite", "-d", "Old app"]
    )
    assert added.exit_code == 0, added.output
    assert "Added connection legacy" in added.output
    assert "OK" in added.output
    text = (project_dir / "connections.yml").read_text(encoding="utf-8")
    assert text.startswith(original.rstrip("\n"))  # template comments preserved

    listed = runner.invoke(app, ["connect", "list", "--json"])
    assert listed.exit_code == 0, listed.output
    assert json.loads(listed.stdout) == [
        {
            "name": "legacy",
            "scheme": "sqlite",
            "url": "sqlite:///data/legacy.sqlite",
            "description": "Old app",
            "strategy": "attach",
        }
    ]

    tested = runner.invoke(app, ["connect", "test", "legacy", "--json"])
    assert tested.exit_code == 0, tested.output
    [check] = json.loads(tested.stdout)
    assert check["name"] == "legacy" and check["ok"] is True

    queried = runner.invoke(app, ["sql", "select sum(a) as s from legacy.main.t", "--json"])
    assert queried.exit_code == 0, queried.output
    assert json.loads(queried.stdout)["rows"] == [[3]]

    removed = runner.invoke(app, ["connect", "rm", "legacy"])
    assert removed.exit_code == 0, removed.output
    assert (project_dir / "connections.yml").read_text(encoding="utf-8") == original


def test_connect_add_masks_and_keeps_placeholders(project_dir: Path) -> None:
    result = runner.invoke(
        app,
        [
            "connect",
            "add",
            "shop",
            "postgres://bob:${PG_PASSWORD}@127.0.0.1:1/shop?connect_timeout=1",
            "--no-test",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["check"] is None
    assert any("PG_PASSWORD" in w for w in data["warnings"])
    assert "${PG_PASSWORD}" in (project_dir / "connections.yml").read_text(encoding="utf-8")

    # env var missing -> test reports failure (exit 2) without a traceback
    tested = runner.invoke(app, ["connect", "test", "--json"])
    assert tested.exit_code == 2
    [check] = json.loads(tested.stdout)
    assert check["ok"] is False and "PG_PASSWORD" in check["message"]


def test_connect_errors(project_dir: Path) -> None:
    bad = runner.invoke(app, ["connect", "add", "x", "kafka://broker/t"])
    assert bad.exit_code == 1
    assert "no connector for scheme" in bad.output
    dup = runner.invoke(app, ["connect", "add", "x", "https://h/a.csv", "--no-test"])
    assert dup.exit_code == 0, dup.output
    again = runner.invoke(app, ["connect", "add", "x", "https://h/b.csv", "--no-test"])
    assert again.exit_code == 1 and "--force" in again.output
    missing = runner.invoke(app, ["connect", "rm", "nope"])
    assert missing.exit_code == 1 and "not defined" in missing.output
    missing_test = runner.invoke(app, ["connect", "test", "nope"])
    assert missing_test.exit_code == 1


def test_connect_list_empty(project_dir: Path) -> None:
    result = runner.invoke(app, ["connect", "list"])
    assert result.exit_code == 0
    assert "No connections yet" in result.output
