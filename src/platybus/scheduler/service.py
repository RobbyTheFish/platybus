"""Pipeline service owned by the server: cron schedules + a worker pool for API runs.

- Cron: APScheduler 3 ``BackgroundScheduler`` with one job per scheduled pipeline
  (``platybus.yml`` → ``scheduler.enabled`` / ``scheduler.timezone``). Pipeline files are
  re-read every :data:`SYNC_INTERVAL` seconds, so edits to ``schedule:`` apply without a
  restart.
- Manual runs (``POST /api/pipelines/{name}:run``) are queued into a thread pool and
  return immediately with a run id; clients poll ``GET /api/runs/{id}``.
- One run per pipeline at a time (:data:`platybus.etl.runner.LOCKS`).
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from platybus.config.loader import Project
from platybus.engine import Engine
from platybus.errors import AlreadyExistsError, ConfigError, PlatybusError
from platybus.etl import history
from platybus.etl.history import RunResult, utcnow
from platybus.etl.runner import LOCKS, run_pipeline
from platybus.etl.specs import load_pipeline, scan_pipelines
from platybus.log import get_logger

log = get_logger(__name__)

SYNC_INTERVAL = 60.0
JOB_PREFIX = "pipeline:"


class PipelineService:
    """Runs pipelines in the background (schedules and queued manual runs)."""

    def __init__(
        self,
        engine: Engine,
        project: Project,
        *,
        schedules: bool | None = None,
        max_workers: int = 2,
        start: bool = True,
    ) -> None:
        self.engine = engine
        self.project = project
        cfg = project.config.scheduler
        self.timezone = cfg.timezone
        self.schedules_enabled = cfg.enabled if schedules is None else schedules
        self._executor = ThreadPoolExecutor(max_workers, thread_name_prefix="platybus-run")
        self._futures: dict[str, Future[Any]] = {}
        self._lock = threading.Lock()
        self._jobs: dict[str, str] = {}  # pipeline -> cron expression
        self._scheduler: Any = None
        if self.schedules_enabled:
            try:
                self._scheduler = BackgroundScheduler(
                    timezone=self.timezone,
                    job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
                )
            except Exception as exc:  # unknown time zone and similar
                raise ConfigError(f"scheduler: invalid timezone {self.timezone!r}: {exc}") from None
        if start:
            self.start()

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        interrupted = history.mark_interrupted(self.engine)
        if interrupted:
            log.warning("marked interrupted runs as failed", count=interrupted)
        if self._scheduler is None:
            return
        self.sync_jobs()
        self._scheduler.add_job(
            self.sync_jobs, "interval", seconds=SYNC_INTERVAL, id="platybus:sync"
        )
        self._scheduler.start()
        log.info("scheduler started", timezone=self.timezone, jobs=len(self._jobs))

    def stop(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------------ schedules
    def sync_jobs(self) -> None:
        """Align cron jobs with ``schedule:`` of the pipeline files on disk."""
        if self._scheduler is None:
            return
        try:
            wanted = {
                p.name: p.spec.schedule
                for p in scan_pipelines(self.project)
                if p.spec is not None and p.spec.schedule
            }
        except ConfigError as exc:
            log.warning("cannot read pipelines for scheduling", error=exc.message)
            return
        with self._lock:
            for name in list(self._jobs):
                if name not in wanted:
                    self._remove_job(name)
            for name, cron in wanted.items():
                if self._jobs.get(name) == cron:
                    continue
                trigger = CronTrigger.from_crontab(cron, timezone=self.timezone)
                self._scheduler.add_job(
                    self.run_scheduled,
                    trigger,
                    args=[name],
                    id=JOB_PREFIX + name,
                    name=f"pipeline {name}",
                    replace_existing=True,
                )
                self._jobs[name] = cron
                log.info("pipeline scheduled", pipeline=name, cron=cron)

    def _remove_job(self, name: str) -> None:
        job = self._scheduler.get_job(JOB_PREFIX + name)
        if job is not None:
            job.remove()
        self._jobs.pop(name, None)

    def scheduled(self) -> dict[str, str]:
        with self._lock:
            return dict(self._jobs)

    def next_run_at(self, name: str) -> datetime | None:
        if self._scheduler is None:
            return None
        job = self._scheduler.get_job(JOB_PREFIX + name)
        if job is None:
            return None
        when: datetime | None = getattr(job, "next_run_time", None)
        if when is None:  # scheduler not started yet (tests)
            when = job.trigger.get_next_fire_time(None, utcnow())
        return when

    def run_scheduled(self, name: str) -> RunResult | None:
        """Cron job body: run ``name`` unless it is already running."""
        if not LOCKS.reserve(name):
            log.warning("scheduled run skipped: pipeline is already running", pipeline=name)
            return None
        try:  # run_pipeline takes over (and releases) the reservation
            return run_pipeline(self.engine, self.project, name, trigger="schedule", reserved=True)
        except PlatybusError as exc:
            log.error("scheduled run failed to start", pipeline=name, error=exc.message)
            return None

    # ------------------------------------------------------------------ manual runs
    def submit(
        self,
        name: str,
        *,
        select: Sequence[str] | None = None,
        full_refresh: bool = False,
        trigger: str = "manual",
    ) -> RunResult:
        """Queue a run and return it immediately (status ``queued``)."""
        load_pipeline(self.project, name)  # 404 / invalid spec before queueing
        if not LOCKS.reserve(name):
            raise AlreadyExistsError(f"pipeline '{name}' is already running")
        run = RunResult(
            run_id=history.new_run_id(),
            pipeline=name,
            trigger=trigger,
            status="queued",
            started_at=utcnow(),
            select=list(select) if select else None,
            full_refresh=full_refresh,
        )
        try:
            history.insert_run(self.engine, run)
            history.set_live(run)
            future = self._executor.submit(self._execute, run)
        except BaseException:
            LOCKS.release(name)
            history.drop_live(run.run_id)
            raise
        with self._lock:
            self._futures[run.run_id] = future
        return run

    def _execute(self, run: RunResult) -> RunResult | None:
        try:
            return run_pipeline(
                self.engine,
                self.project,
                run.pipeline,
                select=run.select,
                full_refresh=run.full_refresh,
                trigger=run.trigger,
                run_id=run.run_id,
                reserved=True,
            )
        except Exception as exc:
            message = exc.message if isinstance(exc, PlatybusError) else repr(exc)
            log.error("queued run failed to start", pipeline=run.pipeline, error=message)
            run.status = "failed"
            run.error = message
            run.finished_at = utcnow()
            with contextlib.suppress(PlatybusError):  # engine closed during shutdown
                history.update_run(self.engine, run)
            return None
        finally:  # the reservation was handed over to (and released by) run_pipeline
            history.drop_live(run.run_id)
            with self._lock:
                self._futures.pop(run.run_id, None)

    def wait(self, run_id: str, timeout: float | None = None) -> None:
        """Block until a queued run finished (tests)."""
        with self._lock:
            future = self._futures.get(run_id)
        if future is not None:
            future.result(timeout=timeout)


def create_pipeline_service(engine: Engine, project: Project) -> PipelineService:
    """Server service factory (``SERVICE_FACTORIES["scheduler"]``)."""
    return PipelineService(engine, project)
