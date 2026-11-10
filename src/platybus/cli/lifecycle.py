"""``platybus up | down | status | logs | open | server`` — start and inspect the platform."""

from __future__ import annotations

import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from platybus.cli._context import current_target
from platybus.cli._output import console, fail, print_json, render_table
from platybus.config import Project, load_project
from platybus.config.runtime import Mode
from platybus.deploy.lite import start_detached, stop_lite
from platybus.deploy.state import read_state, running_server
from platybus.errors import PlatybusError
from platybus.hub import Hub


def _label(target: Hub | Project) -> str:
    return "hub" if isinstance(target, Hub) else "project"


def up(
    lite: Annotated[
        bool, typer.Option("--lite", help="No Docker: one process, local storage + SQLite.")
    ] = False,
    host: Annotated[str | None, typer.Option("--host", help="Bind address.")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="HTTP port.")] = None,
    detach: Annotated[
        bool, typer.Option("--detach", "-d", help="Run in the background (lite mode).")
    ] = False,
    image: Annotated[
        str | None,
        typer.Option(
            "--image", help="Full mode: Platybus image (default $PLATYBUS_IMAGE or GHCR)."
        ),
    ] = None,
    build: Annotated[
        bool,
        typer.Option("--build", help="Full mode: build the image from this source checkout."),
    ] = False,
) -> None:
    """Start the platform (API, scheduler and web UI).

    In a hub directory this serves every project of the hub. In a project directory
    it serves that project: full mode with docker compose (SeaweedFS, Postgres,
    Platybus), or one local process with --lite.

    Example: platybus up --lite
    """
    project = current_target()
    bind_host = host or project.config.server.host
    bind_port = port or project.config.server.port
    if isinstance(project, Hub):
        lite = True  # a hub runs as one local process; stores decide where data lives
    if not lite and isinstance(project, Project):
        from platybus.deploy import full

        state = full.up(project, host=bind_host, port=bind_port, image=image, build=build)
        console.print(f"[green]Platybus is running[/] at {state.url} (full mode)")
        console.print("Status: platybus status | logs: platybus logs | stop: platybus down")
        return
    if image or build:
        raise fail("--image and --build apply to full mode only (drop --lite)")
    if detach:
        state = start_detached(project, bind_host, bind_port)
        console.print(f"[green]Platybus is running[/] at {state.url} (pid {state.pid})")
        console.print("Stop it with: platybus down")
        return
    live = running_server(project)
    if live is not None:
        raise fail(f"platybus is already running at {live.url}")
    from platybus.server.run import serve

    console.print(
        f"[green]Platybus[/] serving {_label(project)} [bold]{project.name}[/] at "
        f"http://{'127.0.0.1' if bind_host == '0.0.0.0' else bind_host}:{bind_port} "  # noqa: S104
        "[dim](Ctrl+C to stop)[/]"
    )
    serve(project, host=bind_host, port=bind_port, mode="lite")


def down(
    volumes: Annotated[
        bool,
        typer.Option("--volumes", help="Full mode: also DELETE data volumes (lake + catalog)."),
    ] = False,
) -> None:
    """Stop the platform started with `platybus up`.

    Example: platybus down
    """
    from platybus.deploy import full

    project = current_target()
    state = read_state(project)
    if isinstance(project, Project) and (
        (state is not None and state.mode == "full") or full.is_deployed(project)
    ):
        full.down(project, volumes=volumes)
        console.print("[green]stopped[/]" + (" (volumes deleted)" if volumes else ""))
        return
    if state is None:
        console.print("platybus is not running")
        return
    stop_lite(project)
    console.print("[green]stopped[/]")


def status(
    as_json: Annotated[bool, typer.Option("--json", help="Print status as JSON.")] = False,
) -> None:
    """Show whether the platform is running, where, and (full mode) its services.

    Example: platybus status --json
    """
    from platybus.deploy import full

    project = current_target()
    state = running_server(project)
    services: list[full.ServiceStatus] = []
    services_error: str | None = None
    if isinstance(project, Project) and (
        (state is not None and state.mode == "full")
        or (state is None and full.is_deployed(project))
    ):
        try:
            services = full.services_status(project)
        except PlatybusError as exc:
            services_error = exc.message
    if as_json:
        print_json(
            {
                "project": project.name,
                "kind": _label(project),
                "projects": (
                    [ref.id for ref in project.refs()] if isinstance(project, Hub) else None
                ),
                "running": state is not None,
                "mode": state.mode if state else None,
                "url": state.url if state else None,
                "pid": state.pid if state else None,
                "services": [s.to_dict() for s in services],
            }
        )
        return
    if state is None:
        console.print(f"[yellow]{project.name}: not running[/] (start with `platybus up`)")
    else:
        console.print(f"[green]{project.name}: running[/] ({state.mode}) at {state.url}")
    if services:
        render_table(
            ["service", "status", "ports"],
            [(s.service, s.describe(), ", ".join(s.ports)) for s in services],
        )
    if services_error:
        console.print(f"[yellow]services unavailable:[/] {services_error}", highlight=False)


def logs(
    service: Annotated[
        str | None, typer.Argument(help="Full mode: platybus, seaweedfs, postgres, …")
    ] = None,
    tail: Annotated[int, typer.Option("--tail", "-n", min=0, help="Lines to show.")] = 100,
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Keep streaming.")] = False,
) -> None:
    """Show server logs (full mode: docker compose logs; lite: .platybus/logs/server.log).

    Example: platybus logs platybus --tail 50 -f
    """
    from platybus.deploy import full
    from platybus.deploy.lite import tail_log

    project = current_target()
    state = read_state(project)
    use_full = isinstance(project, Project) and (
        (state is not None and state.mode == "full")
        or (state is None and full.is_deployed(project))
    )
    if use_full and isinstance(project, Project):
        lines = full.logs(project, service=service, tail=tail, follow=follow)
    elif service is not None and service != "platybus":
        raise fail("lite mode has a single service; omit SERVICE")
    else:
        lines = tail_log(project, lines=tail, follow=follow)
    try:
        for line in lines:
            typer.echo(line)
    except KeyboardInterrupt:
        raise typer.Exit(0) from None


def open_ui(
    no_browser: Annotated[bool, typer.Option("--print", help="Only print the URL.")] = False,
) -> None:
    """Open the web UI in a browser.

    Example: platybus open
    """
    project = current_target()
    state = running_server(project)
    if state is None:
        raise fail("platybus is not running (start it with `platybus up`)")
    console.print(state.url)
    if not no_browser:
        webbrowser.open(state.url)


def server(
    project_dir: Annotated[Path, typer.Option("--project", help="Project directory.")] = Path(),
    hub_dir: Annotated[
        Path | None, typer.Option("--hub", help="Hub directory (serves all its projects).")
    ] = None,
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
    project: Hub | Project = Hub.open(hub_dir) if hub_dir else load_project(project_dir)
    resolved: Mode = "full" if mode == "full" else "lite"
    serve(
        project,
        host=host or project.config.server.host,
        port=port or project.config.server.port,
        mode=resolved,
        record_state=not no_state,
    )
