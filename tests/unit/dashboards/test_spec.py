from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from platybus.config.schema import json_schemas
from platybus_dashboards import plugin
from platybus_dashboards.spec import (
    AreaWidget,
    BarWidget,
    DashboardSpec,
    DateRange,
    KpiWidget,
    LineWidget,
    MarkdownWidget,
    PieWidget,
    TableWidget,
    parse_duration,
    slugify,
)


def spec(**data: Any) -> DashboardSpec:
    return DashboardSpec.model_validate({"title": "T", **data})


def test_every_widget_type_validates_with_defaults() -> None:
    dash = spec(
        widgets=[
            {"type": "kpi", "title": "Revenue", "sql": "select 1"},
            {"type": "line", "title": "Line", "sql": "select 1, 2", "x": "a", "y": "b"},
            {"type": "bar", "sql": "select 1", "stack": True, "horizontal": True},
            {"type": "area", "sql": "select 1", "y": ["a", "b"]},
            {"type": "pie", "sql": "select 'a', 1", "label": "l", "value": "v"},
            {"type": "table", "sql_file": "queries/x.sql", "columns": ["a"], "page_size": 10},
            {"type": "markdown", "content": "# Hi"},
        ]
    )
    kinds = [type(w) for w in dash.widgets]
    assert kinds == [
        KpiWidget,
        LineWidget,
        BarWidget,
        AreaWidget,
        PieWidget,
        TableWidget,
        MarkdownWidget,
    ]
    assert [w.width for w in dash.widgets] == [3, 6, 6, 6, 6, 12, 12]
    assert [w.id for w in dash.widgets] == [
        "revenue",
        "line",
        "widget_3",
        "widget_4",
        "widget_5",
        "widget_6",
        "widget_7",
    ]
    assert isinstance(dash.widgets[3], AreaWidget)
    assert dash.widgets[3].y_columns == ["a", "b"]
    assert not MarkdownWidget.queryable


def test_widget_ids_are_unique_and_explicit_ids_win() -> None:
    dash = spec(
        widgets=[
            {"type": "kpi", "title": "Revenue", "sql": "select 1"},
            {"type": "kpi", "title": "Revenue", "sql": "select 2"},
            {"type": "kpi", "id": "revenue_2", "sql": "select 3"},
        ]
    )
    assert [w.id for w in dash.widgets] == ["revenue", "revenue_3", "revenue_2"]
    with pytest.raises(ValidationError, match="duplicate widget ids"):
        spec(
            widgets=[
                {"type": "kpi", "id": "a", "sql": "select 1"},
                {"type": "kpi", "id": "a", "sql": "select 1"},
            ]
        )


@pytest.mark.parametrize(
    ("widget", "message"),
    [
        ({"type": "kpi"}, "exactly one of sql or sql_file"),
        ({"type": "kpi", "sql": "select 1", "sql_file": "a.sql"}, "exactly one"),
        ({"type": "kpi", "sql": "  "}, "must not be empty"),
        ({"type": "kpi", "sql": "select 1", "format": "money"}, "format"),
        ({"type": "kpi", "sql": "select 1", "width": 13}, "width"),
        ({"type": "line", "sql": "select 1", "series": "s", "y": ["a", "b"]}, "series requires"),
        ({"type": "line", "sql": "select 1", "series": "d", "x": "d"}, "must be different"),
        ({"type": "table", "sql": "select 1", "page_size": 0}, "page_size"),
        ({"type": "markdown"}, "content"),
        ({"type": "markdown", "content": "x", "sql": "select 1"}, "sql"),
        ({"type": "gauge", "sql": "select 1"}, "gauge"),
        ({"type": "kpi", "sql": "select 1", "colour": "red"}, "colour"),
    ],
)
def test_invalid_widgets(widget: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        spec(widgets=[widget])


def test_filters() -> None:
    dash = spec(
        refresh="5m",
        filters=[
            {"name": "period", "type": "daterange", "default": "last_30_days"},
            {
                "name": "range2",
                "type": "daterange",
                "default": {"from": "2024-01-01", "to": "2024-02-01"},
            },
            {"name": "status", "type": "select", "options_sql": "select 1"},
            {"name": "n", "type": "number", "default": 3},
        ],
    )
    assert dash.refresh_seconds == 300
    assert dash.filters[0].param_names == ("period_from", "period_to")
    assert isinstance(dash.filters[1].default, DateRange)
    assert dash.filter("status") is not None
    assert dash.filter("nope") is None


@pytest.mark.parametrize(
    ("flt", "message"),
    [
        ({"name": "p", "type": "daterange", "default": "last_week"}, "daterange default"),
        ({"name": "p", "type": "text", "options": ["a"]}, "only allowed for select"),
        ({"name": "p", "type": "select", "options": ["a"], "options_sql": "select 1"}, "not both"),
        ({"name": "p", "type": "number", "default": "x"}, "must be a number"),
        (
            {"name": "p", "type": "text", "default": {"from": "2024-01-01", "to": "2024-01-02"}},
            "only",
        ),
        (
            {
                "name": "p",
                "type": "daterange",
                "default": {"from": "2024-02-01", "to": "2024-01-01"},
            },
            "before",
        ),
        ({"name": "bad name", "type": "text"}, "pattern"),
    ],
)
def test_invalid_filters(flt: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        spec(filters=[flt])


def test_filter_name_and_param_clashes() -> None:
    with pytest.raises(ValidationError, match="duplicate filter names"):
        spec(filters=[{"name": "a", "type": "text"}, {"name": "a", "type": "text"}])
    with pytest.raises(ValidationError, match="same parameter"):
        spec(
            filters=[
                {"name": "p", "type": "daterange"},
                {"name": "p_from", "type": "text"},
            ]
        )


def test_refresh_duration() -> None:
    assert parse_duration("30s") == 30
    assert parse_duration("1h") == 3600
    assert parse_duration("2d") == 172800
    with pytest.raises(ValidationError):
        spec(refresh="soon")
    with pytest.raises(ValidationError, match="at least 1s"):
        spec(refresh="0s")
    with pytest.raises(ValueError, match="invalid duration"):
        parse_duration("5 minutes")


def test_slugify() -> None:
    assert slugify("Daily revenue (USD)") == "daily_revenue_usd"
    assert slugify("!!!") == ""


def test_json_schema_includes_dashboard() -> None:
    schema = json_schemas(plugin.schemas)["dashboard"]
    assert schema["title"] == "DashboardSpec"
    assert "widgets" in schema["properties"]
