# Architecture decision records

Each architecture-changing decision is recorded here. New records start from
[the template](0000-template.md).

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-duckdb-ducklake-core.md) | DuckDB + DuckLake as engine and table format | accepted |
| [0002](0002-seaweedfs-builtin-s3.md) | SeaweedFS as the built-in S3 in full mode; local FS in lite mode | accepted |
| [0003](0003-cli-routes-through-running-server.md) | CLI routes through a running server, falls back to an in-process lake | proposed |
| [0004](0004-plugin-architecture.md) | Connectors, transform engines and dashboards are plugins | accepted |
| [0005](0005-hub-projects-stores.md) | Platybus is a hub of projects; stores are pluggable | accepted |
| [0006](0006-assistant-skills-mcp.md) | Project assistant: provider plugins, read-only tools, text-only skills, MCP server | accepted |
