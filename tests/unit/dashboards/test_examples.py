"""The jaffle-shop demo dashboards run against marts with the documented columns."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest

from platybus.config import Project
from platybus.dashboards import DashboardService
from platybus.engine import Engine

EXAMPLE_DASHBOARDS = Path(__file__).parents[3] / "examples" / "jaffle-shop" / "dashboards"

STATUSES = "['placed', 'shipped', 'completed', 'return_pending', 'returned']"


def create_marts(engine: Engine) -> None:
    """Synthetic data with the column contract of the jaffle-shop marts."""
    engine.run(
        "create table marts.orders as "
        "select i as order_id, (i % 20) + 1 as customer_id, "
        "date '2024-01-01' + (i % 90)::int as order_date, "
        f"{STATUSES}[(i % 5) + 1] as status, "
        "(i % 7 + 1) * 10.0 as amount, (i % 7 + 1) * 5.0 as credit_card_amount, "
        "(i % 3) * 1.0 as coupon_amount, (i % 7 + 1) * 3.0 as bank_transfer_amount, "
        "(i % 7 + 1) * 2.0 - (i % 3) as gift_card_amount "
        "from range(1, 201) t(i)"
    )
    engine.run(
        "create table marts.customers as "
        "select customer_id, 'First' || customer_id as first_name, 'Last' as last_name, "
        "min(order_date) as first_order, max(order_date) as most_recent_order, "
        "count(*)::bigint as number_of_orders, sum(amount)::double as lifetime_value "
        "from marts.orders group by customer_id"
    )
    engine.run(
        "create table marts.orders_daily as "
        "select order_date as day, count(*)::bigint as orders, sum(amount)::double as revenue "
        "from marts.orders group by 1"
    )


@pytest.fixture
def service(project: Project, engine: Engine) -> DashboardService:
    shutil.rmtree(project.dashboards_dir)
    shutil.copytree(EXAMPLE_DASHBOARDS, project.dashboards_dir)
    create_marts(engine)
    return DashboardService(project, engine, today=lambda: date(2024, 3, 31))


def test_every_widget_type_is_used(service: DashboardService) -> None:
    types = {w.type for d in ("overview", "customers") for w in service.get(d).spec.widgets}
    assert types == {"kpi", "line", "bar", "area", "pie", "table", "markdown"}


@pytest.mark.parametrize(
    "filters",
    [
        {},
        {"period": "last_30_days", "status": "shipped"},
        {"period": {"from": "2024-02-01", "to": "2024-02-29"}, "status": None},
    ],
)
def test_overview_widgets_run(service: DashboardService, filters: dict[str, object]) -> None:
    dash = service.get("overview")
    assert [s.error for s in service.summaries()] == [None, None]
    assert service.filter_options("overview", "status") == [
        "completed",
        "placed",
        "return_pending",
        "returned",
        "shipped",
    ]
    for widget in dash.spec.widgets:
        if widget.type == "markdown" or widget.id is None:
            continue
        result = service.query_widget("overview", widget.id, filters)
        assert result.columns, widget.id
    pie = service.query_widget("overview", "revenue_by_payment_method", filters)
    assert [c.name for c in pie.columns] == ["method", "amount"]
    weekly = service.query_widget("overview", "weekly_orders_by_status", filters)
    assert weekly.columns[0].name == "week"
    table = service.query_widget("overview", "recent_orders", filters)
    assert [c.name for c in table.columns] == [
        "order_id",
        "order_date",
        "customer",
        "status",
        "amount",
    ]


def test_overview_values(service: DashboardService) -> None:
    orders = service.query_widget("overview", "orders")
    assert orders.rows == [[200]]
    shipped = service.query_widget("overview", "orders", {"status": "shipped"})
    assert shipped.rows == [[40]]
    weekly = service.query_widget("overview", "weekly_orders_by_status")
    assert [c.name for c in weekly.columns][1:] == sorted(
        ["completed", "placed", "return_pending", "returned", "shipped"]
    )
    aov = service.query_widget("overview", "average_order_value", {"status": "placed"})
    assert len(aov.rows[0]) == 2


def test_customers_widgets_run(service: DashboardService) -> None:
    dash = service.get("customers")
    assert dash.sql["top_customers"].lstrip().startswith("-- Used by")
    for widget in dash.spec.widgets:
        assert widget.id is not None
        result = service.query_widget("customers", widget.id, {"min_orders": 10})
        assert result.columns, widget.id
    assert service.query_widget("customers", "customers").rows == [[20]]
