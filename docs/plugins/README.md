# Plugins

Platybus keeps its core small. Connectors, transform (ELT) engines and dashboard providers
are **plugins**: separate Python packages the core discovers at start-up
([ADR 0004](../adr/0004-plugin-architecture.md)).

| Kind | What it adds | Plugins in this repository |
|---|---|---|
| `connector` | An external system addressed by URL, plus the form the UI shows to add it | [`postgres`](../connectors/postgres.md), [`clickhouse`](../connectors/clickhouse.md), [`spark`](../connectors/spark.md), [`mysql`](../connectors/mysql.md), [`sqlite`](../connectors/sqlite.md), `files` ([S3](../connectors/s3.md), [GCS](../connectors/gs.md), [HTTP](../connectors/https.md), [local](../connectors/file.md)) |
| `transform` | The engine that builds models in pipelines | [`dbt`](dbt.md) (default), `sql` ([SQL + Jinja models](../models.md)) |
| `dashboards` | Where dashboards come from | `native` ([YAML dashboards](../dashboards.md)), `superset` and `redash` ([web views](webview-dashboards.md)) |
| `store` | Additional table stores | `iceberg` ([Iceberg](../stores/iceberg.md)); `postgres` also provides a [PostgreSQL store](../stores/postgres.md) |
| `datasets` | Loadable sample datasets | `samples` (`tpch`, `jaffle_shop`, `web_events`, `taxi_trips`; see [datasets](../datasets.md)) |
| `assistant` | LLM providers of the project [assistant](../assistant.md) (`Plugin.assistants`) and bundled [skills](../skills.md) (`Plugin.skills`) | `assistant` (`anthropic`, `openai`, `ollama`), `skills` |

## Installing

```bash
pip install "platybus[standard]"        # dbt + dashboards + postgres + files + samples + assistant/skills
pip install "platybus[all]"             # everything in this repository
pip install platybus platybus-clickhouse   # or pick individual plugins
platybus plugins                        # what is installed, and what this project uses
```

The Docker image carries every plugin (`--build-arg PLATYBUS_EXTRA=standard` builds a
smaller one).

## Choosing plugins for a project

```yaml
# platybus.yml
plugins:
  transform: dbt                  # or: sql. Empty = dbt when installed
  dashboards: [native, superset]  # order of the tabs in the UI. Empty = all installed
  settings:
    superset:
      url: http://localhost:8088
      username: admin
      password: ${SUPERSET_PASSWORD}
```

- Every installed **connector** plugin is available; nothing to enable.
- Exactly one **transform** plugin is active. `PLATYBUS_TRANSFORM=sql` overrides the
  default when `plugins.transform` is not set.
- Changes made in the web UI (Plugins page) or with `platybus plugins use` are written to
  `plugins.yml` next to `platybus.yml`; it overrides the `plugins:` section. Secrets typed
  in the UI are stored in `.env` and referenced as `${VAR}`.

With `platybus-sqlmodels` installed (for example via `pip install "platybus[sql]"`), select
engines and dashboard providers:

```bash
platybus plugins use --transform sql --dashboards native --dashboards redash
```

## Writing a plugin

A plugin is a package with one entry point that exposes a `platybus.plugins.Plugin`:

```toml
# pyproject.toml
[project]
name = "platybus-kafka"
dependencies = ["platybus"]

[project.entry-points."platybus.plugins"]
kafka = "platybus_kafka:plugin"
```

The entry-point name must equal `Plugin.name`. A plugin that fails to import is listed by
`platybus plugins` with its error and never stops the platform.

### Connector

Implement the `Connector` protocol (`platybus.connectors.base`; `BaseConnector` and the
helpers in `platybus.connectors.common` / `database` / `files` cover most of it) and
describe the form:

```python
from platybus.plugins import ConnectorSpec, FormField, Plugin

plugin = Plugin(
    name="kafka",
    kind="connector",
    title="Kafka",
    connectors=(
        ConnectorSpec(
            cls=KafkaConnector,
            key="kafka",  # id used by the UI and POST /api/connections
            title="Apache Kafka",
            fields=(
                FormField("host", "Broker", "host", required=True),
                FormField("port", "Port", "port", kind="number", default="9092"),
                FormField("password", "Password", "password", kind="password", secret=True),
                FormField("group", "Consumer group", "query:group"),
            ),
        ),
    ),
)
```

`FormField.part` says where the value goes in the URL: `host`, `port`, `username`,
`password`, `path`, `query:<param>`, or `url` (the whole URL). Pass `build_url=` for forms
the generic builder cannot express. Fields marked `secret` never reach `connections.yml`.

Two strategies: *attach* (DuckDB reads the system natively; implement `attach` and
`source_sql`) or *read* (a Python client streams Arrow batches; implement `read`).
Connectors never open their own DuckDB connection — the engine passes one in.

### Transform engine

Implement `TransformEngine.load(project, variables) -> TransformProject`
(`platybus.plugins.transform`): list and select models, return a plan of steps for a run,
resolve model references for pipeline checks. The pipeline runner keeps owning seeds,
extracts, watermarks, generic checks and run history. `plugins/platybus-sqlmodels` is the
smallest complete example.

### Dashboard provider

Return a `DashboardProvider` (`platybus.plugins.dashboards`) from `Plugin.dashboards`:

- `mode = "webview"` — list `DashboardEntry` items with a `url`; the UI embeds them in a
  frame. Subclass `platybus.plugins.webview.WebviewProvider` and implement `fetch()`.
- `mode = "native"` — dashboards rendered by the Platybus UI; such a plugin also
  contributes its API with `Plugin.routers`.

### Other extension points

| `Plugin` field | Purpose |
|---|---|
| `stores` | `StoreSpec` definitions for additional lakehouse formats or warehouses |
| `datasets` | `DatasetSpec` definitions for sample datasets |
| `sandbox` | `SandboxService` containers emulating the plugin's systems; `settings_sandbox` supplies connection presets |
| `settings_model` | Pydantic model of `plugins.settings.<name>`; the UI renders a form from its JSON Schema |
| `routers` | Extra FastAPI routers, imported only when the server starts |
| `schemas` | Spec models exported by `platybus dev schema` |
| `template` | Files added to new projects by `platybus init` when the plugin is the default of its kind |
| `assistants` | `AssistantProviderSpec`s: an LLM provider (`key`, `factory`, `settings_model`, suggested `models`, `default_model`, `requires_key`, `key_env`). The factory gets validated settings and the resolved API key and returns an object with `stream(ModelRequest)` (yields `TextDelta`, `ToolCall`, then one `TurnEnd`) and `close()` — see `platybus.assistant.base` and [ADR 0006](../adr/0006-assistant-skills-mcp.md) |
| `skills` | `(package, folder)`: a resource directory with one folder per skill (`<name>/SKILL.md`), offered in the [skills marketplace](../skills.md) |

For tests, `platybus.plugins.register_plugin(plugin)` registers a plugin object without
packaging it.
