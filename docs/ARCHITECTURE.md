# Architecture

Platybus is a single Python package (`platybus`) plus a React UI bundled into it.
One process (`platybus server`) hosts the API, the scheduler and the UI; storage and
catalog are either local (lite) or separate containers (full).

## Components and boundaries

| Module | Responsibility | May depend on |
|---|---|---|
| `config` | Parse/validate `platybus.yml`, `connections.yml`, pipeline & dashboard specs; `${ENV}` interpolation; JSON Schema export | — |
| `storage` | `ObjectStore` protocol: `put/get/list/delete/exists`, bucket bootstrap. `LocalStore`, `S3Store` | `config` |
| `catalog` | `TableFormat` protocol; `DuckLakeFormat` attaches the lake catalog to a DuckDB connection; schemas, snapshots | `config`, `storage` |
| `engine` | DuckDB connection pool, per-query timeout/row limit/cancel, returns Arrow | `catalog`, `connectors` |
| `connectors` | `Connector` protocol + URL-scheme registry; attach external systems to DuckDB or stream Arrow batches | `config` |
| `etl` | Pipeline runner: extract (connectors → lake tables), models (Jinja → SQL → DAG), checks, watermarks | `engine`, `connectors`, `catalog` |
| `scheduler` | Cron triggers for pipelines, run history in `platybus_meta.runs` | `etl` |
| `dashboards` | Dashboard spec → parametrized queries, result cache | `engine` |
| `server` | FastAPI routers — thin: validate, call services, serialize | everything above |
| `cli` | Typer commands — thin: parse args, call services, render with Rich | everything above |
| `client` | CLI-facing facade: HTTP API of a running server, or an in-process engine ([ADR 0003](adr/0003-cli-routes-through-running-server.md)) | `engine`, `deploy.state` |
| `sqlutil` | Identifier/literal quoting (leaf module, re-exported by `engine`) | — |
| `deploy` | lite supervisor, compose file rendering, health checks, `server.json` discovery | `config` |

**Rules:** `server` and `cli` contain no business logic. Lower layers never import
`server`/`cli`. Everything that touches DuckDB goes through `engine`.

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
    def snapshots(self, table: str) -> list[Snapshot]: ...


class Connector(Protocol):
    scheme: ClassVar[tuple[str, ...]]  # ("postgres", "postgresql")

    def __init__(self, name: str, url: ParsedUrl) -> None: ...
    def test(self) -> ConnectionCheck: ...
    def attach(self, con: duckdb.DuckDBPyConnection) -> None: ...  # ATTACH / CREATE SECRET
    def read(self, request: ReadRequest) -> pa.RecordBatchReader: ...
```

## Data layout

```
<store root>/
  lake/            # DuckLake DATA_PATH (Parquet files, managed by DuckLake)
  staging/         # temporary extract files
  exports/         # user exports from UI
```

Schemas inside the lake: `raw`, `staging`, `marts` (conventions, user may add more),
and `platybus_meta` (runs, watermarks, dashboard cache metadata).

## Request flow: pipeline run

1. `scheduler`/`cli` calls `etl.run(pipeline)`; a row is inserted into `platybus_meta.runs`.
2. For each extract step: resolve connector by name/URL → `attach` or `read` → write into
   lake table using the load mode (`full` = CREATE OR REPLACE, `append` = INSERT,
   `incremental` = INSERT WHERE cursor > watermark, `merge` = MERGE INTO on key).
3. Models: render Jinja, build DAG from `ref()`, execute in topological order.
4. Checks run; failures mark the run failed (configurable `warn`/`error`).
5. Watermarks committed only after success.

## Security

- Secrets only via `${ENV}` or `.env`; never persisted by Platybus, masked in logs/API.
- `/api/sql` is read-write in lite mode, token-protected in full mode (M8: roles).
- No arbitrary code execution from specs in MVP (SQL + Jinja sandbox only).

## Decisions

See [adr/](adr/).
