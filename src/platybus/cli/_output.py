"""Shared CLI rendering helpers (Rich console, JSON output, error reporting)."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Sequence
from typing import Any, TextIO

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from platybus.errors import PlatybusError

console = Console()
# Errors are never hard-wrapped: piped into logs or CI they must stay greppable.
err_console = Console(stderr=True, soft_wrap=True)


class CliState:
    """Global flags parsed by the root callback."""

    debug: bool = False
    #: ``--project``: project id (inside a hub) or project directory.
    project: str | None = None


state = CliState()


def tolerate_unencodable_output(*streams: TextIO) -> None:
    """Replace characters the console cannot encode instead of crashing.

    A legacy Windows console (cp1251, cp437, ...) cannot show every character of a log
    line or a table, and Python raises ``UnicodeEncodeError`` on such a write.
    """
    for stream in streams or (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper) and stream.errors == "strict":
            stream.reconfigure(errors="replace")


def print_json(data: Any) -> None:
    """Write machine-readable JSON to stdout (no Rich markup)."""
    sys.stdout.write(json.dumps(data, indent=2, default=str, ensure_ascii=False) + "\n")


def render_table(
    columns: Sequence[str], rows: Sequence[Sequence[Any]], *, title: str | None = None
) -> None:
    table = Table(title=title, header_style="bold cyan", show_lines=False)
    for col in columns:
        table.add_column(escape(str(col)), overflow="fold")
    for row in rows:
        # data is not markup: "[/tmp/x]" or "[b]" in a cell must print verbatim
        table.add_row(*("NULL" if v is None else escape(str(v)) for v in row))
    console.print(table)


def fail(message: str, code: int = 1) -> typer.Exit:
    """Print an error and return an Exit to raise: ``raise fail("...")``."""
    err_console.print(f"[bold red]error:[/] {escape(message)}", highlight=False)
    return typer.Exit(code)


def report_error(exc: PlatybusError) -> typer.Exit:
    if state.debug:
        err_console.print_exception()
    return fail(exc.message, exc.exit_code)
