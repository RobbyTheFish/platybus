"""Installed LLM providers and the provider configured for a project."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel

from platybus.assistant.base import AssistantProvider, AssistantProviderSpec, ProviderContext
from platybus.config.assistant import AssistantConfig
from platybus.config.loader import Project, validate_model
from platybus.errors import AssistantNotConfiguredError, ConfigError, NotFoundError


@dataclass(frozen=True)
class InstalledProvider:
    spec: AssistantProviderSpec
    plugin: str


def installed_providers() -> list[InstalledProvider]:
    """Providers of every loaded plugin, sorted by key."""
    from platybus.plugins.registry import load_plugins

    found: dict[str, InstalledProvider] = {}
    for loaded in sorted(load_plugins().values(), key=lambda p: p.name):
        if loaded.plugin is None:
            continue
        for spec in loaded.plugin.assistants:
            found.setdefault(spec.key, InstalledProvider(spec, loaded.name))
    return [found[k] for k in sorted(found)]


def provider_spec(key: str) -> InstalledProvider:
    for item in installed_providers():
        if item.spec.key == key:
            return item
    known = ", ".join(p.spec.key for p in installed_providers()) or "none installed"
    raise NotFoundError(
        f"assistant provider '{key}' is not installed (available: {known}; "
        "try: pip install platybus-assistant)"
    )


@dataclass(frozen=True)
class Resolved:
    """The project's assistant settings checked against the installed providers."""

    config: AssistantConfig
    spec: AssistantProviderSpec | None = None
    settings: BaseModel | None = None
    model: str | None = None
    api_key: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def configured(self) -> bool:
        return self.spec is not None and not self.problems

    @property
    def ready(self) -> bool:
        return self.config.enabled and self.configured


def resolve(project: Project) -> Resolved:
    """Validate the provider, its settings, model and API key; collect problems."""
    config = project.config.assistant
    problems: list[str] = []
    if not config.provider:
        return Resolved(config=config, problems=["no provider selected"])
    try:
        spec = provider_spec(config.provider).spec
    except NotFoundError as exc:
        return Resolved(config=config, problems=[exc.message])
    settings: BaseModel | None = None
    if spec.settings_model is not None:
        try:
            settings = validate_model(
                spec.settings_model,
                dict(config.settings),
                source=f"assistant.settings ({spec.key})",
            )
        except ConfigError as exc:
            problems.append(exc.message)
    api_key = str(config.settings.get("api_key") or "") or None
    if api_key is None and spec.key_env:
        api_key = project.environ.get(spec.key_env) or None
    if spec.requires_key and not api_key:
        hint = f" or set {spec.key_env}" if spec.key_env else ""
        problems.append(f"no API key: add one in the assistant settings{hint}")
    model = config.model or spec.default_model
    if not model:
        problems.append("no model selected")
    return Resolved(
        config=config, spec=spec, settings=settings, model=model, api_key=api_key, problems=problems
    )


def create_provider(
    project: Project, *, timeout: float = 120.0, require_enabled: bool = True
) -> tuple[AssistantProvider, str]:
    """A ready provider client and the model to use; raises when not configured."""
    resolved = resolve(project)
    if require_enabled and not resolved.config.enabled:
        raise AssistantNotConfiguredError(
            "the assistant is disabled for this project (enable it in the assistant settings)"
        )
    if resolved.spec is None or resolved.problems or resolved.model is None:
        raise AssistantNotConfiguredError(
            "the assistant is not configured: " + "; ".join(resolved.problems or ["no model"])
        )
    provider = resolved.spec.factory(
        ProviderContext(
            settings=resolved.settings,
            environ=project.environ,
            api_key=resolved.api_key,
            timeout=timeout,
        )
    )
    return provider, resolved.model
