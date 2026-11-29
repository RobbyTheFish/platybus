"""``platybus sandbox`` — local containers that emulate storage and source systems.

The sandbox is machine-wide (fixed ports, one compose project), so these commands call
Docker directly and work with or without a running hub server, inside or outside a hub.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

import typer

from platybus.cli._output import console, print_json, render_table
from platybus.sandbox.runner import WAIT_TIMEOUT, SandboxRunner, SandboxStatus

app = typer.Typer(
    help="Sandbox: local containers (S3, Postgres, ...) for stores and sources to point at.",
    no_args_is_help=True,
)


def _runner() -> SandboxRunner:
    return SandboxRunner()


def _render(status: SandboxStatus) -> None:
    render_table(
        ["service", "kind", "state", "ports", "plugin", "title"],
        [
            [
                s.name + (" (on demand)" if s.on_demand else ""),
                s.kind,
                "healthy" if s.healthy else s.state,
                ", ".join(f"127.0.0.1:{p}" for p in s.ports),
                s.plugin,
                s.title,
            ]
            for s in status.services
        ],
    )
    console.print(f"sandbox: [bold]{status.state}[/]", highlight=False)
    if status.error:
        console.print(f"[red]error:[/] {status.error}", highlight=False, markup=False)


@app.command("up")
def up(
    services: Annotated[
        list[str] | None,
        typer.Argument(
            help="Services to start, with their dependencies (default: all but the on-demand "
            "ones, such as superset and redash)."
        ),
    ] = None,
    wait: Annotated[
        bool,
        typer.Option("--wait/--no-wait", help="Wait until the services are healthy and seeded."),
    ] = True,
) -> None:
    """Start the sandbox containers (images are pulled on first use).

    Example: platybus sandbox up s3 postgres
    """
    runner = _runner()
    status = runner.start(services or None, wait=WAIT_TIMEOUT if wait else None, capture=False)
    _render(status)
    if wait:
        console.print(
            "[green]Sandbox is ready.[/] Use the sandbox preset of a store or connector, "
            "e.g. `platybus projects create shop --store ducklake --sandbox`."
        )


@app.command("down")
def down(
    services: Annotated[
        list[str] | None,
        typer.Argument(help="Services to stop (default: the whole sandbox)."),
    ] = None,
    volumes: Annotated[
        bool,
        typer.Option("--volumes", help="Also delete the data volumes (of the stopped services)."),
    ] = False,
) -> None:
    """Stop and remove the sandbox containers (data volumes are kept unless --volumes).

    Example: platybus sandbox down superset
    """
    runner = _runner()
    if services:
        stopped = runner.stop_set(services)
        runner.stop(services, volumes=volumes)
        what = ", ".join(stopped)
        console.print(
            f"[green]Stopped {what}[/]" + (" and deleted their data." if volumes else "."),
            highlight=False,
        )
        return
    runner.stop(volumes=volumes)
    console.print(
        "[green]Sandbox stopped[/]" + (" and its data volumes deleted." if volumes else ".")
    )


@app.command("status")
def status(
    as_json: Annotated[bool, typer.Option("--json", help="Print the status as JSON.")] = False,
) -> None:
    """Show the sandbox services and their state (exit code 2 if Docker is unavailable).

    Example: platybus sandbox status --json
    """
    current = _runner().status()
    if as_json:
        print_json(asdict(current))
    elif not current.available:
        console.print(f"[yellow]sandbox is not available:[/] {current.reason}", highlight=False)
    else:
        _render(current)
    if not current.available:
        raise typer.Exit(2)


@app.command("logs")
def logs(
    service: Annotated[str, typer.Argument(help="Service name, see `platybus sandbox status`.")],
    tail: Annotated[int, typer.Option("--tail", "-n", min=1, help="Number of last lines.")] = 100,
) -> None:
    """Print the last log lines of a sandbox service and its init containers.

    Example: platybus sandbox logs postgres -n 50
    """
    for line in _runner().logs(service, tail):
        console.print(line, highlight=False, markup=False)
