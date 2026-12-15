# Dashboards

Dashboards are YAML files in your project's `dashboards/` folder. Each widget is a
read-only SQL query against the lake; the web UI (`platybus up`, then open
<http://localhost:8765/dashboards>) renders them on a 12-column grid.

```yaml
# dashboards/sales.yml  → dashboard id "sales"
title: Sales
description: Revenue from marts.sales_daily
refresh: 5m
filters:
  - { name: period, type: daterange, default: last_30_days }
widgets:
  - type: kpi
    title: Revenue
    format: currency
    sql: select sum(revenue) from marts.sales_daily where day between :period_from and :period_to
  - type: line
    title: Daily revenue
    x: day
    y: revenue
    sql: |
      select day, revenue from marts.sales_daily
      where day between :period_from and :period_to
      order by day
```

Editor completion: `platybus dev schema --out .platybus/schemas` writes
`dashboard.schema.json`; point your YAML extension at it for `dashboards/*.yml`.

A complete demo using every widget type lives in
[`examples/jaffle-shop/dashboards/`](https://github.com/RobbyTheFish/platybus/tree/main/examples/jaffle-shop/dashboards).

## Top-level keys

| Key | Type | Description |
|---|---|---|
| `title` | string, required | Dashboard title. |
| `description` | string | Subtitle. |
| `refresh` | duration (`30s`, `5m`, `1h`, `1d`) | Auto-refresh interval in the UI **and** result cache TTL (default TTL: 5 minutes). |
| `filters` | list | Filter bar inputs, see below. |
| `widgets` | list | Widgets in grid order (left to right, wrapping). |

The dashboard id is the file name without `.yml`/`.yaml`. A file that fails validation
still appears in the dashboard list with its error message.

## Common widget keys

| Key | Description |
|---|---|
| `type` | `kpi`, `line`, `bar`, `area`, `pie`, `table` or `markdown`. |
| `id` | Stable id used by the API. Default: slug of the title (`Daily revenue` → `daily_revenue`), or `widget_<n>`. |
| `title`, `description` | Card heading and help text. |
| `sql` | The query. Exactly one of `sql` / `sql_file` (not for markdown). |
| `sql_file` | Path of a `.sql` file relative to the project root, e.g. `queries/top_customers.sql`. |
| `width` | Grid columns out of 12. Defaults: kpi 3, charts 6, table 12, markdown 12. On narrow screens widgets widen automatically. |
| `height` | Body height in pixels (default depends on the type). |

Only `SELECT` statements are allowed. Queries use the engine's `query_timeout` and
`max_rows` from `platybus.yml`.

## Widget types

### kpi

A single number from the first row. Optional `compare` shows the relative change.

```yaml
- type: kpi
  title: Average order value
  format: currency        # number (default) | currency | percent (0.25 → 25%)
  currency: EUR           # default USD
  decimals: 2             # default: automatic
  prefix: "~"
  suffix: " / order"
  value: aov              # default: first column
  compare: last_month     # optional column with a reference value
  sql: select avg(amount) as aov, 42.0 as last_month from marts.orders
```

### line, area, bar

The first column (or `x`) is the x axis; every other column (or `y`) is a series.
`DATE`/`TIMESTAMP` x values use a time axis on line and area charts.

```yaml
- type: line
  title: Revenue
  x: day
  y: [revenue, cost]      # one or more columns
  smooth: false
  sql: select day, revenue, cost from marts.finance_daily order by day

- type: area
  title: Orders per day
  stack: false
  sql: select day, orders from marts.orders_daily order by day

- type: bar
  title: Top customers
  horizontal: true        # categories on the y axis
  stack: false
  sql: select customer, lifetime_value from marts.customers order by 2 desc limit 10
```

**Long data → series.** With `series`, distinct values of that column become separate
series (pivoted on the server; up to 50). It needs a single `y` column:

```yaml
- type: bar
  title: Weekly orders by status
  x: week
  y: orders
  series: status
  stack: true
  sql: |
    select date_trunc('week', order_date)::date as week, status, count(*) as orders
    from marts.orders group by 1, 2 order by 1, 2
```

### pie

```yaml
- type: pie
  title: Orders by status
  label: status           # default: first column
  value: orders           # default: second column
  donut: true             # default true
  sql: select status, count(*) as orders from marts.orders group by 1
```

### table

```yaml
- type: table
  title: Recent orders
  columns: [order_id, order_date, status, amount]   # subset and order (default: all)
  page_size: 25                                      # default 25
  sql_file: queries/recent_orders.sql
```

### markdown

Static text, rendered as sanitized Markdown (raw HTML such as scripts or styles is
removed). A markdown widget without a title renders without a card.

```yaml
- type: markdown
  content: |
    **Note:** revenue excludes returns. See the `jaffle` pipeline for definitions.
```

## Filters and parameters

Filters appear in a bar above the widgets and are bound into SQL as `:name`
placeholders. Values are always passed as query parameters, never pasted into the SQL
text. Placeholders inside string literals, quoted identifiers and comments are left
alone, and `::type` casts keep working (`:period_from::date`). Unknown `:names` are not
touched (so `list[1:n]` slices still work).

| Key | Description |
|---|---|
| `name` | Parameter name (`[A-Za-z_][A-Za-z0-9_]*`). |
| `type` | `daterange`, `select`, `text` or `number`. |
| `label` | UI label (default: the name). |
| `default` | Initial value (see below). |
| `options` | `select` only: static list of choices. |
| `options_sql` | `select` only: query whose first column gives the choices. |

**daterange** provides two parameters, `:<name>_from` and `:<name>_to` (inclusive
dates). The default is a preset — `all_time` (1900-01-01 … 2999-12-31, also used when
no default is given), `today`, `last_7_days`, `last_30_days`, `last_90_days`,
`last_365_days`, `this_month`, `this_year` — or an explicit range:

```yaml
filters:
  - { name: period, type: daterange, default: { from: 2024-01-01, to: 2024-03-31 } }
```

Presets are computed in UTC relative to today. For `TIMESTAMP` columns compare on the
date: `where created_at::date between :period_from and :period_to`.

**select / text / number** provide `:<name>`. An empty value ("All") binds `NULL`, so the
usual pattern for an optional filter is:

```sql
where (:status is null or status = :status)
```

The UI keeps filter values in the URL (`?period=last_7_days&status=shipped`), so a
filtered dashboard can be shared as a link.

## Caching and refresh

Widget results are cached in memory per dashboard, widget, filter values and, on a DuckLake
primary store, **lake snapshot**. A write to that primary DuckLake (a pipeline run or
`platybus sql "insert ..."`) changes the snapshot, so the next request re-runs the query. For
other primary store types and for secondary-store writes, cached results expire only after
`refresh` (or the default five-minute TTL). The UI re-queries every `refresh` interval; the
**Refresh** button bypasses the cache (`"force": true` in the API).

## HTTP API

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/dashboards` | `[{id, title, description, widget_count, error}]` |
| `GET` | `/api/dashboards/{id}` | Full spec; each widget has `sql` (with `sql_file` resolved) and `spec`. |
| `POST` | `/api/dashboards/{id}/widgets/{widget_id}:query` | Body `{"filters": {...}, "force": false}` → `{columns, rows, row_count, truncated, cached, elapsed_ms, snapshot_id, params}` |
| `GET` | `/api/dashboards/{id}/filters/{name}/options` | Choices of a `select` filter. |

```bash
curl -s -X POST localhost:8765/api/dashboards/sales/widgets/revenue:query \
  -H 'content-type: application/json' \
  -d '{"filters": {"period": {"from": "2024-01-01", "to": "2024-01-31"}}}'
```
