# 0003. CLI routes through a running server, falls back to an in-process lake

- Status: proposed
- Date: 2026-09-30

## Context

Commands like `platybus sql` and `platybus run` need the lake. In full mode the catalog
(Postgres) and store (SeaweedFS) live in containers with container-internal addresses; in
lite mode a server process and the CLI would otherwise both open the SQLite catalog and
compete for its write lock. We also want identical behaviour in both modes.

## Decision

`platybus up` records the server in `.platybus/server.json`. The CLI (`platybus.client`)
checks it with `GET /api/health`: if the server for this project is alive, commands go
through the HTTP API; otherwise the lake is opened in-process with lite defaults
(`--local` forces this). DuckLake is attached with `DATA_INLINING_ROW_LIMIT 0` so table
data always lands as Parquet in the store.

## Alternatives considered

- Always open the lake in-process — needs host-reachable Postgres/S3 in full mode and
  suffers SQLite lock contention with a running server.
- Always require a server — makes quick local use (`platybus sql` right after `init`)
  and tests heavier.

## Consequences

- + One code path for full mode; no lock contention in lite mode.
- + The API is exercised by the CLI, keeping it complete.
- − Two execution paths to test (local and remote); both share `SqlOutcome`.
- − A stale `server.json` is ignored only after a failed health check (1 s timeout).
