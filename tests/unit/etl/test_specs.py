from __future__ import annotations

from typing import Any

import pytest

from platybus.config import Project
from platybus.config.loader import validate_model
from platybus.config.pipelines import PipelineSpec
from platybus.config.schema import json_schemas
from platybus.errors import ConfigError, NotFoundError
from platybus.etl.specs import list_pipelines, load_pipeline, scan_pipelines
from tests.unit.etl.conftest import Writer


def _spec(**data: Any) -> PipelineSpec:
    return validate_model(PipelineSpec, {"name": "p", **data}, source="p.yml")


def test_minimal_and_seed_forms() -> None:
    spec = _spec(seeds=["orders", {"name": "raw_customers", "into": "raw.customers"}])
    assert [s.target for s in spec.seeds] == ["raw.orders", "raw.customers"]
    assert spec.transform is None
    assert spec.schedule is None


def test_extract_defaults_and_alias() -> None:
    spec = _spec(extract=[{"from": "shop", "table": "public.orders", "into": "raw.orders"}])
    step = spec.extract[0]
    assert step.from_ == "shop"
    assert step.mode == "full"
    assert step.retries == 2
    assert step.step_name == "raw.orders"
    dumped = spec.model_dump(by_alias=True, exclude_none=True)
    assert dumped["extract"][0]["from"] == "shop"


@pytest.mark.parametrize(
    ("step", "message"),
    [
        ({"mode": "incremental"}, "needs a cursor"),
        ({"mode": "merge"}, "needs a key"),
        ({"mode": "full", "cursor": "updated_at"}, "cursor is only used"),
        ({"query": "select 1", "table": "a.b"}, "only one of"),
        ({"table": "a.b", "format": "csv"}, "format applies only to path"),
        ({"into": "orders"}, "into"),
        ({"retries": 11}, "retries"),
    ],
)
def test_extract_invalid_combinations(step: dict[str, Any], message: str) -> None:
    base = {"from": "shop", "into": "raw.orders", **step}
    with pytest.raises(ConfigError, match=message):
        _spec(extract=[base])


def test_merge_key_list_and_incremental_upsert() -> None:
    spec = _spec(
        extract=[
            {"from": "s", "into": "raw.a", "mode": "merge", "key": ["id", "day"]},
            {"from": "s", "into": "raw.b", "mode": "incremental", "cursor": "ts", "key": "id"},
        ]
    )
    assert spec.extract[0].keys == ["id", "day"]
    assert spec.extract[1].keys == ["id"]


def test_schedule_validation() -> None:
    assert _spec(schedule=" 0 * * * * ").schedule == "0 * * * *"
    assert _spec(schedule="").schedule is None
    with pytest.raises(ConfigError, match="invalid cron"):
        _spec(schedule="every hour")
    with pytest.raises(ConfigError, match="invalid cron"):
        _spec(schedule="99 * * * *")


def test_checks_validation() -> None:
    spec = _spec(
        checks=[
            {"model": "marts.x", "not_null": ["a"], "unique": ["a", ["b", "c"]]},
            {"sql": "select 1 where false", "severity": "warn"},
        ]
    )
    assert spec.checks[1].severity == "warn"
    with pytest.raises(ConfigError, match="needs not_null"):
        _spec(checks=[{"model": "marts.x"}])
    with pytest.raises(ConfigError, match="need a model"):
        _spec(checks=[{"not_null": ["a"]}])
    with pytest.raises(ConfigError, match="severity"):
        _spec(checks=[{"sql": "select 1", "severity": "fatal"}])


def test_duplicate_targets_and_unknown_keys() -> None:
    with pytest.raises(ConfigError, match=r"both write raw.orders"):
        _spec(seeds=["orders"], extract=[{"from": "s", "into": "raw.orders"}])
    with pytest.raises(ConfigError, match="Extra inputs"):
        _spec(extrakt=[])


def test_load_pipelines_from_project(project: Project, write: Writer) -> None:
    write("pipelines/nameless.yml", "seeds: [orders]\n")
    write("pipelines/broken.yml", "name: broken\nmode: nope\n")
    names = [p.name for p in list_pipelines(project)]
    assert names == ["demo", "nameless"]  # invalid files are skipped
    scanned = {p.name: p for p in scan_pipelines(project)}
    assert scanned["broken"].error is not None
    assert "pipelines/broken.yml" in scanned["broken"].error
    with pytest.raises(ConfigError, match=r"broken.yml"):
        load_pipeline(project, "broken")
    with pytest.raises(NotFoundError, match="available: broken, demo, nameless"):
        load_pipeline(project, "missing")


def test_duplicate_pipeline_names(project: Project, write: Writer) -> None:
    write("pipelines/other.yml", "name: demo\n")
    with pytest.raises(ConfigError, match="defined twice"):
        list_pipelines(project)


def test_pipeline_json_schema() -> None:
    schema = json_schemas()["pipeline"]
    assert "extract" in schema["properties"]
    assert schema["$schema"].endswith("2020-12/schema")
