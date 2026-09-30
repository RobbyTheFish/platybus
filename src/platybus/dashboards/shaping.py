"""Reshape query results into what each widget type renders.

The UI stays dumb: after shaping, charts get ``[x, series...]`` columns, pies get
``[label, value]``, KPIs get ``[value, compare?]`` and tables get the selected columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from platybus.config.dashboards import (
    ChartWidget,
    DataWidget,
    KpiWidget,
    PieWidget,
    TableWidget,
)
from platybus.engine import Column
from platybus.errors import InvalidRequestError

#: Upper bound on series produced by a ``series`` pivot (keeps charts readable).
MAX_SERIES = 50


@dataclass(frozen=True)
class Shaped:
    columns: list[Column]
    rows: list[list[Any]]


def _index(widget: DataWidget, columns: list[Column], name: str, role: str) -> int:
    for i, col in enumerate(columns):
        if col.name == name:
            return i
    available = ", ".join(c.name for c in columns) or "none"
    raise InvalidRequestError(
        f"widget '{widget.id}': {role} column '{name}' is not in the result "
        f"(available: {available})"
    )


def _select(columns: list[Column], rows: list[list[Any]], indexes: list[int]) -> Shaped:
    return Shaped([columns[i] for i in indexes], [[row[i] for i in indexes] for row in rows])


def _series_name(value: Any) -> str:
    return "(null)" if value is None else str(value)


def _chart(widget: ChartWidget, columns: list[Column], rows: list[list[Any]]) -> Shaped:
    if not columns:
        return Shaped(columns, rows)
    xi = _index(widget, columns, widget.x, "x") if widget.x else 0
    si = _index(widget, columns, widget.series, "series") if widget.series else None
    wanted = widget.y_columns
    if wanted is not None:
        yis = [_index(widget, columns, name, "y") for name in wanted]
    else:
        yis = [i for i in range(len(columns)) if i not in (xi, si)]
    if si is None:
        return _select(columns, rows, [xi, *yis])
    if len(yis) != 1:
        raise InvalidRequestError(
            f"widget '{widget.id}': series pivot needs exactly one y column, got {len(yis)}"
        )
    yi = yis[0]
    # long → wide: one output column per distinct series value, x in first-seen order
    series: dict[str, int] = {}
    by_x: dict[Any, dict[str, Any]] = {}
    for row in rows:
        name = _series_name(row[si])
        if name not in series:
            if len(series) >= MAX_SERIES:
                raise InvalidRequestError(
                    f"widget '{widget.id}': more than {MAX_SERIES} distinct values in "
                    f"series column '{columns[si].name}'"
                )
            series[name] = len(series)
        by_x.setdefault(row[xi], {})[name] = row[yi]
    out_columns = [columns[xi], *(Column(name, columns[yi].type) for name in series)]
    out_rows = [[x, *(values.get(name) for name in series)] for x, values in by_x.items()]
    return Shaped(out_columns, out_rows)


def shape(widget: DataWidget, columns: list[Column], rows: list[list[Any]]) -> Shaped:
    """Apply the widget's column mapping (and pivot) to a JSON-ready result."""
    if isinstance(widget, KpiWidget):
        if not columns:
            return Shaped(columns, rows)
        indexes = [_index(widget, columns, widget.value, "value") if widget.value else 0]
        if widget.compare:
            indexes.append(_index(widget, columns, widget.compare, "compare"))
        return _select(columns, rows[:1], indexes)
    if isinstance(widget, ChartWidget):
        return _chart(widget, columns, rows)
    if isinstance(widget, PieWidget):
        if len(columns) < 2 and not (widget.label and widget.value):
            raise InvalidRequestError(
                f"widget '{widget.id}': a pie needs a label and a value column"
            )
        li = _index(widget, columns, widget.label, "label") if widget.label else 0
        vi = _index(widget, columns, widget.value, "value") if widget.value else 1
        return _select(columns, rows, [li, vi])
    if isinstance(widget, TableWidget) and widget.columns:
        return _select(
            columns, rows, [_index(widget, columns, name, "table") for name in widget.columns]
        )
    return Shaped(columns, rows)
