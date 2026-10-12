# Models

Models are built by the project's **transform engine**, a plugin:

| Engine | Package | What it is |
|---|---|---|
| `dbt` (default when installed) | `platybus-dbt` | dbt-core + dbt-duckdb on the lake: macros, packages, dbt tests. See [plugins/dbt.md](plugins/dbt.md) |
| `sql` | `platybus-sqlmodels` | The lightweight engine described on this page: no extra dependencies, no start-up cost |

`platybus plugins use --transform sql|dbt` chooses one per project (stored in
`plugins.yml`); without it the `PLATYBUS_TRANSFORM` environment variable decides, then
`dbt` when installed. `platybus plugins` shows the active engine.

**Common to both engines:** the `models/<schema>/<name>.sql` layout, `ref('name')`,
`source('schema', 'table')`, `var()`, `config(materialized=..., schema=..., unique_key=...,
tags=[...])`, `is_incremental()` / `this`, the [selection syntax](#selection),
`platybus compile`, and pipeline `checks:`. A project that sticks to these (like the
`platybus init` template and `examples/jaffle-shop`) runs unchanged under either engine.

**Specific to the `sql` engine** (the rest of this page): `ref('schema.name')` and
`ref('schema', 'name')`, the same model name in two schemas, sources without a
declaration, the sandboxed Jinja environment, the exact materialization statements below.
With `dbt`, model names are unique per project, sources are declared in YAML, and
everything else follows dbt's own rules.

## The `sql` engine

A model is a SELECT in `models/**/*.sql`, templated with Jinja (dbt-style). The file
`models/<schema>/<name>.sql` becomes the lake relation `<schema>.<name>`; files directly
under `models/` go to `main`. Deeper folders keep the first-level schema
(`models/staging/shop/stg_orders.sql` → `staging.stg_orders`).

```sql
-- models/marts/sales_daily.sql
{{ config(materialized='table', tags=['finance']) }}
select cast(date_trunc('day', o.created_at) as date) as day,
       sum(o.amount)                                 as revenue
from {{ ref('stg_orders') }} o
where o.currency = '{{ var("currency", "USD") }}'
group by 1
```

## Jinja functions

| Function | Description |
|---|---|
| `ref('name')`, `ref('schema.name')`, `ref('schema', 'name')` | Another model; adds a DAG edge. A bare name must be unique across schemas |
| `source('schema', 'table')` | A lake table loaded by seeds or extracts (no DAG edge) |
| `config(...)` | `materialized='view'\|'table'\|'incremental'`, `schema='x'` (override the folder), `unique_key='id'` or a list, `tags=[...]` |
| `var('name', default)` | `vars` from `platybus.yml`, overridden by the pipeline's `vars`; error when missing without a default |
| `is_incremental()` | True when an incremental model already exists and no full refresh was requested |
| `this` | The model's own relation (for incremental filters) |

Names are rendered fully qualified (`"lake"."staging"."stg_orders"`), so views work
from any connection. Templates run in Jinja's **sandbox**: no Python internals, files
or network. Errors name the model file (unknown `ref`, cycles, bad `config`, Jinja syntax).

`platybus compile MODEL` prints the rendered SQL; the UI and `GET /api/models/{schema}/{name}`
show it too.

## Materializations

| `materialized` | Build |
|---|---|
| `view` (default) | `CREATE OR REPLACE VIEW` |
| `table` | `CREATE OR REPLACE TABLE … AS` |
| `incremental` | first run (or `--full-refresh`): table; later runs: `INSERT` the query's rows, or `MERGE INTO … ON unique_key` when `unique_key` is set |

Changing a model between view and table drops the old object first.

```sql
-- models/marts/events_inc.sql
{{ config(materialized='incremental', unique_key='event_id') }}
select * from {{ source('raw', 'events') }}
{% if is_incremental() %}
where loaded_at > (select max(loaded_at) from {{ this }})
{% endif %}
```

## DAG and selection

Dependencies come from `ref()` calls; models run in topological order (ties
alphabetical). Cycles and unknown refs are errors before anything runs.
The selectors below work the same with every engine.

<a id="selection"></a>

| Selector | Selects |
|---|---|
| `stg_orders` / `staging.stg_orders` | one model |
| `staging.*`, `stg_*` | glob on `schema.name` or `name` |
| `+marts.sales_daily` | the model and everything upstream |
| `stg_orders+` | the model and everything downstream |
| `tag:finance` | models with the tag |

Used by `transform.select` / `transform.exclude` in pipelines and `platybus run NAME
--select ...`. A selector that matches nothing is an error (typo protection). Models not
selected are assumed to exist already.
