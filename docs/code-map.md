# Code map

A map of the Platybus repository: what lives where and what it does, as of `v0.1.1`.
Topic references: [CLI](cli.md), [pipelines](pipelines.md), [models](models.md),
[dashboards](dashboards.md), [deployment](deployment.md), [hub](hub.md),
[stores](stores/README.md), [sandbox](sandbox.md), [datasets](datasets.md), [UI](ui.md),
[assistant](assistant.md), [connectors](connectors/README.md), [plugins](plugins/README.md).
Architecture rules: [ARCHITECTURE.md](ARCHITECTURE.md); decisions: [ADRs](adr/README.md).

## 1. What it is

Platybus is a compact data platform: a small core and one CLI that run a real lakehouse.
Everything not everyone needs is a **plugin** — a separate Python package installed on
demand ([ADR 0004](adr/0004-plugin-architecture.md)).

| Layer | What it does | Where |
|---|---|---|
| Hub | Many projects on one server; "Create project" with a store, transform engine, sources and data; project API under `/api/projects/{id}/…` ([ADR 0005](adr/0005-hub-projects-stores.md)) | core |
| Storage | Object storage for lake data: a local folder or S3 | core |
| Stores | Where tables live (`stores.yml`): DuckLake and DuckDB built in, Apache Iceberg and PostgreSQL as plugins; several stores per project, queries across them | core + plugins |
| Sandbox | Local S3, Postgres, ClickHouse, Spark and Iceberg REST containers with one command; Superset and Redash on demand | core + plugins |
| Datasets | `tpch`, `jaffle_shop`, `web_events`, `taxi_trips`, loadable into any store | plugin `samples` |
| Pipelines | Seeds, extracts from sources, incremental watermarks, data quality checks, schedules, run history | core |
| API and UI | HTTP API (FastAPI) and web console (React) | core |
| Assistant | LLM chat with read-only data tools, skills and an MCP server ([ADR 0006](adr/0006-assistant-skills-mcp.md)) | core + plugins |
| Deployment | `platybus up` (Docker) or `platybus up --lite` (no Docker) | core |
| Connectors | External systems by URL: Postgres, ClickHouse, Spark, MySQL, SQLite, S3/GCS/HTTP/files | plugins |
| Transform | Model builds: **dbt** (default) or a lightweight SQL + Jinja engine | plugins |
| Dashboards | Native YAML dashboards, or Superset and Redash embedded | plugins |

Everything is code: connections, pipelines, models, dashboards, skills and the plugin
choice are YAML/SQL/Markdown files in the user's project, kept in git.

## 2. Running it

```bash
pip install "platybus[standard]"        # or, in a checkout: uv sync --all-packages --all-extras
                                        # and build the UI: cd web && npm ci && npm run build

platybus init demo --example jaffle-shop && cd demo
platybus up --lite -d                   # background server, http://127.0.0.1:8765
platybus run jaffle                     # seeds → models (dbt) → checks
platybus sql "select * from marts.orders_daily order by day desc limit 7"
platybus plugins                        # installed and active plugins
platybus open                           # open the UI
platybus down
```

Full mode (Docker): `platybus up` runs SeaweedFS, Postgres and the Platybus image
(`--build` builds it from a checkout). The core alone, without plugins, has storage, the
catalog, SQL and pipelines without models.

## 3. Two modes

| | lite (`platybus up --lite`) | full (`platybus up`) |
|---|---|---|
| Storage | folder `.platybus/data` | SeaweedFS container, bucket `platybus` |
| Catalog | SQLite `.platybus/catalog.sqlite` (WAL) | Postgres 16 container |
| Processes | one: API + scheduler + UI | `platybus` container + infrastructure |
| Secrets | none needed | generated into `.platybus/full.env`; `compose.yml` holds references only |
| For | laptop, demos, tests, CI | a single VM, production-like |

The API and behaviour are the same. Storage and catalog addresses: the
`PLATYBUS_STORAGE_URL` / `PLATYBUS_CATALOG_URL` environment variables → `platybus.yml` →
built-in lite defaults.

**How the CLI finds the server** ([ADR 0003](adr/0003-cli-routes-through-running-server.md)):
`platybus up` writes `.platybus/server.json`. `sql`, `run`, `runs`, `pipelines`, `compile`
and `connect test` first probe `GET /api/health`; if the project's server is alive they go
through its HTTP API, otherwise they open the lake in-process (`--local` forces that).

## 4. Repository layout

```
platybus/
├── src/platybus/            # core (~20k lines of Python)
├── plugins/                 # one uv workspace package per plugin (~10k lines)
│   ├── platybus-dbt/            # transform: dbt (default)
│   ├── platybus-sqlmodels/      # transform: SQL + Jinja models
│   ├── platybus-dashboards/     # dashboards: native YAML dashboards
│   ├── platybus-superset/       # dashboards: Superset, embedded
│   ├── platybus-redash/         # dashboards: Redash, embedded
│   ├── platybus-postgres/       # connector + warehouse store
│   ├── platybus-iceberg/        # Iceberg store + Iceberg REST sandbox service
│   ├── platybus-clickhouse/     # connector + sandbox service
│   ├── platybus-spark/          # connector (Spark Connect) + sandbox service
│   ├── platybus-mysql/          # connector
│   ├── platybus-sqlite/         # connector
│   ├── platybus-files/          # connector: S3, GCS, HTTP(S), local files
│   ├── platybus-samples/        # sample datasets
│   ├── platybus-assistant/      # assistant providers: Anthropic, OpenAI-compatible, Ollama
│   └── platybus-skills/         # bundled assistant skills
├── web/                     # React console (~19k lines of TS/TSX), Playwright e2e in web/e2e/
├── tests/                   # core unit, integration and e2e tests (mirror src/platybus)
├── examples/jaffle-shop/    # demo project, copied by `init --example jaffle-shop`
├── docker/Dockerfile        # image: web build → core + plugins → slim runtime
├── scripts/                 # benchmark, dist checks, demo data generator, mkdocs hooks
├── docs/                    # documentation site (mkdocs), ADRs, plan
├── .github/                 # workflows (see docs/releasing.md) and Dependabot
├── pyproject.toml, uv.lock  # core, plugin extras, ruff / mypy / pytest settings
└── README.md, CHANGELOG.md, LICENSE (MIT)
```

Plugins share the same package shape: `pyproject.toml` with an entry point in the
`platybus.plugins` group and code in `src/platybus_<name>/`; plugin-specific test suites live
in `tests/` where present.

## 5. Core `src/platybus/` by module

Dependency direction: `config` → `storage` → `catalog` / `stores` → `connectors` → `engine`
→ `plugins` → `etl` → `scheduler` → `assistant` → `server` / `cli`. `cli` and `server` are
thin adapters without business logic. The core never imports a plugin package; plugins
import the core.

### 5.1 Top-level modules

| File | Purpose |
|---|---|
| `errors.py` | `PlatybusError` hierarchy: each error has a code, an HTTP status and a CLI exit code |
| `log.py` | structlog setup: console or JSON (`PLATYBUS_LOG_FORMAT=json`), level from `PLATYBUS_LOG_LEVEL` |
| `sqlutil.py` | SQL quoting: `quote_ident`, `quote_qualified`, `quote_literal`, `split_qualified` |
| `scaffold.py` | Project creation for `platybus init`: the core template plus the default transform engine's files (e.g. `dbt_project.yml`), or a bundled example |
| `client.py` | One client for the CLI: `LocalClient` (in-process engine) and `RemoteClient` (the server's HTTP API) |
| `projectfiles.py` | Browse and edit project code (YAML, SQL, CSV) for the UI's file editor; only conventional folders and config files are exposed |
| `datasets.py` | Sample dataset contract (`DatasetSpec`, options as Pydantic models) and loading through the store-aware `create_table_as` |

### 5.2 `config/` — configuration

| File | Purpose |
|---|---|
| `project.py` | `platybus.yml` model: `name`, `server` (host, port, token, allowed_hosts), `storage.url`, `catalog.url`/`name`, `engine`, `scheduler`, `plugins` (transform, dashboards, settings), `assistant`, `vars` |
| `connections.py` | `connections.yml` model: name → URL or `{url, description}`; `${ENV}` references are expanded only when used |
| `pipelines.py` | Pipeline spec: seeds, extract, transform, checks, schedule |
| `env.py` | `${VAR}`, `${VAR:-default}`, `$${VAR}` substitution; reading and writing `.env`; URL substitution with encoded user, password and query |
| `secrets.py` | `mask()` hides passwords and tokens in URLs, DSNs and error texts; `redact()` removes known values |
| `loader.py` | Finds `platybus.yml`, loads the project, merges `plugins.yml`, readable YAML and validation errors |
| `runtime.py` | Resolves the mode and the storage and catalog addresses |
| `schema.py` | JSON Schema export (`platybus`, `connections`, `pipeline` plus plugin models) |

Defaults: port `8765`, host `127.0.0.1`, a pool of 4 connections, 60 s query timeout,
10,000-row limit, scheduler on, UTC, catalog name `lake`.

### 5.3 `storage/` — object storage

The `ObjectStore` protocol (`put`, `get`, `exists`, `delete`, `list`, `ensure`, `location`)
with `LocalStore` (a folder) and `S3Store` (through `obstore`). DuckLake Parquet files live
under `lake/`; extracts are staged in connection-local DuckDB temporary tables rather than a
store-root staging directory.

### 5.4 `catalog/` — DuckLake catalog and metadata

- `base.py` — `TableFormat` protocol and the `Snapshot` type.
- `ducklake.py` — `DuckLakeFormat`: DuckDB extensions, S3 access, attaching the catalog
  (SQLite or Postgres) with `DATA_PATH` in storage. Inlining of small inserts is off, so
  data always lands as Parquet. Creates the `raw`, `staging`, `marts`, `platybus_meta`
  schemas.
- `meta.py` — internal tables `platybus_meta.runs` and `platybus_meta.watermarks`.

### 5.5 `stores/` — where tables live

- `base.py` — store contract: `StoreBackend`, `BaseStore.attach_sql()`, `StoreCapabilities`
  (views, atomic replace, MERGE, snapshots), `StoreSpec`, sandbox presets.
- `builtin.py` — built-in `ducklake` (lakehouse) and `duckdb` (local warehouse file).
- `registry.py` — store types from the core and plugins; builds a project's backends.
- `manage.py` — lists, adds, tests and removes stores in `stores.yml`; form secrets go to
  `.env`. Internal tables live in the primary DuckLake, or in a private `platybus_system`
  store when the primary store is something else.

### 5.6 `connectors/` — connection contract

No connectors live in the core; this is what connector plugins build on:

- `base.py` — the `Connector` contract (`test`, `attach`, `source_sql`, `read`,
  `list_objects`), `ParsedUrl`, `ReadRequest`, `CursorFilter`, `ConnectionCheck`,
  `ConnectorDependencyError`.
- `registry.py` — URL scheme → class registry, filled by plugins.
- `common.py`, `database.py`, `files.py` — shared building blocks for database and file
  connectors.
- `refs.py` — finds which connections a SQL statement mentions (for lazy attaching).
- `manage.py` — `connections.yml` management: line-level add and remove that keeps
  comments, listing, health checks, browsing objects; re-attaches a changed URL at once.

### 5.7 `engine/` — DuckDB engine

- `core.py` — `Engine`: one DuckDB instance, a connection pool, per-query timeout, row limit
  and cancel by `query_id`; read-only mode (only `SELECT`, checked by DuckDB's own parser);
  lazy attaching of sources mentioned in SQL; every store attached as a catalog.
- `result.py`, `serialize.py` — results as Arrow tables; JSON, CSV and Parquet output.
- `introspect.py` — catalog overview: schemas, tables and views, columns.

### 5.8 `plugins/` — plugin system

| File | Purpose |
|---|---|
| `base.py` | `Plugin` (what a plugin contributes, plus an optional `release` hook), `ConnectorSpec` and `FormField` (connection forms for the UI) |
| `transform.py` | Transform engine contract: `TransformEngine`, `TransformProject` (listing and selecting models, the run step plan), `ModelInfo`; `NoTransform` fallback |
| `dashboards.py` | Dashboard provider contract: `DashboardProvider` (`native` or `webview`), `DashboardEntry` |
| `webview.py` | Shared base for webview providers: settings, cached listing, tool API calls |
| `registry.py` | Plugin discovery through entry points, active engine and provider selection; a broken plugin does not take the platform down |
| `forms.py` | Builds a connection URL from form values |
| `manage.py` | Plugin listing with state, saving the selection and settings to `plugins.yml`, moving secrets to `.env`, creating a connection from a form |

Plugin selection: the `plugins:` section of `platybus.yml`; changes from the UI and
`platybus plugins use` go to `plugins.yml`, which overrides it. Transform engine: the YAML
value → `PLATYBUS_TRANSFORM` → dbt if installed → otherwise whichever is installed.

### 5.9 `etl/` — pipelines

Run order: **seeds → extracts → models (plugin) → checks**.

| File | Purpose |
|---|---|
| `specs.py` | Finds and loads `pipelines/*.yml` |
| `seeds.py` | CSV files in `seeds/` → `raw.<name>` tables |
| `extract.py` | Loads from connectors into store tables in one of four modes, with retries; casts types the target store cannot hold |
| `watermarks.py` | Incremental watermarks in `platybus_meta.watermarks`, committed right after each extract |
| `checks.py` | Quality checks: `not_null`, `unique`, `accepted_values`, custom SQL; severity `error` or `warn` |
| `runner.py` | Runs a pipeline: core steps plus the engine's step plan, per-step stats, one run per pipeline at a time |
| `history.py` | Run history in `platybus_meta.runs` and the state of active runs |
| `service.py` | Pipeline, run and model views for the API and CLI |

Load modes (`mode`): `full` — the table is rebuilt; `append` — rows are added;
`incremental` — rows with `cursor` above the saved watermark, upserted when `key` is set;
`merge` — `MERGE INTO` by key (DELETE + INSERT in one transaction where a store lacks MERGE).

### 5.10 `hub/`, `sandbox/`

- **`hub/`** — `core.py`: the `Hub` (a directory with `hub.yml`, projects in `projects/`,
  externally registered projects, single-project mode), project create and remove, project
  metadata (title, description, labels). `service.py`: project summaries and "Create
  project" end to end (store, engine, sources, dataset) with rollback on failure.
- **`sandbox/`** — `base.py` (`SandboxService`), `builtin.py` (S3 and Postgres),
  `registry.py` (built-in + plugin services), `runner.py` (renders one docker compose
  project: ports on 127.0.0.1 only, health checks, init containers), `manager.py`
  (non-blocking start for the API, status, logs). State: `~/.platybus/sandbox`
  (`PLATYBUS_SANDBOX_DIR`). Every project gets its own DuckLake (catalog schema and S3
  prefix) and Postgres warehouse database.

### 5.11 `assistant/` — AI assistant, skills, MCP

| File | Purpose |
|---|---|
| `base.py` | Provider contract: `AssistantProviderSpec` contributed by plugins, streaming events |
| `providers.py` | Installed providers and the one configured for a project |
| `settings.py` | Reads and writes the `assistant:` section of `platybus.yml` in place; keys go to `.env` |
| `tools.py` | Tools: catalog browsing, read-only SQL, run and server logs, pipelines, dashboards (writes only with `allow_dashboard_writes`), skills |
| `sqlguard.py` | Read-only SQL: one `SELECT` or `EXPLAIN` (not `EXPLAIN ANALYZE`), classified by DuckDB's parser and checked for side effects/local reads |
| `redaction.py` | Secret values removed from everything the model sees or returns |
| `agent.py` | The agent loop: model call → tool calls → results → model call, streamed as SSE events |
| `prompt.py` | The system prompt |
| `conversations.py` | Conversations as JSON files in `.platybus/assistant/` |
| `skills.py` | Project skills (`skills/<name>/SKILL.md`) and the marketplace (bundled, local or remote index) |
| `mcp.py` | MCP server with the same tools, plus skills as prompts and resources (stdio and Streamable HTTP) |
| `service.py` | The service used by the HTTP API, the CLI and the MCP server |

### 5.12 `scheduler/`, `server/`, `deploy/`, `cli/`

- **`scheduler/service.py`** — cron schedules (APScheduler) and a worker pool for runs
  started through the API; runs left hanging by a crash are marked failed.
- **`server/`** — FastAPI: `app.py` (one error format, Bearer token, `Host` check, serving
  the UI, mounting plugin routers and the MCP endpoint), `context.py` (per-project context,
  plugin release on close), `providers.py`, `routers/`, `schemas/`.
- **`deploy/`** — `state.py` (`server.json`, health probe), `lite.py` (background server
  process), `full.py` (docker compose: `seaweedfs`, `seaweedfs-init`, `postgres`, `platybus`;
  credentials, readiness wait, status, logs).
- **`cli/`** — commands, see section 8.
- **`templates/default/`** — the project template for `platybus init`.

## 6. Plugins `plugins/`

### 6.1 Connectors

| Plugin | URL schemes | How it works |
|---|---|---|
| `postgres` | `postgres://`, `postgresql://` | DuckDB attaches the database read-only under the connection name; queries and incremental filters run at the source. In `platybus sql` tables are `<connection>.<schema>.<table>` |
| `clickhouse` | `clickhouse://`, `clickhouses://` | `clickhouse-connect` over HTTP, streamed as Arrow. A source for extracts; not a catalog in `platybus sql` |
| `spark` | `sc://` | Spark Connect (`pyspark-client`, no JVM): the query runs in Spark, results stream back as Arrow batches, the cursor is a bound parameter. A source for extracts; not a catalog in `platybus sql`. See [connectors/spark.md](connectors/spark.md) |
| `mysql` | `mysql://`, `mariadb://` | Like Postgres, through the DuckDB extension |
| `sqlite` | `sqlite:///path` | A local SQLite file, column types kept |
| `files` | `s3://`, `gs://`, `gcs://`, `http(s)://`, `file://` | CSV, Parquet and JSON from object stores, URLs and disk |

Each connector describes its form fields (`FormField`); the UI builds the add dialog from
them.

### 6.2 Transform engines

| Plugin | What it does |
|---|---|
| `dbt` (default) | The project root is a dbt project. `platybus run` runs one `dbt build` for the selected models in a persistent worker process; each pipeline step waits for its model. dbt tests become check steps. The profile is generated in `.platybus/dbt/` and contains no connection details; attach statements reach the worker in memory. See [plugins/dbt.md](plugins/dbt.md) |
| `sql` | Models in `models/<schema>/<name>.sql` with `ref()`, `source()`, `config()`, `var()`, `is_incremental()`; `view`, `table` and `incremental` materializations; no extra dependencies, instant start. See [models.md](models.md) |

The same model files work with both engines; switch with
`platybus plugins use --transform sql` or on the Plugins page.

### 6.3 Dashboard providers

| Plugin | Mode | What it does |
|---|---|---|
| `native` (`platybus-dashboards`) | native | Dashboards from `dashboards/*.yml`: parameters, results cached by snapshot, `/api/dashboards`. Widgets: `kpi`, `line`, `bar`, `area`, `pie`, `table`, `markdown` |
| `superset` | webview | Dashboards listed from the Superset API (with credentials) or configured by hand; shown in a frame |
| `redash` | webview | Listed from the Redash API by key; only published dashboards can be embedded |

Webview settings: `plugins.settings.<name>` (at least `url`) or the Plugins page form. What
to allow on the Superset and Redash side: [plugins/webview-dashboards.md](plugins/webview-dashboards.md).

### 6.4 Stores

| Type | Kind | Capabilities | Engines |
|---|---|---|---|
| `ducklake` (core) | lakehouse | everything, including snapshots | `sql`, `dbt` |
| `duckdb` (core) | warehouse | everything but snapshots; one writer process | `sql` |
| `iceberg` (plugin) | lakehouse, REST catalog | no views; atomic rebuilds in one catalog commit (pyiceberg), MERGE and snapshots | `sql`, `dbt` |
| `postgres` (plugin) | warehouse | no views or snapshots | `sql`, `dbt` |

More: [stores/README.md](stores/README.md), [stores/iceberg.md](stores/iceberg.md),
[stores/postgres.md](stores/postgres.md).

### 6.5 Sandbox services and datasets

| Service | Port on 127.0.0.1 | From |
|---|---|---|
| `s3` (SeaweedFS) | 18333 | core |
| `postgres` (`warehouse` and `shop` databases with data) | 15432 | core |
| `clickhouse` (`events` table) | 18123 | plugin `clickhouse` |
| `spark` (Spark Connect, `demo.orders`) | 18002 | plugin `spark` |
| `superset` (on demand) | 18088 | plugin `superset` |
| `redash` + `redash-redis` (on demand) | 18500 | plugin `redash` |
| `iceberg` (REST catalog) | 18181 | plugin `iceberg` |

Datasets of the `samples` plugin: `tpch` (scale 0.01 / 0.1 / 1), `jaffle_shop`,
`web_events`, `taxi_trips`. More: [sandbox.md](sandbox.md), [datasets.md](datasets.md).

### 6.6 Assistant providers and skills

- `platybus-assistant` — providers `anthropic` (default model `claude-sonnet-5-5`),
  `openai` (any OpenAI-compatible Chat Completions API: OpenAI, OpenRouter, vLLM, LM Studio,
  through `base_url`) and `ollama`.
- `platybus-skills` — bundled skills: SQL analyst, dashboard builder, data quality,
  pipeline debugging, dbt modeling.

More: [assistant.md](assistant.md), [skills.md](skills.md), [mcp.md](mcp.md).

## 7. HTTP API

Hub level: `GET /api/hub`, `GET`/`POST /api/projects`, `GET`/`PATCH`/`DELETE
/api/projects/{id}`, `GET /api/services` (store types, engines, connectors, datasets),
`GET /api/datasets`, `GET /api/sandbox`, `POST /api/sandbox:start|stop`,
`GET /api/sandbox/logs`, `GET /api/assistant/providers`, `GET /api/skills/marketplace`.

Everything below belongs to a project and is served under `/api/projects/{id}/…` (without
the prefix — for the default project):

| Method and path | What it does |
|---|---|
| `GET /api/health` | Status, version, mode, catalog type, storage location |
| `POST /api/sql` | Run SQL; `?format=json\|csv\|parquet` |
| `POST /api/queries/{id}:cancel` | Cancel a running query |
| `GET /api/catalog/schemas`, `/tables`, `/tables/{schema}/{table}`, `/snapshots` | Catalog and snapshots |
| `GET`/`PUT`/`DELETE /api/pipelines/{name}`, `GET /api/pipelines` | Pipelines (with the active transform engine) |
| `POST /api/pipelines/{name}:run` | Queue a run (202) |
| `GET /api/runs`, `GET /api/runs/{run_id}` | Run history, steps and log |
| `GET /api/models`, `GET /api/models/{schema}/{name}` | Models, source and compiled SQL |
| `GET /api/connectors` | Installed connectors and their form fields |
| `GET`/`POST /api/connections`, `GET`/`DELETE /api/connections/{name}` | Connections (URLs masked); secrets from forms go to `.env` |
| `POST /api/connections/{name}:test`, `GET /api/connections/{name}/objects` | Health check; tables or objects of the source |
| `GET`/`POST /api/stores`, `DELETE /api/stores/{name}`, `POST /api/stores/{name}:test\|:set-default` | Stores of the project |
| `GET`/`PUT`/`DELETE /api/files/content` | Project file editor |
| `POST /api/datasets/{name}:load` | Load a sample dataset |
| `GET /api/plugins`, `PUT /api/plugins/{name}/settings`, `GET`/`PUT /api/plugin-selection` | Plugins, settings, active engine and providers |
| `GET /api/dashboard-providers`, `/{name}/dashboards`; `/api/dashboards…` (native) | Providers, dashboards, widget data, filter options |
| `GET`/`PUT /api/assistant/config`, `POST /api/assistant/config:test` | Assistant provider settings |
| `GET`/`POST /api/assistant/conversations`, `POST …/{id}/messages` (SSE), `DELETE …/{id}` | Conversations and streamed answers |
| `GET /api/assistant/mcp`; `/mcp/{project}` | MCP connection info; the Streamable HTTP MCP endpoint |
| `GET`/`POST /api/skills`, `GET`/`PATCH`/`DELETE /api/skills/{name}` | Project skills |

Interactive docs: `/api/docs`. Errors are `{"error": {"code", "message"}}`.

## 8. CLI

| Command | What it does |
|---|---|
| `platybus init [DIR] [--example NAME] [--force]` | Create a project from the template or an example |
| `platybus up [--lite] [-d] [--port] [--build] [--image]` | Start the platform |
| `platybus down [--volumes]` | Stop it (`--volumes` deletes full-mode data) |
| `platybus status`, `logs`, `open` | State, logs, open the UI |
| `platybus sql [QUERY] [-f FILE] [-o table\|json\|csv]` | Run SQL |
| `platybus run PIPELINE [--select] [--full-refresh]` | Run a pipeline; exit code 2 on failure |
| `platybus runs [list]`, `runs show RUN_ID` | Run history |
| `platybus pipelines`, `compile MODEL` | Pipelines; a model's compiled SQL |
| `platybus connect add\|list\|test\|rm` | Connections |
| `platybus plugins`, `plugins use` | Installed plugins; engine and provider selection |
| `platybus hub init\|info`, `projects [create\|delete]` | The hub and its projects; global `--project/-P` |
| `platybus stores [types\|add\|test\|rm]` | Stores of a project |
| `platybus sandbox up\|down\|status\|logs` | Sandbox containers |
| `platybus datasets [load NAME]` | Sample datasets |
| `platybus assistant ask\|config` | Ask the assistant from a terminal; provider settings |
| `platybus skills [list\|marketplace\|install\|remove\|enable\|disable]` | Assistant skills |
| `platybus mcp [--project]` | MCP server over stdio |
| `platybus dev schema`, `dev openapi` | JSON Schema and OpenAPI export |

Exit codes: 0 — success, 1 — user or configuration error, 2 — execution failure.

## 9. A user's project

```
my-lake/
├── platybus.yml          # server, storage, catalog, engine, schedules, plugins, assistant, vars
├── plugins.yml           # plugin choice and settings made in the UI (overrides platybus.yml)
├── stores.yml            # stores of the project and the default one
├── connections.yml       # connections by URL, secrets as ${ENV}
├── .env                  # secret values (gitignored); the UI writes here too
├── dbt_project.yml       # for the dbt engine (with macros/ and models/sources.yml)
├── pipelines/*.yml       # seeds + extract + transform + checks + schedule
├── models/<schema>/*.sql # models
├── dashboards/*.yml      # native dashboards
├── skills/<name>/SKILL.md# assistant skills
├── seeds/*.csv           # CSV files loaded as raw.<name>
└── .platybus/            # local state (gitignored): data, catalog, logs, conversations, server.json
```

## 10. Web console `web/`

Vite 6, React 19, TypeScript, TanStack Query, react-router (data router in
`src/routes.tsx`), Monaco (bundled), ECharts. `npm run build` writes into
`src/platybus/server/static/`, which ships in the wheel. Types of the API client are
generated from the OpenAPI schema (`src/api/schema.d.ts`).

The console follows the cloud-console pattern: a top bar with the project picker, hub
pages, and project pages grouped by plane in a left navigation (collapsible on desktop, a
drawer on phones). More: [ui.md](ui.md).

| Page | What it does |
|---|---|
| Projects (`/`) | Projects with store, engine, status and labels; search; delete by typing the id |
| Create project (`/new`) | Wizard: Basics → Store (lakehouse / warehouse cards with capabilities, form from `settings_schema`, "Use sandbox") → Transform (incompatible engines disabled with a reason) → Ingestion (sources, dataset) → Review |
| Sandbox, Services, Marketplace | Sandbox containers with status and logs; the service catalog; the skills marketplace |
| Overview | Stores, sources, ingestion jobs, models, recent runs, quick actions |
| Ingestion | Sources and ingestion jobs: source → tables → mode → schedule → "Run now" |
| Transform | Models with source and compiled SQL in Monaco, pipelines, runs with steps and logs |
| Store | Stores (add, test, make default, remove) and the catalog with snapshots and "Query this version" |
| Analyze | SQL editor (draft and history per project), dashboards, assistant chat (also a side panel, Ctrl/Cmd+I), skills |
| Project | Sample data, project files with an editor, settings (title, labels, plugins, assistant, delete) |

Single-project mode (`platybus up` in a project directory): no project picker and no
"Create project". The UI is dense (12.5 px body text, 26 px controls), every size is a
token in `web/src/styles/tokens.css`; light and dark themes; larger targets on touch
screens.

## 11. Tests, build, security

| Suite | Size |
|---|---|
| Core and plugin unit tests (`tests/unit/`, `plugins/*/tests/`) | 1,065 |
| Integration (Docker, testcontainers): Postgres, MySQL, ClickHouse, Spark Connect, SeaweedFS, S3 lake with a Postgres catalog, full mode, Iceberg and PostgreSQL stores, dbt on PostgreSQL and Iceberg, Apache Polaris (OAuth2), sandbox project isolation | 77 |
| Web unit tests (Vitest) | 141 |
| End-to-end (Playwright against a real hub) | 7 specs |

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy src plugins/*/src
uv run pytest -m "not integration and not e2e"
uv run pytest -m integration
npm --prefix web run lint
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web exec -- playwright install chromium  # once: browser for Playwright
npm --prefix web run build
npm --prefix web run e2e
```

CI and release workflows are listed in [releasing.md](releasing.md#workflows).

Build: `uv build --all-packages` (the core wheel carries the template, the example, the
compose template and the UI bundle; `scripts/check_dist.py` verifies them).
`docker/Dockerfile` builds an image with the plugins of `PLATYBUS_EXTRA` (default `all`).

Security:

- Secrets come from `${ENV}` or `.env` and are masked in logs, the API and CLI output.
  Secrets typed into UI forms go only to `.env`; YAML gets a `${VAR}` reference.
- Without `server.token` the API answers only `localhost` and `server.allowed_hosts` (DNS
  rebinding protection); with a token it requires Bearer auth.
- Dashboard queries use read-only `SELECT` statements checked by DuckDB's parser, and filter
  values are passed as parameters. Assistant and MCP tools accept one `SELECT` or
  `EXPLAIN` (not `EXPLAIN ANALYZE`) with additional function and local-file scans; the
  assistant never sees secret values.
- Identifiers from configs are validated and quoted; Jinja in `sql`-engine models runs in a
  sandbox.

## 12. Known limitations

| Severity | Issue |
|---|---|
| Low | Iceberg: no views (DuckDB cannot read them); SigV4 catalogs rebuild tables non-atomically |
| Low | Iceberg sandbox: the REST fixture keeps one namespace registry, so projects share the catalog |
| Low | dbt on PostgreSQL: types Postgres cannot hold must be cast in the model |

Also:

- **dbt**: a cold start of about 10 s (importing dbt; the `sql` engine starts in ~1.5 s).
  In lite mode dbt runs single-threaded: parallel writes to the SQLite catalog fail with
  `database is locked`. dbt works with PostgreSQL and Iceberg primary stores; on a `duckdb`
  store only the `sql` engine. The generated `profiles.yml` has no connection details, so
  it cannot be used with the dbt CLI by hand.
- **Iceberg**: verified with `apache/iceberg-rest-fixture` and Apache Polaris (OAuth2);
  AWS Glue, SigV4 and catalog credential vending are unverified. No row counts in the
  catalog.
- **Superset and Redash**: embedding verified on a test page, not on live instances; both
  restrict framing by default.
- **ClickHouse**: HTTP interface only, read-only; not available in `platybus sql`.
- **Assistant**: providers are tested against mocked API streams, not the live APIs.
- Compute runs on one machine — a deliberate DuckDB trade-off.
- No roles or permissions yet (planned for M8).
