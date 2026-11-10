"""Project files service: browse and edit the code of a project (YAML, SQL, CSV).

Used by the web UI's editor. Only project *code* is exposed: the conventional folders
and the top-level config files. Secrets (``.env``), local state (``.platybus/``) and
hidden files are never listed, read or written.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from platybus.config.connections import ConnectionsFile
from platybus.config.env import interpolate_tree
from platybus.config.loader import Project, validate_model
from platybus.config.pipelines import PipelineSpec
from platybus.config.project import PlatybusConfig
from platybus.config.stores import StoresFile
from platybus.errors import ConfigError, InvalidRequestError, NotFoundError

#: Folders whose content is project code.
EDITABLE_DIRS = (
    "pipelines",
    "models",
    "dashboards",
    "seeds",
    "macros",
    "queries",
    "tests",
    "analyses",
    "snapshots",
)
#: Top-level files that are project code.
EDITABLE_FILES = (
    "platybus.yml",
    "stores.yml",
    "connections.yml",
    "plugins.yml",
    "dbt_project.yml",
    "packages.yml",
    "README.md",
)
#: Suffixes the editor handles (text formats only).
TEXT_SUFFIXES = (".yml", ".yaml", ".sql", ".csv", ".md", ".json", ".txt")
MAX_FILE_BYTES = 2 * 1024 * 1024
#: Files that must stay loadable: an invalid save would break the whole project.
_CONFIG_MODELS: dict[str, Any] = {
    "platybus.yml": PlatybusConfig,
    "stores.yml": StoresFile,
    "connections.yml": ConnectionsFile,
}


@dataclass(frozen=True)
class FileEntry:
    path: str  # POSIX path relative to the project root
    kind: str  # "file" | "dir"
    size: int | None = None
    modified_at: datetime | None = None


@dataclass(frozen=True)
class FileContent:
    path: str
    content: str
    size: int
    modified_at: datetime
    #: Problems found in the content (the file is saved anyway unless it is a config file).
    problems: list[str]


def _resolve(project: Project, path: str) -> tuple[Path, str]:
    """Absolute path and normalized relative path of an editable project file."""
    raw = path.replace("\\", "/").strip("/")
    pure = PurePosixPath(raw)
    parts = pure.parts
    if not parts or any(p in ("..", ".") or p.startswith(".") for p in parts):
        raise InvalidRequestError(f"invalid path '{path}'")
    if len(parts) == 1:
        if parts[0] not in EDITABLE_FILES and parts[0] not in EDITABLE_DIRS:
            raise InvalidRequestError(f"'{path}' is not an editable project file")
    elif parts[0] not in EDITABLE_DIRS:
        raise InvalidRequestError(
            f"'{path}' is outside the project folders ({', '.join(EDITABLE_DIRS)})"
        )
    target = (project.root / Path(*parts)).resolve()
    if not target.is_relative_to(project.root.resolve()):
        raise InvalidRequestError(f"invalid path '{path}'")
    return target, pure.as_posix()


def _entry(project: Project, path: Path) -> FileEntry:
    rel = path.relative_to(project.root).as_posix()
    if path.is_dir():
        return FileEntry(rel, "dir")
    stat = path.stat()
    return FileEntry(rel, "file", stat.st_size, datetime.fromtimestamp(stat.st_mtime, tz=UTC))


def list_files(project: Project, folder: str = "") -> list[FileEntry]:
    """Entries of the project root (editable ones) or of one project folder."""
    if not folder.strip("/"):
        entries = [
            _entry(project, project.root / name)
            for name in (*EDITABLE_DIRS, *EDITABLE_FILES)
            if (project.root / name).exists()
        ]
        return sorted(entries, key=lambda e: (e.kind != "dir", e.path))
    target, rel = _resolve(project, folder)
    if not target.is_dir():
        raise NotFoundError(f"folder '{rel}' does not exist")
    entries = [
        _entry(project, child)
        for child in target.iterdir()
        if not child.name.startswith(".") and child.name != "__pycache__"
    ]
    return sorted(entries, key=lambda e: (e.kind != "dir", e.path))


def tree(project: Project) -> list[FileEntry]:
    """Every editable file of the project (recursive), folders first."""
    result: list[FileEntry] = []
    for entry in list_files(project):
        result.append(entry)
        if entry.kind == "dir":
            base = project.root / entry.path
            for child in sorted(base.rglob("*")):
                rel_parts = child.relative_to(project.root).parts
                if any(p.startswith(".") or p == "__pycache__" for p in rel_parts):
                    continue
                result.append(_entry(project, child))
    return result


def validate_content(project: Project, rel: str, content: str) -> list[str]:
    """Problems of ``content`` as file ``rel``; raises for config files that must load."""
    name = PurePosixPath(rel).name
    suffix = PurePosixPath(rel).suffix.lower()
    problems: list[str] = []
    if suffix not in (".yml", ".yaml"):
        return problems
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}: " if mark is not None else ""
        message = f"invalid YAML: {where}{getattr(exc, 'problem', None) or exc}"
        if "/" not in rel and name in _CONFIG_MODELS:
            raise ConfigError(f"{name}: {message}") from exc
        return [message]
    if "/" not in rel and name in _CONFIG_MODELS:
        if name == "platybus.yml":
            data = interpolate_tree(data or {}, project.environ, where=name)
            if isinstance(data, dict):
                data = {k: v for k, v in data.items() if v is not None}
        validate_model(_CONFIG_MODELS[name], data if data is not None else {}, source=name)
    elif rel.startswith("pipelines/"):
        try:
            validate_model(PipelineSpec, data, source=rel)
        except ConfigError as exc:
            problems.append(exc.message)
    return problems


def read_file(project: Project, path: str) -> FileContent:
    target, rel = _resolve(project, path)
    if not target.is_file():
        raise NotFoundError(f"file '{rel}' does not exist")
    if target.suffix.lower() not in TEXT_SUFFIXES:
        raise InvalidRequestError(f"'{rel}' is not a text file the editor can open")
    stat = target.stat()
    if stat.st_size > MAX_FILE_BYTES:
        raise InvalidRequestError(f"'{rel}' is too large to edit ({stat.st_size} bytes)")
    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise InvalidRequestError(f"'{rel}' is not UTF-8 text") from None
    return FileContent(
        path=rel,
        content=content,
        size=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        problems=_safe_problems(project, rel, content),
    )


def _safe_problems(project: Project, rel: str, content: str) -> list[str]:
    try:
        return validate_content(project, rel, content)
    except ConfigError as exc:
        return [exc.message]


def write_file(project: Project, path: str, content: str, *, create: bool = True) -> FileContent:
    """Create or overwrite a project file. Config files are validated before saving."""
    target, rel = _resolve(project, path)
    if target.is_dir() or (len(PurePosixPath(rel).parts) == 1 and rel in EDITABLE_DIRS):
        raise InvalidRequestError(f"'{rel}' is a folder")
    if target.suffix.lower() not in TEXT_SUFFIXES:
        raise InvalidRequestError(
            f"unsupported file type '{target.suffix}' (allowed: {', '.join(TEXT_SUFFIXES)})"
        )
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise InvalidRequestError("file is too large")
    if not create and not target.exists():
        raise NotFoundError(f"file '{rel}' does not exist")
    problems = validate_content(project, rel, content)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    tmp.replace(target)
    stat = target.stat()
    return FileContent(
        path=rel,
        content=content,
        size=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
        problems=problems,
    )


def delete_file(project: Project, path: str) -> None:
    target, rel = _resolve(project, path)
    if len(PurePosixPath(rel).parts) == 1:
        raise InvalidRequestError(f"'{rel}' cannot be deleted from the editor")
    if target.is_dir():
        if any(target.iterdir()):
            raise InvalidRequestError(f"folder '{rel}' is not empty")
        target.rmdir()
        return
    if not target.is_file():
        raise NotFoundError(f"file '{rel}' does not exist")
    target.unlink()
