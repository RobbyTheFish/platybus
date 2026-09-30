"""``platybus init`` — scaffold a new project."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from platybus.cli._output import console, print_json
from platybus.scaffold import create_project


def init(
    directory: Annotated[Path, typer.Argument(help="Directory to create the project in.")] = Path(),
    name: Annotated[
        str | None, typer.Option("--name", help="Project name (default: directory name).")
    ] = None,
    example: Annotated[
        str | None,
        typer.Option("--example", help="Start from a bundled example, e.g. jaffle-shop."),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Write into a non-empty directory.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Create a new Platybus project.

    Example: platybus init my-lake
    """
    result = create_project(directory, name=name, example=example, force=force)
    if as_json:
        print_json(
            {
                "root": str(result.root),
                "name": result.name,
                "template": result.template,
                "files": [p.relative_to(result.root).as_posix() for p in result.files],
            }
        )
        return
    console.print(
        f"[green]Created project[/] [bold]{result.name}[/] in {result.root} "
        f"([dim]{result.template}, {len(result.files)} files[/])"
    )
    console.print("\nNext steps:")
    if directory.resolve() != Path.cwd().resolve():
        console.print(f"  cd {directory}")
    console.print("  platybus up --lite")
