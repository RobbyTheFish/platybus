"""Dashboards service: load specs, run widget queries with bound filters, cache results."""

from __future__ import annotations

import hashlib
import json
import threading
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from platybus.config.loader import Project, read_yaml, validate_model
from platybus.engine import Column, Engine
from platybus.engine.serialize import json_value, to_json_rows
from platybus.errors import ConfigError, InvalidRequestError, NotFoundError, PlatybusError
from platybus.log import get_logger
from platybus_dashboards.cache import TTLCache
from platybus_dashboards.params import ParamValue, bind_params, resolve_filters
from platybus_dashboards.shaping import shape
from platybus_dashboards.spec import DashboardSpec, DataWidget, FilterSpec

log = get_logger(__name__)

#: Cache TTL for dashboards without ``refresh`` (the snapshot id in the key already
#: invalidates results when lake data changes).
DEFAULT_TTL = 300.0
#: Maximum number of choices returned for an ``options_sql`` select filter.
MAX_OPTIONS = 1000

_SUFFIXES = (".yml", ".yaml")


@dataclass(frozen=True)
class DashboardSummary:
    id: str
    title: str
    description: str | None
    widget_count: int
    error: str | None = None


@dataclass(frozen=True)
class Dashboard:
    """A validated dashboard with every widget's SQL resolved (``sql_file`` read)."""

    id: str
    path: Path
    spec: DashboardSpec
    sql: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class WidgetResult:
    columns: list[Column]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: float
    snapshot_id: int | None
    cached: bool
    params: dict[str, Any]


def _utc_today() -> date:
    return datetime.now(UTC).date()


def _json_params(params: Mapping[str, ParamValue]) -> dict[str, Any]:
    return {k: json_value(v) for k, v in params.items()}


class DashboardService:
    """Dashboards of one project, evaluated against the lake through :class:`Engine`."""

    def __init__(
        self,
        project: Project,
        engine: Engine,
        *,
        cache: TTLCache[WidgetResult] | None = None,
        today: Callable[[], date] = _utc_today,
    ) -> None:
        self.project = project
        self.engine = engine
        self.cache: TTLCache[WidgetResult] = cache or TTLCache()
        self._options: TTLCache[list[Any]] = TTLCache(max_entries=128)
        self._today = today

    def stop(self) -> None:
        """Release cached results (called on server shutdown)."""
        self.cache.clear()
        self._options.clear()

    # ------------------------------------------------------------------ specs
    def _files(self) -> dict[str, Path]:
        folder = self.project.dashboards_dir
        if not folder.is_dir():
            return {}
        files: dict[str, Path] = {}
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.suffix.lower() in _SUFFIXES:
                files.setdefault(path.stem, path)
        return files

    def summaries(self) -> list[DashboardSummary]:
        """All dashboards; invalid files are listed with ``error`` instead of failing."""
        result: list[DashboardSummary] = []
        for dashboard_id, path in self._files().items():
            try:
                dash = self._load(dashboard_id, path)
            except PlatybusError as exc:
                result.append(DashboardSummary(dashboard_id, dashboard_id, None, 0, exc.message))
                continue
            spec = dash.spec
            result.append(
                DashboardSummary(dashboard_id, spec.title, spec.description, len(spec.widgets))
            )
        return result

    def get(self, dashboard_id: str) -> Dashboard:
        path = self._files().get(dashboard_id)
        if path is None:
            raise NotFoundError(f"dashboard '{dashboard_id}' not found in dashboards/")
        return self._load(dashboard_id, path)

    def _load(self, dashboard_id: str, path: Path) -> Dashboard:
        source = f"dashboards/{path.name}"
        raw = read_yaml(path)
        if not isinstance(raw, dict):
            raise ConfigError(f"{source}: expected a mapping at the top level")
        spec = validate_model(DashboardSpec, raw, source=source)
        sql: dict[str, str] = {}
        for widget in spec.widgets:
            if not isinstance(widget, DataWidget) or widget.id is None:
                continue
            if widget.sql is not None:
                sql[widget.id] = widget.sql
            elif widget.sql_file is not None:
                sql[widget.id] = self._read_sql_file(source, widget.id, widget.sql_file)
        return Dashboard(id=dashboard_id, path=path, spec=spec, sql=sql)

    def _read_sql_file(self, source: str, widget_id: str, name: str) -> str:
        root = self.project.root.resolve()
        target = (root / name).resolve()
        if not target.is_relative_to(root):
            raise ConfigError(
                f"{source}: widget '{widget_id}': sql_file must be inside the project"
            )
        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise ConfigError(
                f"{source}: widget '{widget_id}': sql_file '{name}' not found"
            ) from None
        if not text.strip():
            raise ConfigError(f"{source}: widget '{widget_id}': sql_file '{name}' is empty")
        return text

    # ------------------------------------------------------------------ queries
    def snapshot_id(self) -> int | None:
        """Current lake snapshot id (``None`` if the table format cannot tell)."""
        try:
            value = self.engine.execute(
                "SELECT max(snapshot_id) FROM ducklake_snapshots($lake)",
                {"lake": self.engine.lake},
                read_only=True,
            ).scalar()
        except PlatybusError:
            return None
        return int(value) if isinstance(value, int) else None

    def _ttl(self, spec: DashboardSpec) -> float:
        return float(spec.refresh_seconds or DEFAULT_TTL)

    def query_widget(
        self,
        dashboard_id: str,
        widget_id: str,
        filters: Mapping[str, Any] | None = None,
        *,
        force: bool = False,
    ) -> WidgetResult:
        """Run one widget's query with the given filter values (cached per lake snapshot)."""
        dash = self.get(dashboard_id)
        widget = dash.spec.widget(widget_id)
        if widget is None:
            raise NotFoundError(f"dashboard '{dashboard_id}' has no widget '{widget_id}'")
        if not isinstance(widget, DataWidget):
            raise InvalidRequestError(f"widget '{widget_id}' ({widget.type}) has no query")
        values = resolve_filters(dash.spec, filters or {}, self._today())
        sql, used = bind_params(dash.sql[widget_id], values)
        params = {name: values[name] for name in used}
        json_params = _json_params(params)
        snapshot = self.snapshot_id()
        key = (
            dashboard_id,
            widget_id,
            hashlib.sha256((sql + widget.model_dump_json()).encode()).hexdigest(),
            json.dumps(json_params, sort_keys=True),
            snapshot,
        )
        if not force:
            hit = self.cache.get(key)
            if hit is not None:
                return replace(hit, cached=True)
        result = self.engine.execute(sql, params or None, read_only=True)
        shaped = shape(widget, result.columns, to_json_rows(result.table))
        out = WidgetResult(
            columns=shaped.columns,
            rows=shaped.rows,
            row_count=len(shaped.rows),
            truncated=result.truncated,
            elapsed_ms=result.elapsed_ms,
            snapshot_id=snapshot,
            cached=False,
            params=json_params,
        )
        self.cache.set(key, out, self._ttl(dash.spec))
        log.debug("widget query", dashboard=dashboard_id, widget=widget_id, ms=result.elapsed_ms)
        return out

    def filter_options(self, dashboard_id: str, name: str) -> list[Any]:
        """Choices of a select filter (static ``options`` or the ``options_sql`` result)."""
        dash = self.get(dashboard_id)
        flt: FilterSpec | None = dash.spec.filter(name)
        if flt is None:
            raise NotFoundError(f"dashboard '{dashboard_id}' has no filter '{name}'")
        if flt.type != "select":
            raise InvalidRequestError(f"filter '{name}' is a {flt.type} filter, not a select")
        if flt.options is not None:
            return list(flt.options)
        if flt.options_sql is None:
            return []
        key = (dashboard_id, name, flt.options_sql, self.snapshot_id())
        hit = self._options.get(key)
        if hit is not None:
            return hit
        result = self.engine.execute(flt.options_sql, read_only=True)
        seen: dict[Any, None] = {}
        if result.table.num_columns:
            for value in result.table.column(0).to_pylist():
                if value is None:
                    continue
                seen.setdefault(json_value(value), None)
                if len(seen) >= MAX_OPTIONS:
                    break
        options = list(seen)
        self._options.set(key, options, self._ttl(dash.spec))
        return options


_services: weakref.WeakKeyDictionary[Engine, DashboardService] = weakref.WeakKeyDictionary()
_services_lock = threading.Lock()


def service_for(project: Project, engine: Engine) -> DashboardService:
    """One :class:`DashboardService` (and result cache) per engine."""
    with _services_lock:
        service = _services.get(engine)
        if service is None:
            service = DashboardService(project, engine)
            _services[engine] = service
        return service
