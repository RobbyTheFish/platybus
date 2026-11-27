"""dbt as the Platybus transform engine (the ``TransformEngine`` contract).

``load()`` parses the dbt project (``dbt parse``, cached by the mtimes of the dbt files)
and exposes its models; ``plan()`` turns a selection into runner steps that are all
served by **one** ``dbt build`` (or ``dbt run``) invocation, started by the first step.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

import duckdb
import jinja2
from jinja2.sandbox import SandboxedEnvironment

from platybus.config.loader import Project
from platybus.config.secrets import redact
from platybus.engine import Engine
from platybus.errors import ConfigError, PipelineError
from platybus.etl.sql import qualified, scalar
from platybus.log import get_logger
from platybus.plugins.transform import (
    LogFn,
    ModelDetail,
    ModelInfo,
    PlannedStep,
    StepOutcome,
    TransformPlan,
)
from platybus_dbt.layout import DbtLayout, fingerprint, resolve_layout, sync_generated
from platybus_dbt.manifest import DbtModel, DbtTest, Manifest, load_manifest
from platybus_dbt.profile import PROFILE_NAME, TARGET_NAME, DbtProfile, build_profile
from platybus_dbt.settings import DbtSettings, load_settings
from platybus_dbt.worker import DbtEvent, DbtResult, DbtWorker, EventFn, worker_for

log = get_logger(__name__)

STATE_FILE = "platybus_state.json"
RUN_RESULTS_FILE = "run_results.json"
#: Bump to invalidate manifests cached on disk by older plugin versions.
CACHE_VERSION = "1"
#: Windows limits a command line to ~32k characters; stay well below it.
MAX_SELECT_CHARS = 24_000
#: Informational dbt events worth showing in a run log (warnings and errors always are).
_FORWARDED_INFO = frozenset({"FoundStats", "ConcurrencyLine", "FinishedRunningStats", "StatsLine"})
_MISSING = object()
_ENV = SandboxedEnvironment(
    undefined=jinja2.StrictUndefined, autoescape=False, keep_trailing_newline=True
)


def _dbt_version() -> str:
    try:
        return metadata.version("dbt-core")
    except metadata.PackageNotFoundError:  # pragma: no cover - dbt is a hard dependency
        return "unknown"


_DBT_VERSION = _dbt_version()


# ---------------------------------------------------------------------- caches
@dataclass
class _Entry:
    """Parsed manifest of one target directory (per process)."""

    lock: threading.RLock = field(default_factory=threading.RLock)
    fingerprint: str | None = None
    manifest: Manifest | None = None
    error: str | None = None


_entries_lock = threading.Lock()
_entries: dict[str, _Entry] = {}


def _entry(target: Path) -> _Entry:
    with _entries_lock:
        return _entries.setdefault(str(target), _Entry())


def clear_cache() -> None:
    """Forget every manifest parsed in this process (tests)."""
    with _entries_lock:
        _entries.clear()


# ---------------------------------------------------------------------- context
class DbtContext:
    """Everything needed to invoke dbt for one project and one set of variables."""

    def __init__(self, project: Project, variables: Mapping[str, Any] | None = None) -> None:
        self.project = project
        self.settings: DbtSettings = load_settings(project)
        self.profile: DbtProfile = build_profile(project, self.settings)
        self.layout: DbtLayout = resolve_layout(project, self.profile.capabilities)
        self.variables: dict[str, Any] = {**project.config.vars, **(variables or {})}
        self.vars_json = json.dumps(self.variables, sort_keys=True, default=str)
        self.lake = self.profile.lake
        self.secrets = [*self.profile.secrets, *project.secret_values()]
        base = self.layout.work_dir / "target"
        if self.settings.target_path:
            base = (project.root / self.settings.target_path).resolve()
        if self.variables != dict(project.config.vars):
            # Pipelines with their own vars get their own artifacts, so they do not
            # invalidate each other's partial-parse state and cached manifest.
            digest = hashlib.sha256(self.vars_json.encode()).hexdigest()[:8]
            base = base.with_name(f"{base.name}-{digest}")
        self.target = base
        self.env = {**project.environ, **self.profile.env}

    # ------------------------------------------------------------------ invoking dbt
    @property
    def worker(self) -> DbtWorker:
        return worker_for(self.layout.root, self.layout.work_dir / "worker.log")

    def args(self, command: str, *extra: str) -> list[str]:
        return [
            command,
            *extra,
            "--project-dir",
            str(self.layout.project_dir),
            "--profiles-dir",
            str(self.layout.work_dir),
            "--target-path",
            str(self.target),
            "--log-path",
            str(self.layout.logs_dir),
            "--vars",
            self.vars_json,
            "--no-use-colors",
            "--log-level",
            "none",
            "--no-send-anonymous-usage-stats",
            # The generated profile, whatever ``profile:`` an existing dbt project names.
            "--profile",
            PROFILE_NAME,
            "--target",
            TARGET_NAME,
        ]

    def invoke(self, args: Sequence[str], on_event: EventFn | None = None) -> DbtResult:
        self.profile.write(self.layout.work_dir)
        signature = hashlib.sha256(
            json.dumps([self.profile.text, self.profile.env], sort_keys=True).encode()
        ).hexdigest()
        return self.worker.invoke(
            args,
            on_event,
            env=self.env,
            keep_alive=float(self.settings.keep_alive),
            signature=signature,
        )

    def safe(self, text: str) -> str:
        return redact(text, self.secrets)

    # ------------------------------------------------------------------ manifest
    def fingerprint(self) -> str:
        return fingerprint(
            self.layout,
            CACHE_VERSION,
            _DBT_VERSION,
            self.vars_json,
            self.profile.text,
            str(self.target),
        )

    def _read_state(self) -> dict[str, Any]:
        try:
            data = json.loads((self.target / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_state(self, state: Mapping[str, Any]) -> None:
        self.target.mkdir(parents=True, exist_ok=True)
        path = self.target / STATE_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(path)

    def manifest(self) -> Manifest:
        """The parsed dbt project; ``dbt parse`` runs only when a dbt file changed."""
        if not self.layout.has_models:
            return Manifest(lake=self.lake)
        entry = _entry(self.target)
        current = self.fingerprint()
        if entry.fingerprint != current and entry.manifest is not None and self.worker.busy:
            # dbt is busy (a pipeline is running): serve the previous manifest instead of
            # blocking list requests until the run ends.
            return entry.manifest
        with entry.lock:
            current = self.fingerprint()
            if entry.fingerprint != current:
                entry.manifest, entry.error = self._load_manifest(current)
                entry.fingerprint = current
            if entry.manifest is None:
                raise ConfigError(entry.error or "dbt parse failed")
            return entry.manifest

    def _load_manifest(self, current: str) -> tuple[Manifest | None, str | None]:
        path = self.target / "manifest.json"
        if self._read_state().get("fingerprint") == current and path.is_file():
            try:
                return load_manifest(path, lake=self.lake), None
            except ConfigError:
                pass  # damaged artifact: parse again
        sync_generated(self.layout)
        result = self.invoke(self.args("parse"))
        if not result.success:
            return None, f"dbt parse failed: {self.safe(result.describe())}"
        try:
            manifest = load_manifest(path, lake=self.lake)
        except ConfigError as exc:
            return None, exc.message
        self._write_state({"fingerprint": current})
        return manifest, None

    # ------------------------------------------------------------------ compiled SQL
    def compiled(self, model: DbtModel) -> tuple[str | None, str | None]:
        """``(compiled SQL, error)`` of a model; ``dbt compile`` runs once per change."""
        entry = _entry(self.target)
        with entry.lock:
            current = self.fingerprint()
            state = self._read_state()
            errors: dict[str, str] = {}
            if state.get("compiled") == current:
                errors = dict(state.get("compile_errors") or {})
            else:
                sync_generated(self.layout)
                result = self.invoke(
                    self.args("compile", "--select", "resource_type:model"),
                    lambda event: _collect_error(event, errors),
                )
                errors = {k: self.safe(v) for k, v in errors.items()}
                if not result.success and not errors:
                    return None, f"dbt compile failed: {self.safe(result.describe())}"
                self._write_state(
                    {**state, "fingerprint": current, "compiled": current, "compile_errors": errors}
                )
            path = self.target / "compiled" / model.package / Path(model.info.path)
            if model.unique_id in errors:
                return None, errors[model.unique_id]
            try:
                return path.read_text(encoding="utf-8").strip(), None
            except OSError:
                if model.info.materialized == "ephemeral":
                    return model.raw_code, None
                return None, "dbt did not produce compiled SQL for this model"


def _collect_error(event: DbtEvent, errors: dict[str, str]) -> None:
    if event.name != "NodeFinished":
        return
    result = event.data.get("run_result") or {}
    if str(result.get("status")) == "error":
        unique_id = str((event.data.get("node_info") or {}).get("unique_id"))
        errors[unique_id] = str(result.get("message") or "compilation failed")


# ---------------------------------------------------------------------- execution
@dataclass
class _NodeResult:
    status: str
    message: str | None = None
    failures: int | None = None
    rows: int | None = None


def _node_result(result: Mapping[str, Any]) -> _NodeResult:
    adapter: Mapping[str, Any] = result.get("adapter_response") or {}
    rows = adapter.get("rows_affected")
    failures = result.get("num_failures", result.get("failures"))
    return _NodeResult(
        status=str(result.get("status") or "").lower(),
        message=str(result["message"]) if result.get("message") else None,
        failures=int(failures) if isinstance(failures, int | float) else None,
        rows=int(rows) if isinstance(rows, int | float) and rows >= 0 else None,
    )


class _DbtRun:
    """One dbt invocation shared by all the steps of a plan."""

    def __init__(
        self,
        context: DbtContext,
        args: list[str],
        log_fn: LogFn,
        expected: set[str],
        engine: Engine | None = None,
    ) -> None:
        self.context = context
        self.engine = engine
        self.args = args
        self.log_fn = log_fn
        #: Unique ids of the nodes the plan has steps for.
        self.expected = expected
        self._cond = threading.Condition()
        self._results: dict[str, _NodeResult] = {}
        self._done: DbtResult | None = None
        self._thread: threading.Thread | None = None
        self._closed = False

    def _start(self) -> None:
        if self._thread is None and not self._closed:
            self._thread = threading.Thread(target=self._main, name="platybus-dbt", daemon=True)
            self._thread.start()

    def _main(self) -> None:
        try:
            sync_generated(self.context.layout)
            # Results of an earlier run must not be taken for this one's.
            (self.context.target / RUN_RESULTS_FILE).unlink(missing_ok=True)
            result = self.context.invoke(self.args, self._on_event)
            self._read_run_results()
            if self.engine is not None:
                refresh_stores(self.engine)
        except Exception as exc:  # never leave the steps waiting forever
            log.exception("dbt invocation crashed")
            result = DbtResult(False, f"{type(exc).__name__}: {exc}")
        with self._cond:
            self._done = result
            self._cond.notify_all()

    def _on_event(self, event: DbtEvent) -> None:
        if event.name == "NodeFinished":
            unique_id = str((event.data.get("node_info") or {}).get("unique_id") or "")
            result = event.data.get("run_result")
            if unique_id and isinstance(result, dict):
                with self._cond:
                    self._results[unique_id] = _node_result(result)
                    self._cond.notify_all()
            return
        if not event.msg:
            return
        if event.level in ("warn", "error"):
            self.log_fn(event.level, f"dbt: {self.context.safe(event.msg)}")
        elif event.name in _FORWARDED_INFO:
            # dbt's own counters ("PASS=2 WARN=0"): nothing to redact, and the generic
            # key=value masking would hide the numbers.
            self.log_fn("info", f"dbt: {event.msg}")

    def _read_run_results(self) -> None:
        """Pick up nodes dbt finished without an event (skipped after an upstream failure)."""
        try:
            data = json.loads((self.context.target / RUN_RESULTS_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        with self._cond:
            for item in data.get("results") or []:
                unique_id = str(item.get("unique_id") or "")
                if unique_id and unique_id not in self._results:
                    self._results[unique_id] = _node_result(item)

    def wait(self, unique_id: str) -> tuple[_NodeResult | None, DbtResult | None]:
        """Block until dbt reports ``unique_id`` (or exits): ``(node result, final result)``."""
        self._start()
        with self._cond:
            while unique_id not in self._results and self._done is None:
                if self._closed:
                    raise PipelineError("dbt run was cancelled")
                self._cond.wait(timeout=1.0)
            return self._results.get(unique_id), self._done

    def close(self) -> None:
        self._closed = True
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        with self._cond:
            pending = self.expected - set(self._results)
        # Every node is reported and dbt is only writing its artifacts: let it finish.
        # Otherwise a step failed (or the run was cancelled) while dbt is still building:
        # give it a moment to stop by itself, then stop the process.
        thread.join(timeout=2.0 if pending else 60.0)
        if thread.is_alive():
            self.context.worker.kill()
            thread.join(timeout=10.0)


class DbtTransformProject:
    """The models of one dbt project (the ``TransformProject`` contract)."""

    def __init__(self, context: DbtContext, manifest: Manifest) -> None:
        self.context = context
        self.manifest = manifest

    # ------------------------------------------------------------------ models
    def models(self) -> list[ModelInfo]:
        return self.manifest.infos()

    def select(self, include: Sequence[str] | None, exclude: Sequence[str] = ()) -> list[ModelInfo]:
        return [m.info for m in self.manifest.select(include, exclude)]

    def detail(self, engine: Engine, ref: str) -> ModelDetail:
        model = self.manifest.get(ref)
        compiled, error = self.context.compiled(model)
        return ModelDetail(model.info, model.raw_code, compiled, error)

    def model_id(self, ref: str) -> str | None:
        model = self.manifest.resolve(ref)
        return model.id if model is not None else None

    # ------------------------------------------------------------------ check SQL
    def _render(self, sql: str, *, lake: str, where: str, strict: bool) -> tuple[str, list[str]]:
        refs: list[str] = []
        manifest = self.manifest
        variables = self.context.variables

        def ref(*args: Any) -> str:
            if len(args) == 1 and isinstance(args[0], str) and args[0]:
                target = args[0]
            elif len(args) == 2 and all(isinstance(a, str) and a for a in args):
                # ('schema', 'name') like the sql engine, or dbt's ('package', 'name').
                target = f"{args[0]}.{args[1]}"
                if target not in manifest.models:
                    target = args[1]
            else:
                raise ConfigError("ref() expects 'name', 'schema.name' or ('schema', 'name')")
            model = manifest.resolve(target)
            if model is None:
                raise ConfigError(
                    f"ref('{target}') refers to an unknown model "
                    "(use source('schema', 'table') for tables loaded by seeds or extracts)"
                )
            if model.id not in refs:
                refs.append(model.id)
            return qualified(lake, model.info.schema, model.info.name)

        def source(name: Any, table: Any) -> str:
            if not (isinstance(name, str) and isinstance(table, str) and name and table):
                raise ConfigError("source() expects ('schema', 'table')")
            schema, identifier = manifest.sources.get((name, table), (name, table))
            return qualified(lake, schema, identifier)

        def var(name: Any, default: Any = _MISSING) -> Any:
            if not isinstance(name, str):
                raise ConfigError("var() expects a variable name")
            if name in variables:
                return variables[name]
            if default is _MISSING:
                if not strict:
                    return None
                raise ConfigError(
                    f"var('{name}') is not defined (set it under vars: in platybus.yml or the "
                    "pipeline, or pass a default: var('name', default))"
                )
            return default

        try:
            rendered = _ENV.from_string(sql).render(ref=ref, source=source, var=var)
        except jinja2.TemplateSyntaxError as exc:
            raise ConfigError(f"{where}:{exc.lineno}: Jinja syntax error: {exc.message}") from None
        except ConfigError as exc:
            raise ConfigError(f"{where}: {exc.message}") from None
        except jinja2.TemplateError as exc:
            raise ConfigError(f"{where}: {exc}") from None
        text = rendered.strip()
        while text.endswith(";"):
            text = text[:-1].rstrip()
        return text, refs

    def render_sql(self, sql: str, *, lake: str, where: str) -> str:
        return self._render(sql, lake=lake, where=where, strict=True)[0]

    def sql_model_ids(self, sql: str, *, where: str) -> list[str]:
        return self._render(sql, lake=self.manifest.lake, where=where, strict=False)[1]

    # ------------------------------------------------------------------ plan
    def _select_args(
        self, models: list[DbtModel], tests: list[DbtTest], *, with_tests: bool
    ) -> list[str]:
        everything = {m.id for m in models} == set(self.manifest.models)
        if everything and not with_tests:
            return []  # ``dbt run`` builds every model
        if everything:
            # Tests of the models come along through dbt's (eager) indirect selection.
            return ["--select", "resource_type:model", "--exclude-resource-type", "unit_test"]
        nodes = [m.selector for m in models] + [t.selector for t in tests]
        if sum(len(n) + 1 for n in nodes) > MAX_SELECT_CHARS:
            raise PipelineError(
                f"the selection names {len(nodes)} dbt nodes, too many for one command line; "
                "select whole schemas or tags, or split the pipeline"
            )
        return ["--select", *nodes, "--indirect-selection", "empty"]

    def plan(
        self,
        engine: Engine,
        selected: Sequence[ModelInfo],
        *,
        full_refresh: bool,
        secrets: Sequence[str],
        log: LogFn,
    ) -> TransformPlan:
        plan = TransformPlan()
        models = [self.manifest.models[info.id] for info in selected]
        if not models:
            return plan
        context = self.context
        context.secrets = [*context.secrets, *secrets]
        with_tests = context.settings.tests
        tests = self.manifest.tests_for([m.id for m in models]) if with_tests else []

        args = context.args(
            "build" if with_tests else "run",
            *self._select_args(models, tests, with_tests=with_tests),
            *(["--full-refresh"] if full_refresh else []),
            *context.settings.extra_args,
        )
        expected = {m.unique_id for m in models} | {t.unique_id for t in tests}
        run = _DbtRun(context, args, log, expected, engine)
        plan.close = run.close

        # A test runs right after the last model it reads, as in ``dbt build``.
        position = {m.id: i for i, m in enumerate(models)}
        after: dict[int, list[DbtTest]] = {}
        for test in tests:
            parents = [position[i] for i in test.models if i in position]
            if test.attached in position:
                parents.append(position[test.attached])
            after.setdefault(max(parents, default=len(models) - 1), []).append(test)

        for index, model in enumerate(models):
            plan.steps.append(
                PlannedStep(model.id, "model", _model_action(run, engine, model, self.manifest))
            )
            plan.built.add(model.id)
            for test in after.get(index, []):
                plan.steps.append(PlannedStep(test.name, "check", _test_action(run, test)))
        return plan


def refresh_stores(engine: Engine) -> None:
    """Drop cached catalog metadata of the engine's stores after dbt wrote to them.

    dbt builds in its own process; an attached catalog that caches table and schema
    lists (the DuckDB postgres extension does) would not see what dbt created. Stores
    opt in with a ``refresh(con)`` method.
    """
    for store in list(engine.stores.values()):
        refresh = getattr(store, "refresh", None)
        if not callable(refresh):
            continue
        try:
            with engine.connection() as con:
                refresh(con)
        except Exception as exc:  # a stale cache is not worth failing the run for
            log.debug("store refresh failed", store=store.name, error=type(exc).__name__)


def _failure(run: _DbtRun, done: DbtResult | None, what: str) -> PipelineError:
    detail = done.describe() if done is not None and not done.success else "dbt reported no result"
    return PipelineError(f"{what}: {run.context.safe(detail)}")


def _count_rows(engine: Engine, lake: str, model: DbtModel) -> int | None:
    """Rows of a freshly built table, read through the server's own engine."""
    try:
        with engine.connection() as con:
            value = scalar(
                con,
                f"SELECT count(*) FROM {qualified(lake, model.info.schema, model.info.name)}",
            )
    except duckdb.Error:
        return None
    return int(value) if value is not None else None


def _model_action(
    run: _DbtRun, engine: Engine, model: DbtModel, manifest: Manifest
) -> Callable[[], StepOutcome]:
    materialized = model.info.materialized
    primary = run.context.profile.primary
    note = materialized
    if materialized == "view" and primary is not None and not primary.capabilities.views:
        # The store macros (platybus_dbt.overrides) built it as a table.
        materialized, note = "table", f"table ({primary.type} stores have no views)"

    def action() -> StepOutcome:
        result, done = run.wait(model.unique_id)
        if result is None:
            if materialized == "ephemeral" and done is not None and done.success:
                return None, "ephemeral (inlined into the models that use it)", "success"
            raise _failure(run, done, "dbt did not build the model")
        if result.status == "success":
            rows = result.rows
            if rows is None and materialized not in ("view", "ephemeral"):
                rows = _count_rows(engine, manifest.lake, model)
            return rows, f"{note} ({result.message or 'OK'})", "success"
        if result.status in ("skipped", "skip"):
            raise PipelineError("skipped by dbt: an upstream model or test failed")
        raise PipelineError(run.context.safe(result.message or f"dbt status {result.status}"))

    return action


def _test_action(run: _DbtRun, test: DbtTest) -> Callable[[], StepOutcome]:
    def action() -> StepOutcome:
        result, done = run.wait(test.unique_id)
        if result is None:
            if done is not None and done.success:
                return None, "not run by dbt", "warn"
            raise _failure(run, done, "dbt did not run the test")
        message = run.context.safe(result.message) if result.message else None
        if result.status == "pass":
            return result.failures or 0, "passed", "success"
        if result.status == "warn":
            return result.failures, message or "warning", "warn"
        if result.status == "fail":
            return result.failures, message or "failed", "failed"
        if result.status in ("skipped", "skip"):
            return None, "skipped by dbt: an upstream model or test failed", "warn"
        raise PipelineError(message or f"dbt status {result.status}")

    return action


class DbtTransformEngine:
    name = "dbt"

    def load(
        self, project: Project, variables: Mapping[str, Any] | None = None
    ) -> DbtTransformProject:
        context = DbtContext(project, variables)
        return DbtTransformProject(context, context.manifest())
