"""End-to-end: real dbt on the default template project, through the pipeline runner.

One project and one dbt worker are shared by the whole module (dbt takes seconds to
start). Every model, test and pipeline the scenarios need is written before the first
``dbt parse``, so the project is parsed once.
"""

from __future__ import annotations

import dataclasses
import json
import threading
import time
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from dbt_testkit import load_dbt_project, write
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import Project
from platybus.engine import Engine
from platybus.errors import NotFoundError, PipelineError
from platybus.etl import run_pipeline
from platybus.etl.history import RunResult, StepResult
from platybus.plugins.registry import active_transform_name, load_transform
from platybus.scaffold import create_project
from platybus.server import create_app
from platybus_dbt import DbtTransformProject, shutdown_workers
from platybus_dbt.worker import DbtWorker

SLOW_SQL = (
    "{{ config(materialized='table') }}\nselect sum(i) as total from range(400000000000) t(i)\n"
)


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Project]:
    root = tmp_path_factory.mktemp("dbt") / "demo"
    create_project(root)
    # dbt tests: two generic ones and a warning on staging.stg_orders ...
    write(
        root,
        "models/staging/schema.yml",
        "version: 2\nmodels:\n  - name: stg_orders\n    columns:\n      - name: id\n"
        "        data_tests: [not_null, unique]\n",
    )
    write(
        root,
        "tests/warn_big_orders.sql",
        "{{ config(severity='warn') }}\nselect * from {{ ref('stg_orders') }} where amount > 100\n",
    )
    # ... a model whose (error severity) test fails ...
    write(
        root,
        "models/scratch/flagged.sql",
        "{{ config(materialized='table', tags=['scratch']) }}\n"
        "select id, amount from {{ ref('stg_orders') }} where amount > 100\n",
    )
    write(root, "tests/assert_no_flagged.sql", "select * from {{ ref('flagged') }}\n")
    write(
        root,
        "pipelines/quality.yml",
        "name: quality\nseeds: [orders]\ntransform:\n  select: ['+flagged']\n",
    )
    # ... a model that cannot be built, with a model downstream of it ...
    write(
        root,
        "models/scratch/broken.sql",
        "select no_such_column from {{ ref('stg_orders') }}\n",
    )
    write(root, "models/scratch/after_broken.sql", "select * from {{ ref('broken') }}\n")
    write(
        root,
        "pipelines/broken.yml",
        "name: broken\nseeds: [orders]\ntransform:\n  select: [stg_orders, 'scratch.broken+']\n",
    )
    # ... and one that runs long enough to be cancelled.
    write(root, "models/scratch/slow.sql", SLOW_SQL)
    yield load_dbt_project(root)
    shutdown_workers(root)


@pytest.fixture(scope="module")
def engine(project: Project) -> Iterator[Engine]:
    """Opened before any dbt run and kept open, like the engine of a running server."""
    with Engine.open(project) as eng:
        yield eng


@pytest.fixture
def dbt_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Arguments of every dbt command sent to the worker during a test."""
    calls: list[list[str]] = []
    original = DbtWorker.invoke

    def spy(self: DbtWorker, args: Sequence[str], *rest: Any, **kwargs: Any) -> Any:
        calls.append(list(args))
        return original(self, args, *rest, **kwargs)

    monkeypatch.setattr(DbtWorker, "invoke", spy)
    return calls


def steps(run: RunResult) -> dict[str, StepResult]:
    return {s.name: s for s in run.steps}


def count(engine: Engine, relation: str) -> object:
    return engine.execute(f"select count(*) from {relation}").scalar()


def test_models_come_from_the_dbt_manifest(project: Project, dbt_calls: list[list[str]]) -> None:
    assert active_transform_name(project) == "dbt"
    started = time.perf_counter()
    models = load_transform(project)
    cold = time.perf_counter() - started
    assert isinstance(models, DbtTransformProject)
    assert [c[0] for c in dbt_calls] == ["parse"]

    infos = {m.id: m for m in models.models()}
    assert list(infos) == [
        "scratch.slow",
        "staging.stg_orders",
        "marts.sales_daily",
        "scratch.broken",
        "scratch.flagged",
        "scratch.after_broken",
    ]
    stg = infos["staging.stg_orders"]
    assert (stg.name, stg.schema, stg.materialized) == ("stg_orders", "staging", "view")
    assert stg.path == "models/staging/stg_orders.sql"
    assert stg.sources == ("raw.orders",)
    assert stg.depends_on == ()
    daily = infos["marts.sales_daily"]
    assert daily.materialized == "table"
    assert daily.depends_on == ("staging.stg_orders",)
    assert infos["scratch.flagged"].tags == ("scratch",)
    assert infos["scratch.after_broken"].depends_on == ("scratch.broken",)
    assert [m.id for m in models.select(["staging.*", "marts.*"])] == [
        "staging.stg_orders",
        "marts.sales_daily",
    ]
    assert [m.id for m in models.select(["tag:scratch"])] == ["scratch.flagged"]
    assert models.model_id("sales_daily") == "marts.sales_daily"

    # Warm loads (every pipeline of every list request) do not start dbt again.
    started = time.perf_counter()
    for _ in range(5):
        assert len(load_transform(project).models()) == 6
        assert len(load_transform(project, {"currency": "USD"}).select(None)) == 6
    warm = (time.perf_counter() - started) / 10
    assert [c[0] for c in dbt_calls] == ["parse"]
    assert warm < 0.5, f"warm load took {warm:.3f}s (cold: {cold:.1f}s)"
    # The manifest is also cached on disk, for the next process (each CLI call is one).
    state = json.loads(
        (project.state_dir / "dbt" / "target" / "platybus_state.json").read_text(encoding="utf-8")
    )
    assert state["fingerprint"]


def test_run_builds_models_and_runs_dbt_tests(
    project: Project, engine: Engine, dbt_calls: list[list[str]]
) -> None:
    run = run_pipeline(engine, project, "demo")
    assert run.status == "success", run.log
    assert [(s.kind, s.name, s.status) for s in run.steps] == [
        ("seed", "seed orders", "success"),
        ("model", "staging.stg_orders", "success"),
        ("check", "not_null_stg_orders_id", "success"),
        ("check", "unique_stg_orders_id", "success"),
        ("check", "warn_big_orders", "warn"),
        ("model", "marts.sales_daily", "success"),
        ("check", "not_null(marts.sales_daily.day)", "success"),
        ("check", "not_null(marts.sales_daily.revenue)", "success"),
        ("check", "unique(marts.sales_daily.day)", "success"),
    ]
    by_name = steps(run)
    assert by_name["marts.sales_daily"].rows == 5
    assert by_name["marts.sales_daily"].message == "table (OK)"
    assert by_name["staging.stg_orders"].rows is None
    assert by_name["staging.stg_orders"].message == "view (OK)"
    assert by_name["not_null_stg_orders_id"].rows == 0
    assert by_name["warn_big_orders"].rows == 3
    assert "Got 3 results" in (by_name["warn_big_orders"].message or "")

    # One dbt invocation served every model and test step.
    assert [c[0] for c in dbt_calls] == ["build"]
    (build,) = dbt_calls
    assert "--full-refresh" not in build
    assert build[build.index("--select") + 1 :][:4] == [
        "platybus_project.staging.stg_orders",
        "platybus_project.marts.sales_daily",
        "platybus_project.staging.not_null_stg_orders_id",
        "platybus_project.staging.unique_stg_orders_id",
    ]
    assert build[build.index("--indirect-selection") + 1] == "empty"
    assert build[build.index("--vars") + 1] == '{"currency": "USD"}'
    assert "dbt: Done. PASS=4 WARN=1 ERROR=0" in run.log

    # The engine that was open before dbt started sees what the dbt process built.
    assert count(engine, "marts.sales_daily") == 5
    assert count(engine, "staging.stg_orders") == 9
    assert engine.execute("select sum(orders) from lake.marts.sales_daily").scalar() == 9
    kinds = dict(
        engine.execute(
            "select table_name, table_type from information_schema.tables "
            "where table_catalog = 'lake' and table_schema in ('staging', 'marts')"
        ).rows()
    )
    assert kinds == {"stg_orders": "VIEW", "sales_daily": "BASE TABLE"}
    # Table data is Parquet in the lake's store, exactly like tables built by the core.
    parquet = list((project.state_dir / "data" / "lake" / "marts").rglob("*.parquet"))
    assert parquet, "dbt did not write Parquet under the lake data path"
    # dbt artifacts and logs stay out of the project tree.
    assert not (project.root / "target").exists()
    assert not (project.root / "logs").exists()
    assert (project.state_dir / "dbt" / "target" / "run_results.json").is_file()
    assert (project.state_dir / "dbt" / "profiles.yml").is_file()


def test_select_and_full_refresh(
    project: Project, engine: Engine, dbt_calls: list[list[str]]
) -> None:
    run = run_pipeline(engine, project, "demo", select=["sales_daily"], full_refresh=True)
    assert run.status == "success", run.log
    assert [(s.kind, s.name) for s in run.steps] == [
        ("seed", "seed orders"),
        ("model", "marts.sales_daily"),
        ("check", "not_null(marts.sales_daily.day)"),
        ("check", "not_null(marts.sales_daily.revenue)"),
        ("check", "unique(marts.sales_daily.day)"),
    ]
    (build,) = dbt_calls
    assert build[0] == "build"
    assert "--full-refresh" in build
    selected = build[build.index("--select") + 1 : build.index("--indirect-selection")]
    assert selected == ["platybus_project.marts.sales_daily"]
    assert count(engine, "marts.sales_daily") == 5

    # +name pulls the upstream models (and their dbt tests) in.
    run = run_pipeline(engine, project, "demo", select=["+sales_daily"])
    assert [s.name for s in run.steps if s.kind == "model"] == [
        "staging.stg_orders",
        "marts.sales_daily",
    ]
    assert "warn_big_orders" in steps(run)


def test_tests_can_be_switched_off(
    project: Project, engine: Engine, dbt_calls: list[list[str]]
) -> None:
    plugins = project.config.plugins.model_copy(update={"settings": {"dbt": {"tests": False}}})
    no_tests = dataclasses.replace(
        project, config=project.config.model_copy(update={"plugins": plugins})
    )
    run = run_pipeline(engine, no_tests, "demo")
    assert run.status == "success", run.log
    assert [s.name for s in run.steps if s.kind in ("model", "check")] == [
        "staging.stg_orders",
        "marts.sales_daily",
        "not_null(marts.sales_daily.day)",
        "not_null(marts.sales_daily.revenue)",
        "unique(marts.sales_daily.day)",
    ]
    (command,) = dbt_calls
    assert command[0] == "run"
    assert "platybus_project.staging.not_null_stg_orders_id" not in command


def test_dbt_refusing_to_start_fails_the_run(project: Project, engine: Engine) -> None:
    plugins = project.config.plugins.model_copy(
        update={"settings": {"dbt": {"extra_args": ["--no-such-flag"]}}}
    )
    broken = dataclasses.replace(
        project, config=project.config.model_copy(update={"plugins": plugins})
    )
    run = run_pipeline(engine, broken, "demo")
    assert run.status == "failed"
    # dbt's own message, not the results of the previous (successful) run
    assert run.error is not None
    assert "model staging.stg_orders failed: dbt did not build the model" in run.error
    assert "No such option" in run.error and "--no-such-flag" in run.error
    assert [s.status for s in run.steps if s.kind == "model"] == ["failed", "skipped"]


def test_failing_dbt_test_fails_the_run(project: Project, engine: Engine) -> None:
    run = run_pipeline(engine, project, "quality")
    assert run.status == "failed"
    by_name = steps(run)
    assert by_name["scratch.flagged"].status == "success"
    assert by_name["scratch.flagged"].rows == 3
    failed = by_name["assert_no_flagged"]
    assert (failed.kind, failed.status, failed.rows) == ("check", "failed", 3)
    assert "Got 3 results" in (failed.message or "")
    assert by_name["warn_big_orders"].status == "warn"  # a warning alone does not fail a run
    assert run.error == "1 check(s) failed: assert_no_flagged"
    assert count(engine, "scratch.flagged") == 3  # the model itself was built


def test_failing_model_fails_the_run_with_dbt_error(project: Project, engine: Engine) -> None:
    run = run_pipeline(engine, project, "broken")
    assert run.status == "failed"
    statuses = [(s.name, s.status) for s in run.steps if s.kind == "model"]
    assert statuses == [
        ("staging.stg_orders", "success"),
        ("scratch.broken", "failed"),
        ("scratch.after_broken", "skipped"),
    ]
    message = steps(run)["scratch.broken"].message or ""
    assert "no_such_column" in message
    assert "Binder Error" in message
    assert run.error is not None and run.error.startswith("model scratch.broken failed:")
    assert "no_such_column" in run.error
    # The engine and the worker survive a failed run.
    assert run_pipeline(engine, project, "demo", select=["stg_orders"]).status == "success"


def test_detail_has_raw_and_compiled_sql(
    project: Project, engine: Engine, dbt_calls: list[list[str]]
) -> None:
    models = load_transform(project)
    detail = models.detail(engine, "sales_daily")
    assert detail.info.id == "marts.sales_daily"
    assert "{{ ref('stg_orders') }}" in detail.sql
    assert detail.compile_error is None
    assert detail.compiled_sql is not None
    assert 'from "lake"."staging"."stg_orders"' in detail.compiled_sql
    assert "{{" not in detail.compiled_sql
    assert [c[0] for c in dbt_calls] == ["compile"]

    # `dbt compile` ran once for the whole project: other models are served from disk.
    staging = models.detail(engine, "staging.stg_orders")
    assert staging.compiled_sql is not None
    assert 'from "lake"."raw"."orders"' in staging.compiled_sql
    assert models.detail(engine, "scratch.broken").compiled_sql is not None  # compiles, cannot run
    assert [c[0] for c in dbt_calls] == ["compile"]
    with pytest.raises(NotFoundError, match="model 'nope' not found"):
        models.detail(engine, "nope")


def test_api_reports_dbt_models(project: Project, engine: Engine) -> None:
    app = create_app(project, engine=engine, services=[])
    with TestClient(app, base_url="http://127.0.0.1") as client:
        models = client.get("/api/models").json()
        assert [f"{m['schema']}.{m['name']}" for m in models][:3] == [
            "scratch.slow",
            "staging.stg_orders",
            "marts.sales_daily",
        ]
        pipeline = client.get("/api/pipelines/demo").json()
        assert pipeline["transform"] == "dbt"
        assert pipeline["error"] is None
        assert pipeline["steps"]["models"] == 2
        assert [m["name"] for m in pipeline["models"]] == ["stg_orders", "sales_daily"]
        listed = {p["name"]: p for p in client.get("/api/pipelines").json()}
        assert set(listed) == {"demo", "quality", "broken"}
        assert listed["broken"]["steps"]["models"] == 3
        detail = client.get("/api/models/marts/sales_daily").json()
        assert detail["materialized"] == "table"
        assert '"lake"."staging"."stg_orders"' in detail["compiled_sql"]
        assert client.get("/api/models/marts/nope").status_code == 404
        selection = client.get("/api/plugin-selection").json()
        assert selection["transform"] == "dbt"


def test_cli_run_and_compile(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(project.root)
    runner = CliRunner()
    result = runner.invoke(app, ["run", "demo", "--json"])
    assert result.exit_code == 0, result.output
    run = json.loads(result.stdout)
    assert run["status"] == "success"
    assert [s["name"] for s in run["steps"] if s["kind"] == "model"] == [
        "staging.stg_orders",
        "marts.sales_daily",
    ]
    assert {"name": "warn_big_orders", "status": "warn"}.items() <= next(
        s for s in run["steps"] if s["name"] == "warn_big_orders"
    ).items()

    compiled = runner.invoke(app, ["compile", "marts.sales_daily"])
    assert compiled.exit_code == 0, compiled.output
    assert '"lake"."staging"."stg_orders"' in compiled.stdout

    failed = runner.invoke(app, ["run", "broken"])
    assert failed.exit_code != 0
    assert "no_such_column" in failed.output


def test_close_stops_a_running_dbt(project: Project, engine: Engine) -> None:
    """Runs last: cancelling a run kills the dbt process, the next command starts a new one."""
    models = load_transform(project)
    assert isinstance(models, DbtTransformProject)
    logs: list[tuple[str, str]] = []
    plan = models.plan(
        engine,
        models.select(["scratch.slow"]),
        full_refresh=False,
        secrets=[],
        log=lambda level, message: logs.append((level, message)),
    )
    assert [s.name for s in plan.steps] == ["scratch.slow"]
    assert plan.built == {"scratch.slow"}
    worker = models.context.worker
    outcome: list[BaseException | Any] = []

    def run_step() -> None:
        try:
            outcome.append(plan.steps[0].action())
        except BaseException as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run_step, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not worker.busy and time.monotonic() < deadline:
        time.sleep(0.05)
    assert worker.busy and worker.alive
    time.sleep(1.5)  # let dbt start the model
    assert thread.is_alive(), f"the slow model finished too early: {outcome}"

    started = time.perf_counter()
    plan.close()
    thread.join(timeout=20)
    assert not thread.is_alive()
    assert time.perf_counter() - started < 20
    assert not worker.alive
    (error,) = outcome
    assert isinstance(error, PipelineError)
    assert "dbt was stopped" in error.message or "cancelled" in error.message

    # A killed worker is replaced transparently.
    assert run_pipeline(engine, project, "demo", select=["stg_orders"]).status == "success"
