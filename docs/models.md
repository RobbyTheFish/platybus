# Models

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
