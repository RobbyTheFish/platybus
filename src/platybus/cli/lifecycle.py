"""``platybus up | down | status | open | server`` — start and inspect the platform."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from platybus.cli._output import console, fail, print_json
from platybus.config import load_project
from platybus.config.runtime import Mode
from platybus.deploy.lite import start_detached, stop_lite
from platybus.deploy.state import read_state, running_server


def up(
    lite: Annotated[
        bool, typer.Option("--lite", help="No Docker: one process, local storage + SQLite.")
    ] = False,
    host: Annotated[str | None, typer.Option("--host", help="Bind address.")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="HTTP port.")] = None,
    detach: Annotated[
        bool, typer.Option("--detach", "-d", help="Run in the background (lite mode).")
    ] = False,
) -> None:
    """Start the platform (API, scheduler and web UI).

    Example: platybus up --lite
    """
    project = load_project()
    bind_host = host or project.config.server.host
    bind_port = port or project.config.server.port
    if not lite:
        from platybus.deploy import full

        state = full.up(project, host=bind_host, port=bind_port)
        console.print(f"[green]Platybus is running[/] at {state.url}")
        return
    if detach:
        state = start_detached(project, bind_host, bind_port)
        console.print(f"[green]Platybus (lite) is running[/] at {state.url} (pid {state.pid})")
        console.print("Stop it with: platybus down")
        return
    live = running_server(project)
    if live is not None:
        raise fail(f"platybus is already running at {live.url}")
    from platybus.server.run import serve

    console.print(
        f"[green]Platybus (lite)[/] serving [bold]{project.name}[/] at "
        f"http://{'127.0.0.1' if bind_host == '0.0.0.0' else bind_host}:{bind_port} "  # noqa: S104
        "[dim](Ctrl+C to stop)[/]"
    )
    serve(project, host=bind_host, port=bind_port, mode="lite")


def down(
    volumes: Annotated[
        bool, typer.Option("--volumes", help="Full mode: also delete data volumes.")
    ] = False,
) -> None:
    """Stop the platform started with `platybus up`.

    Example: platybus down
    """
    project = load_project()
    state = read_state(project)
    if state is None:
        console.print("platybus is not running")
        return
    if state.mode == "full":
        from platybus.deploy import full

        full.down(project, volumes=volumes)
    else:
        stop_lite(project)
    console.print("[green]stopped[/]")


def status(
    as_json: Annotated[bool, typer.Option("--json", help="Print status as JSON.")] = False,
) -> None:
    """Show whether the platform is running and where.

    Example: platybus status --json
    """
    project = load_project()
    state = running_server(project)
    services: list[str] = []
    if state is not None and state.mode == "full":
        from platybus.deploy import full

        services = full.services_status(project)
    if as_json:
        print_json(
            {
                "project": project.name,
                "running": state is not None,
                "mode": state.mode if state else None,
                "url": state.url if state else None,
                "pid": state.pid if state else None,
                "services": services,
            }
        )
        return
    if state is None:
        console.print(f"[yellow]{project.name}: not running[/] (start with `platybus up --lite`)")
        return
    console.print(f"[green]{project.name}: running[/] ({state.mode}) at {state.url}")
    for svc in services:
        console.print(f"  {svc}")


def open_ui(
    no_browser: Annotated[bool, typer.Option("--print", help="Only print the URL.")] = False,
) -> None:
    """Open the web UI in a browser.

    Example: platybus open
    """
    project = load_project()
    state = running_server(project)
    if state is None:
        raise fail("platybus is not running (start it with `platybus up --lite`)")
    console.print(state.url)
    if not no_browser:
        webbrowser.open(state.url)


def server(
    project_dir: Annotated[Path, typer.Option("--project", help="Project directory.")] = Path(),
    host: Annotated[str | None, typer.Option("--host", help="Bind address.")] = None,
    port: Annotated[int | None, typer.Option("--port", help="HTTP port.")] = None,
    mode: Annotated[str, typer.Option("--mode", help="lite or full.")] = "lite",
    no_state: Annotated[
        bool, typer.Option("--no-state", help="Do not write .platybus/server.json.")
    ] = False,
) -> None:
    """Run the API server in the foreground (used by `up` and the Docker image).

    Example: platybus server --project . --port 8765
    """
    from platybus.server.run import serve

    if mode not in ("lite", "full"):
        raise fail("--mode must be lite or full")
    project = load_project(project_dir)
    resolved: Mode = "full" if mode == "full" else "lite"
    serve(
        project,
        host=host or project.config.server.host,
        port=port or project.config.server.port,
        mode=resolved,
        record_state=not no_state,
    )
