# CLI reference

Global options: `--version/-V`, `--debug` (verbose logs, tracebacks), `-h/--help`.

Exit codes: `0` ok, `1` user/config error, `2` runtime failure (pipeline or check failed).
Commands that list or report state accept `--json` for machine-readable output.

Commands that need the lake (`sql`, …) use the running server when `platybus up` is
active for the project, otherwise they open the lake in-process (lite defaults).
See [ADR 0003](adr/0003-cli-routes-through-running-server.md).

## `platybus init [DIR]`

Create a project from the default template (or a bundled example).

| Option | Description |
|---|---|
| `--name TEXT` | Project name (default: directory name) |
| `--example NAME` | Start from a bundled example, e.g. `jaffle-shop` |
| `--force` | Write into a non-empty directory (removes `.platybus/` state) |
| `--json` | Print the created files as JSON |

```bash
platybus init my-lake
```

## `platybus up`

Start the platform: API, scheduler and web UI (default port 8765). Without `--lite` starts
full mode with docker compose (SeaweedFS, Postgres, Platybus); see
[deployment.md](deployment.md).

| Option | Description |
|---|---|
| `--lite` | No Docker: one process, `.platybus/data` + SQLite catalog |
| `--host`, `--port/-p` | Bind address and port (default from `platybus.yml`) |
| `--detach/-d` | Lite mode: run in the background, logs in `.platybus/logs/server.log` |
| `--image IMAGE` | Full mode: Platybus image (default `$PLATYBUS_IMAGE`, else the GHCR image of this version) |
| `--build` | Full mode: build `docker/Dockerfile` from the source checkout |

```bash
platybus up --lite -d
platybus up --port 8800
```

## `platybus down [--volumes]`

Stop the platform started by `up`. `--volumes` (full mode) also **deletes** the data
volumes (lake files and catalog).

## `platybus status [--json]`

Whether the platform is running, its mode and URL; in full mode also a table of compose
services (`running (healthy)`, `completed`, `exited (1)`, …). `--json` prints
`{project, running, mode, url, pid, services: [{service, state, health, exit_code, ports, ok}]}`.

## `platybus logs [SERVICE]`

Show logs. Full mode: `docker compose logs` of `platybus`, `seaweedfs`, `seaweedfs-init`,
`postgres` (all when `SERVICE` is omitted), credentials redacted. Lite mode: the tail of
`.platybus/logs/server.log` (written by `up --lite -d`).

| Option | Description |
|---|---|
| `--tail/-n N` | Number of lines (default 100) |
| `--follow/-f` | Keep streaming (Ctrl+C to stop) |

```bash
platybus logs platybus -n 50 -f
```

## `platybus open [--print]`

Open the web UI of the running platform in a browser (or only print the URL).

## `platybus sql [QUERY]`

Run SQL against the lake. Tables are addressed as `schema.table` (`raw`, `staging`,
`marts`, `platybus_meta`); time travel with `AT (VERSION => n)`.

| Option | Description |
|---|---|
| `QUERY` | SQL text; `-` reads from stdin |
| `--file/-f PATH` | Read SQL from a file |
| `--format/-o table\|json\|csv` | Output format (default `table`) |
| `--json` | Shortcut for `--format json` |
| `--max-rows/-n N` | Row limit (default `engine.max_rows`) |
| `--timeout SECONDS` | Query timeout (default `engine.query_timeout`) |
| `--local` | Open the lake in-process even if a server is running |

```bash
platybus sql "select * from marts.sales_daily order by day" -o csv > sales.csv
```

## `platybus dev schema`

Export JSON Schema for `platybus.yml`, `connections.yml` and spec files. Without `--out`
prints one JSON object keyed by file name.

```bash
platybus dev schema --out .platybus/schemas
```

## `platybus dev openapi`

Export the OpenAPI document of the HTTP API (input for the typed web client).

```bash
platybus dev openapi --out web/openapi.json
```
