"""``platybus hub`` and ``platybus projects`` — the hub and its projects."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from platybus.cli._context import current_hub
from platybus.cli._output import console, fail, print_json, render_table
from platybus.client import RemoteClient
from platybus.deploy.state import running_server
from platybus.hub import Hub, slugify_project_id
from platybus.hub import service as hub_service

hub_app = typer.Typer(help="The hub: one installation hosting many projects.", no_args_is_help=True)
projects_app = typer.Typer(help="Projects of the hub.")


def _hub() -> Hub:
    hub = current_hub()
    if hub is None:
        raise fail("not inside a hub (create one with `platybus hub init DIR`)")
    return hub


def _remote(hub: Hub) -> RemoteClient | None:
    state = running_server(hub)
    return RemoteClient(state.url, hub.config.server.token) if state is not None else None


@hub_app.command("init")
def init(
    directory: Annotated[Path, typer.Argument(help="Directory of the hub.")] = Path(),
    name: Annotated[
        str | None, typer.Option("--name", help="Hub name (default: the directory name).")
    ] = None,
) -> None:
    """Create a hub: a directory that hosts many projects behind one server and UI.

    Example: platybus hub init my-hub
    """
    hub = Hub.init(directory, name)
    console.print(f"[green]Created hub[/] [bold]{hub.name}[/] in {hub.root}")
    console.print("\nNext steps:")
    if hub.root != Path.cwd().resolve():
        console.print(f"  cd {directory}")
    console.print("  platybus up                      # start the hub and open the UI")
    console.print("  platybus projects create shop    # or create a project from the CLI")


@hub_app.command("info")
def info(
    as_json: Annotated[bool, typer.Option("--json", help="Print as JSON.")] = False,
) -> None:
    """Show the hub of the working directory and whether its server is running.

    Example: platybus hub info --json
    """
    hub = _hub()
    state = running_server(hub)
    data = {
        "name": hub.name,
        "root": str(hub.root),
        "projects": [ref.id for ref in hub.refs()],
        "default_project": hub.default_project_id(),
        "running": state is not None,
        "url": state.url if state else None,
    }
    if as_json:
        print_json(data)
        return
    console.print(f"hub [bold]{hub.name}[/] at {hub.root}")
    console.print(f"projects: {', '.join(data['projects']) or 'none yet'}")  # type: ignore[arg-type]
    console.print(f"server: {state.url if state else 'not running (start with `platybus up`)'}")


@projects_app.callback(invoke_without_command=True)
def projects(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the list as JSON.")] = False,
) -> None:
    """List the projects of the hub.

    Example: platybus projects --json
    """
    if ctx.invoked_subcommand is not None:
        return
    hub = _hub()
    rows = [hub_service.summarize(ref) for ref in hub.refs()]
    if as_json:
        print_json(
            [
                {
                    "id": r.id,
                    "title": r.title,
                    "store": r.store_type,
                    "transform": r.transform,
                    "path": r.path,
                    "error": r.error,
                }
                for r in rows
            ]
        )
        return
    if not rows:
        console.print("no projects yet (create one with `platybus projects create ID`)")
        return
    render_table(
        ["id", "title", "store", "transform", "path"],
        [[r.id, r.title, r.store_type or "-", r.transform or "-", r.error or r.path] for r in rows],
    )


@projects_app.command("create")
def create(
    project_id: Annotated[
        str, typer.Argument(help="Project id: lowercase letters, digits and hyphens.")
    ],
    title: Annotated[str | None, typer.Option("--title", help="Display name.")] = None,
    store: Annotated[
        str, typer.Option("--store", help="Store type: ducklake, duckdb, iceberg, postgres, …")
    ] = "ducklake",
    store_name: Annotated[
        str | None, typer.Option("--store-name", help="Catalog name of the store in SQL.")
    ] = None,
    setting: Annotated[
        list[str] | None,
        typer.Option("--set", help="Store setting as key=value (repeatable)."),
    ] = None,
    sandbox: Annotated[
        bool, typer.Option("--sandbox", help="Point the store at the local sandbox containers.")
    ] = False,
    transform: Annotated[
        str | None, typer.Option("--transform", help="Transform engine: dbt or sql.")
    ] = None,
    template: Annotated[
        str, typer.Option("--template", help="empty, or demo (a small runnable pipeline).")
    ] = "empty",
    dataset: Annotated[
        str | None, typer.Option("--dataset", help="Sample dataset to load, e.g. tpch.")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Create a project with its store and transform engine.

    Example: platybus projects create shop --store duckdb --transform sql --template demo
    """
    hub = _hub()
    settings: dict[str, Any] = {}
    for item in setting or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise fail(f"--set expects key=value, got '{item}'")
        settings[key.strip()] = value
    name = store_name or ("lake" if store in ("ducklake", "iceberg") else "warehouse")
    body: dict[str, Any] = {
        "id": project_id,
        "title": title,
        "template": template,
        "store": {"name": name, "type": store, "settings": settings, "sandbox": sandbox},
        "transform": transform,
        "dataset": {"name": dataset} if dataset else None,
    }
    remote = _remote(hub)
    if remote is not None:
        created = remote.request("POST", "/api/projects", body)
        summary = {
            "id": created["project"]["id"],
            "path": created["project"]["path"],
            "store_check": created["store_check"],
            "dataset": created["dataset"],
            "dataset_error": created["dataset_error"],
            "warnings": created["warnings"],
        }
    else:
        from platybus.server.context import HubContext

        runtime = HubContext(hub)
        try:
            result = hub_service.provision_project(
                runtime,
                hub_service.ProjectRequest(
                    id=project_id,
                    title=title,
                    template=template,
                    store=hub_service.StoreRequest(
                        type=store, name=name, settings=settings, sandbox=sandbox
                    ),
                    transform=transform,
                    dataset=hub_service.DatasetRequest(name=dataset) if dataset else None,
                ),
            )
        finally:
            runtime.close_all()
        check = result.store_check
        summary = {
            "id": result.project_id,
            "path": str(hub.ref(result.project_id).path),
            "store_check": (
                {"ok": check.ok, "message": check.message} if check is not None else None
            ),
            "dataset": (
                {"schema": result.dataset.schema, "tables": result.dataset.tables}
                if result.dataset is not None
                else None
            ),
            "dataset_error": result.dataset_error,
            "warnings": result.warnings,
        }
    if as_json:
        print_json(summary)
        return
    console.print(f"[green]Created project[/] [bold]{summary['id']}[/] in {summary['path']}")
    if summary["store_check"]:
        console.print(f"  store: {summary['store_check']['message']}", highlight=False)
    if summary["dataset"]:
        tables = ", ".join(f"{t} ({n})" for t, n in summary["dataset"]["tables"].items())
        console.print(f"  sample data in schema {summary['dataset']['schema']}: {tables}")
    if summary["dataset_error"]:
        console.print(f"  [yellow]sample data not loaded:[/] {summary['dataset_error']}")
    for warning in summary["warnings"]:
        console.print(f"  [yellow]warning:[/] {warning}", highlight=False)


@projects_app.command("delete")
def delete(
    project_id: Annotated[str, typer.Argument(help="Project id.")],
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm deleting the project directory and local data.")
    ] = False,
) -> None:
    """Delete a project: its directory with pipelines, models and local data.

    Example: platybus projects delete scratch --yes
    """
    hub = _hub()
    ref = hub.ref(project_id)
    if not yes:
        raise fail(
            f"this deletes {ref.path} with all pipelines, models and local data; "
            "re-run with --yes to confirm"
        )
    remote = _remote(hub)
    if remote is not None:
        remote.request("DELETE", f"/api/projects/{project_id}?purge=true")
    else:
        hub.remove_project(project_id, purge=True)
    console.print(f"[green]deleted[/] project {project_id}")


@projects_app.command("suggest-id", hidden=True)
def suggest_id(title: str) -> None:
    """Print a valid project id for a display name."""
    typer.echo(slugify_project_id(title))
