---
name: add-connector
description: Add a new Platybus connector for an external source or storage identified by a URL scheme (e.g. clickhouse://, gs://, kafka://). Use when asked to support a new database, object store, file source or API as a connection.
---

# Add a connector

A connector maps a URL scheme to a class implementing `platybus.connectors.base.Connector`.

## Steps

1. **Decide the strategy** and note it in the module docstring:
   - *attach*: DuckDB can reach the system natively (extension / `ATTACH` / `CREATE SECRET`).
     Preferred — zero-copy, pushdown.
   - *read*: stream `pyarrow.RecordBatchReader` from a Python client. Use only when no
     DuckDB path exists.
2. Create `src/platybus/connectors/<name>.py`:
   - `scheme: ClassVar[tuple[str, ...]]` with all aliases.
   - Parse options only from the parsed URL (`ParsedUrl.params`); document each option.
   - `test()` must be cheap (e.g. `select 1`, list one object) and return `ConnectionCheck`.
   - Never log the raw URL; use `mask()` from `platybus.config.secrets`.
3. Register it in `src/platybus/connectors/registry.py`. Optional heavy dependency →
   add an extra in `pyproject.toml` (`platybus[<name>]`) and raise a helpful
   `ConnectorDependencyError` with the install command if it is missing.
4. Tests:
   - `tests/unit/connectors/test_<name>.py`: URL parsing, option validation, secret masking.
   - `tests/integration/connectors/test_<name>.py` (marker `integration`): spin up the
     system via testcontainers, run `test()`, read a table, run a `full` and an
     `incremental` extract into the lake.
5. Docs: add a page `docs/connectors/<name>.md` with URL format, options, example
   `connections.yml` entry, and limitations; add a row to the connectors table in README.
6. Run `uv run pytest tests/unit/connectors -q` and the integration test for the connector.

## Checklist

- [ ] URL examples use placeholders (`${PG_PASSWORD}`), no real hosts or credentials
- [ ] Works on Windows paths when the scheme is file-based
- [ ] Registry test `test_all_schemes_registered` updated
