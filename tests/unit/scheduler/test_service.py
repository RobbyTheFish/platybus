from __future__ import annotations

import textwrap
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.engine import Engine
from platybus.errors import AlreadyExistsError, ConfigError, NotFoundError
from platybus.etl import LOCKS, history
from platybus.scheduler import PipelineService


@pytest.fixture
def service(engine: Engine, project: Project) -> Iterator[PipelineService]:
    svc = PipelineService(engine, project, start=False)
    yield svc
    svc.stop()


def test_jobs_registered_from_pipeline_schedules(
    service: PipelineService, project_dir: Path
) -> None:
    service.sync_jobs()
    assert service.scheduled() == {"demo": "0 * * * *"}
    when = service.next_run_at("demo")
    assert isinstance(when, datetime)
    assert when.minute == 0
    assert service.next_run_at("unscheduled") is None

    # Schedule edits and removals are picked up on the next sync.
    (project_dir / "pipelines" / "demo.yml").write_text(
        "name: demo\nschedule: '*/5 * * * *'\nseeds: [orders]\n", encoding="utf-8"
    )
    (project_dir / "pipelines" / "hourly.yml").write_text(
        "name: hourly\nschedule: '30 2 * * *'\n", encoding="utf-8"
    )
    service.sync_jobs()
    assert service.scheduled() == {"demo": "*/5 * * * *", "hourly": "30 2 * * *"}
    (project_dir / "pipelines" / "hourly.yml").unlink()
    service.sync_jobs()
    assert service.scheduled() == {"demo": "*/5 * * * *"}


def test_scheduled_job_runs_pipeline(service: PipelineService, engine: Engine) -> None:
    run = service.run_scheduled("demo")
    assert run is not None and run.ok, run and run.error
    assert history.get_run(engine, run.run_id).trigger == "schedule"


def test_scheduled_job_skips_when_running(service: PipelineService) -> None:
    assert LOCKS.reserve("demo")
    try:
        assert service.run_scheduled("demo") is None
    finally:
        LOCKS.release("demo")


def test_submit_queues_and_runs_in_background(service: PipelineService, engine: Engine) -> None:
    queued = service.submit("demo", select=["stg_orders"], trigger="api")
    assert queued.status == "queued"
    with pytest.raises(AlreadyExistsError):
        service.submit("demo")
    service.wait(queued.run_id, timeout=60)
    done = history.get_run(engine, queued.run_id)
    assert done.status == "success", done.error
    assert done.trigger == "api"
    assert [s.name for s in done.steps if s.kind == "model"] == ["staging.stg_orders"]
    assert not LOCKS.active("demo")


def test_submit_unknown_pipeline(service: PipelineService) -> None:
    with pytest.raises(NotFoundError):
        service.submit("missing")


def test_disabled_scheduler_has_no_jobs(engine: Engine, project_dir: Path) -> None:
    text = (project_dir / "platybus.yml").read_text(encoding="utf-8")
    (project_dir / "platybus.yml").write_text(
        text.replace("enabled: true", "enabled: false"), encoding="utf-8"
    )
    project = load_project(project_dir)
    svc = PipelineService(engine, project)
    try:
        assert svc.scheduled() == {}
        assert svc.next_run_at("demo") is None
    finally:
        svc.stop()


def test_started_service_marks_interrupted_runs(engine: Engine, project: Project) -> None:
    history.insert_run(
        engine,
        history.RunResult(
            run_id="old",
            pipeline="demo",
            trigger="schedule",
            status="running",
            started_at=history.utcnow(),
        ),
    )
    svc = PipelineService(engine, project)  # starts the real BackgroundScheduler
    try:
        assert svc.scheduled() == {"demo": "0 * * * *"}
        assert svc.next_run_at("demo") is not None
        assert history.get_run(engine, "old").status == "failed"
    finally:
        svc.stop()


def test_invalid_timezone(engine: Engine, project_dir: Path) -> None:
    text = (project_dir / "platybus.yml").read_text(encoding="utf-8")
    (project_dir / "platybus.yml").write_text(
        text.replace("timezone: UTC", "timezone: Mars/Olympus"), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="timezone"):
        PipelineService(engine, load_project(project_dir), start=False)


def test_timezone_applies_to_cron(engine: Engine, project_dir: Path) -> None:
    text = (project_dir / "platybus.yml").read_text(encoding="utf-8")
    (project_dir / "platybus.yml").write_text(
        text.replace("timezone: UTC", "timezone: Asia/Tokyo"), encoding="utf-8"
    )
    (project_dir / "pipelines" / "demo.yml").write_text(
        textwrap.dedent("name: demo\nschedule: '0 9 * * *'\n"), encoding="utf-8"
    )
    svc = PipelineService(engine, load_project(project_dir), start=False)
    try:
        svc.sync_jobs()
        when = svc.next_run_at("demo")
        assert when is not None
        assert when.hour == 9 and when.utcoffset() is not None
        assert when.utcoffset().total_seconds() == 9 * 3600  # type: ignore[union-attr]
    finally:
        svc.stop()
