"""``platybus stores`` — the stores of a project (where tables live)."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from platybus.cli._context import current_project
from platybus.cli._output import console, fail, print_json, render_table
from platybus.client import RemoteClient, find_server
from platybus.config.loader import load_project
from platybus.engine import Engine
from platybus.errors import CatalogError, PlatybusError
from platybus.stores import manage, store_specs

app = typer.Typer(help="Stores of a project: lakehouse formats and warehouses.")


def _remote() -> tuple[RemoteClient | None, Any]:
    project = current_project()
    found = find_server(project)
    if found is None:
        return None, project
    state, token = found
    return RemoteClient(state.url, token, project=project.name), project


@app.callback(invoke_without_command=True)
def stores(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the list as JSON.")] = False,
) -> None:
    """List the stores of the project with their status.

    Example: platybus stores --json
    """
    if ctx.invoked_subcommand is not None:
        return
    remote, project = _remote()
    if remote is not None:
        rows = remote.request("GET", "/api/stores")
    else:
        with Engine.open(project) as engine:
            rows = [
                {
                    "name": i.name,
                    "type": i.type,
                    "primary": i.primary,
                    "status": i.status,
                    "error": i.error,
                    "info": i.info,
                }
                for i in manage.store_infos(project, engine)
            ]
    if as_json:
        print_json(rows)
        return
    render_table(
        ["name", "type", "primary", "status", "location"],
        [
            [
                r["name"],
                r["type"],
                "yes" if r["primary"] else "",
                r["error"] or r["status"],
                r["info"].get("location", ""),
            ]
            for r in rows
        ],
    )


@app.command("types")
def types(
    as_json: Annotated[bool, typer.Option("--json", help="Print as JSON.")] = False,
) -> None:
    """List the store types that can be added (built in and from plugins).

    Example: platybus stores types
    """
    specs = store_specs()
    if as_json:
        print_json(
            [
                {
                    "key": s.key,
                    "title": s.title,
                    "category": s.category,
                    "zero_config": s.zero_config,
                    "sandbox": s.sandbox is not None,
                    "transforms": list(s.transforms) if s.transforms else None,
                }
                for s in specs
            ]
        )
        return
    render_table(
        ["type", "title", "category", "notes"],
        [
            [
                s.key,
                s.title,
                s.category,
                ", ".join(
                    n
                    for n in (
                        "works without settings" if s.zero_config else "",
                        "sandbox preset" if s.sandbox else "",
                        f"transforms: {'/'.join(s.transforms)}" if s.transforms else "",
                    )
                    if n
                ),
            ]
            for s in specs
        ],
    )


@app.command("add")
def add(
    name: Annotated[str, typer.Argument(help="Store name: its catalog name in SQL.")],
    store_type: Annotated[str, typer.Argument(help="Store type, see `platybus stores types`.")],
    setting: Annotated[
        list[str] | None, typer.Option("--set", help="Setting as key=value (repeatable).")
    ] = None,
    sandbox: Annotated[
        bool, typer.Option("--sandbox", help="Use the type's sandbox preset as settings.")
    ] = False,
    default: Annotated[bool, typer.Option("--default", help="Make it the primary store.")] = False,
) -> None:
    """Add a store to the project (written to stores.yml; secrets go to .env).

    Example: platybus stores add wh postgres --set host=db --set database=dwh --set user=dwh
    """
    settings: dict[str, Any] = {}
    for item in setting or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise fail(f"--set expects key=value, got '{item}'")
        settings[key.strip()] = value
    remote, project = _remote()
    if remote is not None:
        remote.request(
            "POST",
            "/api/stores",
            {
                "name": name,
                "type": store_type,
                "settings": settings,
                "sandbox": sandbox,
                "make_default": default,
            },
        )
    else:
        from platybus.stores import store_spec

        spec = store_spec(store_type)
        if sandbox:
            if spec.sandbox is None:
                raise fail(f"store type '{store_type}' has no sandbox preset")
            settings = spec.sandbox.settings_for(project.name)
        path = project.stores_file
        previous = path.read_bytes() if path.is_file() else None
        manage.add_store(project, name, store_type, settings, make_default=default)
        try:
            with Engine.open(load_project(project.root)) as engine:
                error = engine.store_errors.get(name)
            if error:
                raise CatalogError(error)
        except PlatybusError:
            # never leave a store that cannot be attached in the project
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(previous)
            raise
    console.print(f"[green]Added store[/] [bold]{name}[/] ({store_type}) to stores.yml")


@app.command("test")
def test(
    name: Annotated[str | None, typer.Argument(help="Store to check (default: all).")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print as JSON.")] = False,
) -> None:
    """Check that stores are reachable (exit code 2 if any check fails).

    Example: platybus stores test wh
    """
    remote, project = _remote()
    names = [name] if name else list(project.stores)
    results: list[dict[str, Any]] = []
    if remote is not None:
        for store in names:
            results.append(remote.request("POST", f"/api/stores/{store}:test"))
    else:
        with Engine.open(project) as engine:
            for store in names:
                check = manage.check_store(engine, store)
                results.append(
                    {
                        "name": check.name,
                        "ok": check.ok,
                        "message": check.message,
                        "latency_ms": check.latency_ms,
                    }
                )
    if as_json:
        print_json(results)
    else:
        for r in results:
            mark = "[green]OK[/]" if r["ok"] else "[red]FAILED[/]"
            console.print(f"{mark} {r['name']}: ", end="")
            console.print(r["message"], highlight=False, markup=False)
    if not all(r["ok"] for r in results):
        raise typer.Exit(2)


@app.command("rm")
def rm(name: Annotated[str, typer.Argument(help="Store to remove.")]) -> None:
    """Remove a secondary store from the project (its data is kept where it is).

    Example: platybus stores rm wh
    """
    remote, project = _remote()
    if remote is not None:
        remote.request("DELETE", f"/api/stores/{name}")
    else:
        manage.remove_store(project, name)
    console.print(f"[green]Removed store[/] {name}")
