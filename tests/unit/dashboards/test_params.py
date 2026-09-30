from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from platybus.config.dashboards import DashboardSpec, DateRange
from platybus.dashboards.params import (
    ALL_TIME,
    bind_params,
    resolve_daterange,
    resolve_filters,
)
from platybus.errors import InvalidRequestError

KNOWN = {"period_from", "period_to", "status", "n"}


@pytest.mark.parametrize(
    ("sql", "expected", "used"),
    [
        (
            "select * from t where d between :period_from and :period_to",
            "select * from t where d between $period_from and $period_to",
            ["period_from", "period_to"],
        ),
        # casts stay casts, also directly after a placeholder
        ("select :period_from::date, x::int", "select $period_from::date, x::int", ["period_from"]),
        ("select '2024-01-01'::date", "select '2024-01-01'::date", []),
        # placeholders inside string literals / identifiers / comments are text
        ("select ':status', \"a:status\" from t", "select ':status', \"a:status\" from t", []),
        ("select 'it''s :status' || :status", "select 'it''s :status' || $status", ["status"]),
        ("select E'\\' :status' , :n", "select E'\\' :status' , $n", ["n"]),
        ("select 1 -- where s = :status\n, :n", "select 1 -- where s = :status\n, $n", ["n"]),
        ("select /* :status */ :n", "select /* :status */ $n", ["n"]),
        ("select $$ :status $$, $q$ :n $q$", "select $$ :status $$, $q$ :n $q$", []),
        # unknown names and slices are kept
        ("select arr[1:2], arr[:other]", "select arr[1:2], arr[:other]", []),
        ("select :status_x", "select :status_x", []),
        # repeated use is reported once
        ("select :n + :n", "select $n + $n", ["n"]),
        # existing DuckDB params untouched
        ("select $n, :n", "select $n, $n", ["n"]),
    ],
)
def test_bind_params(sql: str, expected: str, used: list[str]) -> None:
    assert bind_params(sql, KNOWN) == (expected, used)


def test_bind_params_unterminated_literal_is_left_alone() -> None:
    assert bind_params("select ':n", {"n"}) == ("select ':n", [])


TODAY = date(2024, 3, 15)


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        ("all_time", ALL_TIME),
        ("today", (TODAY, TODAY)),
        ("last_7_days", (date(2024, 3, 9), TODAY)),
        ("last_30_days", (date(2024, 2, 15), TODAY)),
        ("last_90_days", (date(2023, 12, 17), TODAY)),
        ("last_365_days", (date(2023, 3, 17), TODAY)),
        ("this_month", (date(2024, 3, 1), date(2024, 3, 31))),
        ("this_year", (date(2024, 1, 1), date(2024, 12, 31))),
    ],
)
def test_daterange_presets(preset: str, expected: tuple[date, date]) -> None:
    assert resolve_daterange(preset, TODAY) == expected


def test_daterange_explicit_and_unknown() -> None:
    rng = DateRange.model_validate({"from": "2024-01-01", "to": "2024-01-31"})
    assert resolve_daterange(rng, TODAY) == (date(2024, 1, 1), date(2024, 1, 31))
    with pytest.raises(InvalidRequestError, match="unknown date range"):
        resolve_daterange("last_week", TODAY)


SPEC = DashboardSpec.model_validate(
    {
        "title": "T",
        "filters": [
            {"name": "period", "type": "daterange", "default": "this_month"},
            {"name": "status", "type": "select", "options": ["placed", "shipped"]},
            {"name": "region", "type": "select", "options_sql": "select 1", "default": "eu"},
            {"name": "n", "type": "number", "default": 5},
            {"name": "q", "type": "text"},
        ],
    }
)


def test_resolve_filters_defaults() -> None:
    assert resolve_filters(SPEC, {}, TODAY) == {
        "period_from": date(2024, 3, 1),
        "period_to": date(2024, 3, 31),
        "status": None,
        "region": "eu",
        "n": 5,
        "q": None,
    }


def test_resolve_filters_supplied_values() -> None:
    params = resolve_filters(
        SPEC,
        {
            "period": {"from": "2024-01-01", "to": "2024-01-02"},
            "status": "shipped",
            "region": None,
            "n": "7",
            "q": 12,
        },
        TODAY,
    )
    assert params["period_from"] == date(2024, 1, 1)
    assert params["period_to"] == date(2024, 1, 2)
    assert params["status"] == "shipped"
    assert params["region"] is None
    assert params["n"] == 7
    assert params["q"] == "12"
    assert resolve_filters(SPEC, {"n": "2.5", "period": None}, TODAY)["n"] == 2.5
    assert resolve_filters(SPEC, {"period": None}, TODAY)["period_from"] == ALL_TIME[0]


@pytest.mark.parametrize(
    ("supplied", "message"),
    [
        ({"nope": 1}, "unknown filter"),
        ({"status": "lost"}, "not one of the options"),
        ({"n": "abc"}, "expected a number"),
        ({"n": True}, "expected a number"),
        ({"period": {"from": "2024-02-01", "to": "2024-01-01"}}, "invalid date range"),
        ({"period": 3}, "preset name"),
        ({"period": "yesterday-ish"}, "unknown date range"),
        ({"q": {"a": 1}}, "single value"),
    ],
)
def test_resolve_filters_errors(supplied: dict[str, Any], message: str) -> None:
    with pytest.raises(InvalidRequestError, match=message):
        resolve_filters(SPEC, supplied, TODAY)
