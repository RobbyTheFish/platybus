# Jaffle Shop on Platybus

The classic [dbt jaffle-shop](https://github.com/dbt-labs/jaffle_shop) demo: customers,
orders and payments of a fictional sandwich shop, turned into marts.

```bash
platybus init my-shop --example jaffle-shop
cd my-shop
platybus run jaffle                     # seeds -> staging views -> marts -> checks
platybus sql "select * from marts.orders_daily order by day desc limit 7"
platybus up --lite                      # UI + API + hourly schedule
```

| Layer | Relations |
|---|---|
| raw (seeds) | `raw.customers`, `raw.orders`, `raw.payments` |
| staging (views) | `staging.stg_customers`, `staging.stg_orders`, `staging.stg_payments` |
| marts (tables) | `marts.customers`, `marts.orders`, `marts.orders_daily` |

The project is a dbt project (`dbt_project.yml`, `macros/`, `models/sources.yml`,
dbt tests in `models/schema.yml`): with the `platybus-dbt` plugin installed `platybus run`
drives `dbt build`, and the dbt tests show up as check steps next to the pipeline's own
`checks:`. The same models also run without dbt:

```bash
pip install "platybus[sql]"              # install the lightweight SQL engine if needed
platybus plugins use --transform sql    # dbt files are ignored
```

`pipelines/jaffle_pg.yml` shows the same flow with incremental extracts from Postgres
(`mode: incremental`, `cursor: updated_at`); it needs the `shop` connection in
`connections.yml`.

The seed CSVs are synthetic and deterministic (`scripts/generate_jaffle_seeds.py` in the
Platybus repository).
