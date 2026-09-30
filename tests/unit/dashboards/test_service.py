from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from platybus.config import Project
from platybus.config.dashboards import DashboardSpec
from platybus.dashboards import DashboardService, TTLCache
from platybus.dashboards.shaping import shape
from platybus.engine import Column, Engine
from platybus.errors import ConfigError, InvalidRequestError, NotFoundError, QueryError


def write(project: Project, name: str, text: str) -> Path:
    path = project.dashboards_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def service(project: Project, engine: Engine) -> DashboardService:
    return DashboardService(project, engine, today=lambda: date(2024, 1, 31))


@pytest.fixture
def sales_tables(engine: Engine) -> None:
    """Tables the default template's sales.yml reads (normally built by the demo pipeline)."""
    engine.run(
        "create table marts.sales_daily as "
        "select d::date as day, 2::bigint as orders, 10.5::decimal(12,2) as revenue "
        "from range(date '2024-01-01', date '2024-01-11', interval 1 day) t(d)"
    )
    engine.run(
        "create table staging.stg_orders as "
        "select * from (values (1, 'ann', 10.0), (2, 'bob', 5.0), (3, 'ann', 1.0)) "
        "t(id, customer, amount)"
    )


def test_default_template_dashboard_renders(service: DashboardService, sales_tables: None) -> None:
    [summary] = service.summaries()
    assert (summary.id, summary.title, summary.widget_count, summary.error) == (
        "sales",
        "Sales",
        4,
        None,
    )
    dash = service.get("sales")
    ids = [w.id for w in dash.spec.widgets]
    assert ids == ["revenue", "orders", "daily_revenue", "orders_by_customer"]
    revenue = service.query_widget("sales", "revenue")
    assert revenue.rows == [[105.0]]
    assert revenue.params == {"period_from": "1900-01-01", "period_to": "2999-12-31"}
    line = service.query_widget(
        "sales", "daily_revenue", {"period": {"from": "2024-01-02", "to": "2024-01-04"}}
    )
    assert [c.name for c in line.columns] == ["day", "revenue"]
    assert [r[0] for r in line.rows] == ["2024-01-02", "2024-01-03", "2024-01-04"]
    table = service.query_widget("sales", "orders_by_customer")
    assert table.rows[0] == ["ann", 2, 11.0]
    assert table.params == {}


def test_cache_hit_force_and_snapshot_invalidation(
    service: DashboardService, engine: Engine, sales_tables: None
) -> None:
    first = service.query_widget("sales", "orders")
    assert first.cached is False
    assert first.snapshot_id is not None
    second = service.query_widget("sales", "orders")
    assert second.cached is True
    assert second.rows == first.rows
    assert service.query_widget("sales", "orders", force=True).cached is False
    # different filter values are cached separately
    other = service.query_widget("sales", "orders", {"period": "last_7_days"})
    assert other.cached is False
    assert other.rows == [[None]]
    # a new lake snapshot invalidates the cached result
    engine.run("insert into marts.sales_daily values (date '2024-01-20', 100, 1)")
    fresh = service.query_widget("sales", "orders")
    assert fresh.cached is False
    assert fresh.snapshot_id is not None
    assert fresh.snapshot_id > first.snapshot_id
    assert fresh.rows == [[120]]


def test_cache_ttl_expiry() -> None:
    now = [0.0]
    cache: TTLCache[int] = TTLCache(max_entries=2, clock=lambda: now[0])
    cache.set("a", 1, ttl=10)
    assert cache.get("a") == 1
    now[0] = 11
    assert cache.get("a") is None
    cache.set("a", 1, ttl=10)
    cache.set("b", 2, ttl=10)
    cache.set("c", 3, ttl=10)
    assert cache.get("a") is None  # evicted (LRU, max 2)
    assert len(cache) == 2
    cache.set("z", 0, ttl=0)
    assert cache.get("z") is None
    cache.clear()
    assert len(cache) == 0


def test_sql_file_filters_and_options(service: DashboardService, project: Project) -> None:
    (project.root / "queries").mkdir()
    (project.root / "queries" / "q.sql").write_text(
        "select :status as s, :n::int + 1 as n, ':n' as literal", encoding="utf-8"
    )
    write(
        project,
        "ops.yaml",
        """
title: Ops
refresh: 30s
filters:
  - {name: status, type: select, options_sql: "from (values ('b'), ('a'), (null), ('b')) t(x)"}
  - {name: kind, type: select, options: [x, y], default: x}
  - {name: n, type: number, default: 1}
  - {name: q, type: text}
widgets:
  - {type: table, id: t, sql_file: queries/q.sql}
  - {type: markdown, id: md, content: "hello"}
""",
    )
    dash = service.get("ops")
    assert dash.sql["t"].startswith("select :status")
    result = service.query_widget("ops", "t", {"status": "a", "n": 41})
    assert result.rows == [["a", 42, ":n"]]
    assert result.params == {"status": "a", "n": 41}
    assert service.filter_options("ops", "status") == ["b", "a"]
    assert service.filter_options("ops", "kind") == ["x", "y"]
    with pytest.raises(InvalidRequestError, match="has no query"):
        service.query_widget("ops", "md")
    with pytest.raises(InvalidRequestError, match="not a select"):
        service.filter_options("ops", "n")
    with pytest.raises(NotFoundError):
        service.filter_options("ops", "missing")
    with pytest.raises(NotFoundError):
        service.query_widget("ops", "missing")
    with pytest.raises(NotFoundError):
        service.get("missing")


def test_widget_sql_is_read_only(service: DashboardService, project: Project) -> None:
    write(
        project,
        "bad.yml",
        "title: Bad\nwidgets:\n  - {type: table, id: t, sql: 'drop table marts.x'}\n",
    )
    with pytest.raises(InvalidRequestError, match="only SELECT"):
        service.query_widget("bad", "t")


def test_broken_dashboards_are_listed_with_error(
    service: DashboardService, project: Project
) -> None:
    write(project, "a_broken.yml", "title: X\nwidgets:\n  - {type: gauge, sql: 'select 1'}\n")
    write(project, "b_syntax.yml", "title: [unclosed\n")
    write(project, "c_empty.yml", "")
    write(project, "d_file.yml", "title: F\nwidgets:\n  - {type: kpi, sql_file: nope.sql}\n")
    write(project, "e_escape.yml", "title: F\nwidgets:\n  - {type: kpi, sql_file: ../x.sql}\n")
    summaries = {s.id: s for s in service.summaries()}
    assert summaries["sales"].error is None
    assert "gauge" in (summaries["a_broken"].error or "")
    assert "invalid YAML" in (summaries["b_syntax"].error or "")
    assert "mapping" in (summaries["c_empty"].error or "")
    assert "not found" in (summaries["d_file"].error or "")
    assert "inside the project" in (summaries["e_escape"].error or "")
    with pytest.raises(ConfigError):
        service.get("a_broken")


def test_query_errors_propagate(service: DashboardService, project: Project) -> None:
    write(
        project, "q.yml", "title: Q\nwidgets:\n  - {type: kpi, id: k, sql: 'select * from nope'}\n"
    )
    with pytest.raises(QueryError):
        service.query_widget("q", "k")


# ------------------------------------------------------------------ shaping
COLS = [Column("day", "DATE"), Column("status", "VARCHAR"), Column("amount", "DOUBLE")]
ROWS: list[list[object]] = [
    ["d1", "placed", 1.0],
    ["d1", "shipped", 2.0],
    ["d2", "placed", 3.0],
    ["d3", None, 4.0],
]


def widget(data: dict[str, object]) -> object:
    return DashboardSpec.model_validate({"title": "T", "widgets": [data]}).widgets[0]


def test_shape_series_pivot() -> None:
    w = widget({"type": "bar", "sql": "x", "x": "day", "y": "amount", "series": "status"})
    shaped = shape(w, COLS, ROWS)  # type: ignore[arg-type]
    assert [c.name for c in shaped.columns] == ["day", "placed", "shipped", "(null)"]
    assert shaped.columns[1].type == "DOUBLE"
    assert shaped.rows == [["d1", 1.0, 2.0, None], ["d2", 3.0, None, None], ["d3", None, None, 4.0]]


def test_shape_defaults_and_selection() -> None:
    line = widget({"type": "line", "sql": "x"})
    assert shape(line, COLS, ROWS).columns == COLS  # type: ignore[arg-type]
    line = widget({"type": "line", "sql": "x", "x": "status", "y": ["amount"]})
    assert shape(line, COLS, ROWS).rows[0] == ["placed", 1.0]  # type: ignore[arg-type]
    pie = widget({"type": "pie", "sql": "x", "label": "status", "value": "amount"})
    assert shape(pie, COLS, ROWS).rows[1] == ["shipped", 2.0]  # type: ignore[arg-type]
    kpi = widget({"type": "kpi", "sql": "x", "value": "amount", "compare": "day"})
    shaped = shape(kpi, COLS, ROWS)  # type: ignore[arg-type]
    assert shaped.rows == [[1.0, "d1"]]
    table = widget({"type": "table", "sql": "x", "columns": ["amount", "day"]})
    assert shape(table, COLS, ROWS).rows[0] == [1.0, "d1"]  # type: ignore[arg-type]


def test_shape_missing_column_is_readable() -> None:
    w = widget({"type": "line", "sql": "x", "x": "missing"})
    with pytest.raises(InvalidRequestError, match=r"x column 'missing' .*available: day"):
        shape(w, COLS, ROWS)  # type: ignore[arg-type]
