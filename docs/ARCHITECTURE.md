# Architecture

Platybus is a small core package (`platybus`) with a React UI bundled into it, plus
**plugins** — separate packages for connectors, transform engines, stores, dashboard providers,
datasets and assistant integrations ([ADR 0004](adr/0004-plugin-architecture.md),
[plugins/](plugins/README.md)).
One process (`platybus server`) hosts the API, the scheduler and the UI; storage and
catalog are either local (lite) or separate containers (full).

## Components and boundaries

### Core (`src/platybus/`)

| Module | Responsibility | May depend on |
|---|---|---|
| `config` | Parse/validate `platybus.yml` (+ `plugins.yml`), `connections.yml`, pipeline specs; `${ENV}` interpolation; `.env`; JSON Schema export | — |
| `storage` | `ObjectStore` protocol: `put/get/list/delete/exists`, bucket bootstrap. `LocalStore`, `S3Store` | `config` |
| `catalog` | `TableFormat` protocol; `DuckLakeFormat` attaches the lake catalog to a DuckDB connection; schemas, snapshots | `config`, `storage` |
| `stores` | Store contracts, built-in DuckLake/DuckDB stores, registry and `stores.yml` management | `config`, `catalog`, `storage`, `sandbox` |
| `connectors` | `Connector` protocol, URL-scheme registry, shared helpers for connector plugins, `connections.yml` management | `config`, `catalog` (extension loading) |
| `engine` | DuckDB connection pool, per-query timeout/row limit/cancel, returns Arrow | `catalog`, `connectors` |
| `plugins` | Plugin contracts (`Plugin`, `ConnectorSpec`, `TransformEngine`, `DashboardProvider`, `StoreSpec`, `DatasetSpec`, `SandboxService`, `AssistantProviderSpec` and skills), entry-point discovery, selection/settings management | `engine`, `connectors`, `config`, `stores` |
| `datasets` | Sample-dataset contract and store-aware loading | `config`, `engine`, `stores`, `etl` |
| `hub` | Hub/project registry, metadata and project provisioning with rollback | `config`, `connectors`, `datasets`, `engine`, `plugins`, `stores` |
| `etl` | Pipeline runner: seeds, extracts (connectors → lake tables), the transform plugin's model steps, generic checks, watermarks, run history | `engine`, `connectors`, `plugins` |
| `scheduler` | Cron triggers for pipelines, worker pool for API runs | `etl` |
| `assistant` | Assistant: provider contract, read-only tools over the services above, agent loop, conversations (`.platybus/assistant/`), skills, MCP server | `engine`, `etl`, `plugins`, `config` |
| `server` | FastAPI routers — thin: validate, call services, serialize; starts dashboard providers and plugin routers | everything above |
| `cli` | Typer commands — thin: parse args, call services, render with Rich | everything above |
| `client` | CLI-facing facade: HTTP API of a running server, or an in-process engine ([ADR 0003](adr/0003-cli-routes-through-running-server.md)) | `engine`, `etl`, `deploy.state` |
| `sqlutil` | Identifier/literal quoting (leaf module, re-exported by `engine`) | — |
| `deploy` | lite supervisor, compose file rendering, health checks, `server.json` discovery | `config` |
| `sandbox` | Sandbox-service registry and loopback-only Docker Compose runner | `config`, `deploy`, `plugins` |

### Plugins (`plugins/platybus-*/`)

| Package | Kind | Provides |
|---|---|---|
| `platybus-dbt` | transform | dbt as the model engine (default) |
| `platybus-sqlmodels` | transform | lightweight SQL + Jinja models (`ref`, `source`, `config`, incremental) |
| `platybus-dashboards` | dashboards | native YAML dashboards: spec, parameter binding, cache, `/api/dashboards` |
| `platybus-superset`, `platybus-redash` | dashboards | web views of external BI tools |
| `platybus-assistant` | assistant | LLM providers: Anthropic, OpenAI-compatible, Ollama ([assistant](assistant.md)) |
| `platybus-skills` | assistant | bundled assistant [skills](skills.md) |
| `platybus-iceberg` | store | Iceberg REST store and sandbox service ([Iceberg](stores/iceberg.md)) |
| `platybus-postgres` | connector, store | PostgreSQL source and warehouse store ([PostgreSQL](stores/postgres.md)) |
| `platybus-spark` | connector | Spark Connect source and sandbox service ([Spark](connectors/spark.md)) |
| `platybus-samples` | datasets | bundled sample datasets ([datasets](datasets.md)) |
| `platybus-clickhouse`, `platybus-mysql`, `platybus-sqlite`, `platybus-files` | connector | external sources addressed by URL |

**Rules:** `server` and `cli` contain no business logic. Lower layers never import
`server`/`cli`. The core never imports a plugin package; plugins import the core.
Everything in the core that touches DuckDB goes through `engine`; an out-of-process
engine such as dbt attaches the same lake with its own DuckDB connection.

## Deployment modes

| | lite | full |
|---|---|---|
| Command | `platybus up --lite` | `platybus up` |
| Object store | local dir `.platybus/data` | SeaweedFS container (S3 API :8333) |
| Catalog DB | SQLite `.platybus/catalog.sqlite` | Postgres container |
| Processes | one (server + scheduler) | `platybus` container + infra containers |
| Use | laptop, demos, tests, CI | single VM, "prod-like" |

Both modes expose the same API and behave identically from the user's point of view.
Details (ports, volumes, credentials, external S3/Postgres): [deployment.md](deployment.md).

## Key protocols (sketch)

```python
class ObjectStore(Protocol):
    uri: str  # e.g. s3://platybus/lake/ or file:///...

    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def list(self, prefix: str = "") -> Iterator[ObjectInfo]: ...


class TableFormat(Protocol):
    def attach(self, con: duckdb.DuckDBPyConnection) -> None: ...
    def snapshots(
        self, con: duckdb.DuckDBPyConnection, table: str | None = None
    ) -> list[Snapshot]: ...


class Connector(Protocol):
    scheme: ClassVar[tuple[str, ...]]  # ("postgres", "postgresql")

    def __init__(self, name: str, url: ParsedUrl) -> None: ...
    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck: ...
    def attach(self, con: duckdb.DuckDBPyConnection) -> None: ...  # ATTACH / CREATE SECRET
    def read(
        self, con: duckdb.DuckDBPyConnection, request: ReadRequest
    ) -> pa.RecordBatchReader: ...
```

## Data layout

```
<store root>/
  lake/            # DuckLake DATA_PATH (Parquet files, managed by DuckLake)
```

Extracts are staged in connection-local DuckDB temporary tables, not in a store-root staging
directory. Schemas inside the lake are `raw`, `staging`, `marts` (conventions; users may add
more) and `platybus_meta` (only `runs` and `watermarks`). Native dashboard results use an
in-memory TTL/LRU cache in the dashboards plugin, not `platybus_meta`.

## Request flow: pipeline run

1. `scheduler`/`cli` calls `etl.run(pipeline)`; a row is inserted into `platybus_meta.runs`.
2. For each extract step: resolve connector by name/URL → `attach` or `read` → stage the
   result in a connection-local DuckDB temporary table → write through store-aware helpers
   (`full` replaces the table, atomically where supported; `append` = INSERT;
   `incremental` = INSERT WHERE cursor > watermark; `merge` = MERGE INTO on key, or
   DELETE + INSERT in one transaction where MERGE is unavailable).
3. Models: the active transform plugin plans one step per model (dbt, or the `sql`
   engine: render Jinja, build the DAG from `ref()`), executed in topological order.
4. Checks run; failures mark the run failed (configurable `warn`/`error`).
5. An extract's watermark is committed right after its rows are loaded, so a later
   failure (a model, a check) never makes the next run load the same rows again.

## Security

- Secrets only via `${ENV}` or `.env`, masked in logs/API. Secrets typed into the UI are
  written to the project's `.env` (never to YAML) and referenced as `${VAR}`.
- Without `server.token` the API only answers to loopback hosts and
  `server.allowed_hosts` (DNS-rebinding protection).
- `/api/sql` is read-write in lite mode, token-protected in full mode (M8: roles).
- No arbitrary code execution from specs in MVP (SQL + Jinja sandbox only).
- The assistant and the MCP endpoints (`/mcp/{project}`, behind the same Host check / token)
  only run one read-only `SELECT` or `EXPLAIN` (not `EXPLAIN ANALYZE`), with statement-type,
  function and local-file scans; they mask and size-limit tool output and write nothing but
  opt-in dashboards. Skills are text only
  ([ADR 0006](adr/0006-assistant-skills-mcp.md)).

## Decisions

See [adr/](adr/README.md).
