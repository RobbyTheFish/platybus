"""Typer application: ``platybus <command>``.

Commands stay thin: parse arguments, call a service, render the result.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer
from typer import _click
from typer.core import TyperGroup

from platybus import __version__
from platybus.cli import assistant as assistant_cli
from platybus.cli import connect, datasets, dev, sandbox, stores
from platybus.cli import hub as hub_cli
from platybus.cli import plugins as plugins_cli
from platybus.cli._output import console, report_error, state, tolerate_unencodable_output
from platybus.cli.init import init
from platybus.cli.lifecycle import down, logs, open_ui, server, status, up
from platybus.cli.pipelines import compile_model, pipelines, run, runs_app
from platybus.cli.sql import sql
from platybus.errors import PlatybusError
from platybus.log import configure_logging


class _PlatybusGroup(TyperGroup):
    """Root group that turns :class:`PlatybusError` into a readable message + exit code."""

    def invoke(self, ctx: _click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except PlatybusError as exc:
            raise report_error(exc) from None


app = typer.Typer(
    name="platybus",
    cls=_PlatybusGroup,
    help="A compact data platform: S3 storage, lakehouse tables, ETL and dashboards.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _version(value: bool) -> None:
    if value:
        console.print(f"platybus {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version", "-V", callback=_version, is_eager=True, help="Show version and exit."
        ),
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="Verbose logs and tracebacks on errors.")
    ] = False,
    project: Annotated[
        str | None,
        typer.Option(
            "--project",
            "-P",
            envvar="PLATYBUS_PROJECT",
            help="Project to work on: an id of the current hub, or a project directory.",
        ),
    ] = None,
) -> None:
    """Platybus command line."""
    state.debug = debug
    state.project = project
    configure_logging("DEBUG" if debug else None)


app.command("init")(init)
app.command("up")(up)
app.command("down")(down)
app.command("status")(status)
app.command("logs")(logs)
app.command("open")(open_ui)
app.command("sql")(sql)
app.command("run")(run)
app.add_typer(runs_app, name="runs")
app.command("pipelines")(pipelines)
app.command("compile")(compile_model)
app.command("server", hidden=True)(server)
app.add_typer(hub_cli.hub_app, name="hub")
app.add_typer(hub_cli.projects_app, name="projects")
app.add_typer(stores.app, name="stores")
app.add_typer(connect.app, name="connect")
app.add_typer(sandbox.app, name="sandbox")
app.add_typer(datasets.app, name="datasets")
app.add_typer(plugins_cli.app, name="plugins")
app.add_typer(assistant_cli.app, name="assistant")
app.add_typer(assistant_cli.skills_app, name="skills")
app.command("mcp")(assistant_cli.mcp)
app.add_typer(dev.app, name="dev")


def main() -> None:
    """Console-script entry point."""
    tolerate_unencodable_output()
    app()


__all__ = ["app", "main"]
