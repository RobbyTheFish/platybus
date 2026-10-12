"""Real dbt on the jaffle-shop example and on a project without ``dbt_project.yml``."""

from __future__ import annotations

import shutil
from pathlib import Path

from dbt_testkit import load_dbt_project, write

from platybus.engine import Engine
from platybus.etl import run_pipeline
from platybus.plugins.registry import load_transform
from platybus.scaffold import create_project
from platybus_dbt import shutdown_workers


def test_jaffle_shop_example(tmp_path: Path) -> None:
    root = tmp_path / "shop"
    create_project(root, example="jaffle-shop")
    project = load_dbt_project(root)
    try:
        with Engine.open(project) as engine:
            models = load_transform(project)
            assert [m.id for m in models.models()] == [
                "staging.stg_customers",
                "staging.stg_orders",
                "staging.stg_payments",
                "marts.orders",
                "marts.customers",
                "marts.orders_daily",
            ]
            assert [m.id for m in models.select(["tag:finance+"])] == [
                "marts.orders",
                "marts.customers",
                "marts.orders_daily",
            ]

            run = run_pipeline(engine, project, "jaffle")
            assert run.status == "success", run.log
            by_name = {s.name: s for s in run.steps}
            assert by_name["marts.orders"].rows == 1000
            assert by_name["marts.customers"].rows == 100
            assert by_name["staging.stg_payments"].message == "view (OK)"
            # dbt tests from models/schema.yml and the pipeline's own checks both ran
            dbt_tests = [s for s in run.steps if s.kind == "check" and "(" not in s.name]
            assert {s.name for s in dbt_tests} >= {
                "unique_orders_order_id",
                "not_null_orders_customer_id",
                "unique_stg_customers_customer_id",
            }
            assert by_name["orders_have_customers"].status == "success"
            assert by_name["unique(marts.orders.order_id)"].status == "success"
            assert all(s.status == "success" for s in run.steps), run.log
            # each dbt test sits right after the model it is attached to
            names = [s.name for s in run.steps]
            assert names.index("unique_orders_order_id") == names.index("marts.orders") + 3
            assert names.index("marts.customers") > names.index("unique_orders_order_id")

            assert engine.execute("select count(*) from marts.orders").scalar() == 1000
            # var('excluded_statuses') from platybus.yml reached dbt (returned orders
            # produce no revenue)
            revenue = engine.execute(
                "select round(sum(revenue), 2), "
                "(select round(sum(amount), 2) from marts.orders "
                " where status not in ('returned', 'return_pending')) from marts.orders_daily"
            ).rows()[0]
            assert revenue[0] == revenue[1]
    finally:
        shutdown_workers(root)


def test_project_without_dbt_project_file(tmp_path: Path) -> None:
    """A project written for the ``sql`` engine runs under dbt through a generated project."""
    root = tmp_path / "plain"
    create_project(root)
    (root / "dbt_project.yml").unlink()
    (root / "models" / "sources.yml").unlink()
    shutil.rmtree(root / "macros")
    # sql-engine style reference, a var() and a model directly under models/
    write(
        root,
        "models/marts/sales_daily.sql",
        "{{ config(materialized='table') }}\n"
        "select cast(date_trunc('day', created_at) as date) as day,\n"
        "       '{{ var('currency') }}' as currency, sum(amount) as revenue\n"
        "from {{ ref('staging.stg_orders') }}\ngroup by 1\n",
    )
    write(
        root,
        "models/orders_count.sql",
        "select count(*) as n from {{ ref('staging', 'stg_orders') }}\n",
    )
    project = load_dbt_project(root)
    try:
        with Engine.open(project) as engine:
            models = load_transform(project)
            assert [(m.id, m.path) for m in models.models()] == [
                ("staging.stg_orders", "models/staging/stg_orders.sql"),
                ("main.orders_count", "models/orders_count.sql"),
                ("marts.sales_daily", "models/marts/sales_daily.sql"),
            ]
            assert models.models()[0].sources == ("raw.orders",)

            run = run_pipeline(engine, project, "demo")
            assert run.status == "success", run.log
            assert [s.name for s in run.steps if s.kind == "model"] == [
                "staging.stg_orders",
                "marts.sales_daily",
            ]
            assert engine.execute(
                "select count(*), min(currency) from marts.sales_daily"
            ).rows() == [(5, "USD")]

            detail = models.detail(engine, "sales_daily")
            assert detail.compiled_sql is not None
            assert '"lake"."staging"."stg_orders"' in detail.compiled_sql
            assert "'USD' as currency" in detail.compiled_sql

        generated = project.state_dir / "dbt" / "project"
        assert (generated / "dbt_project.yml").is_file()
        assert (generated / "models" / "_platybus_sources.yml").is_file()
        # nothing dbt-specific was written into the user's project
        assert not (root / "dbt_project.yml").exists()
        assert not (root / "macros").exists()
        assert not (root / "target").exists()
        assert sorted(p.name for p in (root / "models").iterdir()) == [
            "marts",
            "orders_count.sql",
            "staging",
        ]
    finally:
        shutdown_workers(root)
