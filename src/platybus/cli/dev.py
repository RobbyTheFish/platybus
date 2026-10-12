"""``platybus dev`` — developer utilities (schema export, OpenAPI)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from platybus.cli._output import console, print_json
from platybus.config.schema import json_schemas

app = typer.Typer(help="Developer utilities.", no_args_is_help=True)


@app.command("schema")
def schema(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write <name>.schema.json files into this directory."),
    ] = None,
) -> None:
    """Export JSON Schema for platybus.yml, connections.yml and spec files.

    Example: platybus dev schema --out schemas
    """
    from platybus.plugins.registry import load_plugins

    extra = {
        name: model
        for loaded in load_plugins().values()
        if loaded.plugin is not None
        for name, model in loaded.plugin.schemas.items()
    }
    schemas = json_schemas(extra)
    if out is None:
        print_json(schemas)
        return
    out.mkdir(parents=True, exist_ok=True)
    for name, body in schemas.items():
        target = out / f"{name}.schema.json"
        target.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        console.print(f"wrote {target}")


@app.command("openapi")
def openapi(
    out: Annotated[Path | None, typer.Option("--out", help="Write to this file.")] = None,
) -> None:
    """Export the OpenAPI document of the HTTP API (for the TS client in web/).

    Example: platybus dev openapi --out web/openapi.json
    """
    from platybus.server.openapi import openapi_document

    doc = openapi_document()
    if out is None:
        print_json(doc)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    console.print(f"wrote {out}")
