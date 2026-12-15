# __PROJECT_NAME__

A [Platybus](https://github.com/RobbyTheFish/platybus) project.

```bash
platybus up --lite -d     # start the platform locally in the background (no Docker)
platybus run demo         # load seeds and build models
platybus sql "select * from marts.sales_daily order by day"
platybus open             # web UI
```

Layout: `pipelines/` (extract + transform + schedule), `models/` (SQL models),
`dashboards/` (dashboards as code), `seeds/` (CSV files loaded as tables).
