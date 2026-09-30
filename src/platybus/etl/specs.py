"""Discover and load pipeline specs from ``pipelines/*.yml``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from platybus.config.loader import Project, read_yaml, validate_model
from platybus.config.pipelines import PipelineSpec
from platybus.errors import ConfigError, NotFoundError

PIPELINE_SUFFIXES = (".yml", ".yaml")


@dataclass(frozen=True)
class PipelineFile:
    """A pipeline file: parsed spec, or the error that prevented parsing."""

    name: str
    path: Path
    spec: PipelineSpec | None = None
    error: str | None = None


def pipeline_paths(project: Project) -> list[Path]:
    root = project.pipelines_dir
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix in PIPELINE_SUFFIXES)


def parse_pipeline(path: Path, *, project_root: Path | None = None) -> PipelineSpec:
    """Parse one pipeline file (``name`` defaults to the file stem)."""
    source = path.relative_to(project_root).as_posix() if project_root else path.name
    raw = read_yaml(path)
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: expected a mapping at the top level")
    raw.setdefault("name", path.stem)
    return validate_model(PipelineSpec, raw, source=source)


def scan_pipelines(project: Project) -> list[PipelineFile]:
    """All pipeline files, including invalid ones (with their error message)."""
    result: list[PipelineFile] = []
    for path in pipeline_paths(project):
        try:
            spec = parse_pipeline(path, project_root=project.root)
        except ConfigError as exc:
            result.append(PipelineFile(name=path.stem, path=path, error=exc.message))
            continue
        result.append(PipelineFile(name=spec.name, path=path, spec=spec))
    names: dict[str, Path] = {}
    for item in result:
        if item.name in names:
            raise ConfigError(
                f"pipeline name '{item.name}' is defined twice: "
                f"{names[item.name].name} and {item.path.name}"
            )
        names[item.name] = item.path
    return result


def list_pipelines(project: Project) -> list[PipelineSpec]:
    """Valid pipelines, sorted by name (invalid files are skipped)."""
    return sorted((p.spec for p in scan_pipelines(project) if p.spec), key=lambda s: s.name)


def load_pipeline(project: Project, name: str) -> PipelineSpec:
    """The pipeline called ``name``; raises :class:`NotFoundError` or :class:`ConfigError`."""
    for item in scan_pipelines(project):
        if item.name == name:
            if item.spec is None:
                raise ConfigError(item.error or f"pipeline '{name}' is invalid")
            return item.spec
    known = ", ".join(sorted(p.stem for p in pipeline_paths(project))) or "none"
    raise NotFoundError(f"pipeline '{name}' not found in pipelines/ (available: {known})")
