"""``platybus connect`` — manage external connections in ``connections.yml``."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

import typer

from platybus.cli._context import current_project
from platybus.cli._output import console, err_console, print_json, render_table
from platybus.client import connect as connect_client
from platybus.config import load_project
from platybus.connectors import manage
from platybus.connectors.base import ConnectionCheck
from platybus.connectors.registry import registered_schemes

app = typer.Typer(
    help="Manage connections to external systems (connections.yml).",
    no_args_is_help=True,
)

JsonOpt = Annotated[bool, typer.Option("--json", help="Machine-readable JSON output.")]
LocalOpt = Annotated[
    bool, typer.Option("--local", help="Test in-process even if a server is running.")
]


def _check_json(name: str, check: ConnectionCheck) -> dict[str, object]:
    return {"name": name, **asdict(check)}


def _print_check(name: str, check: ConnectionCheck) -> None:
    mark = "[green]OK[/]" if check.ok else "[red]FAILED[/]"
    console.print(
        f"{mark} [bold]{name}[/]: {check.message} [dim]({check.latency_ms:.0f} ms)[/]",
        highlight=False,
    )


@app.command("add")
def add(
    name: Annotated[str, typer.Argument(help="Connection name (lowercase, used as SQL alias).")],
    url: Annotated[
        str,
        typer.Argument(help="Connection URL; use ${ENV} for secrets (quote it in the shell)."),
    ],
    description: Annotated[
        str | None, typer.Option("--description", "-d", help="Free-text description.")
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing connection.")] = False,
    test: Annotated[
        bool, typer.Option("--test/--no-test", help="Check the connection after saving.")
    ] = True,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Add a connection to connections.yml.

    Example: platybus connect add shop 'postgres://analyst:${PG_PASSWORD}@db:5432/shop'
    """
    project = current_project()
    result = manage.add_connection(project, name, url, description=description, force=force)
    check: ConnectionCheck | None = None
    if test:
        with connect_client(load_project(project.root), local=local) as client:
            check = client.test_connection(name)
    if as_json:
        print_json(
            {
                **asdict(result.info),
                "replaced": result.replaced,
                "warnings": result.warnings,
                "check": _check_json(name, check) if check else None,
            }
        )
        return
    for warning in result.warnings:
        err_console.print(f"[yellow]warning:[/] {warning}", highlight=False)
    verb = "Replaced" if result.replaced else "Added"
    console.print(
        f"{verb} connection [bold]{name}[/] ({result.info.url}) in connections.yml",
        highlight=False,
    )
    if check is not None:
        _print_check(name, check)


@app.command("list")
def list_(as_json: JsonOpt = False) -> None:
    """List connections (secrets masked).

    Example: platybus connect list --json
    """
    infos = manage.list_connections(current_project())
    if as_json:
        print_json([asdict(i) for i in infos])
        return
    if not infos:
        console.print(
            "No connections yet. Add one with `platybus connect add NAME URL` "
            f"(schemes: {', '.join(registered_schemes())})."
        )
        return
    render_table(
        ["name", "scheme", "url", "description"],
        [[i.name, i.scheme, i.url, i.description or ""] for i in infos],
    )


@app.command("test")
def test(
    name: Annotated[
        str | None, typer.Argument(help="Connection to test (default: all connections).")
    ] = None,
    as_json: JsonOpt = False,
    local: LocalOpt = False,
) -> None:
    """Check that connections are reachable (exit code 2 if any check fails).

    Example: platybus connect test shop
    """
    project = current_project()
    names = [name] if name else [i.name for i in manage.list_connections(project)]
    if name is not None:
        manage.get_connection(project, name)  # NotFoundError before opening the lake
    results: list[tuple[str, ConnectionCheck]] = []
    if names:
        with connect_client(project, local=local) as client:
            results = [(n, client.test_connection(n)) for n in names]
    if as_json:
        print_json([_check_json(n, c) for n, c in results])
    elif not results:
        console.print("No connections to test.")
    else:
        for n, c in results:
            _print_check(n, c)
    if any(not c.ok for _, c in results):
        raise typer.Exit(2)


@app.command("rm")
def rm(
    name: Annotated[str, typer.Argument(help="Connection to remove.")],
    as_json: JsonOpt = False,
) -> None:
    """Remove a connection from connections.yml (comments are kept).

    Example: platybus connect rm shop
    """
    manage.remove_connection(current_project(), name)
    if as_json:
        print_json({"name": name, "removed": True})
        return
    console.print(f"Removed connection [bold]{name}[/]", highlight=False)
