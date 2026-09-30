"""Filter values → SQL parameters.

Dashboard SQL uses ``:name`` placeholders. :func:`bind_params` rewrites the known ones into
DuckDB named parameters (``$name``) with a small tokenizer, so ``::`` casts, string
literals, quoted identifiers, comments and dollar-quoted strings are left untouched.
Values are always passed as bound parameters, never interpolated into the SQL text.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from platybus.config.dashboards import DATERANGE_PRESETS, DashboardSpec, DateRange, FilterSpec
from platybus.errors import InvalidRequestError

type ParamValue = str | int | float | bool | date | None

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DOLLAR_TAG = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
_IDENT_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")

#: ``all_time`` bounds: wide enough for any real data, still valid DATE values.
ALL_TIME = (date(1900, 1, 1), date(2999, 12, 31))


def _skip_quoted(sql: str, start: int, quote: str, *, backslash: bool = False) -> int:
    """Index just past the literal/identifier opened at ``start`` (doubled quotes escape)."""
    i = start + 1
    n = len(sql)
    while i < n:
        ch = sql[i]
        if backslash and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if i + 1 < n and sql[i + 1] == quote:
                i += 2
                continue
            return i + 1
        i += 1
    return n


def bind_params(sql: str, known: Iterable[str]) -> tuple[str, list[str]]:
    """Rewrite ``:name`` → ``$name`` for names in ``known``.

    Returns the rewritten SQL and the referenced parameter names (first-use order).
    Unknown ``:x`` tokens are kept as-is (e.g. list slices ``arr[1:n]``).
    """
    names = set(known)
    out: list[str] = []
    used: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        prev = sql[i - 1] if i else ""
        if ch in "eE" and i + 1 < n and sql[i + 1] == "'" and prev not in _IDENT_CHARS:
            end = _skip_quoted(sql, i + 1, "'", backslash=True)
            out.append(sql[i:end])
            i = end
        elif ch in "'\"":
            end = _skip_quoted(sql, i, ch)
            out.append(sql[i:end])
            i = end
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end < 0 else end
            out.append(sql[i:end])
            i = end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            end = n if end < 0 else end + 2
            out.append(sql[i:end])
            i = end
        elif ch == "$" and (tag := _DOLLAR_TAG.match(sql, i)) is not None:
            close = sql.find(tag.group(0), tag.end())
            end = n if close < 0 else close + len(tag.group(0))
            out.append(sql[i:end])
            i = end
        elif ch == ":":
            if i + 1 < n and sql[i + 1] == ":":  # ``::type`` cast
                out.append("::")
                i += 2
                continue
            match = _IDENT.match(sql, i + 1)
            if match is not None and match.group(0) in names:
                name = match.group(0)
                out.append("$" + name)
                if name not in used:
                    used.append(name)
                i = match.end()
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), used


def resolve_daterange(value: str | DateRange, today: date) -> tuple[date, date]:
    """A preset name or explicit range → inclusive ``(from, to)`` dates."""
    if isinstance(value, DateRange):
        return value.from_, value.to
    match value:
        case "all_time":
            return ALL_TIME
        case "today":
            return today, today
        case "last_7_days":
            return today - timedelta(days=6), today
        case "last_30_days":
            return today - timedelta(days=29), today
        case "last_90_days":
            return today - timedelta(days=89), today
        case "last_365_days":
            return today - timedelta(days=364), today
        case "this_month":
            return today.replace(day=1), today.replace(day=monthrange(today.year, today.month)[1])
        case "this_year":
            return date(today.year, 1, 1), date(today.year, 12, 31)
    raise InvalidRequestError(
        f"unknown date range {value!r} (expected one of {', '.join(DATERANGE_PRESETS)} "
        "or {from, to})"
    )


def _daterange_value(flt: FilterSpec, raw: Any) -> str | DateRange:
    if raw is None:
        return "all_time"
    if isinstance(raw, DateRange):
        return raw
    if isinstance(raw, str):
        return raw
    if isinstance(raw, Mapping):
        try:
            return DateRange.model_validate(dict(raw))
        except ValidationError as exc:
            msg = "; ".join(str(e["msg"]) for e in exc.errors())
            raise InvalidRequestError(f"filter '{flt.name}': invalid date range: {msg}") from None
    raise InvalidRequestError(f"filter '{flt.name}': expected a preset name or {{from, to}}")


def _scalar_value(flt: FilterSpec, raw: Any) -> ParamValue:
    if raw is None or raw == "":
        return None
    if isinstance(raw, Mapping | DateRange | list):
        raise InvalidRequestError(f"filter '{flt.name}': expected a single value")
    if flt.type == "number":
        if isinstance(raw, bool):
            raise InvalidRequestError(f"filter '{flt.name}': expected a number")
        if isinstance(raw, int | float):
            return raw
        try:
            number = float(str(raw))
        except ValueError:
            raise InvalidRequestError(f"filter '{flt.name}': expected a number") from None
        return int(number) if number.is_integer() and "." not in str(raw) else number
    if flt.type == "text":
        return str(raw)
    # select
    if flt.options is not None and str(raw) not in {str(o) for o in flt.options}:
        raise InvalidRequestError(
            f"filter '{flt.name}': {raw!r} is not one of the options "
            f"({', '.join(str(o) for o in flt.options)})"
        )
    if isinstance(raw, str | int | float | bool):
        return raw
    raise InvalidRequestError(f"filter '{flt.name}': unsupported value")


def resolve_filters(
    spec: DashboardSpec, supplied: Mapping[str, Any], today: date
) -> dict[str, ParamValue]:
    """Supplied filter values (or defaults) → SQL parameter values for every filter."""
    unknown = sorted(set(supplied) - {f.name for f in spec.filters})
    if unknown:
        raise InvalidRequestError(f"unknown filter(s): {', '.join(unknown)}")
    params: dict[str, ParamValue] = {}
    for flt in spec.filters:
        raw = supplied.get(flt.name, flt.default)
        if flt.type == "daterange":
            start, end = resolve_daterange(_daterange_value(flt, raw), today)
            params[f"{flt.name}_from"], params[f"{flt.name}_to"] = start, end
        else:
            params[flt.name] = _scalar_value(flt, raw)
    return params
