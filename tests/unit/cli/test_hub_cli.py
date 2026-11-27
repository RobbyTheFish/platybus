from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import load_project

runner = CliRunner()


@pytest.fixture
def hub_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "hub"
    result = runner.invoke(app, ["hub", "init", str(root)])
    assert result.exit_code == 0, result.output
    monkeypatch.chdir(root)
    return root


def invoke(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, result.output


def test_hub_init_and_info(hub_dir: Path) -> None:
    assert (hub_dir / "hub.yml").is_file()
    code, out = invoke("hub", "info", "--json")
    assert code == 0, out
    info = json.loads(out)
    assert info["name"] == "hub" and info["projects"] == [] and info["running"] is False
    code, out = invoke("hub", "init", str(hub_dir))
    assert code == 1 and "already a hub" in out


def test_commands_outside_a_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    code, out = invoke("projects")
    assert code == 1 and "not inside a hub" in out
    code, out = invoke("up", "--lite")
    assert code == 1 and "hub init" in out


def test_projects_create_list_delete(hub_dir: Path) -> None:
    code, out = invoke("projects")
    assert code == 0 and "no projects yet" in out
    code, out = invoke(
        "projects",
        "create",
        "shop",
        "--title",
        "Shop analytics",
        "--store",
        "duckdb",
        "--transform",
        "sql",
        "--template",
        "demo",
        "--json",
    )
    assert code == 0, out
    created = json.loads(out)
    assert created["id"] == "shop" and created["store_check"]["ok"] is True
    project = load_project(hub_dir / "projects" / "shop")
    assert project.title == "Shop analytics" and project.default_store == "warehouse"
    assert project.stores["warehouse"].type == "duckdb"

    code, out = invoke("projects", "--json")
    rows = json.loads(out)
    assert [(r["id"], r["store"], r["transform"]) for r in rows] == [("shop", "duckdb", "sql")]

    code, out = invoke("projects", "create", "shop")
    assert code == 1 and "already exists" in out
    code, out = invoke("projects", "create", "Bad_Id")
    assert code == 1 and "invalid project id" in out
    code, out = invoke("projects", "create", "x-y-z", "--set", "novalue")
    assert code == 1 and "key=value" in out

    code, out = invoke("projects", "delete", "shop")
    assert code == 1 and "--yes" in out
    code, out = invoke("projects", "delete", "shop", "--yes")
    assert code == 0, out
    assert not (hub_dir / "projects" / "shop").exists()


def test_project_selection_inside_a_hub(hub_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("alpha", "beta"):
        code, out = invoke("projects", "create", name, "--transform", "sql", "--template", "demo")
        assert code == 0, out
    # two projects: commands in the hub root need --project
    code, out = invoke("sql", "select 1")
    assert code == 1 and "--project" in out
    code, out = invoke("-P", "alpha", "run", "demo", "--json")
    assert code == 0, out
    assert json.loads(out)["status"] == "success"
    code, out = invoke(
        "-P", "alpha", "sql", "select count(*) as n from marts.sales_daily", "--json"
    )
    assert json.loads(out)["rows"] == [[5]]
    # beta is a different lake
    code, out = invoke("-P", "beta", "sql", "select count(*) from marts.sales_daily")
    assert code == 1 and "does not exist" in out
    # the environment variable and the working directory select a project too
    monkeypatch.setenv("PLATYBUS_PROJECT", "alpha")
    code, out = invoke("pipelines", "--json")
    assert code == 0 and json.loads(out)[0]["name"] == "demo"
    monkeypatch.delenv("PLATYBUS_PROJECT")
    monkeypatch.chdir(hub_dir / "projects" / "beta" / "models")
    code, out = invoke("sql", "select current_database() as db", "--json")
    assert code == 0 and json.loads(out)["rows"] == [["lake"]]
    code, out = invoke("-P", "ghost", "sql", "select 1")
    assert code == 1 and "does not exist" in out


def test_stores_commands(hub_dir: Path) -> None:
    invoke("projects", "create", "shop", "--transform", "sql")
    code, out = invoke("-P", "shop", "stores", "--json")
    assert code == 0, out
    assert [(s["name"], s["type"], s["primary"]) for s in json.loads(out)] == [
        ("lake", "ducklake", True)
    ]
    code, out = invoke("stores", "types", "--json")
    assert {t["key"] for t in json.loads(out)} >= {"ducklake", "duckdb"}

    code, out = invoke("-P", "shop", "stores", "add", "wh", "duckdb", "--set", "path=data/wh.db")
    assert code == 0, out
    text = (hub_dir / "projects/shop/stores.yml").read_text(encoding="utf-8")
    assert "path: data/wh.db" in text and "default: lake" in text
    code, out = invoke("-P", "shop", "stores", "test", "--json")
    assert code == 0 and [c["ok"] for c in json.loads(out)] == [True, True]

    # a store that cannot be attached is not kept
    code, out = invoke(
        "-P", "shop", "stores", "add", "bad", "duckdb", "--set", "path=platybus.yml/x/y.db"
    )
    assert code != 0 and "cannot attach store" in out
    assert "bad" not in (hub_dir / "projects/shop/stores.yml").read_text(encoding="utf-8")
    code, out = invoke("-P", "shop", "stores", "add", "x", "oracle")
    assert code == 1 and "unknown store type" in out
    code, out = invoke("-P", "shop", "stores", "add", "x", "duckdb", "--sandbox")
    assert code == 1 and "no sandbox preset" in out

    code, out = invoke("-P", "shop", "stores", "rm", "lake")
    assert code == 1 and "primary store" in out
    code, out = invoke("-P", "shop", "stores", "rm", "wh")
    assert code == 0, out
    assert list(load_project(hub_dir / "projects" / "shop").stores) == ["lake"]


def test_status_in_a_hub(hub_dir: Path) -> None:
    invoke("projects", "create", "shop", "--transform", "sql")
    code, out = invoke("status", "--json")
    assert code == 0, out
    status = json.loads(out)
    assert status["kind"] == "hub" and status["projects"] == ["shop"]
    assert status["running"] is False


def test_standalone_project_still_works(project_dir: Path) -> None:
    """A project directory outside any hub behaves as before."""
    code, out = invoke("status", "--json")
    assert code == 0 and json.loads(out)["kind"] == "project"
    code, out = invoke("stores", "--json")
    assert code == 0 and json.loads(out)[0]["name"] == "lake"
    code, out = invoke("projects")
    assert code == 1 and "not inside a hub" in out


def test_errors_are_not_hard_wrapped(capsys: pytest.CaptureFixture[str]) -> None:
    """Regression: piped (non-terminal) errors were wrapped at 80 columns, splitting words."""
    from platybus.cli._output import fail

    message = "/very/long/" + "x" * 120 + " is already a hub"
    fail(message)
    err = capsys.readouterr().err
    assert message in err and err.count("\n") == 1
