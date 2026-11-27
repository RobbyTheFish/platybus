"""``platybus assistant`` (ask, config), ``platybus skills`` and ``platybus mcp``.

Like other commands, they go through the running server when there is one (it owns the
stores and keeps its configuration in memory); otherwise they work on the project files
and open the stores in this process.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from typing import Annotated, Any
from urllib.parse import quote

import typer
from rich.markup import escape

from platybus.cli._context import current_project
from platybus.cli._output import console, err_console, fail, print_json, render_table
from platybus.client import RemoteClient, find_server
from platybus.config.loader import Project

app = typer.Typer(help="Ask the project assistant and configure it.", no_args_is_help=True)
skills_app = typer.Typer(help="Assistant skills of the project and the skills marketplace.")


def _remote(project: Project, *, local: bool = False) -> RemoteClient | None:
    if local:
        return None
    found = find_server(project)
    if found is None:
        return None
    state, token = found
    return RemoteClient(state.url, token, project=project.name, timeout=3600)


def _q(part: str) -> str:
    return quote(part, safe="")


# ---------------------------------------------------------------------- ask
def _short(value: Any, limit: int = 120) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _local_events(
    project: Project, conversation: str | None, question: str, cancel: threading.Event
) -> Iterator[tuple[str, dict[str, Any]]]:
    from platybus.assistant.conversations import ConversationStore, title_from
    from platybus.assistant.service import answer
    from platybus.engine import Engine

    store = ConversationStore(project)
    cid = conversation or str(store.create(title_from(question)[:60])["id"])
    with Engine.open(project) as engine:
        yield "conversation", {"id": cid}
        yield from answer(project, engine, cid, question, cancel=cancel, hub_root=None)


def _remote_events(
    client: RemoteClient, conversation: str | None, question: str
) -> Iterator[tuple[str, dict[str, Any]]]:
    from platybus.assistant.conversations import title_from

    cid = conversation
    if cid is None:
        created = client.request(
            "POST", "/api/assistant/conversations", {"title": title_from(question)[:60]}
        )
        cid = str(created["id"])
    yield "conversation", {"id": cid}
    yield from client.stream_events(
        "POST", f"/api/assistant/conversations/{_q(cid)}/messages", {"content": question}
    )


@app.command("ask")
def ask(
    question: Annotated[str, typer.Argument(help="What to ask.")],
    conversation: Annotated[
        str | None,
        typer.Option("--conversation", "-c", help="Continue this conversation (id)."),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the raw events as JSON lines.")
    ] = False,
    local: Annotated[
        bool, typer.Option("--local", help="Open the stores in this process even if a server runs.")
    ] = False,
) -> None:
    """Ask the project assistant; the answer streams, tool calls are summarized.

    Example: platybus assistant ask "Which customers ordered most last month?"
    """
    project = current_project()
    client = _remote(project, local=local)
    cancel = threading.Event()
    events = (
        _remote_events(client, conversation, question)
        if client is not None
        else _local_events(project, conversation, question, cancel)
    )
    failed = False
    open_text = False
    try:
        for name, data in events:
            if as_json:
                print_json({"event": name, "data": data})
                continue
            if name == "conversation":
                err_console.print(f"[dim]conversation {data['id']}[/]", highlight=False)
            elif name == "text":
                console.print(escape(str(data.get("delta", ""))), end="", highlight=False)
                open_text = True
            elif name == "tool_call":
                if open_text:
                    console.print()
                    open_text = False
                tool = escape(str(data["name"]))
                args = escape(_short(data["input"]))
                err_console.print(f"[cyan]> {tool}[/] [dim]{args}[/]", highlight=False)
            elif name == "tool_result":
                style = "green" if data.get("ok") else "red"
                err_console.print(
                    f"  [{style}]{escape(_short(data.get('summary', ''), 200))}[/]",
                    highlight=False,
                )
            elif name == "error":
                failed = True
                if open_text:
                    console.print()
                    open_text = False
                err_console.print(f"[bold red]error:[/] {escape(str(data.get('message')))}")
            elif name == "done":
                if open_text:
                    console.print()
                    open_text = False
                usage = data.get("usage") or {}
                reason = data.get("stop_reason")
                note = "" if reason in ("end_turn", None) else f" stop: {reason}"
                err_console.print(
                    f"[dim]tokens in {usage.get('input_tokens', '?')}, "
                    f"out {usage.get('output_tokens', '?')}{note}[/]",
                    highlight=False,
                )
    except KeyboardInterrupt:
        cancel.set()
        raise typer.Exit(130) from None
    if failed:
        raise typer.Exit(2)


# ---------------------------------------------------------------------- config
def _config_rows(config: dict[str, Any]) -> list[list[Any]]:
    keys = (
        "enabled",
        "provider",
        "model",
        "effective_model",
        "allow_dashboard_writes",
        "max_steps",
        "row_limit",
        "marketplace_url",
        "configured",
    )
    rows: list[list[Any]] = [[k, config.get(k)] for k in keys]
    for key, value in (config.get("settings") or {}).items():
        rows.append([f"settings.{key}", value])
    rows.append(["skills_enabled", ", ".join(config.get("skills_enabled") or []) or "-"])
    for problem in config.get("problems") or []:
        rows.append(["problem", problem])
    return rows


@app.command("config")
def config(
    enable: Annotated[
        bool | None, typer.Option("--enable/--disable", help="Turn the assistant on or off.")
    ] = None,
    provider: Annotated[
        str | None, typer.Option("--provider", help="anthropic, openai or ollama.")
    ] = None,
    model: Annotated[str | None, typer.Option("--model", help="Model id.")] = None,
    base_url: Annotated[
        str | None, typer.Option("--base-url", help="API base URL (OpenAI-compatible, proxies).")
    ] = None,
    api_key_env: Annotated[
        str | None,
        typer.Option(
            "--api-key-env", help="Read the API key from this environment variable (${NAME})."
        ),
    ] = None,
    set_key: Annotated[
        bool, typer.Option("--set-key", help="Prompt for the API key (saved to .env).")
    ] = False,
    dashboard_writes: Annotated[
        bool | None,
        typer.Option(
            "--dashboard-writes/--no-dashboard-writes",
            help="Allow the assistant to create and update dashboards.",
        ),
    ] = None,
    test: Annotated[bool, typer.Option("--test", help="Send a test prompt.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Show or change the assistant settings (`assistant:` in platybus.yml).

    Example: platybus assistant config --enable --provider anthropic --set-key
    """
    project = current_project()
    update: dict[str, Any] = {}
    if enable is not None:
        update["enabled"] = enable
    if provider is not None:
        update["provider"] = provider
    if model is not None:
        update["model"] = model or None
    if dashboard_writes is not None:
        update["allow_dashboard_writes"] = dashboard_writes
    settings: dict[str, Any] | None = None
    if base_url is not None or api_key_env is not None or set_key:
        from platybus.assistant.settings import SECRET_PLACEHOLDER, raw_section

        settings = dict(raw_section(project).get("settings") or {})
        settings = {k: (SECRET_PLACEHOLDER if k == "api_key" else v) for k, v in settings.items()}
        if base_url is not None:
            settings["base_url"] = base_url or None
        if api_key_env is not None:
            settings["api_key"] = f"${{{api_key_env}}}" if api_key_env else ""
        if set_key:
            settings["api_key"] = typer.prompt("API key", hide_input=True)
        update["settings"] = settings

    client = _remote(project)
    result: dict[str, Any]
    if client is not None:
        if update:
            client.request("PUT", "/api/assistant/config", update)
        result = client.request("GET", "/api/assistant/config")
        tested = client.request("POST", "/api/assistant/config:test") if test else None
    else:
        from platybus.assistant import service
        from platybus.assistant.settings import save_config

        if update:
            project = save_config(project, update)
        result = service.config_view(project)
        tested = service.test_config(project) if test else None
    if as_json:
        print_json({**result, "test": tested} if tested else result)
        return
    if update:
        console.print("[green]saved[/] assistant settings")
    render_table(["setting", "value"], _config_rows(result))
    if tested is not None:
        style = "green" if tested["ok"] else "red"
        console.print(f"[{style}]test:[/] {escape(str(tested['message']))}")
        if not tested["ok"]:
            raise typer.Exit(2)


# ---------------------------------------------------------------------- skills
def _skills_list(project: Project) -> list[dict[str, Any]]:
    client = _remote(project)
    if client is not None:
        result: list[dict[str, Any]] = client.request("GET", "/api/skills")
        return result
    from platybus.assistant import service
    from platybus.assistant import skills as skills_service

    return [service.skill_view(s) for s in skills_service.project_skills(project)]


@skills_app.callback(invoke_without_command=True)
def skills(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """List the project's skills (same as `platybus skills list`)."""
    if ctx.invoked_subcommand is None:
        list_skills(as_json=as_json)


@skills_app.command("list")
def list_skills(
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Skills installed in the project (skills/<name>/SKILL.md)."""
    rows = _skills_list(current_project())
    if as_json:
        print_json(rows)
        return
    if not rows:
        console.print("no skills installed (see: platybus skills marketplace)")
        return
    render_table(
        ["name", "title", "version", "source", "state"],
        [
            [
                r["name"],
                r["title"],
                r["version"],
                r["source"],
                r.get("error") or ("enabled" if r["enabled"] else "disabled"),
            ]
            for r in rows
        ],
    )


@skills_app.command("marketplace")
def marketplace(
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
) -> None:
    """Installable skills: bundled with plugins, plus the project's remote index."""
    project = current_project()
    client = _remote(project)
    if client is not None:
        rows: list[dict[str, Any]] = client.request(
            "GET", f"/api/skills/marketplace?project={_q(project.name)}"
        )
    else:
        from platybus.assistant import service

        rows = service.marketplace_view(project)
    if as_json:
        print_json(rows)
        return
    render_table(
        ["name", "title", "source", "version", "installed"],
        [
            [r["name"], r["title"], r["plugin"] or r["source"], r["version"], r["installed"]]
            for r in rows
        ],
    )


def _change(method: str, path: str, body: Any, local: Any) -> None:
    project = current_project()
    client = _remote(project)
    if client is not None:
        client.request(method, path, body)
    else:
        local(project)


@skills_app.command("install")
def install(
    name: Annotated[str, typer.Argument(help="Skill name from the marketplace.")],
) -> None:
    """Copy a marketplace skill into skills/ and enable it."""
    from platybus.assistant import service

    _change("POST", "/api/skills", {"name": name}, lambda p: service.install_skill(p, name))
    console.print(f"[green]installed[/] skills/{escape(name)}/SKILL.md")


@skills_app.command("remove")
def remove(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Delete a skill folder from the project."""
    from platybus.assistant import service

    _change("DELETE", f"/api/skills/{_q(name)}", None, lambda p: service.remove_skill(p, name))
    console.print(f"[green]removed[/] skills/{escape(name)}")


@skills_app.command("enable")
def enable_skill(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Let the assistant load this skill."""
    from platybus.assistant import service

    _change(
        "PATCH",
        f"/api/skills/{_q(name)}",
        {"enabled": True},
        lambda p: service.update_skill(p, name, enabled=True),
    )
    console.print(f"[green]enabled[/] {escape(name)}")


@skills_app.command("disable")
def disable_skill(name: Annotated[str, typer.Argument(help="Skill name.")]) -> None:
    """Hide this skill from the assistant (the file stays)."""
    from platybus.assistant import service

    _change(
        "PATCH",
        f"/api/skills/{_q(name)}",
        {"enabled": False},
        lambda p: service.update_skill(p, name, enabled=False),
    )
    console.print(f"[green]disabled[/] {escape(name)}")


# ---------------------------------------------------------------------- MCP
def mcp(
    project_option: Annotated[
        str | None,
        typer.Option(
            "--project",
            "-P",
            help="Project id (inside a hub) or directory (default: the current project).",
        ),
    ] = None,
) -> None:
    """Serve the project's assistant tools to an MCP client over stdio.

    Configure it in the client as: command `platybus`, args `mcp --project <dir>`.
    With a running server, MCP clients can also use http://<server>/mcp/<project>.
    """
    import anyio

    from platybus.assistant.mcp import serve_stdio
    from platybus.assistant.service import tool_context
    from platybus.cli._output import state
    from platybus.engine import Engine

    if project_option:
        state.project = project_option
    project = current_project()
    if find_server(project) is not None:
        err_console.print(
            "[yellow]note:[/] a Platybus server is running for this project; prefer its "
            f"HTTP endpoint /mcp/{escape(project.name)} (stdio opens the stores here too)",
            highlight=False,
        )
    try:
        with Engine.open(project) as engine:
            anyio.run(serve_stdio, tool_context(project, engine))
    except KeyboardInterrupt:
        raise typer.Exit(0) from None
    except OSError as exc:  # pragma: no cover - broken pipe when the client goes away
        raise fail(str(exc)) from None
