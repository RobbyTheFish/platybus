"""Read and write the ``assistant:`` section of ``platybus.yml``.

The UI and ``platybus assistant config`` change the section in place: the rest of the file
(comments included) is kept. Secrets typed in (``api_key`` and other sensitive keys) go to
the project's ``.env`` and the YAML only references them as ``${VAR:-}``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from platybus.config.assistant import AssistantConfig
from platybus.config.env import interpolate_tree, set_dotenv_value
from platybus.config.loader import PROJECT_FILE, Project, load_project, read_yaml, validate_model
from platybus.config.secrets import MASK, SENSITIVE_KEYS
from platybus.errors import ConfigError, PlatybusError

SECTION = "assistant"
#: What the API returns in place of a stored secret.
SECRET_PLACEHOLDER = "********"  # noqa: S105 - a placeholder, not a secret
_PLACEHOLDERS = frozenset({SECRET_PLACEHOLDER, MASK})
_SECTION_START = re.compile(rf"^{SECTION}\s*:")
#: Keys written by the API (``settings`` is merged, the rest replaced).
WRITABLE = (
    "enabled",
    "provider",
    "model",
    "settings",
    "allow_dashboard_writes",
    "max_steps",
    "row_limit",
    "max_output_tokens",
    "tool_output_chars",
    "skills_enabled",
    "marketplace_url",
)


def is_secret_key(key: str) -> bool:
    return key.lower() in SENSITIVE_KEYS


def raw_section(project: Project) -> dict[str, Any]:
    """The ``assistant:`` section as written (``${ENV}`` references not resolved)."""
    try:
        raw = read_yaml(project.root / PROJECT_FILE) or {}
    except PlatybusError:
        return {}
    section = raw.get(SECTION) if isinstance(raw, dict) else None
    return dict(section) if isinstance(section, dict) else {}


def masked_settings(project: Project) -> dict[str, Any]:
    """Provider settings for the UI: secrets replaced by a placeholder when set."""
    raw = dict(raw_section(project).get("settings") or {})
    resolved = project.config.assistant.settings
    result: dict[str, Any] = {}
    for key, value in raw.items():
        if is_secret_key(key):
            result[key] = SECRET_PLACEHOLDER if resolved.get(key) else None
        else:
            result[key] = value  # as written: keeps ${ENV} references
    return result


def _render_section(data: Mapping[str, Any]) -> str:
    body = yaml.safe_dump(
        {SECTION: dict(data)}, sort_keys=False, allow_unicode=True, default_flow_style=False
    )
    return body


def replace_section(text: str, rendered: str) -> str:
    """Replace the top-level ``assistant:`` block of a YAML document (or append one)."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if _SECTION_START.match(line)), None)
    if start is None:
        prefix = text if text.endswith("\n") or not text else text + "\n"
        return f"{prefix}\n{rendered}" if prefix.strip() else rendered
    end = start + 1
    last = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() == "":
            end += 1
            continue
        if line[:1] in (" ", "\t"):
            end += 1
            last = end
            continue
        break
    return "".join(lines[:start]) + rendered + "".join(lines[last:])


def _env_var(key: str) -> str:
    return f"PLATYBUS_ASSISTANT_{key}".upper().replace("-", "_")


@dataclass
class SecretWrites:
    """``.env`` values written while saving settings."""

    values: dict[str, str] = field(default_factory=dict)


def _store_settings(
    project: Project, new: Mapping[str, Any], previous: Mapping[str, Any]
) -> tuple[dict[str, Any], SecretWrites]:
    stored: dict[str, Any] = {}
    writes = SecretWrites()
    # A stored secret the caller did not send is kept (clear it with an empty value).
    for key, value in previous.items():
        if is_secret_key(key) and key not in new and value:
            stored[key] = value
    for key, value in new.items():
        if not is_secret_key(key):
            if value not in (None, ""):
                stored[key] = value
            continue
        if value in _PLACEHOLDERS:
            if previous.get(key):
                stored[key] = previous[key]
            continue
        if value in (None, ""):
            continue  # cleared
        text = str(value)
        if text.startswith("${"):
            stored[key] = text
            continue
        var = _env_var(key)
        writes.values[var] = text
        stored[key] = f"${{{var}:-}}"
    return stored, writes


def save_config(project: Project, update: Mapping[str, Any]) -> Project:
    """Merge ``update`` into the ``assistant:`` section, write it and reload the project.

    Fields left out are kept; ``settings`` replaces the provider settings, except that a
    secret sent back as the placeholder keeps its stored value. Returns the reloaded
    project; on a validation error nothing is written.
    """
    unknown = sorted(set(update) - set(WRITABLE))
    if unknown:
        raise ConfigError(f"assistant: unknown settings {', '.join(unknown)}")
    current = raw_section(project)
    merged: dict[str, Any] = dict(current)
    writes = SecretWrites()
    for key, value in update.items():
        if key == "settings":
            previous = dict(current.get("settings") or {})
            if value is None:
                merged.pop("settings", None)
                continue
            if not isinstance(value, Mapping):
                raise ConfigError("assistant.settings must be a mapping")
            stored, writes = _store_settings(project, value, previous)
            if stored:
                merged["settings"] = stored
            else:
                merged.pop("settings", None)
        elif value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    environ = {**project.environ, **writes.values}
    validate_model(
        AssistantConfig,
        interpolate_tree(merged, environ, where=f"{PROJECT_FILE}: {SECTION}"),
        source=f"{PROJECT_FILE}: {SECTION}",
    )
    path = project.root / PROJECT_FILE
    original = path.read_text(encoding="utf-8")
    updated = replace_section(original, _render_section(merged)) if merged else original
    if not merged:
        updated = replace_section(original, "")
    for var, value in writes.values.items():
        set_dotenv_value(project.root / ".env", var, value)
        project.environ[var] = value
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(updated, encoding="utf-8", newline="\n")
    tmp.replace(path)
    try:
        return load_project(project.root)
    except PlatybusError:
        path.write_text(original, encoding="utf-8", newline="\n")
        raise
