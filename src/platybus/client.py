"""One interface for the CLI, whether a server is running or not.

If ``platybus up`` is running for the project, commands go through its HTTP API (the
server owns the lake; this is the only option in full mode). Otherwise the lake is
opened in-process (lite defaults).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol
from urllib.parse import quote

from platybus import errors
from platybus.config.loader import Project
from platybus.connectors.base import ConnectionCheck
from platybus.deploy.state import ServerState, server_status
from platybus.engine import Engine
from platybus.engine.serialize import to_json_rows

Params = Sequence[Any] | Mapping[str, Any] | None
#: Called with each finished step (API ``RunStep`` shape) while a pipeline runs.
StepHandler = Callable[[dict[str, Any]], None]
#: Seconds between ``GET /api/runs/{id}`` polls of a remote run.
POLL_INTERVAL = 0.5


def jsonable(value: Any) -> Any:
    """Datetimes → ISO strings, recursively (the shapes the HTTP API returns)."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value


@dataclass(frozen=True)
class SqlOutcome:
    query_id: str
    statement_type: str
    columns: list[tuple[str, str]]
    rows: list[list[Any]]
    truncated: bool
    elapsed_ms: float

    @property
    def row_count(self) -> int:
        return len(self.rows)


class PlatybusClient(Protocol):
    #: "local" (in-process engine) or the base URL of the server.
    target: str

    def sql(
        self,
        sql: str,
        params: Params = None,
        *,
        max_rows: int | None = None,
        timeout: float | None = None,
    ) -> SqlOutcome: ...

    def request(self, method: str, path: str, body: Any = None) -> Any:
        """Raw API call (remote) — local clients raise ``NotImplementedError``."""
        ...

    def list_pipelines(self) -> list[dict[str, Any]]:
        """``GET /api/pipelines`` shapes."""
        ...

    def run_pipeline(
        self,
        name: str,
        *,
        select: Sequence[str] | None = None,
        full_refresh: bool = False,
        on_step: StepHandler | None = None,
    ) -> dict[str, Any]:
        """Run a pipeline to completion; returns the ``GET /api/runs/{id}`` shape."""
        ...

    def list_runs(
        self, *, pipeline: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]: ...

    def get_run(self, run_id: str) -> dict[str, Any]: ...

    def get_model(self, ref: str) -> dict[str, Any]:
        """Model detail (with compiled SQL) by ``schema.name`` or unique name."""
        ...

    def test_connection(self, name: str) -> ConnectionCheck:
        """Run the cheap reachability check of connection ``name``."""
        ...


class LocalClient:
    target = "local"

    def __init__(self, project: Project, engine: Engine) -> None:
        self.project = project
        self.engine = engine

    def sql(
        self,
        sql: str,
        params: Params = None,
        *,
        max_rows: int | None = None,
        timeout: float | None = None,
    ) -> SqlOutcome:
        result = self.engine.execute(sql, params, max_rows=max_rows, timeout=timeout)
        return SqlOutcome(
            query_id=result.query_id,
            statement_type=result.statement_type,
            columns=[(c.name, c.type) for c in result.columns],
            rows=to_json_rows(result.table),
            truncated=result.truncated,
            elapsed_ms=result.elapsed_ms,
        )

    def request(self, method: str, path: str, body: Any = None) -> Any:
        raise NotImplementedError("local client has no HTTP API")

    def list_pipelines(self) -> list[dict[str, Any]]:
        from platybus.etl import service

        rows = service.list_pipeline_summaries(
            self.engine, self.project, service.cron_next_run(self.project)
        )
        return [jsonable(r) for r in rows]

    def run_pipeline(
        self,
        name: str,
        *,
        select: Sequence[str] | None = None,
        full_refresh: bool = False,
        on_step: StepHandler | None = None,
    ) -> dict[str, Any]:
        from platybus.etl import service
        from platybus.etl.history import RunResult, StepResult
        from platybus.etl.runner import run_pipeline

        def _progress(_: RunResult, step: StepResult) -> None:
            if on_step is not None:
                on_step(jsonable(step.to_dict()))

        run = run_pipeline(
            self.engine,
            self.project,
            name,
            select=select,
            full_refresh=full_refresh,
            trigger="cli",
            on_step=_progress,
        )
        detail: dict[str, Any] = jsonable(service.run_detail(run))
        return detail

    def list_runs(
        self, *, pipeline: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        from platybus.etl import history, service

        runs = history.list_runs(self.engine, pipeline=pipeline, status=status, limit=limit)
        return [jsonable(service.run_summary(r)) for r in runs]

    def get_run(self, run_id: str) -> dict[str, Any]:
        from platybus.etl import history, service

        detail: dict[str, Any] = jsonable(service.run_detail(history.get_run(self.engine, run_id)))
        return detail

    def get_model(self, ref: str) -> dict[str, Any]:
        from platybus.etl import service

        detail: dict[str, Any] = jsonable(service.model_detail(self.engine, self.project, ref))
        return detail

    def test_connection(self, name: str) -> ConnectionCheck:
        from platybus.connectors.manage import test_connection

        return test_connection(self.project, self.engine, name)


def _error_class(code: str) -> type[errors.PlatybusError]:
    for cls in _all_error_classes(errors.PlatybusError):
        if getattr(cls, "code", None) == code:
            return cls
    return errors.PlatybusError


def _all_error_classes(base: type[errors.PlatybusError]) -> Iterator[type[errors.PlatybusError]]:
    for sub in base.__subclasses__():
        yield sub
        yield from _all_error_classes(sub)


class RemoteClient:
    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        timeout: float = 3600,
        project: str | None = None,
    ) -> None:
        self.target = base_url
        self.token = token
        self.timeout = timeout
        #: Project the calls are scoped to (``/api/x`` -> ``/api/projects/<id>/x``).
        self.project = project

    def _scoped(self, path: str) -> str:
        hub_level = (
            "/api/projects",
            "/api/health",
            "/api/hub",
            "/api/services",
            "/api/assistant/providers",
            "/api/skills/marketplace",
        )
        if self.project is None or not path.startswith("/api/") or path.startswith(hub_level):
            return path
        return f"/api/projects/{quote(self.project, safe='')}{path[4:]}"

    def request(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 - base URL comes from our state file
            f"{self.target}{self._scoped(path)}", data=data, method=method
        )
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            try:
                err = json.loads(payload)["error"]
                cls = _error_class(str(err["code"]))
                raise cls(str(err["message"])) from None
            except (ValueError, KeyError, TypeError):
                raise errors.PlatybusError(
                    f"server returned HTTP {exc.code}: {payload[:200]!r}"
                ) from None
        except urllib.error.URLError as exc:
            raise errors.DeployError(
                f"cannot reach server at {self.target}: {exc.reason}"
            ) from None
        return json.loads(raw) if raw else None

    def stream_events(
        self, method: str, path: str, body: Any = None
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """Call an endpoint answering with server-sent events; yields ``(event, data)``."""
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 - base URL comes from our state file
            f"{self.target}{self._scoped(path)}", data=data, method=method
        )
        req.add_header("Accept", "text/event-stream")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)  # noqa: S310
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            try:
                err = json.loads(payload)["error"]
            except (ValueError, KeyError, TypeError):
                raise errors.PlatybusError(
                    f"server returned HTTP {exc.code}: {payload[:200]!r}"
                ) from None
            raise _error_class(str(err["code"]))(str(err["message"])) from None
        except urllib.error.URLError as exc:
            raise errors.DeployError(
                f"cannot reach server at {self.target}: {exc.reason}"
            ) from None
        with resp:
            event = "message"
            lines: list[str] = []
            for raw in resp:
                line = raw.decode("utf-8").rstrip("\r\n")
                if not line:
                    if lines:
                        yield event, json.loads("\n".join(lines))
                    event, lines = "message", []
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    lines.append(line[5:].strip())

    def sql(
        self,
        sql: str,
        params: Params = None,
        *,
        max_rows: int | None = None,
        timeout: float | None = None,
    ) -> SqlOutcome:
        body: dict[str, Any] = {"sql": sql}
        if params is not None:
            body["params"] = params if isinstance(params, dict) else list(params)
        if max_rows is not None:
            body["max_rows"] = max_rows
        if timeout is not None:
            body["timeout"] = timeout
        data = self.request("POST", "/api/sql", body)
        return SqlOutcome(
            query_id=data["query_id"],
            statement_type=data["statement_type"],
            columns=[(c["name"], c["type"]) for c in data["columns"]],
            rows=data["rows"],
            truncated=data["truncated"],
            elapsed_ms=data["elapsed_ms"],
        )

    @staticmethod
    def _quote(part: str) -> str:
        return urllib.parse.quote(part, safe="")

    def list_pipelines(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self.request("GET", "/api/pipelines")
        return result

    def run_pipeline(
        self,
        name: str,
        *,
        select: Sequence[str] | None = None,
        full_refresh: bool = False,
        on_step: StepHandler | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"full_refresh": full_refresh, "trigger": "cli"}
        if select:
            body["select"] = list(select)
        queued = self.request("POST", f"/api/pipelines/{self._quote(name)}:run", body)
        run_id = str(queued["run_id"])
        reported = 0
        while True:
            run = self.get_run(run_id)
            finished = run["status"] in ("success", "failed")
            steps: list[dict[str, Any]] = run.get("steps", [])
            # Steps are pre-listed as "skipped" and filled in order as they finish.
            while reported < len(steps) and (finished or steps[reported]["status"] != "skipped"):
                if on_step is not None:
                    on_step(steps[reported])
                reported += 1
            if finished:
                return run
            time.sleep(POLL_INTERVAL)

    def list_runs(
        self, *, pipeline: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        query: dict[str, str] = {"limit": str(limit)}
        if pipeline:
            query["pipeline"] = pipeline
        if status:
            query["status"] = status
        result: list[dict[str, Any]] = self.request(
            "GET", f"/api/runs?{urllib.parse.urlencode(query)}"
        )
        return result

    def get_run(self, run_id: str) -> dict[str, Any]:
        result: dict[str, Any] = self.request("GET", f"/api/runs/{self._quote(run_id)}")
        return result

    def get_model(self, ref: str) -> dict[str, Any]:
        if "." not in ref:
            matches = [m for m in self.request("GET", "/api/models") if m["name"] == ref]
            if len(matches) != 1:
                what = "is ambiguous" if matches else "not found"
                raise errors.NotFoundError(f"model '{ref}' {what}")
            ref = f"{matches[0]['schema']}.{ref}"
        schema, _, name = ref.partition(".")
        result: dict[str, Any] = self.request(
            "GET", f"/api/models/{self._quote(schema)}/{self._quote(name)}"
        )
        return result

    def test_connection(self, name: str) -> ConnectionCheck:
        data = self.request("POST", f"/api/connections/{quote(name, safe='')}:test")
        return ConnectionCheck(
            ok=bool(data["ok"]),
            message=str(data["message"]),
            latency_ms=float(data.get("latency_ms") or 0.0),
            details={str(k): str(v) for k, v in (data.get("details") or {}).items()},
        )


def _unresponsive(what: str, state: ServerState) -> errors.DeployError:
    return errors.DeployError(
        f"the Platybus server of {what} at {state.url} is not responding. Commands go "
        "through the running server so that only one process writes to the stores; wait "
        "and retry, restart it (`platybus down`, `platybus up`), or pass --local to open "
        "the stores in this process anyway"
    )


def find_server(project: Project) -> tuple[ServerState, str | None] | None:
    """The running server that serves ``project`` and the API token it expects.

    Either the project is served directly (state in its own ``.platybus/``) or by the
    hub whose directory contains it. Raises :class:`DeployError` when such a server
    exists but does not respond: falling back to an in-process engine then would write
    to the stores behind the server's back.
    """
    status, state = server_status(project)
    if state is not None and status == "running":
        return state, project.config.server.token
    if state is not None and status == "unresponsive":
        raise _unresponsive(f"project '{project.name}'", state)
    from platybus.hub import Hub

    try:
        hub = Hub.find(project.root.parent)
    except errors.PlatybusError:
        return None
    if hub is None or all(ref.path != project.root for ref in hub.refs()):
        return None
    status, state = server_status(hub)
    if state is not None and status == "running":
        return state, hub.config.server.token
    if state is not None and status == "unresponsive":
        raise _unresponsive(f"hub '{hub.name}'", state)
    return None


@contextmanager
def connect(project: Project, *, local: bool = False) -> Iterator[PlatybusClient]:
    """Client for ``project``: the running server if any (unless ``local``), else in-process."""
    if not local:
        found = find_server(project)
        if found is not None:
            state, token = found
            yield RemoteClient(state.url, token, project=project.name)
            return
    with Engine.open(project) as engine:
        yield LocalClient(project, engine)
