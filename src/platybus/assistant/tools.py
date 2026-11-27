"""Tools of the assistant (the same tools are served over MCP).

Every tool is built on an existing service (engine introspection, read-only SQL, run
history, dashboards files, skills). A tool returns a :class:`ToolOutcome`: a one-line
``summary`` and structured ``data`` for the UI, and ``content`` for the model. Everything
leaving a tool is masked (known secret values and URL credentials) and ``content`` is
size-limited, because tool output is untrusted data that flows back into the model.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from platybus.assistant import skills as skills_service
from platybus.assistant.base import ToolSpec
from platybus.assistant.redaction import scrub
from platybus.assistant.sqlguard import check_read_only
from platybus.config.assistant import SKILL_NAME_PATTERN, AssistantConfig
from platybus.config.loader import Project, format_validation_error
from platybus.engine import Engine
from platybus.engine.introspect import list_columns, list_schemas, list_tables
from platybus.engine.serialize import json_value, to_json_rows
from platybus.errors import InvalidRequestError, NotFoundError, PlatybusError
from platybus.log import get_logger, recent_lines
from platybus.sqlutil import quote_qualified

log = get_logger(__name__)

DASHBOARD_NAME_PATTERN = r"^[A-Za-z0-9_\-]{1,64}$"
_DASHBOARD_SUFFIXES = (".yml", ".yaml")
MAX_LISTED_TABLES = 500
MAX_RUN_LOG_LINES = 300
SAMPLE_ROWS = 5


@dataclass
class ToolContext:
    """What tools run against: one open project."""

    project: Project
    engine: Engine
    #: Values masked in every tool output.
    secrets: Sequence[str] = ()
    #: Directory of the hub serving the project (its server log lives there).
    hub_root: Path | None = None

    @property
    def config(self) -> AssistantConfig:
        return self.project.config.assistant


@dataclass(frozen=True)
class ToolOutcome:
    ok: bool
    summary: str
    #: ``ToolData`` for the UI (``kind``: table, dashboard, log, json) or None.
    data: dict[str, Any] | None = None
    #: What the model reads (JSON or text; masked and truncated by :func:`run_tool`).
    content: str = ""


Handler = Callable[[ToolContext, Any], ToolOutcome]


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    input_model: type[BaseModel]
    handler: Handler
    #: Offered only when the project allows dashboard writes.
    needs_dashboard_writes: bool = False


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _jsonable(value: Any) -> Any:
    return json.loads(_dump(value)) if value is not None else None


# ---------------------------------------------------------------------- catalog
class ListSchemasInput(_Input):
    store: str | None = Field(None, description="Store name (default: every attached store).")


def _list_schemas(ctx: ToolContext, args: ListSchemasInput) -> ToolOutcome:
    engine = ctx.engine
    names = [args.store] if args.store else list(engine.stores)
    stores = []
    count = 0
    for name in names:
        backend = engine.store(name)
        schemas = [{"name": s.name, "tables": s.table_count} for s in list_schemas(engine, name)]
        count += len(schemas)
        stores.append(
            {
                "store": backend.name,
                "type": backend.type,
                "primary": backend.name == engine.primary.name,
                "schemas": schemas,
            }
        )
    value = {"stores": stores, "unavailable_stores": dict(engine.store_errors)}
    summary = f"{count} schema(s) in {len(stores)} store(s)"
    return ToolOutcome(True, summary, {"kind": "json", "value": value}, _dump(value))


class ListTablesInput(_Input):
    schema_: str | None = Field(None, alias="schema", description="Only tables of this schema.")
    store: str | None = Field(None, description="Store name (default: the primary store).")


def _list_tables(ctx: ToolContext, args: ListTablesInput) -> ToolOutcome:
    tables = list_tables(ctx.engine, args.schema_, args.store)
    store = ctx.engine.store(args.store).name
    rows = [
        {
            "table": t.qualified,
            "kind": t.kind,
            "row_count": t.row_count,
            "comment": t.comment,
        }
        for t in tables[:MAX_LISTED_TABLES]
    ]
    value: dict[str, Any] = {"store": store, "tables": rows, "total": len(tables)}
    if len(tables) > MAX_LISTED_TABLES:
        value["note"] = f"only the first {MAX_LISTED_TABLES} tables are listed: filter by schema"
    return ToolOutcome(
        True, f"{len(tables)} table(s) in {store}", {"kind": "json", "value": value}, _dump(value)
    )


class DescribeTableInput(_Input):
    table: str = Field(
        ...,
        min_length=1,
        description="schema.table (primary store) or store.schema.table; a bare table name "
        "works when it is unique.",
    )


def _resolve_table(ctx: ToolContext, name: str) -> tuple[str | None, str, str]:
    parts = name.split(".")
    if len(parts) == 3:
        return parts[0], parts[1], parts[2]
    if len(parts) == 2:
        if parts[0] in ctx.engine.stores and parts[0] != ctx.engine.primary.name:
            matches = [t for t in list_tables(ctx.engine, None, parts[0]) if t.name == parts[1]]
            if len(matches) == 1:
                return parts[0], matches[0].schema, parts[1]
        return None, parts[0], parts[1]
    if len(parts) == 1:
        matches = [t for t in list_tables(ctx.engine) if t.name == name]
        if len(matches) == 1:
            return None, matches[0].schema, name
        if matches:
            options = ", ".join(t.qualified for t in matches)
            raise InvalidRequestError(f"table '{name}' is ambiguous: {options}")
        raise NotFoundError(f"table '{name}' does not exist (use list_tables)")
    raise InvalidRequestError(f"invalid table name {name!r}")


def _describe_table(ctx: ToolContext, args: DescribeTableInput) -> ToolOutcome:
    store, schema, table = _resolve_table(ctx, args.table)
    columns = list_columns(ctx.engine, schema, table, store)
    catalog = ctx.engine.store(store).name
    info = next(t for t in list_tables(ctx.engine, schema, store) if t.name == table)
    sample: dict[str, Any] = {}
    try:
        result = ctx.engine.execute(
            f"SELECT * FROM {quote_qualified(catalog, schema, table)} LIMIT {SAMPLE_ROWS}",
            max_rows=SAMPLE_ROWS,
            read_only=True,
        )
        sample = {"columns": [c.name for c in result.columns], "rows": to_json_rows(result.table)}
    except PlatybusError as exc:
        sample = {"error": exc.message}
    value = {
        "table": f"{catalog}.{schema}.{table}",
        "kind": info.kind,
        "row_count": info.row_count,
        "comment": info.comment,
        "columns": [
            {"name": c.name, "type": c.type, "nullable": c.nullable, "comment": c.comment}
            for c in columns
        ],
        "sample": sample,
    }
    summary = f"{schema}.{table}: {len(columns)} column(s)"
    return ToolOutcome(True, summary, {"kind": "json", "value": value}, _dump(value))


# ---------------------------------------------------------------------- SQL
class RunSqlInput(_Input):
    sql: str = Field(
        ...,
        min_length=1,
        max_length=100_000,
        description="One read-only DuckDB statement: SELECT, WITH, DESCRIBE, SHOW, SUMMARIZE "
        "or EXPLAIN. Refer to tables as schema.table (primary store) or store.schema.table.",
    )
    limit: Annotated[int, Field(ge=1)] | None = Field(
        None, description="Maximum rows to return (capped by the project's row limit)."
    )


def _run_sql(ctx: ToolContext, args: RunSqlInput) -> ToolOutcome:
    kind = check_read_only(args.sql)
    cap = ctx.config.row_limit
    limit = min(args.limit or cap, cap)
    result = ctx.engine.execute(args.sql, max_rows=limit, read_only=kind == "SELECT")
    rows = to_json_rows(result.table)
    columns = [{"name": c.name, "type": c.type} for c in result.columns]
    data = {
        "kind": "table",
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": result.truncated,
        "sql": args.sql,
    }
    for_model = {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": result.truncated,
    }
    if result.truncated:
        for_model["note"] = f"more rows exist; only the first {limit} are returned"
    summary = f"{len(rows)} row(s)" + (f" (truncated at {limit})" if result.truncated else "")
    return ToolOutcome(True, summary, data, _dump(for_model))


# ---------------------------------------------------------------------- pipelines and runs
class NoInput(_Input):
    pass


def _list_pipelines(ctx: ToolContext, _: NoInput) -> ToolOutcome:
    from platybus.etl import service

    rows = _jsonable(
        service.list_pipeline_summaries(ctx.engine, ctx.project, service.cron_next_run(ctx.project))
    )
    value = {"pipelines": rows}
    return ToolOutcome(
        True, f"{len(rows)} pipeline(s)", {"kind": "json", "value": value}, _dump(value)
    )


class ListRunsInput(_Input):
    pipeline: str | None = Field(None, description="Only runs of this pipeline.")
    limit: Annotated[int, Field(ge=1, le=100)] = Field(20, description="Number of runs.")


def _list_runs(ctx: ToolContext, args: ListRunsInput) -> ToolOutcome:
    from platybus.etl import history, service

    runs = history.list_runs(ctx.engine, pipeline=args.pipeline, limit=args.limit)
    rows = _jsonable([service.run_summary(r) for r in runs])
    value = {"runs": rows}
    return ToolOutcome(True, f"{len(rows)} run(s)", {"kind": "json", "value": value}, _dump(value))


class GetRunInput(_Input):
    run_id: str = Field(..., min_length=1, max_length=128, description="Run id (list_runs).")


def _get_run(ctx: ToolContext, args: GetRunInput) -> ToolOutcome:
    from platybus.etl import history, service

    detail = _jsonable(service.run_detail(history.get_run(ctx.engine, args.run_id)))
    lines = str(detail.pop("log", "") or "").splitlines()
    if len(lines) > MAX_RUN_LOG_LINES:
        detail["log_note"] = f"only the last {MAX_RUN_LOG_LINES} of {len(lines)} log lines"
        lines = lines[-MAX_RUN_LOG_LINES:]
    detail["log"] = lines
    summary = f"run {args.run_id}: {detail.get('status')}"
    return ToolOutcome(True, summary, {"kind": "json", "value": detail}, _dump(detail))


class ReadServerLogInput(_Input):
    tail: Annotated[int, Field(ge=1, le=1000)] = Field(200, description="Number of lines.")
    grep: str | None = Field(
        None, max_length=200, description="Only lines containing this text (case-insensitive)."
    )


def _server_log_lines(ctx: ToolContext) -> tuple[str, list[str]]:
    candidates = [ctx.project.state_dir / "logs" / "server.log"]
    if ctx.hub_root is not None:
        candidates.append(ctx.hub_root / ".platybus" / "logs" / "server.log")
    for path in candidates:
        if path.is_file():
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                return "server.log", [line.rstrip("\n") for line in deque(handle, maxlen=20_000)]
    return "process", recent_lines()


def _read_server_log(ctx: ToolContext, args: ReadServerLogInput) -> ToolOutcome:
    source, lines = _server_log_lines(ctx)
    if args.grep:
        needle = args.grep.lower()
        lines = [line for line in lines if needle in line.lower()]
    lines = [scrub(line, ctx.secrets) for line in lines[-args.tail :]]
    data = {"kind": "log", "source": source, "lines": lines}
    summary = f"{len(lines)} log line(s) from {source}"
    return ToolOutcome(True, summary, data, "\n".join(lines) or "(no matching log lines)")


# ---------------------------------------------------------------------- dashboards
def dashboard_model() -> type[BaseModel] | None:
    """The native dashboard spec model, from whichever plugin provides it."""
    from platybus.plugins.registry import load_plugins

    for loaded in sorted(load_plugins().values(), key=lambda p: p.name):
        if loaded.plugin is not None and "dashboard" in loaded.plugin.schemas:
            return loaded.plugin.schemas["dashboard"]
    return None


def _dashboard_files(project: Project) -> dict[str, Path]:
    folder = project.dashboards_dir
    if not folder.is_dir():
        return {}
    files: dict[str, Path] = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in _DASHBOARD_SUFFIXES:
            files.setdefault(path.stem, path)
    return files


def _validate_dashboard(spec: Any, where: str) -> BaseModel | None:
    model = dashboard_model()
    if model is None:
        return None
    if not isinstance(spec, dict):
        raise InvalidRequestError(f"{where}: expected a mapping")
    try:
        return model.model_validate(spec)
    except ValidationError as exc:
        raise InvalidRequestError(format_validation_error(where, exc)) from None


def _dashboard_url(project: Project, name: str) -> str:
    return f"/p/{project.name}/dashboards/{name}"


def _list_dashboards(ctx: ToolContext, _: NoInput) -> ToolOutcome:
    items = []
    for name, path in _dashboard_files(ctx.project).items():
        entry: dict[str, Any] = {"name": name, "path": f"dashboards/{path.name}"}
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            spec = _validate_dashboard(raw, f"dashboards/{path.name}")
            entry["title"] = (raw or {}).get("title", name) if isinstance(raw, dict) else name
            entry["widgets"] = len(getattr(spec, "widgets", []) or [])
        except (PlatybusError, yaml.YAMLError, OSError) as exc:
            entry["error"] = exc.message if isinstance(exc, PlatybusError) else str(exc)
        items.append(entry)
    value = {"dashboards": items, "writes_allowed": ctx.config.allow_dashboard_writes}
    return ToolOutcome(
        True, f"{len(items)} dashboard(s)", {"kind": "json", "value": value}, _dump(value)
    )


class GetDashboardInput(_Input):
    name: str = Field(..., pattern=DASHBOARD_NAME_PATTERN, description="Dashboard name.")


def _get_dashboard(ctx: ToolContext, args: GetDashboardInput) -> ToolOutcome:
    path = _dashboard_files(ctx.project).get(args.name)
    if path is None:
        raise NotFoundError(f"dashboard '{args.name}' not found in dashboards/")
    text = path.read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    title = raw.get("title", args.name) if isinstance(raw, dict) else args.name
    data = {
        "kind": "dashboard",
        "name": args.name,
        "title": str(title),
        "path": f"dashboards/{path.name}",
        "url": _dashboard_url(ctx.project, args.name),
    }
    value = {**data, "yaml": text}
    try:
        _validate_dashboard(raw, f"dashboards/{path.name}")
    except PlatybusError as exc:
        value["error"] = exc.message
    return ToolOutcome(True, f"dashboard {args.name}", data, _dump(value))


class SaveDashboardInput(_Input):
    name: str = Field(
        ...,
        pattern=DASHBOARD_NAME_PATTERN,
        description="File name without .yml (letters, digits, _ and -).",
    )
    spec: dict[str, Any] | str = Field(
        ...,
        description="The native dashboard spec (title, description, refresh, filters, "
        "widgets), as an object or as YAML text. Widget SQL must be read-only.",
    )


class _LiteralDumper(yaml.SafeDumper):
    """Multi-line strings (SQL, Markdown) as ``|`` blocks."""


def _str_presenter(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_LiteralDumper.add_representer(str, _str_presenter)


def _save_dashboard(ctx: ToolContext, args: SaveDashboardInput) -> ToolOutcome:
    if not ctx.config.allow_dashboard_writes:
        raise InvalidRequestError(
            "dashboard writes are disabled for this project (assistant.allow_dashboard_writes)"
        )
    spec: Any = args.spec
    if isinstance(spec, str):
        try:
            spec = yaml.safe_load(spec)
        except yaml.YAMLError as exc:
            raise InvalidRequestError(f"spec: invalid YAML: {exc}") from None
    if dashboard_model() is None:
        raise InvalidRequestError(
            "native dashboards are not installed (pip install platybus-dashboards)"
        )
    where = f"dashboards/{args.name}.yml"
    _validate_dashboard(spec, where)
    for widget in spec.get("widgets") or []:
        sql = widget.get("sql") if isinstance(widget, dict) else None
        if isinstance(sql, str) and sql.strip():
            try:
                check_read_only(re.sub(r"(?<!:):[A-Za-z_][A-Za-z0-9_]*", "NULL", sql))
            except PlatybusError as exc:
                widget_id = widget.get("id") or widget.get("title") or "?"
                raise InvalidRequestError(f"{where}: widget '{widget_id}': {exc.message}") from None
    existing = _dashboard_files(ctx.project).get(args.name)
    path = existing or ctx.project.dashboards_dir / f"{args.name}.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "# Saved by the Platybus assistant.\n" + yaml.dump(
        spec, Dumper=_LiteralDumper, sort_keys=False, allow_unicode=True, width=100
    )
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)
    data = {
        "kind": "dashboard",
        "name": args.name,
        "title": str(spec.get("title", args.name)),
        "path": f"dashboards/{path.name}",
        "url": _dashboard_url(ctx.project, args.name),
    }
    verb = "updated" if existing else "created"
    return ToolOutcome(True, f"dashboard {args.name} {verb}", data, _dump({**data, "saved": verb}))


# ---------------------------------------------------------------------- skills
def _list_skills(ctx: ToolContext, _: NoInput) -> ToolOutcome:
    items = [
        {"name": s.name, "title": s.meta.title, "description": s.meta.description}
        for s in skills_service.enabled_skills(ctx.project)
    ]
    value = {"skills": items}
    return ToolOutcome(
        True, f"{len(items)} skill(s)", {"kind": "json", "value": value}, _dump(value)
    )


class LoadSkillInput(_Input):
    name: str = Field(..., pattern=SKILL_NAME_PATTERN, description="Skill name (list_skills).")


def _load_skill(ctx: ToolContext, args: LoadSkillInput) -> ToolOutcome:
    skill = skills_service.load_enabled_skill(ctx.project, args.name)
    value = {"name": skill.name, "title": skill.meta.title, "version": skill.meta.version}
    content = f"# Skill: {skill.meta.title}\n\n{skill.body}"
    return ToolOutcome(
        True, f"skill {skill.name} loaded", {"kind": "json", "value": value}, content
    )


# ---------------------------------------------------------------------- registry
def _tool(
    name: str,
    description: str,
    model: type[BaseModel],
    handler: Handler,
    *,
    read_only: bool = True,
    needs_dashboard_writes: bool = False,
) -> Tool:
    schema = model.model_json_schema(by_alias=True)
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        if isinstance(prop, dict):
            prop.pop("title", None)
    schema.setdefault("properties", {})
    return Tool(
        ToolSpec(name, description, schema, read_only), model, handler, needs_dashboard_writes
    )


TOOLS: dict[str, Tool] = {
    t.spec.name: t
    for t in (
        _tool(
            "list_schemas",
            "List the stores attached to the project and their schemas with table counts.",
            ListSchemasInput,
            _list_schemas,
        ),
        _tool(
            "list_tables",
            "List tables and views (with estimated row counts) of a store, optionally of one "
            "schema.",
            ListTablesInput,
            _list_tables,
        ),
        _tool(
            "describe_table",
            "Columns (name, type, nullability, comment), row count and a few sample rows of "
            "one table.",
            DescribeTableInput,
            _describe_table,
        ),
        _tool(
            "run_sql",
            "Run one read-only DuckDB query against the project's lake and return rows "
            "(capped by the row limit). Writes, DDL, settings and local file reads are "
            "refused.",
            RunSqlInput,
            _run_sql,
        ),
        _tool(
            "list_pipelines",
            "List pipelines with schedule, step counts and the last run.",
            NoInput,
            _list_pipelines,
        ),
        _tool(
            "list_runs",
            "Recent pipeline runs (newest first) with status, duration and error.",
            ListRunsInput,
            _list_runs,
        ),
        _tool(
            "get_run",
            "One pipeline run with per-step results and its log (secrets masked).",
            GetRunInput,
            _get_run,
        ),
        _tool(
            "read_server_log",
            "Last lines of the Platybus server log, optionally filtered (secrets masked).",
            ReadServerLogInput,
            _read_server_log,
        ),
        _tool(
            "list_dashboards",
            "List the native YAML dashboards in dashboards/ (title, widgets, errors).",
            NoInput,
            _list_dashboards,
        ),
        _tool(
            "get_dashboard",
            "The YAML of one native dashboard.",
            GetDashboardInput,
            _get_dashboard,
        ),
        _tool(
            "save_dashboard",
            "Create or replace a native dashboard (dashboards/<name>.yml) after validating "
            "it against the dashboard schema. Only available when the project allows it.",
            SaveDashboardInput,
            _save_dashboard,
            read_only=False,
            needs_dashboard_writes=True,
        ),
        _tool(
            "list_skills",
            "List the skills enabled in this project (name, title, description).",
            NoInput,
            _list_skills,
        ),
        _tool(
            "load_skill",
            "Load the instructions of a skill. Load a skill before a task it describes.",
            LoadSkillInput,
            _load_skill,
        ),
    )
}


def available_tools(config: AssistantConfig) -> list[Tool]:
    """Tools offered for a project (dashboard writes only when allowed)."""
    return [
        t for t in TOOLS.values() if not t.needs_dashboard_writes or config.allow_dashboard_writes
    ]


def _scrub_tree(value: Any, secrets: Sequence[str]) -> Any:
    if isinstance(value, str):
        return scrub(value, secrets)
    if isinstance(value, list):
        return [_scrub_tree(v, secrets) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_tree(v, secrets) for k, v in value.items()}
    return json_value(value)


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated: {len(text) - limit} more characters]"


def run_tool(ctx: ToolContext, name: str, arguments: Mapping[str, Any] | None) -> ToolOutcome:
    """Validate the input, run the tool, then mask and size-limit what it returns."""
    tool = TOOLS.get(name)
    allowed = {t.spec.name for t in available_tools(ctx.config)}
    if tool is None or name not in allowed:
        if tool is not None and tool.needs_dashboard_writes:
            message = (
                "dashboard writes are disabled for this project (assistant.allow_dashboard_writes)"
            )
        else:
            message = f"unknown tool '{name}'"
        return ToolOutcome(False, message, None, message)
    try:
        args = tool.input_model.model_validate(dict(arguments or {}))
    except ValidationError as exc:
        message = format_validation_error(f"{name} input", exc)
        return ToolOutcome(False, "invalid input", None, message)
    try:
        outcome = tool.handler(ctx, args)
    except PlatybusError as exc:
        message = scrub(exc.message, ctx.secrets)
        return ToolOutcome(False, truncate(message, 300), None, message)
    except Exception:  # a broken tool must not end the conversation
        log.exception("assistant tool failed", tool=name)
        message = "internal error while running the tool (see the server log)"
        return ToolOutcome(False, message, None, message)
    data = _scrub_tree(outcome.data, ctx.secrets) if outcome.data is not None else None
    content = truncate(scrub(outcome.content, ctx.secrets), ctx.config.tool_output_chars)
    return ToolOutcome(outcome.ok, scrub(outcome.summary, ctx.secrets), data, content)
