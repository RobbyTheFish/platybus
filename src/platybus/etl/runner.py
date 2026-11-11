"""Pipeline runner: seeds → extracts → models (transform plugin) → checks, with run history.

See docs/ARCHITECTURE.md, "Request flow: pipeline run". An extract's watermark is
committed right after its rows are loaded: if a later step (a model, a check) fails,
the next run must not load the same rows again.
Only one run per pipeline executes at a time in a process (:data:`LOCKS`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from platybus.config.loader import Project
from platybus.config.pipelines import ExtractStep, PipelineSpec, SeedSpec
from platybus.config.secrets import mask, redact
from platybus.connectors.base import Connector
from platybus.connectors.registry import resolve_connector
from platybus.engine import Engine
from platybus.errors import AlreadyExistsError, CheckFailedError, PlatybusError
from platybus.etl import history
from platybus.etl.checks import CheckDef, expand_checks, run_check
from platybus.etl.extract import run_extract
from platybus.etl.history import RunResult, StepKind, StepResult, utcnow
from platybus.etl.seeds import load_seed
from platybus.etl.specs import load_pipeline
from platybus.etl.watermarks import Watermark, commit_watermarks
from platybus.log import get_logger
from platybus.plugins.registry import load_transform
from platybus.plugins.transform import ModelInfo, TransformPlan, TransformProject

log = get_logger(__name__)

StepCallback = Callable[[RunResult, StepResult], None]
#: A step body: returns ``(rows, message, status)``.
_Action = Callable[[], tuple[int | None, str | None, str]]


class PipelineLocks:
    """Process-wide "one run per pipeline" reservations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[str] = set()

    def reserve(self, name: str) -> bool:
        with self._lock:
            if name in self._active:
                return False
            self._active.add(name)
            return True

    def release(self, name: str) -> None:
        with self._lock:
            self._active.discard(name)

    def active(self, name: str) -> bool:
        with self._lock:
            return name in self._active


LOCKS = PipelineLocks()


@dataclass
class _Step:
    name: str
    kind: StepKind
    action: _Action


def select_models(
    spec: PipelineSpec, models: TransformProject, select: Sequence[str] | None = None
) -> list[ModelInfo]:
    """Models a run builds: ``select`` overrides the pipeline's ``transform`` section."""
    if select:
        return models.select(list(select))
    if spec.transform is None:
        return []
    return models.select(spec.transform.select, spec.transform.exclude)


class _Run:
    def __init__(
        self,
        engine: Engine,
        project: Project,
        spec: PipelineSpec,
        run: RunResult,
        *,
        full_refresh: bool,
        on_step: StepCallback | None,
        connector_factory: Callable[[Project, str], Connector],
    ) -> None:
        self.engine = engine
        self.project = project
        self.spec = spec
        self.run = run
        self.full_refresh = full_refresh
        self.on_step = on_step
        self.connector_factory = connector_factory
        self.secrets = project.secret_values()
        self.watermarks: list[Watermark] = []
        self.transform_plan: TransformPlan | None = None

    def safe(self, text: str) -> str:
        return redact(text, self.secrets)

    def info(self, message: str) -> None:
        self.run.add_log("info", self.safe(message))

    # -------------------------------------------------------------- plan
    def plan(
        self,
        models: TransformProject | None,
        selected: list[ModelInfo],
        *,
        only_selected_checks: bool = False,
    ) -> list[_Step]:
        """Steps in execution order; with an explicit ``--select`` checks on models that
        are not built in this run are left out."""
        steps: list[_Step] = []
        for seed in self.spec.seeds:
            steps.append(_Step(f"seed {seed.name}", "seed", self._seed_action(seed)))
        for extract in self.spec.extract:
            steps.append(
                _Step(f"extract {extract.step_name}", "extract", self._extract_action(extract))
            )
        if models is not None:
            self.transform_plan = models.plan(
                self.engine,
                selected,
                full_refresh=self.full_refresh,
                secrets=self.secrets,
                log=self.run.add_log,
            )
            for planned in self.transform_plan.steps:
                steps.append(_Step(planned.name, planned.kind, planned.action))
            built = self.transform_plan.built
            for check in expand_checks(self.spec.checks):
                if only_selected_checks and not _checks_built(models, check, built):
                    continue
                steps.append(_Step(check.name, "check", self._check_action(models, check)))
        return steps

    def _seed_action(self, seed: SeedSpec) -> _Action:
        def action() -> tuple[int | None, str | None, str]:
            out = load_seed(self.engine, self.project, seed, self.secrets)
            return out.rows, out.message, "success"

        return action

    def _extract_action(self, step: ExtractStep) -> _Action:
        def action() -> tuple[int | None, str | None, str]:
            def on_retry(attempt: int, exc: PlatybusError) -> None:
                self.run.add_log(
                    "warn", self.safe(f"extract {step.step_name}: attempt {attempt} failed: {exc}")
                )

            out = run_extract(
                self.engine,
                self.project,
                self.spec.name,
                step,
                full_refresh=self.full_refresh,
                on_retry=on_retry,
                connector_factory=self.connector_factory,
            )
            if out.watermark is not None:
                # The rows are in the target now, so the watermark moves with them:
                # committing it only after the whole run would re-load (and, without
                # a key, duplicate) these rows whenever a later step failed.
                commit_watermarks(self.engine, [out.watermark])
                self.watermarks.append(out.watermark)
                mark = out.watermark
                self.info(f"watermark {mark.target}.{mark.cursor_column} = {mark.value}")
            return out.rows, out.message, "success"

        return action

    def _check_action(self, models: TransformProject, check: CheckDef) -> _Action:
        def action() -> tuple[int | None, str | None, str]:
            result = run_check(self.engine, models, check, self.secrets)
            return result.failing_rows, result.message, result.status

        return action

    # -------------------------------------------------------------- execute
    def notify(self, step: StepResult) -> None:
        if self.on_step is not None:
            try:
                self.on_step(self.run, step)
            except Exception:  # pragma: no cover - progress callbacks must not break runs
                log.exception("step callback failed")

    def execute(self, steps: list[_Step]) -> None:
        self.run.steps = [StepResult(s.name, s.kind, "skipped") for s in steps]
        failed_checks: list[str] = []
        for index, step in enumerate(steps):
            started = time.perf_counter()
            try:
                rows, message, status = step.action()
            except Exception as exc:
                message = self.safe(exc.message if isinstance(exc, PlatybusError) else repr(exc))
                if not isinstance(exc, PlatybusError):
                    log.exception("unexpected pipeline step error", step=step.name)
                result = StepResult(
                    step.name,
                    step.kind,
                    "failed",
                    None,
                    (time.perf_counter() - started) * 1000,
                    message,
                )
                self.run.steps[index] = result
                self.run.add_log("error", f"{step.kind} {step.name}: {message}")
                self.notify(result)
                if step.kind == "check":
                    failed_checks.append(step.name)
                    continue
                raise _StepFailedError(f"{step.kind} {step.name} failed: {message}") from None
            result = StepResult(
                step.name,
                step.kind,
                status,  # type: ignore[arg-type]
                rows,
                (time.perf_counter() - started) * 1000,
                self.safe(message) if message else None,
            )
            self.run.steps[index] = result
            level = {"success": "info", "warn": "warn"}.get(status, "error")
            self.run.add_log(level, f"{step.kind} {step.name}: {result.message or status}")
            self.notify(result)
            if status == "failed":
                failed_checks.append(step.name)
        if failed_checks:
            raise CheckFailedError(
                f"{len(failed_checks)} check(s) failed: {', '.join(failed_checks)}"
            )


def _checks_built(models: TransformProject, check: CheckDef, built: set[str]) -> bool:
    """Whether every model ``check`` reads was built in this run (plain tables always are)."""
    try:
        if check.sql is not None:
            return all(i in built for i in models.sql_model_ids(check.sql, where=check.name))
        model_id = models.model_id(check.model or "")
        return model_id is None or model_id in built
    except PlatybusError:
        return True  # a broken ref: let the check report it


class _StepFailedError(PlatybusError):
    code = "pipeline_error"


def run_pipeline(
    engine: Engine,
    project: Project,
    name: str,
    *,
    select: Sequence[str] | None = None,
    full_refresh: bool = False,
    trigger: str = "manual",
    run_id: str | None = None,
    reserved: bool = False,
    on_step: StepCallback | None = None,
    connector_factory: Callable[[Project, str], Connector] = resolve_connector,
) -> RunResult:
    """Run pipeline ``name`` synchronously and record it in ``platybus_meta.runs``.

    ``run_id`` refers to a row already inserted with status ``queued`` (API runs).
    ``reserved`` means the caller already reserved the pipeline in :data:`LOCKS` and hands
    the reservation over: this function always releases it (just before the final run
    row is written, so a client that sees the run finished can start the next one).
    Returns the finished run; a failed run is returned, not raised.
    """
    if not reserved and not LOCKS.reserve(name):
        raise AlreadyExistsError(f"pipeline '{name}' is already running")
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            LOCKS.release(name)

    try:
        spec = load_pipeline(project, name)
        return _run_reserved(
            engine,
            project,
            spec,
            select=select,
            full_refresh=full_refresh or bool(spec.transform and spec.transform.full_refresh),
            trigger=trigger,
            run_id=run_id,
            on_step=on_step,
            connector_factory=connector_factory,
            release=release,
        )
    finally:
        release()


def _run_reserved(
    engine: Engine,
    project: Project,
    spec: PipelineSpec,
    *,
    select: Sequence[str] | None,
    full_refresh: bool,
    trigger: str,
    run_id: str | None,
    on_step: StepCallback | None,
    connector_factory: Callable[[Project, str], Connector],
    release: Callable[[], None],
) -> RunResult:
    run = RunResult(
        run_id=run_id or history.new_run_id(),
        pipeline=spec.name,
        trigger=trigger,
        status="running",
        started_at=utcnow(),
        select=list(select) if select else None,
        full_refresh=full_refresh,
    )
    history.set_live(run)
    try:
        if run_id is None:
            history.insert_run(engine, run)
        else:
            history.update_run(engine, run)
        worker = _Run(
            engine,
            project,
            spec,
            run,
            full_refresh=full_refresh,
            on_step=on_step,
            connector_factory=connector_factory,
        )
        run.add_log("info", f"run {run.run_id} of pipeline {spec.name} started ({trigger})")
        log.info("pipeline started", pipeline=spec.name, run_id=run.run_id, trigger=trigger)
        try:
            needs_models = bool(select) or spec.transform is not None or bool(spec.checks)
            models = load_transform(project, dict(spec.vars)) if needs_models else None
            selected = select_models(spec, models, select) if models is not None else []
            worker.execute(worker.plan(models, selected, only_selected_checks=bool(select)))
            run.status = "success"
        except Exception as exc:
            message = exc.message if isinstance(exc, PlatybusError) else repr(exc)
            if not isinstance(exc, PlatybusError):
                log.exception("pipeline failed unexpectedly", pipeline=spec.name)
            run.status = "failed"
            run.error = mask(worker.safe(message))
            if not isinstance(exc, _StepFailedError | CheckFailedError):
                run.add_log("error", run.error)
        finally:
            if worker.transform_plan is not None:
                try:
                    worker.transform_plan.close()
                except Exception:  # pragma: no cover - cleanup must not mask the run result
                    log.exception("transform plan cleanup failed")
        run.finished_at = utcnow()
        run.add_log("info", f"run finished: {run.status} in {(run.duration_ms or 0) / 1000:.2f}s")
        log.info("pipeline finished", pipeline=spec.name, run_id=run.run_id, status=run.status)
        release()
        history.update_run(engine, run)
        return run
    finally:
        history.drop_live(run.run_id)
