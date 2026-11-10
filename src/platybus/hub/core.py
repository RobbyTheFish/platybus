"""The hub: one Platybus installation that hosts many projects.

A hub is a directory with ``hub.yml``. Projects live in ``<hub>/projects/<id>/`` (or
anywhere, when registered under ``projects:``); each is an ordinary project directory
that also works on its own. A single project served directly (``platybus up`` inside a
project directory) is wrapped in an *ephemeral* hub, so the server has one code path.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import Field

from platybus.config.base import StrictModel
from platybus.config.env import build_environ, interpolate_tree
from platybus.config.loader import (
    PROJECT_FILE,
    STATE_DIR,
    Project,
    load_project,
    read_yaml,
    validate_model,
)
from platybus.config.project import NAME_PATTERN, ServerConfig
from platybus.errors import (
    AlreadyExistsError,
    ConfigError,
    InvalidRequestError,
    NotFoundError,
    PlatybusError,
)
from platybus.log import get_logger

log = get_logger(__name__)

HUB_FILE = "hub.yml"
#: Project ids created through the hub: lowercase, digits and hyphens, 3-63 characters
#: (the same shape as a Google Cloud project id).
PROJECT_ID_PATTERN = r"^[a-z][a-z0-9-]{1,61}[a-z0-9]$"
_PROJECT_ID = re.compile(PROJECT_ID_PATTERN)

_HUB_TEMPLATE = """# Platybus hub: one installation hosting many projects (`platybus up`).
version: 1
name: {name}

server:
  host: 127.0.0.1
  port: 8765
  # token: ${{PLATYBUS_TOKEN}}       # require a bearer token for the API

# Projects are created under this directory (`platybus projects create`, or the UI).
projects_dir: projects
"""


class HubConfig(StrictModel):
    """Root model of ``hub.yml``."""

    version: Literal[1] = Field(1, description="Config format version.")
    name: Annotated[str, Field(pattern=NAME_PATTERN, max_length=64)] = Field(
        "platybus", description="Hub name (shown in the UI)."
    )
    title: str | None = Field(None, description="Display name.")
    server: ServerConfig = Field(default_factory=ServerConfig)  # type: ignore[arg-type]
    projects_dir: str = Field("projects", description="Where new projects are created.")
    projects: dict[str, str] = Field(
        default_factory=dict,
        description="Projects kept elsewhere: id -> path (absolute, or relative to the hub).",
    )
    default_project: str | None = Field(
        None, description="Project used by the un-scoped /api/* shortcuts."
    )


@dataclass(frozen=True)
class ProjectRef:
    """Where a project lives. ``error`` is set when its ``platybus.yml`` is unreadable."""

    id: str
    path: Path
    external: bool = False
    error: str | None = None


def slugify_project_id(text: str) -> str:
    """Suggest a valid project id for a display name."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"p-{slug}" if slug else "project"
    slug = slug[:63].rstrip("-")
    return slug if len(slug) >= 3 else f"{slug}-project"[:63]


def validate_project_id(project_id: str) -> None:
    if not _PROJECT_ID.fullmatch(project_id):
        raise InvalidRequestError(
            f"invalid project id '{project_id}': use 3-63 lowercase letters, digits and "
            "hyphens, starting with a letter and not ending with a hyphen"
        )


@dataclass
class Hub:
    """A hub directory and its projects."""

    root: Path
    config: HubConfig
    environ: dict[str, str] = field(default_factory=dict, repr=False)
    #: Set for an ephemeral hub wrapping one project that is served directly.
    single: Project | None = None

    # ------------------------------------------------------------------ construction
    @classmethod
    def open(cls, root: Path) -> Hub:
        """Open the hub whose ``hub.yml`` is in ``root``."""
        root = root.resolve()
        path = root / HUB_FILE
        if not path.is_file():
            raise ConfigError(f"no {HUB_FILE} in {root} (create a hub with `platybus hub init`)")
        environ = build_environ(root)
        raw = read_yaml(path) or {}
        if not isinstance(raw, dict):
            raise ConfigError(f"{HUB_FILE}: expected a mapping at the top level")
        raw = {k: v for k, v in raw.items() if v is not None}
        config = validate_model(
            HubConfig, interpolate_tree(raw, environ, where=HUB_FILE), source=HUB_FILE
        )
        return cls(root=root, config=config, environ=environ)

    @classmethod
    def find(cls, start: Path | None = None) -> Hub | None:
        """The hub containing ``start`` (default: cwd), searching parent directories."""
        here = (start or Path.cwd()).resolve()
        for candidate in (here, *here.parents):
            if (candidate / HUB_FILE).is_file():
                return cls.open(candidate)
        return None

    @classmethod
    def for_project(cls, project: Project) -> Hub:
        """An ephemeral hub serving exactly ``project`` (no ``hub.yml`` on disk)."""
        config = HubConfig.model_validate({"name": project.name})
        config = config.model_copy(update={"server": project.config.server})
        return cls(root=project.root, config=config, environ=dict(project.environ), single=project)

    @classmethod
    def init(cls, root: Path, name: str | None = None) -> Hub:
        """Create ``hub.yml`` and the projects directory in ``root``."""
        root = root.resolve()
        if (root / HUB_FILE).exists():
            raise AlreadyExistsError(f"{root} is already a hub")
        if (root / PROJECT_FILE).exists():
            raise InvalidRequestError(
                f"{root} is a project directory; create the hub in its own directory"
            )
        hub_name = name or re.sub(r"[^A-Za-z0-9_-]+", "-", root.name).strip("-") or "platybus"
        if not re.fullmatch(NAME_PATTERN, hub_name):
            hub_name = f"hub-{hub_name}"
        root.mkdir(parents=True, exist_ok=True)
        (root / HUB_FILE).write_text(_HUB_TEMPLATE.format(name=hub_name), encoding="utf-8")
        (root / "projects").mkdir(exist_ok=True)
        gitignore = root / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text(".platybus/\n.env\n", encoding="utf-8")
        return cls.open(root)

    # ------------------------------------------------------------------ facts
    @property
    def name(self) -> str:
        return self.config.name

    @property
    def title(self) -> str:
        return self.config.title or self.config.name

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_DIR

    @property
    def is_single(self) -> bool:
        return self.single is not None

    @property
    def projects_dir(self) -> Path:
        return self.root / self.config.projects_dir

    # ------------------------------------------------------------------ projects
    @staticmethod
    def _read_id(path: Path) -> tuple[str, str | None]:
        """Project id from ``platybus.yml`` (falls back to the directory name)."""
        try:
            raw = read_yaml(path / PROJECT_FILE)
            name = raw.get("name") if isinstance(raw, dict) else None
            if isinstance(name, str) and name:
                return name, None
            return path.name, f"{PROJECT_FILE}: missing project name"
        except PlatybusError as exc:
            return path.name, exc.message

    def refs(self) -> list[ProjectRef]:
        """Every project of the hub, sorted by id."""
        if self.single is not None:
            return [ProjectRef(self.single.name, self.single.root)]
        found: dict[str, ProjectRef] = {}
        if self.projects_dir.is_dir():
            for path in sorted(self.projects_dir.iterdir()):
                if not (path / PROJECT_FILE).is_file():
                    continue
                project_id, error = self._read_id(path)
                if project_id in found:
                    log.warning("duplicate project id ignored", id=project_id, path=str(path))
                    continue
                found[project_id] = ProjectRef(project_id, path.resolve(), error=error)
        for project_id, raw_path in self.config.projects.items():
            path = Path(raw_path)
            path = (path if path.is_absolute() else self.root / path).resolve()
            error = None if (path / PROJECT_FILE).is_file() else f"no {PROJECT_FILE} in {path}"
            found[project_id] = ProjectRef(project_id, path, external=True, error=error)
        return [found[k] for k in sorted(found)]

    def ref(self, project_id: str) -> ProjectRef:
        for ref in self.refs():
            if ref.id == project_id:
                return ref
        raise NotFoundError(f"project '{project_id}' does not exist")

    def load_project(self, project_id: str) -> Project:
        """Load a project's configuration from disk."""
        ref = self.ref(project_id)
        if not (ref.path / PROJECT_FILE).is_file():
            raise ConfigError(f"project '{project_id}': {ref.error}")
        return load_project(ref.path)

    def default_project_id(self) -> str | None:
        """The project the un-scoped ``/api/*`` shortcuts refer to, if unambiguous."""
        ids = [r.id for r in self.refs()]
        if self.config.default_project in ids:
            return self.config.default_project
        return ids[0] if len(ids) == 1 else None

    def create_project(
        self,
        project_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        labels: Mapping[str, str] | None = None,
        template: str = "empty",
        example: str | None = None,
        transform: str | None = None,
    ) -> Project:
        """Create ``<hub>/projects/<id>`` from a template and return the loaded project."""
        from platybus.scaffold import create_project

        if self.single is not None:
            raise InvalidRequestError(
                "this server runs a single project; create a hub with `platybus hub init` "
                "to host several"
            )
        validate_project_id(project_id)
        if any(r.id == project_id for r in self.refs()):
            raise AlreadyExistsError(f"project '{project_id}' already exists")
        target = self.projects_dir / project_id
        if target.exists() and any(target.iterdir()):
            raise AlreadyExistsError(f"{target} already exists and is not empty")
        create_project(
            target, name=project_id, example=example, template=template, transform=transform
        )
        set_project_metadata(target, title=title, description=description, labels=labels)
        return load_project(target)

    def remove_project(self, project_id: str, *, purge: bool = False) -> None:
        """Remove a project from the hub.

        Without ``purge`` only a registration under ``projects:`` can be removed. With
        ``purge`` the project directory is deleted, which is allowed only for projects
        inside the hub's projects directory.
        """
        if self.single is not None:
            raise InvalidRequestError("a single-project server cannot remove its project")
        ref = self.ref(project_id)
        inside = ref.path.is_relative_to(self.projects_dir.resolve())
        if ref.external:
            raise InvalidRequestError(
                f"project '{project_id}' lives outside the hub ({ref.path}); remove it from "
                f"`projects:` in {HUB_FILE}"
            )
        if not purge:
            raise InvalidRequestError(
                "deleting a project removes its directory with all pipelines, models and "
                "local data; pass purge to confirm"
            )
        if not inside:  # pragma: no cover - guarded by the checks above
            raise InvalidRequestError(f"refusing to delete {ref.path}: outside the hub")
        shutil.rmtree(ref.path)


# ---------------------------------------------------------------------- project metadata
_META_KEYS = ("title", "description", "labels")


def set_project_metadata(
    root: Path,
    *,
    title: str | None = None,
    description: str | None = None,
    labels: Mapping[str, str] | None = None,
) -> None:
    """Set ``title`` / ``description`` / ``labels`` in a project's ``platybus.yml``.

    The rest of the file (comments included) is kept: only these top-level keys are
    rewritten, right after ``name:``. ``None`` leaves a key as it is; an empty string or
    empty mapping removes it.
    """
    path = root / PROJECT_FILE
    raw = read_yaml(path)
    if not isinstance(raw, dict):
        raise ConfigError(f"{PROJECT_FILE}: expected a mapping at the top level")
    values: dict[str, Any] = {k: raw.get(k) for k in _META_KEYS}
    for key, new in (("title", title), ("description", description), ("labels", labels)):
        if new is not None:
            values[key] = dict(new) if isinstance(new, Mapping) else new
    lines = path.read_text(encoding="utf-8").splitlines()
    kept: list[str] = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if not stripped or not line[0].isspace():
            # a blank line, a comment or the next top-level key ends a metadata block
            key = line.split(":", 1)[0].strip()
            skipping = bool(stripped) and not line.startswith("#") and key in _META_KEYS
        if not skipping:
            kept.append(line)
    block: list[str] = []
    for key in _META_KEYS:
        value = values.get(key)
        if value in (None, "", {}):
            continue
        dumped = yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=False)
        block.extend(dumped.rstrip("\n").splitlines())
    index = next((i for i, line in enumerate(kept) if line.startswith("name:")), -1)
    kept[index + 1 : index + 1] = block
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
    tmp.replace(path)
