---
name: data-quality
title: Data quality review
description: Profile tables and find data quality problems (nulls, duplicates, orphans, stale or out-of-range data), then propose pipeline checks that catch them.
version: 0.1.0
tags: [data-quality, profiling, checks]
author: Platybus
---

# Data quality review

Use this skill when the user asks whether data can be trusted, why numbers look wrong,
or what checks a table should have.

## Profile

1. `describe_table` for columns and sample rows.
2. `run_sql` with `SUMMARIZE schema.table` for min/max, approximate distinct counts and
   null percentages of every column in one query.
3. Targeted queries, each returning a few aggregate rows:
   - **Keys**: `SELECT count(*), count(DISTINCT id) FROM t` — duplicates when they differ;
     list examples with `GROUP BY id HAVING count(*) > 1 LIMIT 10`.
   - **Nulls** in required columns: `count(*) FILTER (WHERE col IS NULL)`.
   - **Orphans**: `LEFT JOIN parent p ON ... WHERE p.id IS NULL` (count, then examples).
   - **Ranges**: negative amounts, dates in the future or before the business existed,
     percentages outside 0-1, unexpected categorical values (`SELECT col, count(*) GROUP BY 1`).
   - **Freshness**: `max(updated_at)` vs `now()`; compare with the pipeline's schedule.
   - **Volume**: rows per day for the last weeks; look for gaps and sudden drops.
4. Compare layers when numbers disagree: `raw` → `staging` → `marts` row counts and sums
   for the same period show where rows are lost or duplicated.

## Report

- A short table: check, result, severity (blocking / warning / fine), example rows or ids.
- Explain the likely cause (source system, join fan-out, late-arriving data, timezone).
- Propose checks for the pipeline YAML (generic checks run after models; a failing
  `error` check fails the run, `warn` only reports):

```yaml
checks:
  - model: marts.orders                 # a model or table: marts.x, stg_orders, raw.x
    unique: [order_id]                  # or a combination: [[customer_id, order_date]]
    not_null: [order_id, customer_id, order_date]
    accepted_values:
      status: [placed, shipped, returned]
  - name: no_negative_amounts
    sql: SELECT * FROM {{ ref('orders') }} WHERE amount < 0   # rows returned = failures
    severity: warn
```

Check the project's existing pipelines (`list_pipelines`) and models before proposing
names; with dbt, the same rules are usually `unique` / `not_null` / `relationships` tests in
the model's YAML. You cannot change pipelines yourself: give the user the snippet.
