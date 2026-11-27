"""Assistant service used by the HTTP API, the CLI and the MCP server."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from platybus.assistant import skills as skills_service
from platybus.assistant.agent import Agent, Event
from platybus.assistant.base import ModelRequest, TextDelta, TurnEnd, UserTurn
from platybus.assistant.conversations import ConversationStore
from platybus.assistant.providers import create_provider, installed_providers, resolve
from platybus.assistant.redaction import project_secrets, scrub
from platybus.assistant.settings import masked_settings, save_config
from platybus.assistant.tools import ToolContext, available_tools
from platybus.config.loader import Project
from platybus.engine import Engine
from platybus.errors import PlatybusError

#: Timeout (seconds) of one model call.
MODEL_TIMEOUT = 300.0


def tool_context(project: Project, engine: Engine, *, hub_root: Path | None = None) -> ToolContext:
    """Tool context of an open project; masks project secrets and the provider key."""
    try:
        api_key = resolve(project).api_key
    except PlatybusError:
        api_key = None
    return ToolContext(
        project=project,
        engine=engine,
        secrets=project_secrets(project, [api_key]),
        hub_root=hub_root,
    )


# ---------------------------------------------------------------------- providers / config
def providers_view() -> list[dict[str, Any]]:
    result = []
    for item in installed_providers():
        spec = item.spec
        schema = spec.settings_model.model_json_schema() if spec.settings_model else None
        result.append(
            {
                "key": spec.key,
                "title": spec.title,
                "description": spec.description,
                "plugin": item.plugin,
                "settings_schema": schema,
                "models": list(spec.models),
                "default_model": spec.default_model,
                "requires_key": spec.requires_key,
                "key_env": spec.key_env,
                "help": spec.help,
            }
        )
    return result


def config_view(project: Project) -> dict[str, Any]:
    """The ``GET .../assistant/config`` shape (secrets masked)."""
    config = project.config.assistant
    resolved = resolve(project)
    return {
        "enabled": config.enabled,
        "provider": config.provider,
        "model": config.model,
        "effective_model": resolved.model,
        "settings": masked_settings(project),
        "allow_dashboard_writes": config.allow_dashboard_writes,
        "max_steps": config.max_steps,
        "row_limit": config.row_limit,
        "max_output_tokens": config.max_output_tokens,
        "tool_output_chars": config.tool_output_chars,
        "skills_enabled": [
            s.name for s in skills_service.project_skills(project) if s.enabled and s.skill
        ],
        "marketplace_url": config.marketplace_url,
        "configured": resolved.configured,
        "ready": resolved.ready,
        "problems": [scrub(p, project_secrets(project)) for p in resolved.problems],
    }


def test_config(project: Project) -> dict[str, Any]:
    """Send a tiny prompt to the configured provider (``config:test``)."""
    try:
        provider, model = create_provider(project, timeout=60.0, require_enabled=False)
    except PlatybusError as exc:
        return {"ok": False, "message": exc.message, "model": resolve(project).model}
    secrets = project_secrets(project, [resolve(project).api_key])
    request = ModelRequest(
        model=model,
        system="You are a connectivity check. Answer with one short word.",
        turns=(UserTurn("Reply with OK."),),
        tools=(),
        max_tokens=512,
    )
    text = ""
    try:
        for event in provider.stream(request):
            if isinstance(event, TextDelta):
                text += event.text
            elif isinstance(event, TurnEnd):
                break
    except PlatybusError as exc:
        return {"ok": False, "message": scrub(exc.message, secrets), "model": model}
    finally:
        provider.close()
    reply = " ".join(text.split())[:80]
    return {"ok": True, "message": f"model replied: {reply or '(empty)'}", "model": model}


# ---------------------------------------------------------------------- chat
def answer(
    project: Project,
    engine: Engine,
    conversation_id: str,
    content: str,
    *,
    cancel: threading.Event | None = None,
    hub_root: Path | None = None,
) -> Iterator[Event]:
    """Answer one message; raises before the first event when not configured."""
    store = ConversationStore(project)
    store.get(conversation_id)  # 404 before streaming
    provider, model = create_provider(project, timeout=MODEL_TIMEOUT)
    ctx = tool_context(project, engine, hub_root=hub_root)
    agent = Agent(ctx, provider, model, store, cancel=cancel)

    def _events() -> Iterator[Event]:
        try:
            yield from agent.run(conversation_id, content)
        finally:
            provider.close()

    return _events()


def mcp_tools(project: Project) -> list[dict[str, Any]]:
    return [
        {"name": t.spec.name, "description": t.spec.description, "read_only": t.spec.read_only}
        for t in available_tools(project.config.assistant)
    ]


# ---------------------------------------------------------------------- skills
def skill_view(item: skills_service.ProjectSkill, *, content: bool = False) -> dict[str, Any]:
    """API shape of a project skill (an invalid one shows its error, disabled)."""
    skill = item.skill
    view: dict[str, Any] = {
        "name": item.name,
        "title": skill.meta.title if skill else item.name,
        "description": skill.meta.description if skill else "",
        "version": skill.meta.version if skill else "",
        "tags": list(skill.meta.tags) if skill else [],
        "author": skill.meta.author if skill else None,
        "source": skill.source if skill else "custom",
        "enabled": item.enabled,
        "error": item.error,
    }
    if content:
        # The whole SKILL.md (front matter + body): what the UI edits and sends back.
        file = item.path / skills_service.SKILL_FILE
        try:
            view["content"] = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            view["content"] = skills_service.render_skill(skill) if skill else ""
    return view


def marketplace_view(project: Project | None) -> list[dict[str, Any]]:
    installed = {s.name for s in skills_service.project_skills(project)} if project else set()
    entries = skills_service.marketplace(project) if project else skills_service.bundled_skills()
    return [
        {
            "name": s.name,
            "title": s.meta.title,
            "description": s.meta.description,
            "version": s.meta.version,
            "tags": list(s.meta.tags),
            "author": s.meta.author,
            "source": "remote" if s.source == "remote" else "bundled",
            "plugin": s.plugin,
            "installed": s.name in installed,
        }
        for s in entries
    ]


def _set_enabled(project: Project, name: str, enabled: bool) -> Project:
    """Persist ``assistant.skills_enabled`` with ``name`` added or removed."""
    current = project.config.assistant.skills_enabled
    if current is None:
        if enabled:
            return project  # every skill is enabled already
        names = [s.name for s in skills_service.project_skills(project) if s.skill is not None]
    else:
        names = list(current)
    if enabled and name not in names:
        names.append(name)
    if not enabled:
        names = [n for n in names if n != name]
    return save_config(project, {"skills_enabled": sorted(set(names))})


def install_skill(project: Project, name: str, content: str | None = None) -> Project:
    """Install from the marketplace (no content) or write a custom skill; enables it."""
    if content is None:
        skills_service.install(project, name)
    else:
        skills_service.write_skill(project, skills_service.custom_skill(name, content))
    return _set_enabled(project, name, True)


def update_skill(
    project: Project, name: str, *, enabled: bool | None = None, content: str | None = None
) -> Project:
    item = skills_service.get_project_skill(project, name)
    if content is not None:
        skill = skills_service.custom_skill(name, content, previous=item.skill)
        skills_service.write_skill(project, skill, overwrite=True)
    if enabled is not None:
        project = _set_enabled(project, name, enabled)
    return project


def remove_skill(project: Project, name: str) -> Project:
    skills_service.remove_skill(project, name)
    current = project.config.assistant.skills_enabled
    if current is not None and name in current:
        return save_config(project, {"skills_enabled": [n for n in current if n != name]})
    return project
