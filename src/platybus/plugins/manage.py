"""Plugin management service: listing, selection, settings and UI-driven connections.

Everything the UI changes is written as code into the project: plugin selection and
settings go to ``plugins.yml`` (merged over ``plugins:`` of ``platybus.yml``), secrets go
to ``.env`` and are referenced as ``${VAR}``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import yaml

from platybus.config.env import interpolate_tree, set_dotenv_value
from platybus.config.loader import PLUGINS_FILE, Project, read_yaml
from platybus.config.secrets import MASK, SENSITIVE_KEYS
from platybus.connectors import manage as connections
from platybus.errors import ConfigError, InvalidRequestError, PlatybusError
from platybus.plugins.base import ConnectorSpec, LoadedPlugin, validate_settings
from platybus.plugins.forms import build_url, clean_values
from platybus.plugins.registry import (
    active_transform_name,
    connector_spec,
    get_plugin,
    load_plugins,
    plugins_of,
)
from platybus.stores.base import SandboxPreset

_HEADER = (
    "# Plugin selection and settings managed by the Platybus UI (`platybus plugins`).\n"
    "# Overrides the `plugins:` section of platybus.yml. Secrets live in .env.\n"
)
_PLACEHOLDER_PREFIX = "${"


@dataclass(frozen=True)
class PluginInfo:
    name: str
    kind: str | None
    title: str
    description: str
    package: str | None
    version: str | None
    error: str | None
    #: connector: always; transform: the selected engine; dashboards: enabled and configured.
    active: bool
    #: False when the plugin needs settings that are missing or invalid.
    configured: bool
    settings: dict[str, Any] = field(default_factory=dict)
    settings_schema: dict[str, Any] | None = None
    settings_error: str | None = None
    #: Settings that connect the plugin to the local sandbox, if it has a preset.
    settings_sandbox: SandboxPreset | None = None


def _is_secret(key: str) -> bool:
    return key.lower() in SENSITIVE_KEYS


def _masked(settings: Mapping[str, Any]) -> dict[str, Any]:
    return {k: (MASK if _is_secret(k) and v else v) for k, v in settings.items()}


# ---------------------------------------------------------------------- overrides file
def read_overrides(project: Project) -> dict[str, Any]:
    path = project.root / PLUGINS_FILE
    if not path.is_file():
        return {}
    data = read_yaml(path) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{PLUGINS_FILE}: expected a mapping at the top level")
    return data


def write_overrides(project: Project, data: Mapping[str, Any]) -> None:
    path = project.root / PLUGINS_FILE
    body = yaml.safe_dump(dict(data), sort_keys=False, allow_unicode=True, default_flow_style=False)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_HEADER + body, encoding="utf-8")
    tmp.replace(path)


def raw_settings(project: Project, name: str) -> dict[str, Any]:
    """Settings of plugin ``name`` as written in the files (``${ENV}`` not resolved)."""
    base: dict[str, Any] = {}
    try:
        raw = read_yaml(project.root / "platybus.yml") or {}
        base = dict(((raw.get("plugins") or {}).get("settings") or {}).get(name) or {})
    except PlatybusError:
        base = {}
    extra = (read_overrides(project).get("settings") or {}).get(name) or {}
    return {**base, **extra}


# ---------------------------------------------------------------------- listing
def _settings_state(
    project: Project, loaded: LoadedPlugin
) -> tuple[bool, str | None, dict[str, Any] | None]:
    plugin = loaded.plugin
    if plugin is None or plugin.settings_model is None:
        return True, None, None
    schema = plugin.settings_model.model_json_schema()
    current = project.config.plugins.settings.get(plugin.name)
    required = bool(schema.get("required"))
    if not current and required:
        return False, "not configured yet", schema
    try:
        validate_settings(plugin, current)
    except ConfigError as exc:
        return False, exc.message, schema
    return True, None, schema


def plugin_infos(project: Project) -> list[PluginInfo]:
    """Every discovered plugin with its state for this project."""
    transform = active_transform_name(project)
    enabled = project.config.plugins.dashboards
    result: list[PluginInfo] = []
    for loaded in sorted(
        load_plugins().values(), key=lambda p: (p.plugin.kind if p.plugin else "", p.name)
    ):
        plugin = loaded.plugin
        configured, settings_error, schema = _settings_state(project, loaded)
        active = False
        if plugin is not None:
            if plugin.kind in ("connector", "assistant"):
                active = True
            elif plugin.kind == "transform":
                active = plugin.name == transform
            else:
                active = configured and (enabled is None or plugin.name in enabled)
        result.append(
            PluginInfo(
                name=loaded.name,
                kind=plugin.kind if plugin else None,
                title=plugin.title if plugin else loaded.name,
                description=plugin.description if plugin else "",
                package=loaded.package,
                version=loaded.version,
                error=loaded.error,
                active=active,
                configured=configured,
                settings=_masked(raw_settings(project, loaded.name)),
                settings_schema=schema,
                settings_error=settings_error,
                settings_sandbox=plugin.settings_sandbox if plugin else None,
            )
        )
    return result


# ---------------------------------------------------------------------- changes
def set_selection(
    project: Project,
    *,
    transform: str | None = None,
    dashboards: list[str] | None = None,
) -> None:
    """Persist which transform engine / dashboard providers the project uses."""
    data = read_overrides(project)
    if transform is not None:
        get_plugin(transform, "transform")
        data["transform"] = transform
    if dashboards is not None:
        if not dashboards:
            raise InvalidRequestError("dashboards: at least one provider must stay enabled")
        for name in dashboards:
            get_plugin(name, "dashboards")
        if len(set(dashboards)) != len(dashboards):
            raise InvalidRequestError("dashboards: duplicate provider names")
        data["dashboards"] = list(dashboards)
    write_overrides(project, data)


def _store_secrets(
    project: Project, prefix: str, values: Mapping[str, Any], previous: Mapping[str, Any]
) -> dict[str, Any]:
    """Move literal secrets to ``.env``; an empty or masked secret keeps the stored one."""
    stored: dict[str, Any] = {}
    for key, value in values.items():
        if not _is_secret(key):
            stored[key] = value
            continue
        if value in (None, "", MASK):
            if previous.get(key):
                stored[key] = previous[key]
            continue
        text = str(value)
        if text.startswith(_PLACEHOLDER_PREFIX):
            stored[key] = text
            continue
        var = f"{prefix}_{key}".upper().replace("-", "_")
        set_dotenv_value(project.root / ".env", var, text)
        project.environ[var] = text
        stored[key] = f"${{{var}}}"
    return stored


def set_settings(project: Project, name: str, values: Mapping[str, Any]) -> None:
    """Validate and persist ``plugins.settings.<name>`` (secrets go to ``.env``)."""
    plugin = get_plugin(name)
    if plugin.settings_model is None:
        raise InvalidRequestError(f"plugin '{name}' has no settings")
    cleaned = {k: v for k, v in values.items() if v not in (None, "") or _is_secret(k)}
    stored = _store_secrets(project, f"PLATYBUS_{name}", cleaned, raw_settings(project, name))
    validate_settings(plugin, interpolate_tree(stored, project.environ, where=f"plugin {name}"))
    data = read_overrides(project)
    settings = dict(data.get("settings") or {})
    settings[name] = stored
    data["settings"] = settings
    write_overrides(project, data)


# ---------------------------------------------------------------------- connections
def connector_catalog() -> list[ConnectorSpec]:
    """Connectors the UI can offer (ensures plugins are loaded)."""
    plugins_of("connector")
    from platybus.plugins.registry import connector_specs

    return connector_specs()


def add_connection_from_form(
    project: Project,
    connector: str,
    name: str,
    values: Mapping[str, Any],
    *,
    description: str | None = None,
    force: bool = False,
) -> connections.AddResult:
    """Build the URL from form values and add the connection.

    Secret fields are written to ``.env`` as ``<NAME>_<FIELD>`` and the URL in
    ``connections.yml`` only references them.
    """
    spec = connector_spec(connector)
    connections.validate_name(name, project)
    cleaned = clean_values(spec, values)
    for form_field in spec.fields:
        value = cleaned.get(form_field.name)
        if not form_field.secret or not value or value.startswith(_PLACEHOLDER_PREFIX):
            continue
        var = f"{name}_{form_field.name}".upper()
        set_dotenv_value(project.root / ".env", var, value)
        project.environ[var] = value
        cleaned[form_field.name] = f"${{{var}}}"
    url = build_url(spec, cleaned)
    return connections.add_connection(project, name, url, description=description, force=force)
