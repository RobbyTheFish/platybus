# platybus-assistant

LLM providers for the Platybus project assistant: the Anthropic Messages API, any
OpenAI-compatible Chat Completions API (OpenAI, OpenRouter, vLLM, LM Studio, gateways) and
a preset for a local Ollama.

A plugin for [Platybus](https://github.com/RobbyTheFish/platybus), a compact data platform:
a hub of projects with pluggable stores (DuckLake, Iceberg, PostgreSQL), a DuckDB engine,
ETL, dbt and dashboards.

```bash
pip install platybus platybus-assistant platybus-skills
```

Platybus discovers the plugin through the `platybus.plugins` entry point. Pick a provider
in the UI (project settings → Assistant) or in `platybus.yml`:

```yaml
assistant:
  enabled: true
  provider: anthropic          # or: openai, ollama
  model: claude-sonnet-5-5
  settings:
    api_key: ${ANTHROPIC_API_KEY}
```

API keys are secrets: keep them in `.env` or the environment, never in YAML. Documentation:
<https://robbythefish.github.io/platybus/assistant/>.

License: MIT.
