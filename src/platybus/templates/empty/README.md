# __PROJECT_NAME__

A [Platybus](https://github.com/yaroslav-ozerov/platybus) project.

| Path | What it holds |
|---|---|
| `stores.yml` | Stores: where tables live (DuckLake, Iceberg, a warehouse) |
| `connections.yml` | Sources for ingestion, addressed by URL |
| `pipelines/` | Ingestion jobs and transform runs (YAML) |
| `models/` | SQL models, one folder per schema |
| `dashboards/` | Dashboards as code |
| `seeds/` | CSV files loaded as tables |
