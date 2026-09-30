"""Project scaffolding used by ``platybus init``."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from platybus.errors import AlreadyExistsError, InvalidRequestError, NotFoundError

NAME_PLACEHOLDER = "__PROJECT_NAME__"
DEFAULT_TEMPLATE = "default"
#: Files where NAME_PLACEHOLDER is substituted. Other files (SQL models with Jinja) are
#: copied byte-for-byte.
_RENDERED = {"platybus.yml", "README.md"}
_SKIP = {"__pycache__", ".platybus", ".DS_Store", "__init__.py"}
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")


@dataclass(frozen=True)
class ScaffoldResult:
    root: Path
    name: str
    template: str
    files: list[Path]


def project_name_from_dir(path: Path) -> str:
    """Derive a valid project name from a directory name."""
    name = re.sub(r"[^A-Za-z0-9_\-]+", "-", path.resolve().name).strip("-")
    if not name:
        return "lake"
    if not re.match(r"[A-Za-z_]", name):
        name = f"lake-{name}"
    return name[:64]


def _resource_dir(*parts: str) -> Traversable:
    node = resources.files("platybus")
    for part in parts:
        node = node / part
    return node


def available_examples() -> list[str]:
    examples = _resource_dir("examples")
    if not examples.is_dir():
        return []
    return sorted(p.name for p in examples.iterdir() if p.is_dir() and p.name not in _SKIP)


def _source_root(example: str | None) -> Traversable:
    if example is None:
        return _resource_dir("templates", DEFAULT_TEMPLATE)
    candidate = _resource_dir("examples", example)
    if not candidate.is_dir():
        known = ", ".join(available_examples()) or "none"
        raise NotFoundError(f"unknown example '{example}' (available: {known})")
    return candidate


def _copy_tree(src: Traversable, dst: Path, name: str, written: list[Path]) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.name in _SKIP:
            continue
        target = dst / item.name
        if item.is_dir():
            _copy_tree(item, target, name, written)
            continue
        data = item.read_bytes()
        if item.name in _RENDERED:
            data = data.replace(NAME_PLACEHOLDER.encode(), name.encode())
        target.write_bytes(data)
        written.append(target)


def create_project(
    target: Path,
    *,
    name: str | None = None,
    example: str | None = None,
    force: bool = False,
) -> ScaffoldResult:
    """Create a new project in ``target`` from the default template or an example.

    Refuses to write into a non-empty directory unless ``force`` is set; with ``force``
    an existing ``.platybus`` state directory is removed so the project starts clean.
    """
    target = target.resolve()
    if target.exists() and not target.is_dir():
        raise InvalidRequestError(f"{target} exists and is not a directory")
    project_name = name or project_name_from_dir(target)
    if not _NAME_RE.fullmatch(project_name) or len(project_name) > 64:
        raise InvalidRequestError(f"invalid project name '{project_name}'")
    source = _source_root(example)
    if target.exists() and any(target.iterdir()):
        if not force:
            raise AlreadyExistsError(f"{target} is not empty (use --force to overwrite)")
        shutil.rmtree(target / ".platybus", ignore_errors=True)

    written: list[Path] = []
    _copy_tree(source, target, project_name, written)
    return ScaffoldResult(
        root=target,
        name=project_name,
        template=example or DEFAULT_TEMPLATE,
        files=sorted(written),
    )
