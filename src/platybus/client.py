"""One interface for the CLI, whether a server is running or not.

If ``platybus up`` is running for the project, commands go through its HTTP API (the
server owns the lake; this is the only option in full mode). Otherwise the lake is
opened in-process (lite defaults).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote

from platybus import errors
from platybus.config.loader import Project
from platybus.connectors.base import ConnectionCheck
from platybus.deploy.state import running_server
from platybus.engine import Engine
from platybus.engine.serialize import to_json_rows

Params = Sequence[Any] | Mapping[str, Any] | None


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
    def __init__(self, base_url: str, token: str | None = None, *, timeout: float = 3600) -> None:
        self.target = base_url
        self.token = token
        self.timeout = timeout

    def request(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 - base URL comes from our state file
            f"{self.target}{path}", data=data, method=method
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

    def test_connection(self, name: str) -> ConnectionCheck:
        data = self.request("POST", f"/api/connections/{quote(name, safe='')}:test")
        return ConnectionCheck(
            ok=bool(data["ok"]),
            message=str(data["message"]),
            latency_ms=float(data.get("latency_ms") or 0.0),
            details={str(k): str(v) for k, v in (data.get("details") or {}).items()},
        )


@contextmanager
def connect(project: Project, *, local: bool = False) -> Iterator[PlatybusClient]:
    """Client for ``project``: the running server if any (unless ``local``), else in-process."""
    if not local:
        state = running_server(project)
        if state is not None:
            yield RemoteClient(state.url, project.config.server.token)
            return
    with Engine.open(project) as engine:
        yield LocalClient(project, engine)
