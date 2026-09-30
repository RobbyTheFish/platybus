# 0001. DuckDB + DuckLake as engine and table format

- Status: accepted
- Date: 2026-09-30

## Context

Platybus needs relational analytical tables with ACID semantics on top of object
storage, runnable on a laptop and on a single VM, without a JVM or a cluster.
Several processes (server, scheduler, CLI) must be able to read and write concurrently.

## Decision

Use DuckDB as the query engine and DuckLake as the table format: data as Parquet in
the object store, metadata in a SQL catalog (SQLite in lite mode, Postgres in full mode).
Access to the table format goes through the `TableFormat` protocol.

## Alternatives considered

- Single `.duckdb` file — one writer process only, not stored in S3.
- Apache Iceberg + pyiceberg — heavier catalog story (REST catalog service), slower
  writes from Python; kept as a future second `TableFormat`.
- ClickHouse / Postgres as warehouse — extra server, not "lake on S3".
- Delta Lake (delta-rs) — good, but DuckDB write support and multi-writer story weaker.

## Consequences

- + Small footprint, SQL-native, snapshots/time travel for free.
- + Postgres catalog allows multiple concurrent DuckDB clients.
- − DuckLake is young: pin DuckDB version, cover catalog behaviour with integration tests.
- − Single-node compute by design; documented as a non-goal.
