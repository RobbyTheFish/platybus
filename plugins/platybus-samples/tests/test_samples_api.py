"""Sample datasets through the hub API and the CLI."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from samples_testkit import SMALLEST
from typer.testing import CliRunner

from platybus.cli import app as cli_app
from platybus.hub import Hub
from platybus.server import create_app

HOST = "http://127.0.0.1"


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(Hub.init(tmp_path / "hub"), services=[]), base_url=HOST) as client:
        yield client


def test_datasets_are_listed(api: TestClient) -> None:
    datasets = {d["key"]: d for d in api.get("/api/datasets").json()}
    assert {"tpch", "jaffle_shop", "web_events", "taxi_trips"} <= set(datasets)
    tpch = datasets["tpch"]
    assert tpch["default_schema"] == "tpch" and tpch["size"]
    assert {t["name"] for t in tpch["tables"]} == set(SMALLEST["tpch"][1])
    scale = tpch["options_schema"]["properties"]["scale"]
    assert scale["default"] == 0.01 and scale["enum"] == [0.01, 0.1, 1.0]
    web = datasets["web_events"]["options_schema"]["properties"]
    assert web["days"]["maximum"] == 365 and web["users"]["minimum"] == 10


def test_load_tpch_into_a_project(api: TestClient) -> None:
    created = api.post("/api/projects", json={"id": "bench", "transform": "sql"})
    assert created.status_code == 201, created.text
    resp = api.post("/api/projects/bench/datasets/tpch:load", json={"options": {"scale": 0.01}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["dataset"] == "tpch" and body["schema"] == "tpch" and body["store"] == "lake"
    assert body["tables"] == SMALLEST["tpch"][1] and body["elapsed_ms"] > 0
    rows = api.post(
        "/api/projects/bench/sql", json={"sql": "select count(*) from tpch.lineitem"}
    ).json()["rows"]
    assert rows == [[60175]]


def test_invalid_options_are_400(api: TestClient) -> None:
    api.post("/api/projects", json={"id": "bench", "transform": "sql"})
    resp = api.post("/api/projects/bench/datasets/tpch:load", json={"options": {"scale": 3}})
    assert resp.status_code == 400
    assert "scale must be one of" in resp.json()["error"]["message"]
    resp = api.post("/api/projects/bench/datasets/nope:load", json={})
    assert resp.status_code == 404


def test_create_project_with_a_dataset(api: TestClient) -> None:
    resp = api.post(
        "/api/projects",
        json={
            "id": "clicks",
            "transform": "sql",
            "dataset": {
                "name": "web_events",
                "schema": "clicks",
                "options": {"days": 1, "users": 10},
            },
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["dataset_error"] is None
    assert body["dataset"]["schema"] == "clicks"
    assert body["dataset"]["tables"] == SMALLEST["web_events"][1]


# ---------------------------------------------------------------------- CLI
cli = CliRunner()


def test_cli_lists_datasets(project_dir: Path) -> None:
    result = cli.invoke(cli_app, ["datasets", "--json"])
    assert result.exit_code == 0, result.output
    keys = {d["key"] for d in json.loads(result.output)}
    assert {"tpch", "jaffle_shop", "web_events", "taxi_trips"} <= keys
    result = cli.invoke(cli_app, ["datasets"])
    assert result.exit_code == 0 and "taxi_trips" in result.output


def test_cli_loads_a_dataset(project_dir: Path) -> None:
    result = cli.invoke(
        cli_app,
        ["datasets", "load", "taxi_trips", "--set", "rows=100", "--schema", "rides", "--json"],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["schema"] == "rides" and data["tables"] == SMALLEST["taxi_trips"][1]
    result = cli.invoke(cli_app, ["datasets", "load", "jaffle_shop", "--set", "orders=50"])
    assert result.exit_code == 0, result.output
    assert "Loaded jaffle_shop" in result.output and "payments" in result.output


def test_cli_rejects_bad_options(project_dir: Path) -> None:
    result = cli.invoke(cli_app, ["datasets", "load", "taxi_trips", "--set", "rows"])
    assert result.exit_code != 0 and "key=value" in result.output
    result = cli.invoke(cli_app, ["datasets", "load", "taxi_trips", "--set", "rows=5"])
    assert result.exit_code != 0 and "rows" in result.output
