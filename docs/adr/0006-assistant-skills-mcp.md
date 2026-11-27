# 0006. Project assistant: provider plugins, read-only tools, skills and MCP

- Status: accepted
- Date: 2026-11-28

## Context

Users want to ask questions about a project ("what was revenue last week", "why did the
nightly pipeline fail") and to get dashboards drafted for them, from the UI, the CLI and
their own AI clients (Claude Desktop, Cursor, IDE agents). This needs:

- access to several LLM APIs (Anthropic, OpenAI and every OpenAI-compatible server,
  local models) without tying the core to any vendor SDK;
- tools that can read the project's data and operations safely, even when the model is
  steered by prompt injection hidden in table rows, logs or skill text;
- reusable instructions ("skills") that teams can share without shipping code;
- the same tools for external agents through the Model Context Protocol.

## Decision

- **Providers are plugins.** `Plugin.assistants` holds `AssistantProviderSpec`s (kind
  `assistant`); the core defines a small streaming protocol (`AssistantProvider.stream`
  yields text deltas, tool calls and a final event over a provider-neutral history). The
  `platybus-assistant` plugin implements `anthropic` (Messages API, official SDK),
  `openai` (Chat Completions, official SDK, any `base_url`) and an `ollama` preset.
  Raw provider responses are stored next to each round so a provider can replay its own
  turns unchanged (thinking signatures) and rebuild others' from neutral blocks.
- **The agent loop, tools, conversations and skills live in the core**
  (`platybus.assistant`). Tools are thin wrappers over existing services (engine
  introspection, run history, dashboards files). All DuckDB access goes through `engine`.
- **Read-only by construction, defence in depth.** `run_sql` accepts one statement whose
  DuckDB statement type is `SELECT` or `EXPLAIN` (not `EXPLAIN ANALYZE`); a token scan
  (sqlglot, DuckDB dialect) also refuses functions with side effects or that read local
  files, settings, environment or secrets. Rows are capped (`assistant.row_limit`), tool
  output is masked (known secret values, URL credentials) and size-limited, and the
  system prompt states that tool output is untrusted data. The only write is
  `save_dashboard`, off unless `assistant.allow_dashboard_writes` is set, and validated
  against the native dashboard schema.
- **Configuration is code.** `assistant:` in `platybus.yml` (Pydantic model, JSON
  Schema); the UI edits that section in place and writes typed API keys to `.env`
  (referenced as `${VAR:-}`), never to YAML. Conversations are JSON files in
  `.platybus/assistant/`.
- **Skills are text only.** A skill is `skills/<name>/SKILL.md` (YAML front matter +
  Markdown). The model sees names and descriptions and loads a body with `load_skill`
  (progressive disclosure). The marketplace lists skills bundled by plugins
  (`Plugin.skills`, shipped in `platybus-skills`) and an optional remote JSON index,
  fetched over HTTPS with a timeout and size limits and validated before anything is
  written.
- **MCP in the core.** The official `mcp` SDK serves the same tools (plus skills as
  prompts and resources) over stdio (`platybus mcp`) and Streamable HTTP at
  `/mcp/{project_id}` (stateless, JSON responses) behind the API's Host check / bearer
  token. `mcp` (and `httpx`) become core dependencies: the MCP server works without any
  LLM provider installed.
- `platybus[standard]` includes `platybus-assistant` and `platybus-skills`: the assistant
  is off until a provider and key are configured, and projects created by `platybus init`
  should be able to turn it on without another install.

## Alternatives considered

- **One vendor SDK in the core** — simplest, but ties every installation to one vendor and
  its dependencies; providers as plugins follow ADR 0004.
- **A framework (LangChain, LiteLLM)** — broad provider coverage, but a large dependency
  surface and its own abstractions over tool calling and streaming; the protocol we need
  is ~20 lines.
- **Read-only DuckDB connection or a separate read-only database** — DuckDB attaches the
  lake catalogs once per database instance and the engine shares it; a second instance
  would double memory and catalog connections. Statement-type checks plus the function
  scan keep one engine.
- **Executable skills / plugins written by the model** — powerful, but arbitrary code
  execution from shared files is exactly what MVP avoids (ARCHITECTURE.md, Security).
- **MCP as a plugin** — would make the CLI command and the endpoint conditional; the SDK
  is small compared to the rest of the stack.

## Consequences

- Any OpenAI-compatible server works through `base_url`; providers with other APIs are a
  new plugin, not a core change.
- The SQL guard is a deny list on top of DuckDB's own parser: new DuckDB table functions
  with side effects must be added to it. Masking only knows secrets the project knows
  (connections, `.env` names that look secret, the server token, the provider key).
- Conversations replay the full history to the model; long conversations cost more and
  will need compaction or summarization later.
- `platybus mcp` over stdio opens the stores in its own process; with a running server,
  clients should prefer the HTTP endpoint (ADR 0003).
