"""``platybus run | runs | pipelines | compile`` — pipelines, run history and models."""

from __future__ import annotations

from typing import Annotated, Any

import typer
from rich.syntax import Syntax
from rich.table import Table

from platybus.cli._context import current_project
from platybus.cli._output import console, err_console, print_json
from platybus.client import connect

_STATUS_STYLE = {
    "success": "green",
    "failed": "bold red",
    "warn": "yellow",
    "skipped": "dim",
    "running": "cyan",
    "queued": "cyan",
}

LocalOpt = Annotated[
    bool, typer.Option("--local", help="Run in-process even if a server is running.")
]
JsonOpt = Annotated[bool, typer.Option("--json", help="Print the result as JSON.")]


def _status(value: str | None) -> str:
    text = value or "-"
    style = _STATUS_STYLE.get(text, "")
    return f"[{style}]{text}[/]" if style else text


def _duration(ms: float | None) -> str:
    if ms is None:
        return "-"
    return f"{ms / 1000:.2f}s" if ms >= 1000 else f"{ms:.0f}ms"


def _rows(value: int | None) -> str:
    return "-" if value is None else str(value)


def _print_step(step: dict[str, Any]) -> None:
    rows = f" {step['rows']} rows" if step.get("rows") is not None else ""
    console.print(
        f"  {_status(step['status']):<20} {step['kind']:<8} {step['name']}"
        f"[dim]{rows} ({_duration(step.get('duration_ms'))})[/]",
        highlight=False,
    )


def _steps_table(steps: list[dict[str, Any]]) -> Table:
    table = Table(header_style="bold cyan")
    for col in ("step", "kind", "status", "rows", "time", "message"):
        table.add_column(col, overflow="fold")
    for step in steps:
        table.add_row(
            step["name"],
            step["kind"],
            _status(step["status"]),
            _rows(step.get("rows")),
            _duration(step.get("duration_ms")),
            step.get("message") or "",
        )
    return table


def _run_header(run: dict[str, Any]) -> str:
    return (
        f"run [bold]{run['run_id']}[/] of [bold]{run['pipeline']}[/]: {_status(run['status'])} "
        f"in {_duration(run.get('duration_ms'))} [dim]({run['trigger']})[/]"
    )


def run(
    pipeline: Annotated[str, typer.Argument(help="Pipeline name (pipelines/<name>.yml).")],
    select: Annotated[
        list[str] | None,
        typer.Option(
            "--select",
            "-s",
            help="Models to build (overrides transform.select): staging.*, +name, name+, tag:x.",
        ),
    ] = None,
    full_refresh: Annotated[
        bool,
        typer.Option("--full-refresh", help="Rebuild incremental models and reload extracts."),
    ] = False,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Run a pipeline: seeds, extracts, models and checks. Exit code 2 if it fails.

    Example: platybus run demo --select +marts.sales_daily
    """
    project = current_project()
    with connect(project, local=local) as client:
        if not as_json:
            where = "" if client.target == "local" else f" on {client.target}"
            console.print(f"Running pipeline [bold]{pipeline}[/]{where}")
        result = client.run_pipeline(
            pipeline,
            select=select or None,
            full_refresh=full_refresh,
            on_step=None if as_json else _print_step,
        )
    if as_json:
        print_json(result)
    else:
        console.print(_run_header(result))
        if result.get("error"):
            err_console.print(f"[bold red]error:[/] {result['error']}", highlight=False)
    if result["status"] != "success":
        raise typer.Exit(2)


runs_app = typer.Typer(
    help="Pipeline run history. Without a subcommand lists recent runs.",
    invoke_without_command=True,
)

PipelineOpt = Annotated[
    str | None, typer.Option("--pipeline", "-p", help="Only runs of this pipeline.")
]
StatusOpt = Annotated[
    str | None, typer.Option("--status", help="Filter: queued, running, success, failed.")
]
LimitOpt = Annotated[int, typer.Option("--limit", "-n", min=1, max=1000, help="Max runs.")]


def _list_runs(
    pipeline: str | None, status: str | None, limit: int, as_json: bool, local: bool
) -> None:
    project = current_project()
    with connect(project, local=local) as client:
        rows = client.list_runs(pipeline=pipeline, status=status, limit=limit)
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("[dim]no runs yet (start one with `platybus run <pipeline>`)[/]")
        return
    table = Table(header_style="bold cyan")
    for col in ("run_id", "pipeline", "status", "trigger", "started_at", "duration"):
        table.add_column(col, no_wrap=True)
    table.add_column("error", overflow="fold")
    for r in rows:
        table.add_row(
            r["run_id"],
            r["pipeline"],
            _status(r["status"]),
            r["trigger"],
            str(r["started_at"])[:19].replace("T", " "),
            _duration(r.get("duration_ms")),
            (r.get("error") or "")[:120],
        )
    console.print(table)


@runs_app.callback()
def runs_root(
    ctx: typer.Context,
    pipeline: PipelineOpt = None,
    status: StatusOpt = None,
    limit: LimitOpt = 20,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Pipeline run history.

    Example: platybus runs --pipeline demo
    """
    if ctx.invoked_subcommand is None:
        _list_runs(pipeline, status, limit, as_json, local)


@runs_app.command("list")
def runs_list(
    pipeline: PipelineOpt = None,
    status: StatusOpt = None,
    limit: LimitOpt = 20,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """List recent runs, newest first.

    Example: platybus runs list --status failed
    """
    _list_runs(pipeline, status, limit, as_json, local)


@runs_app.command("show")
def runs_show(
    run_id: Annotated[str, typer.Argument(help="Run id from `platybus runs`.")],
    log: Annotated[bool, typer.Option("--log", help="Also print the run log.")] = False,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Show one run with its steps.

    Example: platybus runs show 3f2a9c0d1e2b4a5c --log
    """
    project = current_project()
    with connect(project, local=local) as client:
        detail = client.get_run(run_id)
    if as_json:
        print_json(detail)
        return
    console.print(_run_header(detail))
    if detail.get("error"):
        console.print(f"[bold red]error:[/] {detail['error']}", highlight=False)
    if detail.get("steps"):
        console.print(_steps_table(detail["steps"]))
    if log and detail.get("log"):
        console.print(detail["log"], highlight=False, markup=False)


def pipelines(
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """List pipelines with their schedule and last run.

    Example: platybus pipelines
    """
    project = current_project()
    with connect(project, local=local) as client:
        rows = client.list_pipelines()
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("[dim]no pipelines in pipelines/[/]")
        return
    table = Table(header_style="bold cyan")
    for col in ("pipeline", "schedule", "steps", "last run", "next run", "description"):
        table.add_column(col, overflow="fold")
    for p in rows:
        steps = p["steps"]
        last = p.get("last_run")
        last_text = (
            f"{_status(last['status'])} {str(last['started_at'])[:16].replace('T', ' ')}"
            if last
            else "-"
        )
        desc = p.get("description") or ""
        if p.get("error"):
            desc = f"[red]invalid:[/] {p['error'].splitlines()[0]}"
        table.add_row(
            p["name"],
            p.get("schedule") or "-",
            f"{steps['seeds']} seeds, {steps['extract']} extracts, "
            f"{steps['models']} models, {steps['checks']} checks",
            last_text,
            str(p.get("next_run_at") or "-")[:16].replace("T", " "),
            desc,
        )
    console.print(table)


def compile_model(
    model: Annotated[str, typer.Argument(help="Model as schema.name or a unique name.")],
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Print the compiled SQL of a model (Jinja rendered, refs resolved).

    Example: platybus compile marts.sales_daily
    """
    project = current_project()
    with connect(project, local=local) as client:
        detail = client.get_model(model)
    if as_json:
        print_json(detail)
        return
    if detail.get("compiled_sql") is None:
        err_console.print(f"[bold red]error:[/] {detail.get('compile_error')}", highlight=False)
        raise typer.Exit(1)
    err_console.print(
        f"[dim]-- {detail['schema']}.{detail['name']} ({detail['materialized']}) "
        f"from {detail['path']}[/]"
    )
    if console.is_terminal:
        console.print(Syntax(detail["compiled_sql"], "sql", word_wrap=True))
    else:
        console.print(detail["compiled_sql"], highlight=False, markup=False, soft_wrap=True)
