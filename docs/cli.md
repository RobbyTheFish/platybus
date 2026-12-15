# CLI reference

Global options: `--version/-V`, `--debug` (verbose logs, tracebacks), `-h/--help`, and
`--project/-P ID|DIR` to select a project id in the current hub or a project directory
(also configurable through `PLATYBUS_PROJECT`).

Exit codes: `0` ok, `1` user/config error, `2` runtime failure (pipeline or check failed).
Commands that list or report state accept `--json` for machine-readable output.

Commands that need the lake (`sql`, `run`, `runs`, `pipelines`, `compile`) use the running server when `platybus up` is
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

Start the platform: API, scheduler and web UI (default port 8765). Without `--lite`, a single
project starts in full mode with docker compose (SeaweedFS, Postgres, Platybus). In a hub
directory, `platybus up` always runs one local lite-mode process instead. See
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
`{kind, project, projects, running, mode, url, pid, services: [{service, state, health, exit_code, ports, ok}]}`.
`kind` is `hub` or `project`; `projects` lists hub project ids and is `null` for a single project.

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

Tables of database connections are addressed as `<connection>.<schema>.<table>`; the
connection is attached (read-only) on first use. Paths under an `s3://`/`gs://`
connection's bucket are authenticated automatically:

```bash
platybus sql "select * from shop.public.orders limit 5"
platybus sql "select count(*) from read_parquet('s3://partner-bucket/exports/*.parquet')"
```


## `platybus run PIPELINE`

Run a pipeline (`pipelines/<name>.yml`): seeds → extracts → models → checks. Prints each
step as it finishes. Exit code `2` when the run fails (a step errors or an `error`-severity
check fails). With a running server the run is queued there (`POST /api/pipelines/NAME:run`)
and polled until it finishes. See [pipelines.md](pipelines.md).

| Option | Description |
|---|---|
| `--select/-s SEL` | Models to build instead of `transform.select` (repeatable): `staging.*`, `+name`, `name+`, `tag:x` |
| `--full-refresh` | Rebuild incremental models and reload incremental extracts from scratch |
| `--json` | Print the finished run (same shape as `GET /api/runs/{id}`) |
| `--local` | Run in-process even if a server is running |

```bash
platybus run jaffle --select +marts.orders_daily
```

## `platybus runs [list] | runs show RUN_ID`

Run history, newest first. `runs` without a subcommand is `runs list`.

| Option | Description |
|---|---|
| `--pipeline/-p NAME` | Only runs of this pipeline |
| `--status STATUS` | `queued`, `running`, `success`, `failed` |
| `--limit/-n N` | Number of runs (default 20) |
| `--json` | Machine-readable output |

`runs show RUN_ID [--log] [--json] [--local]` prints the per-step table (status, rows, time,
message) and optionally the run log. `runs`, `runs list` and `runs show` all accept `--local`
to bypass a running server.

## `platybus pipelines [--json] [--local]`

List pipelines with schedule, step counts, last run and next scheduled run. Invalid
pipeline files are listed with their error.

## `platybus compile MODEL [--json] [--local]`

Print the compiled SQL of a model (`schema.name` or a unique name): Jinja rendered,

`ref()`/`source()` resolved to fully-qualified lake names. See [models.md](models.md).

## `platybus hub`

Manage the hub in the current directory:

| Command | Description |
|---|---|
| `hub init [DIR] [--name NAME]` | Create a hub directory (default name: directory name) |
| `hub info [--json]` | Show the hub, its projects, default project and running server URL |

## `platybus projects`

Manage projects in the current hub. Rename and label operations are available through the UI
and `PATCH /api/projects/{id}`, not as separate CLI subcommands.

| Command | Description |
|---|---|
| `projects [--json]` | List projects with title, store, transform and path |
| `projects create ID` | Create a project; options include `--title`, `--store`, `--store-name`, repeatable `--set key=value`, `--sandbox`, `--transform`, `--template empty|demo`, `--dataset` and `--json` |
| `projects delete ID --yes` | Delete the project directory and local data; `--yes` is required |

## `platybus stores`

Manage stores of the selected project; see [stores/README.md](stores/README.md).

| Command | Description |
|---|---|
| `stores [--json]` | List stores with type, primary flag, status and location |
| `stores types [--json]` | List built-in and plugin store types and supported transforms |
| `stores add NAME TYPE [--set key=value] [--sandbox] [--default]` | Add a store to `stores.yml`, optionally making it primary; secrets go to `.env` |
| `stores test [NAME] [--json]` | Check one store or all stores; exit code `2` if any check fails |
| `stores rm NAME` | Remove a secondary store without deleting its underlying data |

## `platybus connect`

Manage `connections.yml`. URLs keep `${ENV}` placeholders exactly as typed (quote them
in the shell); output always masks secrets. Edits preserve comments and other entries.
Supported schemes and options: [docs/connectors](connectors/README.md).

### `platybus connect add NAME URL`

| Option | Description |
|---|---|
| `NAME` | Lowercase identifier; also the SQL catalog alias (`lake`, `main`, `memory`, `system`, `temp` are reserved) |
| `URL` | e.g. `postgres://analyst:${PG_PASSWORD}@db:5432/shop` |
| `--description/-d TEXT` | Free-text description |
| `--force` | Replace an existing connection |
| `--test/--no-test` | Check the connection after saving (default: on) |
| `--local` | Run the check in-process even if a server is running |
| `--json` | Print the result (masked URL, warnings, check) as JSON |

Unknown schemes and unsupported URL options are rejected (exit 1). Warnings are printed
for unset `${ENV}` variables and literal secrets in the URL.

```bash
platybus connect add shop 'postgres://analyst:${PG_PASSWORD}@db.local:5432/shop'
```

### `platybus connect list [--json]`

Name, scheme, masked URL and description of every connection.

### `platybus connect test [NAME] [--json] [--local]`

Cheap reachability check of one or all connections (through the running server if any).
Exit code `2` if any check fails; secrets are redacted from error messages.

### `platybus connect rm NAME [--json]`

Remove a connection from `connections.yml` (comments elsewhere in the file are kept).

## `platybus plugins [--json]`

List installed plugins (`connector`, `transform`, `dashboards`, `store`, `datasets` and
`assistant`) with their package and version; inside a project also whether each one is active. See
[plugins/README.md](plugins/README.md).

### `platybus plugins use`

Choose the project's transform engine and dashboard providers; writes `plugins.yml`
(restart `platybus up` to apply; the web UI applies the same change live).

| Option | Description |
|---|---|
| `--transform NAME` | Transform engine, e.g. `dbt` or `sql` |
| `--dashboards NAME` | Dashboard provider to enable (repeatable, in order) |

```bash
platybus plugins use --transform sql --dashboards native --dashboards superset
```

## `platybus sandbox`

Local containers (S3, Postgres, ClickHouse, ... from plugins) that store and connector
sandbox presets point at; one compose project per machine, ports on 127.0.0.1 only.
Works inside or outside a hub, with or without a running server. Needs Docker. See
[sandbox.md](sandbox.md).

| Command | Description |
|---|---|
| `sandbox up [SERVICE...] [--wait/--no-wait]` | Start the services (default: all but the on-demand ones, `superset` and `redash`) with their dependencies; waits until healthy and seeded unless `--no-wait` |
| `sandbox down [SERVICE...] [--volumes]` | Stop and remove the containers (default: all; named: just those); `--volumes` also deletes their data |
| `sandbox status [--json]` | Services, state, ports and contributing plugin; exit code `2` if Docker is unavailable |
| `sandbox logs SERVICE [-n N]` | Last `N` (default 100) log lines of a service and its init containers, credentials redacted |

```bash
platybus sandbox up s3 postgres
platybus projects create shop --store ducklake --sandbox --template demo
platybus sandbox down --volumes
```

## `platybus datasets [--json]`

List the installed sample datasets with their tables, default schema, size and options.
See [datasets.md](datasets.md).

### `platybus datasets load NAME`

Load a sample dataset into the project's primary store (through the running server if
any). Existing tables of the dataset in the target schema are replaced.

| Option | Description |
|---|---|
| `--schema S` | Target schema (default: the dataset's own, e.g. `tpch`) |
| `--set key=value` | Dataset option, repeatable (e.g. `--set scale=0.1`); invalid options exit 1 |
| `--json` | Print the result (`dataset`, `store`, `schema`, `tables`, `elapsed_ms`) as JSON |

```bash
platybus datasets load tpch --set scale=0.1
platybus -P shop datasets load web_events --set days=7 --set users=200 --schema clicks
```

## `platybus assistant`

The project [assistant](assistant.md). Uses the running server when there is one,
otherwise opens the project in-process.

### `platybus assistant ask QUESTION`

Ask the assistant. The answer streams to stdout; tool calls and their one-line results go to
stderr, followed by token usage. Exit code `2` when the provider fails, `1` when the
assistant is not configured.

| Option | Description |
|---|---|
| `--conversation/-c ID` | Continue a conversation (the id is printed on stderr) |
| `--json` | Print every event (`conversation`, `message`, `text`, `tool_call`, `tool_result`, `done`, `error`) as JSON |
| `--local` | Open the stores in this process even if a server runs |

```bash
platybus assistant ask "Top 5 customers by revenue in October?"
```

### `platybus assistant config`

Show the `assistant:` settings (secrets masked) and what is missing; with options, change
them.

| Option | Description |
|---|---|
| `--enable/--disable` | Turn the assistant on or off |
| `--provider P` | `anthropic`, `openai` or `ollama` (installed providers) |
| `--model M` | Model id (default: the provider's default) |
| `--base-url URL` | API base URL (OpenAI-compatible servers, proxies) |
| `--api-key-env NAME` | Use `${NAME}` as the API key |
| `--set-key` | Prompt for the API key (hidden; saved to `.env`) |
| `--dashboard-writes/--no-dashboard-writes` | Allow the assistant to save dashboards |
| `--test` | Send a tiny prompt to check provider, key and model |
| `--json` | Print JSON |

```bash
platybus assistant config --enable --provider anthropic --api-key-env ANTHROPIC_API_KEY --test
platybus assistant config --enable --provider ollama --model qwen3
```

## `platybus skills [list] [--json]`

List the project's [skills](skills.md) (`skills/<name>/SKILL.md`) and whether they are
enabled.

| Subcommand | Description |
|---|---|
| `marketplace [--json]` | Skills bundled with plugins plus the remote index (`assistant.marketplace_url`) |
| `install NAME` | Copy a marketplace skill into `skills/` and enable it |
| `remove NAME` | Delete the skill folder |
| `enable NAME` / `disable NAME` | Update `assistant.skills_enabled` |

## `platybus mcp [--project ID]`

Serve the project's assistant tools to an [MCP](mcp.md) client over stdio (`--project`
takes a project id inside a hub or a project directory). With a running server, clients can
use `http://<server>/mcp/<project>` instead.

```bash
platybus mcp --project ~/projects/shop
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
