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
#: Built-in templates: ``default`` is a small runnable demo, ``empty`` only the skeleton.
TEMPLATES = ("default", "empty")
#: Directories every project has (created even when a template ships no files for them).
PROJECT_DIRS = ("pipelines", "models", "dashboards", "seeds")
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


def _examples_dir() -> Traversable | None:
    """Bundled examples: ``platybus/examples`` in a wheel, ``<repo>/examples`` in a checkout."""
    bundled = _resource_dir("examples")
    if bundled.is_dir():
        return bundled
    checkout = Path(__file__).resolve().parents[2] / "examples"
    if checkout.is_dir():
        return checkout
    return None


def available_examples() -> list[str]:
    examples = _examples_dir()
    if examples is None:
        return []
    return sorted(p.name for p in examples.iterdir() if p.is_dir() and p.name not in _SKIP)


def _source_root(example: str | None, template: str = DEFAULT_TEMPLATE) -> Traversable:
    if example is None:
        if template not in TEMPLATES:
            raise NotFoundError(
                f"unknown template '{template}' (available: {', '.join(TEMPLATES)})"
            )
        return _resource_dir("templates", template)
    examples = _examples_dir()
    if not example or "/" in example or "\\" in example or example.startswith("."):
        raise InvalidRequestError(f"invalid example name '{example}'")
    candidate = examples / example if examples is not None else None
    if candidate is None or not candidate.is_dir():
        known = ", ".join(available_examples()) or "none"
        raise NotFoundError(f"unknown example '{example}' (available: {known})")
    return candidate


def _transform_template(transform: str | None = None) -> Traversable | None:
    """Extra project files of a transform plugin (e.g. dbt_project.yml).

    ``transform`` names the engine the project will use; without it the default engine
    (the first installed one in the preference order) is assumed.
    """
    from platybus.plugins.registry import DEFAULT_TRANSFORM_ORDER, plugins_of

    installed = {p.name: p for p in plugins_of("transform")}
    for name in (transform,) if transform else DEFAULT_TRANSFORM_ORDER:
        plugin = installed.get(name)
        if plugin is None:
            continue
        if plugin.template is None:
            return None
        package, folder = plugin.template
        candidate = resources.files(package) / folder
        return candidate if candidate.is_dir() else None
    return None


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
    template: str = DEFAULT_TEMPLATE,
    transform: str | None = None,
) -> ScaffoldResult:
    """Create a new project in ``target`` from the default template or an example.

    Refuses to write into a non-empty directory unless ``force`` is set; with ``force``
    an existing ``.platybus`` state directory is removed so the project starts clean.
    ``template`` picks a built-in template (ignored with ``example``); ``transform`` the
    engine whose project files (e.g. ``dbt_project.yml``) are added.
    """
    target = target.resolve()
    if target.exists() and not target.is_dir():
        raise InvalidRequestError(f"{target} exists and is not a directory")
    project_name = name or project_name_from_dir(target)
    if not _NAME_RE.fullmatch(project_name) or len(project_name) > 64:
        raise InvalidRequestError(f"invalid project name '{project_name}'")
    source = _source_root(example, template)
    if target.exists() and any(target.iterdir()):
        if not force:
            raise AlreadyExistsError(f"{target} is not empty (use --force to overwrite)")
        shutil.rmtree(target / ".platybus", ignore_errors=True)

    written: list[Path] = []
    _copy_tree(source, target, project_name, written)
    if example is None:
        overlay = _transform_template(transform)
        if overlay is not None:
            _copy_tree(overlay, target, project_name, written)
        for folder in PROJECT_DIRS:
            (target / folder).mkdir(exist_ok=True)
    return ScaffoldResult(
        root=target,
        name=project_name,
        template=example or template,
        files=sorted(written),
    )
