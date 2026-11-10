"""Run history in ``platybus_meta.runs`` plus an in-process view of live runs.

Rows are written when a run is queued/started and when it finishes. While a run is in
progress its steps and log live in memory (:data:`_LIVE`), so polling clients see
progress without a lake commit per step.
"""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import duckdb

from platybus.catalog.meta import META_SCHEMA
from platybus.engine import Engine
from platybus.errors import NotFoundError, PipelineError
from platybus.etl.sql import qualified

RunStatus = Literal["queued", "running", "success", "failed"]
StepKind = Literal["seed", "extract", "model", "check"]
StepStatus = Literal["success", "failed", "skipped", "warn"]
Trigger = Literal["manual", "schedule", "api", "cli"]
FINISHED: frozenset[str] = frozenset({"success", "failed", "cancelled"})

#: Serializes writes to platybus_meta (DuckLake has optimistic concurrency per table).
META_LOCK = threading.RLock()


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_run_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class StepResult:
    name: str
    kind: StepKind
    status: StepStatus
    rows: int | None = None
    duration_ms: float = 0.0
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "rows": self.rows,
            "duration_ms": round(self.duration_ms, 3),
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StepResult:
        return cls(
            name=str(data.get("name", "")),
            kind=data.get("kind", "model"),
            status=data.get("status", "success"),
            rows=data.get("rows"),
            duration_ms=float(data.get("duration_ms") or 0.0),
            message=data.get("message"),
        )


@dataclass
class RunResult:
    """One pipeline run (also the in-memory state of a live run)."""

    run_id: str
    pipeline: str
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = None
    steps: list[StepResult] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)
    select: list[str] | None = None
    full_refresh: bool = False

    @property
    def duration_ms(self) -> float | None:
        if self.finished_at is None:
            return None
        return round((self.finished_at - self.started_at).total_seconds() * 1000, 3)

    @property
    def log(self) -> str:
        return "\n".join(self.log_lines)

    @property
    def ok(self) -> bool:
        return self.status == "success"

    def add_log(self, level: str, message: str) -> None:
        stamp = utcnow().strftime("%H:%M:%S")
        self.log_lines.append(f"{stamp} {level.upper():<5} {message}")

    def stats_json(self) -> str:
        return json.dumps(
            {
                "steps": [s.to_dict() for s in self.steps],
                "select": self.select,
                "full_refresh": self.full_refresh,
            }
        )


# ---------------------------------------------------------------------- live runs
_LIVE: dict[str, RunResult] = {}
_LIVE_LOCK = threading.Lock()


def set_live(run: RunResult) -> None:
    with _LIVE_LOCK:
        _LIVE[run.run_id] = run


def drop_live(run_id: str) -> None:
    with _LIVE_LOCK:
        _LIVE.pop(run_id, None)


def get_live(run_id: str) -> RunResult | None:
    with _LIVE_LOCK:
        return _LIVE.get(run_id)


# ---------------------------------------------------------------------- persistence
_COLUMNS = "run_id, pipeline, trigger, status, started_at, finished_at, error, stats, log"


def _table(engine: Engine) -> str:
    return qualified(engine.meta_catalog, META_SCHEMA, "runs")


def _write(engine: Engine, sql: str, params: list[Any]) -> None:
    with META_LOCK, engine.connection() as con:
        try:
            con.execute(sql, params)
        except duckdb.Error as exc:
            raise PipelineError(f"cannot write run history: {exc}") from None


def insert_run(engine: Engine, run: RunResult) -> None:
    _write(
        engine,
        f"INSERT INTO {_table(engine)} ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            run.run_id,
            run.pipeline,
            run.trigger,
            run.status,
            run.started_at,
            run.finished_at,
            run.error,
            run.stats_json(),
            run.log,
        ],
    )


def update_run(engine: Engine, run: RunResult) -> None:
    _write(
        engine,
        f"UPDATE {_table(engine)} SET status = ?, started_at = ?, finished_at = ?, error = ?, "
        "stats = ?, log = ? WHERE run_id = ?",
        [
            run.status,
            run.started_at,
            run.finished_at,
            run.error,
            run.stats_json(),
            run.log,
            run.run_id,
        ],
    )


def _from_row(row: tuple[Any, ...]) -> RunResult:
    run_id, pipeline, trigger, status, started, finished, error, stats, log = row
    steps: list[StepResult] = []
    select: list[str] | None = None
    full_refresh = False
    if stats:
        try:
            data = json.loads(stats)
            steps = [StepResult.from_dict(s) for s in data.get("steps", [])]
            select = data.get("select")
            full_refresh = bool(data.get("full_refresh", False))
        except (ValueError, AttributeError, TypeError):
            steps = []
    return RunResult(
        run_id=run_id,
        pipeline=pipeline,
        trigger=trigger,
        status=status,
        started_at=started,
        finished_at=finished,
        error=error,
        steps=steps,
        log_lines=(log or "").splitlines(),
        select=select,
        full_refresh=full_refresh,
    )


def _overlay(run: RunResult) -> RunResult:
    """Prefer the in-memory state of a run that is still in progress."""
    if run.status in FINISHED:
        return run
    live = get_live(run.run_id)
    return live if live is not None else run


def list_runs(
    engine: Engine,
    *,
    pipeline: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[RunResult]:
    """Runs, newest first."""
    where: list[str] = []
    params: list[Any] = []
    if pipeline:
        where.append("pipeline = ?")
        params.append(pipeline)
    if status:
        where.append("status = ?")
        params.append(status)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    params.append(max(1, limit))
    with engine.connection() as con:
        rows = con.execute(
            f"SELECT {_COLUMNS} FROM {_table(engine)} {clause} "
            "ORDER BY started_at DESC, run_id DESC LIMIT ?",
            params,
        ).fetchall()
    return [_overlay(_from_row(r)) for r in rows]


def get_run(engine: Engine, run_id: str) -> RunResult:
    with engine.connection() as con:
        row = con.execute(
            f"SELECT {_COLUMNS} FROM {_table(engine)} WHERE run_id = ? LIMIT 1", [run_id]
        ).fetchone()
    if row is None:
        live = get_live(run_id)
        if live is not None:
            return live
        raise NotFoundError(f"run '{run_id}' not found")
    return _overlay(_from_row(row))


def last_runs(engine: Engine) -> dict[str, RunResult]:
    """Latest run per pipeline."""
    with engine.connection() as con:
        rows = con.execute(
            f"SELECT {_COLUMNS} FROM {_table(engine)} "
            "QUALIFY row_number() OVER (PARTITION BY pipeline "
            "ORDER BY started_at DESC, run_id DESC) = 1"
        ).fetchall()
    runs = (_overlay(_from_row(r)) for r in rows)
    return {r.pipeline: r for r in runs}


def mark_interrupted(engine: Engine) -> int:
    """Fail runs left queued/running by a previous process (e.g. after a crash)."""
    live = set()
    with _LIVE_LOCK:
        live = set(_LIVE)
    with engine.connection() as con:
        rows = con.execute(
            f"SELECT run_id FROM {_table(engine)} WHERE status IN ('queued', 'running')"
        ).fetchall()
    stale = [r[0] for r in rows if r[0] not in live]
    for run_id in stale:
        _write(
            engine,
            f"UPDATE {_table(engine)} SET status = 'failed', finished_at = ?, "
            "error = 'interrupted: the server stopped before the run finished' WHERE run_id = ?",
            [utcnow(), run_id],
        )
    return len(stale)
