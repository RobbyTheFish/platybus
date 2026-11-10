"""``platybus sql`` — run SQL against the lake."""

from __future__ import annotations

import csv
import io
import json
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from platybus.cli._context import current_project
from platybus.cli._output import console, err_console, fail, print_json, render_table
from platybus.client import connect


class OutputFormat(StrEnum):
    table = "table"
    json = "json"
    csv = "csv"


def sql(
    query: Annotated[
        str | None, typer.Argument(help="SQL to run. Use '-' to read from stdin.")
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", "-f", help="Read SQL from a file.", exists=True)
    ] = None,
    output: Annotated[
        OutputFormat, typer.Option("--format", "-o", help="Output format.")
    ] = OutputFormat.table,
    as_json: Annotated[bool, typer.Option("--json", help="Shortcut for --format json.")] = False,
    max_rows: Annotated[
        int | None, typer.Option("--max-rows", "-n", min=1, help="Row limit (default: config).")
    ] = None,
    timeout: Annotated[
        float | None, typer.Option("--timeout", min=0.1, help="Timeout in seconds.")
    ] = None,
    local: Annotated[
        bool, typer.Option("--local", help="Open the lake in-process even if a server runs.")
    ] = False,
) -> None:
    """Run SQL against the lake and print the result.

    Example: platybus sql "select * from marts.sales_daily limit 10"
    """
    if file is not None:
        text = file.read_text(encoding="utf-8")
    elif query == "-":
        text = sys.stdin.read()
    elif query:
        text = query
    else:
        raise fail("pass a query, '-' for stdin, or --file")
    fmt = OutputFormat.json if as_json else output

    project = current_project()
    with connect(project, local=local) as client:
        outcome = client.sql(text, max_rows=max_rows, timeout=timeout)

    if fmt is OutputFormat.json:
        print_json(
            {
                "query_id": outcome.query_id,
                "statement_type": outcome.statement_type,
                "columns": [{"name": n, "type": t} for n, t in outcome.columns],
                "rows": outcome.rows,
                "row_count": outcome.row_count,
                "truncated": outcome.truncated,
                "elapsed_ms": outcome.elapsed_ms,
            }
        )
        return
    if fmt is OutputFormat.csv:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow([n for n, _ in outcome.columns])
        for row in outcome.rows:
            writer.writerow([json.dumps(v) if isinstance(v, dict | list) else v for v in row])
        sys.stdout.write(buf.getvalue())
        return
    if not outcome.columns:
        console.print(f"[green]OK[/] {outcome.statement_type} ({outcome.elapsed_ms:.0f} ms)")
        return
    render_table([n for n, _ in outcome.columns], outcome.rows)
    note = f"{outcome.row_count} row(s) in {outcome.elapsed_ms:.0f} ms"
    if outcome.truncated:
        note += " [yellow](truncated; use --max-rows)[/]"
    err_console.print(f"[dim]{note}[/]")
