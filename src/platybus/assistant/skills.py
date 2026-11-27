"""Assistant skills: ``skills/<name>/SKILL.md`` files of a project, and the marketplace.

A skill is text only: YAML front matter (``name``, ``title``, ``description``, ``version``,
``tags``, optional ``author``) followed by Markdown instructions for the assistant. Skills
never contain executable code; installing one copies a single ``SKILL.md`` file.

The marketplace lists skills bundled with installed plugins (``Plugin.skills``) and,
optionally, a remote JSON index (``assistant.marketplace_url``) fetched with a timeout and
size limits and validated before anything is written.
"""

from __future__ import annotations

import contextlib
import ipaddress
import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from platybus.config.assistant import SKILL_NAME_PATTERN
from platybus.config.loader import Project, format_validation_error
from platybus.errors import (
    AlreadyExistsError,
    ConfigError,
    InvalidRequestError,
    NotFoundError,
    PlatybusError,
)
from platybus.log import get_logger

log = get_logger(__name__)

SKILLS_DIR = "skills"
SKILL_FILE = "SKILL.md"
#: Largest accepted SKILL.md (front matter + body).
MAX_SKILL_BYTES = 64 * 1024
#: Largest accepted remote index.
MAX_INDEX_BYTES = 1024 * 1024
#: Seconds allowed for one remote fetch.
FETCH_TIMEOUT = 10.0
MAX_INDEX_ENTRIES = 500

SkillSource = Literal["bundled", "remote", "custom"]
_NAME_RE = re.compile(SKILL_NAME_PATTERN)
_FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)

#: Transport used for remote fetches (tests install an ``httpx.MockTransport``).
HTTP_TRANSPORT: httpx.BaseTransport | None = None


class SkillFrontMatter(BaseModel):
    """Validated front matter of a SKILL.md."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    name: Annotated[str, Field(pattern=SKILL_NAME_PATTERN)]
    title: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(min_length=1, max_length=1024)]
    version: Annotated[str, Field(max_length=32)] = "0.1.0"
    tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=20)
    author: Annotated[str, Field(max_length=120)] | None = None
    source: SkillSource | None = None


@dataclass(frozen=True)
class Skill:
    """A parsed skill (project, bundled or remote)."""

    meta: SkillFrontMatter
    body: str
    source: SkillSource
    plugin: str | None = None
    #: Where the body can be fetched (remote marketplace entries only).
    url: str | None = None

    @property
    def name(self) -> str:
        return self.meta.name


@dataclass(frozen=True)
class ProjectSkill:
    """A skill folder of a project; ``error`` is set when its SKILL.md is invalid."""

    name: str
    path: Path
    skill: Skill | None
    enabled: bool
    error: str | None = None


# ---------------------------------------------------------------------- parsing
def parse_skill(text: str, *, source: SkillSource = "custom", where: str = SKILL_FILE) -> Skill:
    """Parse and validate the text of a SKILL.md."""
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise InvalidRequestError(f"{where}: larger than {MAX_SKILL_BYTES // 1024} KiB")
    match = _FRONT_MATTER.match(text)
    if match is None:
        raise InvalidRequestError(
            f"{where}: expected YAML front matter between '---' lines (name, title, description)"
        )
    try:
        data = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise InvalidRequestError(f"{where}: invalid YAML front matter: {exc}") from None
    if not isinstance(data, dict):
        raise InvalidRequestError(f"{where}: front matter must be a mapping")
    try:
        meta = SkillFrontMatter.model_validate(data)
    except ValidationError as exc:
        raise InvalidRequestError(format_validation_error(where, exc)) from None
    body = text[match.end() :].strip("\n")
    if not body.strip():
        raise InvalidRequestError(f"{where}: the skill has no instructions after the front matter")
    return Skill(meta=meta, body=body, source=meta.source or source)


def render_skill(skill: Skill) -> str:
    """SKILL.md text of ``skill`` (front matter re-rendered from validated values)."""
    meta: dict[str, Any] = {
        "name": skill.meta.name,
        "title": skill.meta.title,
        "description": skill.meta.description,
        "version": skill.meta.version,
        "tags": list(skill.meta.tags),
    }
    if skill.meta.author:
        meta["author"] = skill.meta.author
    meta["source"] = skill.source
    front = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=100).strip()
    return f"---\n{front}\n---\n\n{skill.body.strip()}\n"


def validate_name(name: str) -> str:
    if not _NAME_RE.match(name):
        raise InvalidRequestError(
            f"invalid skill name {name!r}: use lower-case letters, digits and dashes"
        )
    return name


# ---------------------------------------------------------------------- project skills
def skills_dir(project: Project) -> Path:
    return project.root / SKILLS_DIR


def _skill_file(project: Project, name: str) -> Path:
    return skills_dir(project) / validate_name(name) / SKILL_FILE


def _enabled(project: Project, name: str) -> bool:
    configured = project.config.assistant.skills_enabled
    return configured is None or name in configured


def project_skills(project: Project) -> list[ProjectSkill]:
    """Skill folders of the project, sorted by name (invalid ones carry ``error``)."""
    folder = skills_dir(project)
    if not folder.is_dir():
        return []
    result: list[ProjectSkill] = []
    for path in sorted(folder.iterdir()):
        file = path / SKILL_FILE
        if not path.is_dir() or not _NAME_RE.match(path.name) or not file.is_file():
            continue
        where = f"{SKILLS_DIR}/{path.name}/{SKILL_FILE}"
        try:
            skill = parse_skill(file.read_text(encoding="utf-8"), where=where)
            if skill.name != path.name:
                raise InvalidRequestError(
                    f"{where}: name '{skill.name}' does not match the folder '{path.name}'"
                )
        except (PlatybusError, OSError, UnicodeDecodeError) as exc:
            message = exc.message if isinstance(exc, PlatybusError) else str(exc)
            result.append(ProjectSkill(path.name, path, None, False, message))
            continue
        result.append(ProjectSkill(path.name, path, skill, _enabled(project, path.name)))
    return result


def get_project_skill(project: Project, name: str) -> ProjectSkill:
    validate_name(name)
    for item in project_skills(project):
        if item.name == name:
            return item
    raise NotFoundError(f"skill '{name}' is not installed in this project")


def enabled_skills(project: Project) -> list[Skill]:
    """Valid skills the assistant may load."""
    return [s.skill for s in project_skills(project) if s.skill is not None and s.enabled]


def load_enabled_skill(project: Project, name: str) -> Skill:
    item = get_project_skill(project, name)
    if item.skill is None:
        raise InvalidRequestError(f"skill '{name}' is invalid: {item.error}")
    if not item.enabled:
        raise InvalidRequestError(f"skill '{name}' is disabled in this project")
    return item.skill


def write_skill(project: Project, skill: Skill, *, overwrite: bool = False) -> Path:
    """Write ``skills/<name>/SKILL.md`` (only this one text file)."""
    path = _skill_file(project, skill.name)
    if path.exists() and not overwrite:
        raise AlreadyExistsError(f"skill '{skill.name}' is already installed")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(SKILL_FILE + ".tmp")
    tmp.write_text(render_skill(skill), encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


def remove_skill(project: Project, name: str) -> None:
    path = _skill_file(project, name)
    folder = path.parent
    if not folder.is_dir():
        raise NotFoundError(f"skill '{name}' is not installed in this project")
    root = skills_dir(project).resolve()
    if not folder.resolve().is_relative_to(root):  # pragma: no cover - names are validated
        raise InvalidRequestError(f"invalid skill name {name!r}")
    shutil.rmtree(folder)


def custom_skill(name: str, content: str, previous: Skill | None = None) -> Skill:
    """A skill from user text: a full SKILL.md, or a Markdown body (metadata kept/derived)."""
    validate_name(name)
    if _FRONT_MATTER.match(content):
        skill = parse_skill(content, where=f"skill '{name}'")
        if skill.name != name:
            raise InvalidRequestError(f"front matter name '{skill.name}' does not match '{name}'")
        return skill
    body = content.strip()
    if not body:
        raise InvalidRequestError("skill content is empty")
    if len(body.encode("utf-8")) > MAX_SKILL_BYTES:
        raise InvalidRequestError(f"skill content is larger than {MAX_SKILL_BYTES // 1024} KiB")
    if previous is not None:
        return replace(previous, body=body)
    title = name.replace("-", " ").capitalize()
    meta = SkillFrontMatter(name=name, title=title, description=f"Custom skill: {title}.")
    return Skill(meta=meta, body=body, source="custom")


# ---------------------------------------------------------------------- marketplace
class RemoteEntry(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    name: Annotated[str, Field(pattern=SKILL_NAME_PATTERN)]
    title: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(min_length=1, max_length=1024)]
    version: Annotated[str, Field(max_length=32)] = "0.1.0"
    tags: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=20)
    author: Annotated[str, Field(max_length=120)] | None = None
    url: Annotated[str, Field(max_length=2048)]


class RemoteIndex(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    skills: list[RemoteEntry] = Field(default_factory=list, max_length=MAX_INDEX_ENTRIES)


def bundled_skills() -> list[Skill]:
    """Skills shipped by installed plugins (``Plugin.skills``)."""
    from platybus.plugins.registry import load_plugins

    found: list[Skill] = []
    for loaded in sorted(load_plugins().values(), key=lambda p: p.name):
        plugin = loaded.plugin
        if plugin is None or plugin.skills is None:
            continue
        package, folder = plugin.skills
        try:
            root = resources.files(package) / folder
            entries = sorted(root.iterdir(), key=lambda e: e.name)
        except (ModuleNotFoundError, FileNotFoundError, NotADirectoryError) as exc:
            log.warning("plugin skills not found", plugin=loaded.name, error=str(exc))
            continue
        for entry in entries:
            file = entry / SKILL_FILE
            if not entry.is_dir() or not file.is_file():
                continue
            try:
                skill = parse_skill(
                    file.read_text(encoding="utf-8"),
                    source="bundled",
                    where=f"{loaded.name}:{entry.name}/{SKILL_FILE}",
                )
            except PlatybusError as exc:
                log.warning("bundled skill invalid", plugin=loaded.name, error=exc.message)
                continue
            found.append(replace(skill, source="bundled", plugin=loaded.name))
    return found


def _check_url(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    loopback = host == "localhost"
    with contextlib.suppress(ValueError):
        loopback = loopback or ipaddress.ip_address(host).is_loopback
    if parts.scheme == "https" or (parts.scheme == "http" and loopback):
        return url
    raise InvalidRequestError(f"skills marketplace URLs must use https: {url!r}")


def _fetch(url: str, limit: int) -> bytes:
    """GET ``url`` with a timeout, refusing bodies larger than ``limit`` bytes."""
    _check_url(url)
    try:
        with (
            httpx.Client(
                timeout=FETCH_TIMEOUT, follow_redirects=False, transport=HTTP_TRANSPORT
            ) as client,
            client.stream("GET", url, headers={"Accept": "application/json, text/*"}) as resp,
        ):
            if resp.status_code != 200:
                raise ConfigError(f"skills marketplace: GET {url} returned HTTP {resp.status_code}")
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise ConfigError(f"skills marketplace: {url} is larger than {limit} bytes")
            data = bytearray()
            for chunk in resp.iter_bytes():
                data.extend(chunk)
                if len(data) > limit:
                    raise ConfigError(f"skills marketplace: {url} is larger than {limit} bytes")
            return bytes(data)
    except httpx.HTTPError as exc:
        raise ConfigError(f"skills marketplace: cannot fetch {url}: {exc}") from None


def remote_skills(url: str) -> list[Skill]:
    """Entries of a remote index (bodies are fetched only on install)."""
    raw = _fetch(url, MAX_INDEX_BYTES)
    try:
        index = RemoteIndex.model_validate_json(raw)
    except ValidationError as exc:
        raise ConfigError(format_validation_error("skills marketplace index", exc)) from None
    result: list[Skill] = []
    for entry in index.skills:
        meta = SkillFrontMatter(
            name=entry.name,
            title=entry.title,
            description=entry.description,
            version=entry.version,
            tags=list(entry.tags),
            author=entry.author,
        )
        result.append(Skill(meta=meta, body="", source="remote", url=entry.url))
    return result


def marketplace(project: Project) -> list[Skill]:
    """Bundled skills, then remote ones whose names are not taken (remote errors are logged)."""
    skills = bundled_skills()
    url = project.config.assistant.marketplace_url
    if url:
        try:
            names = {s.name for s in skills}
            skills.extend(s for s in remote_skills(url) if s.name not in names)
        except PlatybusError as exc:
            log.warning("remote skills index unavailable", error=exc.message)
    return skills


def install(project: Project, name: str, *, available: Iterable[Skill] | None = None) -> Skill:
    """Copy a marketplace skill into the project's ``skills/``."""
    validate_name(name)
    candidates = list(available) if available is not None else marketplace(project)
    entry = next((s for s in candidates if s.name == name), None)
    if entry is None:
        raise NotFoundError(f"skill '{name}' is not in the marketplace")
    skill = entry
    if entry.source == "remote":
        if not entry.url:
            raise ConfigError(f"skill '{name}' has no url in the marketplace index")
        text = _fetch(entry.url, MAX_SKILL_BYTES).decode("utf-8", errors="replace")
        skill = parse_skill(text, source="remote", where=f"skill '{name}' ({entry.url})")
        if skill.name != name:
            raise ConfigError(f"skill at {entry.url} is named '{skill.name}', expected '{name}'")
        skill = replace(skill, source="remote", url=entry.url)
    write_skill(project, skill)
    return skill
