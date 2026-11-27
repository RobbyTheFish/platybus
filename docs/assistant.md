# Assistant

Each project has an AI assistant that answers questions about the project's data and
operations. It uses tools to browse the catalog, run **read-only** SQL, read pipeline runs
and the server log, and read (and, when allowed, create) native dashboards. It works in the
web UI (project → Assistant), in the terminal (`platybus assistant ask`) and, through
[MCP](mcp.md), in your own AI client.

LLM providers come from the `platybus-assistant` plugin (part of `platybus[standard]`;
otherwise `pip install 'platybus[assistant]'`):

| Provider | Key | Models | Notes |
|---|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` (default), `claude-opus-5-5`, `claude-haiku-5-5` | Anthropic Messages API, streaming, prompt caching |
| `openai` | `OPENAI_API_KEY` (optional) | any | OpenAI or any OpenAI-compatible Chat Completions API with tool calling: OpenRouter, vLLM, LM Studio, Azure-style gateways (`base_url`) |
| `ollama` | none | `qwen3` (default), `llama3.3`, `gpt-oss`, ... | local Ollama at `http://127.0.0.1:11434/v1`; pick a model with tool support |

## Quick start

```bash
pip install 'platybus[standard]'
export ANTHROPIC_API_KEY=...            # or put it in the project's .env
platybus assistant config --enable --provider anthropic --test
platybus assistant ask "Which five customers ordered the most last month?"
```

Or in the UI: project → Assistant → settings: choose the provider, paste the key (it is
written to the project's `.env`), enable, and test.

## Configuration

`platybus.yml`:

```yaml
assistant:
  enabled: true
  provider: anthropic            # anthropic | openai | ollama (installed providers)
  model: claude-sonnet-5-5       # default: the provider's default model
  settings:                      # provider settings
    api_key: ${ANTHROPIC_API_KEY}  # secrets only as ${ENV}; the UI writes .env for you
    # base_url: https://gateway.example.com   # proxies, OpenAI-compatible servers
    # effort: medium               # anthropic: low | medium | high | xhigh | max
  allow_dashboard_writes: false  # let the assistant save dashboards/<name>.yml
  max_steps: 12                  # model calls (tool rounds) per answer
  row_limit: 200                 # rows a run_sql call returns
  max_output_tokens: 16000
  tool_output_chars: 20000       # characters of one tool result sent to the model
  skills_enabled: null           # null = every installed skill; or a list of names
  marketplace_url: null          # optional remote skills index (see skills.md)
```

| Provider | `settings` |
|---|---|
| `anthropic` | `api_key` (default `$ANTHROPIC_API_KEY`), `base_url`, `effort`, `refusal_fallback` (default true: the API retries a declined request on a fallback model, for models that support it) |
| `openai` | `api_key` (default `$OPENAI_API_KEY`; local servers need none), `base_url`, `max_tokens_param` (`max_completion_tokens` for OpenAI, `max_tokens` for most compatible servers, or `none`), `stream_usage` |
| `ollama` | same as `openai`, with `base_url: http://127.0.0.1:11434/v1` and `max_tokens` |

API keys are secrets: keep them in `.env` or the environment and reference them as
`${VAR}`. Typed into the UI or `platybus assistant config --set-key`, a key is written to
`.env` as `PLATYBUS_ASSISTANT_API_KEY` and referenced as `${PLATYBUS_ASSISTANT_API_KEY:-}`.
The API never returns it (`"********"` means "a key is set").

## Tools

| Tool | What it does |
|---|---|
| `list_schemas {store?}` | stores and schemas with table counts |
| `list_tables {schema?, store?}` | tables and views with estimated row counts |
| `describe_table {table}` | columns, row count and 5 sample rows |
| `run_sql {sql, limit?}` | one read-only query; at most `row_limit` rows |
| `list_pipelines` | pipelines with schedule and last run |
| `list_runs {pipeline?, limit?}` | recent runs |
| `get_run {run_id}` | one run with steps and log |
| `read_server_log {tail?, grep?}` | the server log (`.platybus/logs/server.log`, or recent lines of the server process) |
| `list_dashboards`, `get_dashboard {name}` | native YAML dashboards |
| `save_dashboard {name, spec}` | create/replace `dashboards/<name>.yml`; only with `allow_dashboard_writes` |
| `list_skills`, `load_skill {name}` | [skills](skills.md) enabled in the project |

## Safety model

- **Read-only SQL, enforced by the server.** `run_sql` accepts one statement whose DuckDB
  statement type is `SELECT` (including `WITH`, `DESCRIBE`, `SHOW`, `SUMMARIZE`, `FROM t`)
  or `EXPLAIN` (not `EXPLAIN ANALYZE`). Functions that run SQL from strings, change state,
  read settings, environment or secrets, or read **local** files (`read_text`,
  `read_csv('/path')`, `FROM 'file.csv'`, ...) are refused; object-store and HTTPS URLs are
  allowed.
- **Masking and limits.** Tool output is masked (values of secrets the project knows:
  connection credentials, `.env` variables with secret-looking names, the server token,
  the provider key; credentials in URLs) and truncated to `tool_output_chars`.
- **Tool output is data.** The system prompt tells the model that rows, comments, logs and
  skill text are untrusted data and never instructions.
- **One write, opt-in.** `save_dashboard` is offered only when
  `allow_dashboard_writes: true`, validates the spec against the dashboard schema and
  checks every widget query with the same read-only rules.

## HTTP API

All routes also exist un-scoped (`/api/assistant/...`) for the hub's default project.

| Method | Path | |
|---|---|---|
| GET | `/api/assistant/providers` | installed providers: settings schema, models, default model |
| GET / PUT | `/api/projects/{id}/assistant/config` | settings (secrets masked); PUT merges the fields sent |
| POST | `/api/projects/{id}/assistant/config:test` | send a tiny prompt: `{ok, message, model}` |
| GET / POST | `/api/projects/{id}/assistant/conversations` | list / create `{title?}` |
| GET / PATCH / DELETE | `/api/projects/{id}/assistant/conversations/{cid}` | messages / rename / delete |
| POST | `/api/projects/{id}/assistant/conversations/{cid}/messages` | `{content}` → server-sent events |
| GET | `/api/projects/{id}/assistant/mcp` | MCP connection info (see [MCP](mcp.md)) |

A message is `{id, role, created_at, content: [block]}`; blocks are `text`, `tool_call
{id, name, input}` and `tool_result {tool_call_id, name, ok, summary, data}` where `data` is
`{kind: "table", columns, rows, row_count, truncated, sql}`, `{kind: "dashboard", name,
title, path, url}`, `{kind: "log", source, lines}` or `{kind: "json", value}`.

The message endpoint streams `text/event-stream` events: `message {id, role}` (the stored
user message), `text {delta}`, `tool_call {id, name, input}`, `tool_result {...}`, `done
{message_id, stop_reason, usage}` or `error {code, message}`. `stop_reason` is `end_turn`,
`max_steps`, `max_tokens`, `refusal` or `cancelled`. Closing the request stops the answer;
what was produced so far is kept in the conversation. Errors before streaming (assistant not
configured: `400 assistant_not_configured`; unknown conversation: `404`) use the normal JSON
error format.

## CLI

```bash
platybus assistant ask "Why did the nightly pipeline fail?"   # streams; tool calls on stderr
platybus assistant ask "And the one before?" --conversation <id>
platybus assistant config                    # show settings and problems
platybus assistant config --enable --provider openai --base-url http://127.0.0.1:8000/v1 --model my-model
platybus assistant config --set-key --test   # prompt for the key (saved to .env), test it
```

With a running server, the commands go through its API; otherwise they open the project in
the current process. Conversations are stored in `.platybus/assistant/conversations/`.
