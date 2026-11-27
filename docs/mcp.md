# MCP server

Platybus serves the [assistant's tools](assistant.md#tools) to any
[Model Context Protocol](https://modelcontextprotocol.io) client — Claude Desktop, Claude
Code, Cursor, IDE agents — so they can explore a project's data with the same read-only
guarantees as the built-in assistant. No LLM provider is needed for MCP.

- **Tools:** `list_schemas`, `list_tables`, `describe_table`, `run_sql` (read-only, row
  limit), `list_pipelines`, `list_runs`, `get_run`, `read_server_log`, `list_dashboards`,
  `get_dashboard`, `list_skills`, `load_skill`, and `save_dashboard` only when the project
  sets `assistant.allow_dashboard_writes: true`. Read-only tools carry the `readOnlyHint`
  annotation.
- **Prompts and resources:** every enabled [skill](skills.md) is a prompt (its name) and a
  resource `skill://<name>`.
- Output is masked and size-limited exactly as for the assistant.

## Over HTTP (running server)

Every project has a Streamable HTTP endpoint (stateless, JSON responses):

```
http://127.0.0.1:8765/mcp/<project-id>
```

It sits behind the same protection as the API: without `server.token` it only answers to
localhost and `server.allowed_hosts`; with a token, clients must send
`Authorization: Bearer <token>`. `GET /api/projects/{id}/assistant/mcp` (and the UI,
project → Assistant → MCP) returns the URL and ready-to-paste client snippets.

Cursor (`.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "platybus-demo": { "url": "http://127.0.0.1:8765/mcp/demo" }
  }
}
```

## Over stdio

```bash
platybus mcp --project /path/to/project     # or a project id inside a hub
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "platybus-demo": {
      "command": "platybus",
      "args": ["mcp", "--project", "/path/to/project"]
    }
  }
}
```

The stdio server opens the project's stores in its own process. When a Platybus server is
already running for the project, prefer the HTTP endpoint (the server owns the stores, see
[ADR 0003](adr/0003-cli-routes-through-running-server.md)).
