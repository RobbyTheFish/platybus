from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from platybus.config import load_project
from platybus.datasets import DatasetContext, DatasetSpec, DatasetTable
from platybus.errors import (
    AlreadyExistsError,
    CatalogError,
    ConfigError,
    InvalidRequestError,
    NotFoundError,
)
from platybus.etl.sql import create_table_as
from platybus.hub import Hub, set_project_metadata, slugify_project_id, validate_project_id
from platybus.hub import service as hub_service
from platybus.plugins import Plugin, register_plugin, unregister_plugin
from platybus.server.context import HubContext


def _load_numbers(ctx: DatasetContext) -> dict[str, int]:
    rows = int(ctx.options.get("rows", 3))
    with ctx.engine.connection() as con:
        create_table_as(
            con, ctx.store, ctx.schema, "numbers", f"select range as n from range({rows})"
        )
    return {"numbers": rows}


@pytest.fixture
def numbers_dataset() -> Iterator[None]:
    from pydantic import BaseModel, Field

    class Options(BaseModel):
        rows: int = Field(3, ge=1, le=1000)

    register_plugin(
        Plugin(
            name="test_samples",
            kind="datasets",
            title="Test samples",
            datasets=(
                DatasetSpec(
                    key="numbers",
                    title="Numbers",
                    load=_load_numbers,
                    tables=(DatasetTable("numbers", "0..n"),),
                    options_model=Options,
                ),
            ),
        )
    )
    yield
    unregister_plugin("test_samples")


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    return Hub.init(tmp_path / "hub")


@pytest.fixture
def runtime(hub: Hub) -> Iterator[HubContext]:
    ctx = HubContext(hub)
    yield ctx
    ctx.close_all()


# ---------------------------------------------------------------------- hub basics
def test_init_creates_hub_files(tmp_path: Path) -> None:
    hub = Hub.init(tmp_path / "My Hub!")
    assert hub.name == "My-Hub"
    assert (hub.root / "hub.yml").is_file() and (hub.root / "projects").is_dir()
    assert ".platybus/" in (hub.root / ".gitignore").read_text(encoding="utf-8")
    assert hub.refs() == [] and hub.default_project_id() is None
    with pytest.raises(AlreadyExistsError):
        Hub.init(hub.root)


def test_init_refuses_project_directory(project_dir: Path) -> None:
    with pytest.raises(InvalidRequestError, match="project directory"):
        Hub.init(project_dir)


def test_find_walks_up(hub: Hub) -> None:
    project = hub.create_project("shop-one")
    found = Hub.find(project.root / "models")
    assert found is not None and found.root == hub.root
    assert Hub.find(hub.root.parent) is None


def test_open_requires_hub_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"no hub\.yml"):
        Hub.open(tmp_path)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Shop Analytics", "shop-analytics"),
        ("42 things", "p-42-things"),
        ("Я", "project"),
        ("ab", "ab-project"),
    ],
)
def test_slugify_project_id(title: str, expected: str) -> None:
    slug = slugify_project_id(title)
    assert slug == expected
    validate_project_id(slug)


@pytest.mark.parametrize("bad", ["Shop", "a", "1shop", "shop_", "shop-", "x" * 64, "has space"])
def test_invalid_project_ids(bad: str) -> None:
    with pytest.raises(InvalidRequestError, match="invalid project id"):
        validate_project_id(bad)


def test_create_list_and_remove_projects(hub: Hub) -> None:
    hub.create_project("shop", title="Shop analytics", description="Orders", labels={"env": "dev"})
    hub.create_project("ops", template="default")
    assert [r.id for r in hub.refs()] == ["ops", "shop"]
    shop = hub.load_project("shop")
    assert (shop.title, shop.config.description) == ("Shop analytics", "Orders")
    assert shop.config.labels == {"env": "dev"}
    assert not list((shop.root / "pipelines").iterdir())  # empty template
    assert (hub.load_project("ops").root / "pipelines" / "demo.yml").is_file()
    assert hub.default_project_id() is None  # ambiguous with two projects
    with pytest.raises(AlreadyExistsError):
        hub.create_project("shop")
    with pytest.raises(InvalidRequestError, match="purge"):
        hub.remove_project("shop")
    hub.remove_project("shop", purge=True)
    assert [r.id for r in hub.refs()] == ["ops"] and hub.default_project_id() == "ops"
    with pytest.raises(NotFoundError):
        hub.ref("shop")


def test_external_project_registration(hub: Hub, tmp_path: Path) -> None:
    from platybus.scaffold import create_project

    create_project(tmp_path / "elsewhere", name="legacy")
    (hub.root / "hub.yml").write_text(
        "name: hub\nprojects:\n  legacy: ../elsewhere\n  ghost: ../missing\n", encoding="utf-8"
    )
    reopened = Hub.open(hub.root)
    refs = {r.id: r for r in reopened.refs()}
    assert refs["legacy"].external and refs["legacy"].error is None
    assert refs["ghost"].error is not None
    assert reopened.load_project("legacy").name == "legacy"
    with pytest.raises(InvalidRequestError, match="outside the hub"):
        reopened.remove_project("legacy", purge=True)
    assert (tmp_path / "elsewhere" / "platybus.yml").is_file()


def test_broken_project_is_listed_with_error(hub: Hub) -> None:
    hub.create_project("good")
    broken = hub.root / "projects" / "broken"
    broken.mkdir()
    (broken / "platybus.yml").write_text("name: [oops\n", encoding="utf-8")
    refs = {r.id: r for r in hub.refs()}
    assert refs["broken"].error is not None and refs["good"].error is None
    summary = hub_service.summarize(refs["broken"])
    assert summary.status == "error" and "invalid YAML" in (summary.error or "")


def test_ephemeral_hub_for_a_single_project(project_dir: Path) -> None:
    project = load_project(project_dir)
    hub = Hub.for_project(project)
    assert hub.is_single and [r.id for r in hub.refs()] == ["demo"]
    assert hub.default_project_id() == "demo"
    assert hub.load_project("demo").root == project.root
    with pytest.raises(InvalidRequestError, match="single project"):
        hub.create_project("another")
    with pytest.raises(InvalidRequestError):
        hub.remove_project("demo", purge=True)


def test_set_project_metadata_keeps_comments(project_dir: Path) -> None:
    before = (project_dir / "platybus.yml").read_text(encoding="utf-8")
    set_project_metadata(project_dir, title="Demo: A/B", labels={"team": "data"})
    text = (project_dir / "platybus.yml").read_text(encoding="utf-8")
    assert "# Platybus project settings" in text and "query_timeout: 60      # seconds" in text
    project = load_project(project_dir)
    assert project.title == "Demo: A/B" and project.config.labels == {"team": "data"}
    set_project_metadata(project_dir, title="", labels={})
    assert (project_dir / "platybus.yml").read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------- provisioning
def test_provision_default_project(runtime: HubContext) -> None:
    result = hub_service.provision_project(
        runtime,
        hub_service.ProjectRequest(id="shop", title="Shop", template="demo", transform="sql"),
    )
    assert result.store_check is not None and result.store_check.ok
    ctx = runtime.get("shop")
    assert ctx.engine.primary.type == "ducklake"
    assert ctx.project.config.plugins.transform == "sql"
    summary = hub_service.summarize(runtime.hub.ref("shop"), *runtime.status("shop"))
    assert (summary.status, summary.store_type, summary.transform) == ("ready", "ducklake", "sql")


def test_provision_with_store_sources_and_dataset(
    runtime: HubContext, numbers_dataset: None, tmp_path: Path
) -> None:
    (tmp_path / "feeds").mkdir()
    (tmp_path / "feeds" / "a.csv").write_text("x\n1\n", encoding="utf-8")
    request = hub_service.ProjectRequest(
        id="wh-project",
        store=hub_service.StoreRequest(type="duckdb", name="wh"),
        transform="sql",
        sources=(
            hub_service.SourceRequest(
                name="feeds", connector="file", values={"path": (tmp_path / "feeds").as_posix()}
            ),
            hub_service.SourceRequest(
                name="shop",
                connector="postgres",
                values={"host": "127.0.0.1", "port": "1", "database": "x", "password": "pw!"},
            ),
        ),
        dataset=hub_service.DatasetRequest(name="numbers", options={"rows": 5}),
    )
    result = hub_service.provision_project(runtime, request)
    project = runtime.get("wh-project").project
    assert list(project.stores) == ["wh"]  # exactly the requested store
    assert result.source_checks["feeds"].ok and not result.source_checks["shop"].ok
    assert result.dataset is not None and result.dataset.tables == {"numbers": 5}
    assert result.dataset.schema == "samples" and result.dataset_error is None
    engine = runtime.get("wh-project").engine
    assert engine.execute("select count(*) from samples.numbers").scalar() == 5
    assert "pw!" not in (project.root / "connections.yml").read_text(encoding="utf-8")


def test_provision_rolls_back_when_the_store_cannot_open(runtime: HubContext) -> None:
    with pytest.raises(CatalogError, match="cannot attach store 'wh'"):
        hub_service.provision_project(
            runtime,
            hub_service.ProjectRequest(
                id="broken",
                store=hub_service.StoreRequest(
                    type="duckdb", name="wh", settings={"path": "platybus.yml/sub/x.duckdb"}
                ),
                transform="sql",
            ),
        )
    assert runtime.hub.refs() == []
    assert not (runtime.hub.root / "projects" / "broken").exists()


def test_provision_validates_before_creating(runtime: HubContext, numbers_dataset: None) -> None:
    bad = [
        hub_service.ProjectRequest(id="Bad"),
        hub_service.ProjectRequest(id="ok-id", template="nope"),
        hub_service.ProjectRequest(id="ok-id", transform="flink"),
        # a plugin of another kind is not a transform engine (regression: ConfigError)
        hub_service.ProjectRequest(id="ok-id", transform="files"),
        hub_service.ProjectRequest(id="ok-id", store=hub_service.StoreRequest(type="oracle")),
        hub_service.ProjectRequest(id="ok-id", dataset=hub_service.DatasetRequest(name="nope")),
        hub_service.ProjectRequest(
            id="ok-id", sources=(hub_service.SourceRequest(name="k", connector="kafka"),)
        ),
        hub_service.ProjectRequest(
            id="ok-id", store=hub_service.StoreRequest(type="duckdb", sandbox=True)
        ),
    ]
    for request in bad:
        with pytest.raises((InvalidRequestError, NotFoundError)):
            hub_service.provision_project(runtime, request)
        assert runtime.hub.refs() == []


def test_dataset_failure_is_reported_not_fatal(runtime: HubContext, numbers_dataset: None) -> None:
    result = hub_service.provision_project(
        runtime,
        hub_service.ProjectRequest(
            id="shop",
            transform="sql",
            dataset=hub_service.DatasetRequest(name="numbers", options={"rows": 0}),
        ),
    )
    assert result.dataset is None and "rows" in (result.dataset_error or "")
    assert [r.id for r in runtime.hub.refs()] == ["shop"]


# ---------------------------------------------------------------------- hub context
def test_hub_context_opens_lazily_and_reopens(runtime: HubContext) -> None:
    runtime.hub.create_project("shop", transform="sql")
    assert runtime.status("shop") == ("closed", None)
    ctx = runtime.get("shop")
    assert runtime.status("shop")[0] == "ready" and runtime.get("shop") is ctx
    again = runtime.reopen("shop")
    assert again is not ctx
    runtime.close("shop")
    assert runtime.peek("shop") is None
    with pytest.raises(NotFoundError):
        runtime.get("ghost")


def test_hub_context_records_open_errors(runtime: HubContext) -> None:
    project = runtime.hub.create_project("shop", transform="sql")
    (project.root / "stores.yml").write_text("stores:\n  wh: {type: oracle}\n", encoding="utf-8")
    with pytest.raises(NotFoundError, match="unknown store type"):
        runtime.get("shop")
    status, error = runtime.status("shop")
    assert status == "error" and "oracle" in (error or "")
    runtime.warm(["shop"])  # never raises
