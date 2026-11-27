"""``platybus datasets`` — sample datasets to try a project with."""

from __future__ import annotations

from typing import Annotated, Any

import typer

from platybus.cli._context import current_project
from platybus.cli._output import console, fail, print_json, render_table
from platybus.client import RemoteClient, find_server
from platybus.datasets import DatasetSpec, dataset_specs, load_dataset
from platybus.engine import Engine

app = typer.Typer(help="Sample datasets: ready-made tables to try a project with.")


def _options_help(schema: dict[str, Any] | None) -> str:
    """``key=default`` pairs of a dataset's options, for the listing."""
    if not schema:
        return ""
    return ", ".join(
        f"{name}={prop.get('default')}" for name, prop in schema.get("properties", {}).items()
    )


@app.callback(invoke_without_command=True)
def datasets(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the list as JSON.")] = False,
) -> None:
    """List the installed sample datasets.

    Example: platybus datasets --json
    """
    if ctx.invoked_subcommand is not None:
        return
    specs = dataset_specs()
    if as_json:
        print_json([_row(spec) for spec in specs])
        return
    if not specs:
        console.print("no sample datasets installed (try: pip install platybus-samples)")
        return
    render_table(
        ["dataset", "title", "schema", "tables", "size", "options"],
        [
            [
                spec.key,
                spec.title,
                spec.default_schema,
                ", ".join(t.name for t in spec.tables),
                spec.size,
                _options_help(_options_schema(spec)),
            ]
            for spec in specs
        ],
    )


def _options_schema(spec: DatasetSpec) -> dict[str, Any] | None:
    return spec.options_model.model_json_schema() if spec.options_model is not None else None


def _row(spec: DatasetSpec) -> dict[str, Any]:
    """The same shape as an item of ``GET /api/datasets``."""
    return {
        "key": spec.key,
        "title": spec.title,
        "description": spec.description,
        "size": spec.size,
        "default_schema": spec.default_schema,
        "tables": [{"name": t.name, "description": t.description} for t in spec.tables],
        "options_schema": _options_schema(spec),
    }


@app.command("load")
def load(
    name: Annotated[str, typer.Argument(help="Dataset key, see `platybus datasets`.")],
    schema: Annotated[
        str | None,
        typer.Option("--schema", help="Target schema (default: the dataset's own)."),
    ] = None,
    option: Annotated[
        list[str] | None,
        typer.Option("--set", help="Dataset option as key=value (repeatable)."),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Load a sample dataset into the project's primary store (existing tables of the
    dataset in that schema are replaced).

    Example: platybus datasets load tpch --set scale=0.1 --schema tpch
    """
    options: dict[str, Any] = {}
    for item in option or []:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise fail(f"--set expects key=value, got '{item}'")
        options[key.strip()] = value
    project = current_project()
    found = find_server(project)
    result: dict[str, Any]
    if found is not None:
        state, token = found
        remote = RemoteClient(state.url, token, project=project.name)
        result = remote.request(
            "POST", f"/api/datasets/{name}:load", {"schema": schema, "options": options}
        )
    else:
        with Engine.open(project) as engine:
            loaded = load_dataset(engine, project, name, schema=schema, options=options)
        result = {
            "dataset": loaded.dataset,
            "store": loaded.store,
            "schema": loaded.schema,
            "tables": loaded.tables,
            "elapsed_ms": loaded.elapsed_ms,
        }
    if as_json:
        print_json(result)
        return
    console.print(
        f"[green]Loaded[/] [bold]{result['dataset']}[/] into "
        f"{result['store']}.{result['schema']} in {result['elapsed_ms'] / 1000:.1f}s"
    )
    render_table(["table", "rows"], [[t, n] for t, n in result["tables"].items()])
