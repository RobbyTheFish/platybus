# platybus-sqlmodels

lightweight SQL + Jinja model engine (ref, source, config, incremental).

A plugin for [Platybus](https://github.com/RobbyTheFish/platybus), a compact data platform:
a hub of projects with pluggable stores (DuckLake, Iceberg, PostgreSQL), a DuckDB engine,
ETL, dbt and dashboards.

```bash
pip install platybus platybus-sqlmodels
```

Platybus discovers the plugin through the `platybus.plugins` entry point; no configuration
is needed. Documentation: <https://robbythefish.github.io/platybus/> (this plugin: <https://robbythefish.github.io/platybus/models/>).

License: MIT.
