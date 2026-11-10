"""``platybus plugins`` — installed plugins and which ones the project uses."""

from __future__ import annotations

from typing import Annotated

import typer

from platybus.cli._context import current_project
from platybus.cli._output import console, print_json, render_table
from platybus.errors import ProjectNotFoundError
from platybus.plugins import manage
from platybus.plugins.registry import load_plugins

app = typer.Typer(help="Installed plugins: connectors, transform engines, dashboards.")


@app.callback(invoke_without_command=True)
def plugins(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the list as JSON.")] = False,
) -> None:
    """List installed plugins (inside a project: with their state for it).

    Example: platybus plugins --json
    """
    if ctx.invoked_subcommand is not None:
        return
    try:
        project = current_project()
    except ProjectNotFoundError:
        project = None
    if project is not None:
        rows = [
            {
                "name": p.name,
                "kind": p.kind,
                "title": p.title,
                "package": p.package,
                "version": p.version,
                "active": p.active,
                "configured": p.configured,
                "error": p.error or p.settings_error,
            }
            for p in manage.plugin_infos(project)
        ]
    else:
        rows = [
            {
                "name": p.name,
                "kind": p.plugin.kind if p.plugin else None,
                "title": p.plugin.title if p.plugin else p.name,
                "package": p.package,
                "version": p.version,
                "active": None,
                "configured": None,
                "error": p.error,
            }
            for p in sorted(load_plugins().values(), key=lambda p: p.name)
        ]
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("no plugins installed (try: pip install 'platybus[standard]')")
        return
    render_table(
        ["kind", "name", "title", "package", "version", "state"],
        [
            [
                r["kind"] or "?",
                r["name"],
                r["title"],
                r["package"],
                r["version"],
                r["error"]
                or ("active" if r["active"] else "installed" if r["active"] is not None else ""),
            ]
            for r in sorted(rows, key=lambda r: (str(r["kind"]), str(r["name"])))
        ],
    )


@app.command("use")
def use(
    transform: Annotated[
        str | None, typer.Option("--transform", help="Transform engine, e.g. dbt or sql.")
    ] = None,
    dashboards: Annotated[
        list[str] | None,
        typer.Option("--dashboards", help="Dashboard provider to enable (repeatable, in order)."),
    ] = None,
) -> None:
    """Choose the project's transform engine and dashboard providers (writes plugins.yml).

    Example: platybus plugins use --transform dbt --dashboards native --dashboards superset
    """
    project = current_project()
    manage.set_selection(project, transform=transform, dashboards=dashboards or None)
    console.print("[green]saved[/] plugins.yml (restart `platybus up` to apply)")
