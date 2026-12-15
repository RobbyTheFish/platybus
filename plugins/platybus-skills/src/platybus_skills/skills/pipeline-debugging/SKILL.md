---
name: pipeline-debugging
title: Pipeline debugging
description: Diagnose failed or slow pipeline runs from run steps, run logs, the server log and the data itself, and suggest a concrete fix.
version: 0.1.0
tags: [pipelines, etl, debugging, operations]
author: Platybus
---

# Pipeline debugging

Use this skill when a pipeline run failed, is stuck, is slow, or loaded unexpected data.

## How a Platybus pipeline runs

A pipeline (`pipelines/<name>.yml`) runs its steps in order: **seeds** (CSV files into
tables), **extract** (connections → lake tables with a load mode: `full`, `append`,
`incremental` on a cursor column with a watermark, or `merge` on a key), **models** (the
transform engine — dbt or SQL models — in dependency order), then **checks**. An extract's
watermark is committed as soon as its rows are loaded, so a later failure does not make the
next run load the same rows twice.

## Investigate

1. `list_runs` (optionally with `pipeline`) to find the failing run and whether it fails
   every time or started failing recently (compare with the last success).
2. `get_run` for the steps: the first step with status `failed` is where to look. After a
   failed seed, extract or model step, later steps are `skipped`. Failed checks do not stop
   later checks; the run fails after they have been evaluated. Read the failed step's
   `message` and the run log lines around it.
3. Classify the error:
   - **Connection / auth** ("cannot attach connection", timeouts, 401): the source is
     down or its credentials changed. Credentials live in `.env`; never ask for them.
   - **Schema drift** ("column ... not found", type conversion errors): the source table
     changed. Compare with `describe_table` on the loaded raw table.
   - **Model SQL** (binder/parser errors in a model step): the model references a column
     or table that does not exist (yet); check upstream models ran.
   - **Check failures**: query the table with the check's condition to show offending rows.
   - **Incremental gaps or duplicates**: inspect `max(cursor)` in the target vs the source,
     and duplicates on the merge key.
4. `read_server_log` with `grep` set to the pipeline name or the run id for errors outside
   the run log (scheduler, worker crashes, out-of-memory).
5. Use `run_sql` to confirm the hypothesis with data, not only with the log.

## Answer

- One sentence: what failed and why (with the step name and the decisive log line).
- The evidence (masked log lines, a query result).
- The fix: a concrete change to the pipeline YAML, the model, the connection, or the
  source, and how to verify it (`platybus run <pipeline>`, or rerun from the UI).
- You cannot rerun pipelines or edit files yourself; say what the user should do.
