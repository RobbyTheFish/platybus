---
name: dashboard-builder
title: Dashboard builder
description: Design native Platybus dashboards (YAML + SQL in dashboards/), test every widget query, and save them when the project allows dashboard writes.
version: 0.1.0
tags: [dashboards, visualization, yaml]
author: Platybus
---

# Dashboard builder

Use this skill when the user asks for a dashboard, a chart, a KPI page or a report that
should stay in the project.

## Workflow

1. Clarify the audience and the 3-6 questions the dashboard must answer. Keep it small.
2. `list_dashboards`, and `get_dashboard` on one or two existing ones: reuse their naming,
   filters and style.
3. Explore the data (`list_tables`, `describe_table`) and prefer `marts` tables.
4. Write each widget query and **test it with `run_sql`** (replace `:param` placeholders
   with literal values while testing). Check that column names match what the widget uses.
5. Save with `save_dashboard` (name: lower_snake_case, e.g. `sales_overview`). It validates
   the spec; fix any reported error and save again. If writes are disabled, give the YAML
   in your answer and tell the user to save it as `dashboards/<name>.yml`.
6. Tell the user the dashboard name; it opens in the UI under Dashboards.

## Spec reference

```yaml
title: Sales overview            # required
description: Orders and revenue  # optional subtitle
refresh: 5m                      # optional auto-refresh / cache TTL (30s, 5m, 1h)
filters:
  - name: period                 # gives :period_from and :period_to (dates)
    type: daterange
    default: last_30_days        # all_time, today, last_7_days, last_30_days, last_90_days,
                                 # last_365_days, this_month, this_year, or {from, to}
  - name: status
    type: select                 # select | text | number | daterange
    options_sql: SELECT DISTINCT status FROM marts.orders ORDER BY 1
widgets:                         # 12-column grid, in order
  - type: kpi                    # kpi | line | bar | area | pie | table | markdown
    title: Revenue
    width: 3
    format: currency             # number | currency | percent (ratio, 0.25 = 25%)
    currency: USD
    value: revenue               # column (default: first)
    compare: previous            # optional column; the UI shows the change
    sql: |
      SELECT sum(amount) AS revenue
      FROM marts.orders
      WHERE order_date BETWEEN :period_from AND :period_to
  - type: line
    title: Revenue by day
    width: 8
    x: day
    y: revenue                   # one column or a list
    series: channel              # optional: long → wide pivot (needs a single y)
    sql: |
      SELECT order_date AS day, channel, sum(amount) AS revenue
      FROM marts.orders
      WHERE order_date BETWEEN :period_from AND :period_to
      GROUP BY ALL ORDER BY 1
  - type: table
    title: Top customers
    columns: [customer, orders, revenue]
    page_size: 10
    sql: SELECT ... ORDER BY revenue DESC LIMIT 100
  - type: markdown
    content: "**Note:** revenue excludes refunds."
```

## Rules of thumb

- Filters are bound as parameters (`:name`); a filter with no value is NULL, so write
  `(:status IS NULL OR status = :status)` for optional filters.
- Put KPIs (width 3, four per row) first, then trends (line/area, width 6-8), then
  breakdowns (bar/pie, width 4-6), then detail tables (width 12).
- Bars for categories, lines for time, pie only for 2-6 parts of a whole.
- Every widget query must be read-only and return few rows (aggregate in SQL).
- Give widgets titles; ids are derived from them.
