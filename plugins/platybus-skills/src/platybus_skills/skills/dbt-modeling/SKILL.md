---
name: dbt-modeling
title: dbt modeling
description: Plan and write staging and mart models (dbt or the SQL transform engine) on top of the project's raw tables, with tests and sensible materializations.
version: 0.1.0
tags: [dbt, modeling, transform, sql]
author: Platybus
---

# dbt modeling

Use this skill when the user wants new models, a refactor of existing ones, or advice on
how to model their raw data.

## Know the project

- `list_pipelines` shows which pipelines build models and which transform engine the
  project uses (`dbt`, or the lightweight `sql` engine with the same `ref()` / `source()`
  / `config()` Jinja).
- Raw data lands in the `raw` schema; staging models go to `staging`, business-facing
  models to `marts`. Inspect sources with `describe_table` before modelling them.
- You cannot write model files: produce the files' contents and their paths
  (`models/staging/stg_orders.sql`, `models/marts/fct_orders.sql`, YAML next to them).

## Layers

1. **Staging** (`stg_<source>__<entity>`): one model per raw table; rename to
   snake_case, cast types, convert units (cents → amount), normalize status values,
   deduplicate with `QUALIFY row_number() OVER (PARTITION BY id ORDER BY updated_at DESC) = 1`.
   No joins. Materialize as views.
2. **Intermediate** (optional, `int_...`): reusable joins or aggregations.
3. **Marts** (`fct_...` for events/transactions at a clear grain, `dim_...` for entities):
   joins and business logic; tables, or `incremental` for large append-mostly facts:

```sql
{{ config(materialized='incremental', unique_key='order_id') }}
SELECT ...
FROM {{ ref('stg_shop__orders') }}
{% if is_incremental() %}
WHERE updated_at > (SELECT max(updated_at) FROM {{ this }})
{% endif %}
```

## Tests and docs

State the grain of every model in its description and test it:

```yaml
version: 2
models:
  - name: fct_orders
    description: One row per order.
    columns:
      - name: order_id
        tests: [unique, not_null]
      - name: customer_id
        tests:
          - relationships: {to: ref('dim_customers'), field: customer_id}
```

## Validate with data

Before proposing a model, run its core query with `run_sql` (replace `ref()` with the
real `schema.table`) to check row counts, the grain (`count(*) = count(DISTINCT key)`),
and a few sample rows. Mention edge cases you found (NULL keys, late updates, time zones).
