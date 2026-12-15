# 0005. Platybus is a hub of projects; stores are pluggable (DuckLake, Iceberg, warehouses)

- Status: accepted
- Date: 2026-11-10

## Context

Platybus started as one project per server, with one hard-wired lake (DuckLake). The goal
is a *hub for data platforms*: create a project, then switch on and configure its
ingestion, transform and store services — the way a cloud console works (a project, an
API library, resources inside the project). Users also want a choice of where tables
live: an open lakehouse format (Iceberg) or a warehouse.

## Decision

**Hub → projects → services.**

- A *hub* is a directory with `hub.yml`; one server and one UI serve all its projects.
  Projects live in `<hub>/projects/<id>/` and stay ordinary, git-friendly project
  directories. A project served directly (`platybus up` in a project directory) is
  wrapped in an ephemeral single-project hub, so there is one code path.
- The API is resource-oriented: hub-level `/api/projects`, `/api/services` (the catalog
  of what can be enabled), `/api/sandbox`, `/api/datasets`; everything inside a project
  under `/api/projects/{project_id}/...`. Un-scoped `/api/...` paths remain as shortcuts
  for the hub's default project and are not part of the OpenAPI document.
- A project has three service planes, each filled by plugins (ADR 0004):
  **store** (where tables live), **ingestion** (sources = connections, ingestion jobs =
  pipelines) and **transform** (the model engine).
- "Create project" provisions all of it in one request and rolls back if the store cannot
  be opened.

**Stores.** DuckDB stays the single query and ETL engine. A *store* is a catalog attached
to it under its own name (`stores.yml`); the primary store is the default target, and
other stores are reachable as `store.schema.table` (federation for free).

| Store type | Kind | Provided by |
|---|---|---|
| `ducklake` | lakehouse | core (ADR 0001) |
| `duckdb` | warehouse: one local DuckDB file | core |
| `iceberg` | lakehouse: Iceberg REST catalog + object store | plugin `platybus-iceberg` |
| `postgres` | warehouse: PostgreSQL | plugin `platybus-postgres` |

Stores differ in what they support through DuckDB, so each declares
`StoreCapabilities` (`replace_table`, `views`, `merge`, `snapshots`) and the ETL helpers
in `etl/sql.py` choose the statement that works (DROP + CREATE instead of
`CREATE OR REPLACE`, tables instead of views, DELETE + INSERT instead of `MERGE`).
Verified on DuckDB 1.5.6: Iceberg (REST) lacks `CREATE OR REPLACE TABLE` and views;
Postgres lacks views created from DuckDB; both support `MERGE`.

Service tables (`platybus_meta`: run history, watermarks) stay in the primary store when
it is DuckLake; otherwise they go to a private local DuckLake (`platybus_system`), because
they see many small updates.

**Sandbox and sample data.** A *sandbox* (local containers with fixed development
credentials, loopback only) emulates storage and source systems, like cloud emulators;
store types and connectors ship presets that point at it. *Sample datasets* are loaded
through the same store-aware helpers, so they also exercise each store.

## Alternatives considered

- One server per project plus a separate "launcher" UI — simpler servers, but no shared
  catalog of services, N ports, and no place for cross-project features.
- Push transforms down into the warehouse (dbt-postgres, a ClickHouse engine) — true ELT
  on the DWH, but a second execution model with its own dialect for every warehouse; too
  large for a compact platform. ClickHouse therefore stays a *source*, not a store.
- A separate metadata database for every project regardless of the store — uniform, but
  changes the proven DuckLake layout and full-mode deployment for no gain.
- Iceberg through pyiceberg with a SQL catalog (no REST server) — works without
  containers, but DuckDB could then only read such tables; writes need a REST catalog.

## Consequences

- + One UI and API for many projects; a new project is a few clicks or one request.
- + Iceberg and warehouses are first-class without touching pipelines or models.
- + Stores are plugins: a new one is a `StoreSpec` with a settings model and capabilities.
- − On stores without `CREATE OR REPLACE`, replacing a table is not atomic.
- − Iceberg needs a REST catalog and an object store (the sandbox provides both for
  development); the DuckDB file store allows one writer process and no dbt.
- − Compute is still a single DuckDB process: data moves through it when the store is a
  remote warehouse.
- − Full mode (`platybus up` with docker compose) still deploys one project with its own
  SeaweedFS and Postgres; running a whole hub in containers is future work.

## Implementation note (v0.1.1)

The main Iceberg ETL path now uses a store-specific `TableWriter`: pyiceberg can replace a
table in one atomic catalog commit, preserving its history, instead of using the generic
non-atomic DROP + CREATE fallback described above. SigV4-signed/read-only catalogs and dbt
`table` models still use non-atomic rebuilds; append and delete+insert remain separate
Iceberg commits.
