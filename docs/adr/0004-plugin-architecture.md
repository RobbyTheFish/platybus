# 0004. Connectors, transform engines and dashboards are plugins

- Status: accepted
- Date: 2026-10-12

## Context

Platybus should stay small, flexible and modular. Until now connectors, the SQL model
engine and dashboards were compiled into the core package: every install carried all of
them, and replacing one (dbt instead of the built-in models, Superset instead of the
built-in dashboards) meant changing the core.

## Decision

The core (`platybus`) keeps only storage, the lake catalog, the engine, the pipeline
runner (seeds, extracts, watermarks, generic checks, history, schedules), the API, the
CLI, deployment and the UI shell. Everything else is a **plugin**: a separate Python
distribution that exposes a `platybus.plugins.Plugin` object through the
`platybus.plugins` entry-point group.

Three plugin kinds, each behind a protocol in `platybus/plugins/`:

| Kind | Contract | Plugins in this repo (`plugins/`) |
|---|---|---|
| `connector` | `Connector` + `ConnectorSpec` (form fields for the UI) | `postgres`, `clickhouse`, `mysql`, `sqlite`, `files` (S3, GCS, HTTP, local) |
| `transform` | `TransformEngine` / `TransformProject` (models, selection, plan of steps) | `dbt` (default), `sql` (the former built-in engine) |
| `dashboards` | `DashboardProvider` (`native` or `webview`) | `native` (YAML + ECharts), `superset`, `redash` |

- Selection lives in `platybus.yml` under `plugins:` (`transform`, `dashboards`,
  `settings.<name>`). The UI writes its changes to `plugins.yml`, which overrides that
  section; secrets typed in the UI go to `.env` and are referenced as `${VAR}`.
- With nothing configured the transform engine is `dbt` when installed, else the installed
  one; all installed dashboard providers are offered.
- Plugins may add API routers, JSON Schema models and project template files.
- The repository is a uv workspace; extras (`platybus[dbt]`, `platybus[standard]`,
  `platybus[all]`) pull plugin distributions.

## Alternatives considered

- Keep everything built in and add optional extras for heavy dependencies only — simple,
  but the core keeps growing and a third party cannot add a connector without a fork.
- Plugins as in-tree modules toggled by configuration — no packaging work, but nothing is
  actually optional at install time and the dependency direction is not enforced.
- A non-Python plugin protocol (subprocess / gRPC) — language-agnostic, far heavier than
  this project needs.

## Consequences

- + A minimal install has few dependencies; dbt, ClickHouse clients etc. are opt-in.
- + New connectors, engines and BI integrations need no core change.
- + The UI builds connection forms from plugin metadata instead of hard-coded screens.
- − A bare `pip install platybus` can do little; users install `platybus[standard]`.
- − More packages to version and release; contracts in `platybus/plugins/` must stay stable.
- − Engines such as dbt open their own DuckDB connection to the lake, so "all DuckDB
  access goes through `engine`" now holds for the core and in-process plugins only.
