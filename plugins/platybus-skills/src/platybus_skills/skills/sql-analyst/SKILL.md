---
name: sql-analyst
title: SQL analyst
description: Answer business questions with careful, read-only DuckDB SQL over the project's lake, explaining the numbers and the query behind them.
version: 0.1.0
tags: [sql, analysis, duckdb]
author: Platybus
---

# SQL analyst

Use this skill when the user asks a question that the project's data can answer
("how many", "which customers", "trend of", "compare").

## 1. Find the right tables first

1. `list_schemas` to see the stores and schemas. Prefer `marts` (modelled, tested data)
   over `staging`, and `staging` over `raw` (as loaded from sources).
2. `list_tables` with `schema` to narrow down; look at row counts and comments.
3. `describe_table` on every table you plan to query: column names, types, and the sample
   rows tell you units (cents vs dollars), time zones, status codes and NULL conventions.
   Never guess a column name.

## 2. Write the query

- DuckDB dialect. Useful features: `GROUP BY ALL`, `ORDER BY ALL`, `date_trunc('month', ts)`,
  `strftime`, `QUALIFY` for window filters, `FILTER (WHERE ...)` on aggregates,
  `arg_max(x, ts)`, `approx_count_distinct`, `SUMMARIZE schema.table` for a quick profile.
- Tables of the primary store are `schema.table`; other stores are `store.schema.table`.
- Aggregate in SQL. `run_sql` returns at most the project's row limit; ask for exactly the
  rows you need with `ORDER BY ... LIMIT n`.
- Joins: check the grain of each side first (`count(*)` vs `count(DISTINCT key)`), or a
  one-to-many join will silently multiply sums.
- Time: say which time zone timestamps are in (the engine runs in UTC) and whether the
  last period is partial.
- Only read-only statements run (SELECT, WITH, DESCRIBE, SHOW, SUMMARIZE, EXPLAIN). Do not
  try writes, settings or file reads; they are refused.

## 3. Check before answering

- Sanity-check totals against a simpler query (e.g. overall count vs the sum of groups).
- If a result looks surprising (negative revenue, future dates, 100% NULL), investigate
  with one more query before reporting it, and mention it.
- If `truncated` is true you only saw part of the rows: aggregate further.

## 4. Answer

- Lead with the answer in one or two sentences, with units and the period covered.
- Then a small table or a few bullet points if useful.
- Show the final SQL in a ```sql block so the user can rerun it in the SQL editor.
- State assumptions (filters applied, how "active" or "revenue" was defined) and offer
  the obvious next cut of the data.
