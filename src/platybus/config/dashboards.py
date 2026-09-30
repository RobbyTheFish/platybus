"""``dashboards/*.yml`` — dashboards as code (YAML + SQL).

A dashboard has filters (bound into widget SQL as ``:name`` parameters) and a list of
widgets laid out on a 12-column grid. Data widgets take their query from ``sql`` or
``sql_file``; the ``markdown`` widget renders static text.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import Field, field_validator, model_validator

from platybus.config.base import StrictModel

IDENT_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"
WIDGET_ID_PATTERN = r"^[A-Za-z0-9_\-]{1,64}$"
DURATION_PATTERN = r"^\s*\d+\s*(s|m|h|d)\s*$"

_DURATION = re.compile(r"^\s*(\d+)\s*(s|m|h|d)\s*$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}

#: Relative date ranges accepted as a ``daterange`` filter value or default.
DATERANGE_PRESETS = (
    "all_time",
    "today",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "last_365_days",
    "this_month",
    "this_year",
)
DateRangePreset = Literal[
    "all_time",
    "today",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "last_365_days",
    "this_month",
    "this_year",
]


def parse_duration(value: str) -> int:
    """``30s`` / ``5m`` / ``1h`` / ``1d`` → seconds."""
    match = _DURATION.match(value)
    if match is None:
        raise ValueError(f"invalid duration {value!r} (expected e.g. 30s, 5m, 1h)")
    return int(match.group(1)) * _UNIT_SECONDS[match.group(2)]


def slugify(text: str) -> str:
    """``Daily revenue (USD)`` → ``daily_revenue_usd``."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:64]


# --------------------------------------------------------------------------- filters
class DateRange(StrictModel):
    """An explicit, inclusive date range."""

    from_: date = Field(..., alias="from", description="First day (inclusive).")
    to: date = Field(..., description="Last day (inclusive).")

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.to < self.from_:
            raise ValueError("'to' must not be before 'from'")
        return self


type FilterScalar = str | int | float | bool
type FilterDefault = DateRangePreset | DateRange | FilterScalar


class FilterSpec(StrictModel):
    """A dashboard filter, bound into widget SQL as ``:name``.

    A ``daterange`` filter named ``period`` provides ``:period_from`` and ``:period_to``.
    """

    name: Annotated[str, Field(pattern=IDENT_PATTERN, max_length=64)] = Field(
        ..., description="Parameter name used in SQL as :name."
    )
    type: Literal["daterange", "select", "text", "number"] = Field(
        ..., description="Input kind shown in the filter bar."
    )
    label: str | None = Field(None, description="Label in the UI (default: the name).")
    default: FilterDefault | None = Field(
        None,
        description="Initial value. daterange: a preset (all_time, today, last_7_days, "
        "last_30_days, last_90_days, last_365_days, this_month, this_year) or {from, to}; "
        "empty = all_time. Other types: empty = no value (the parameter is NULL).",
    )
    options: list[FilterScalar] | None = Field(
        None, description="Static choices of a select filter."
    )
    options_sql: str | None = Field(
        None,
        description="Read-only query whose first column provides the choices of a select "
        "filter (distinct values, in query order).",
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.type != "select" and (self.options is not None or self.options_sql is not None):
            raise ValueError("options / options_sql are only allowed for select filters")
        if self.options is not None and self.options_sql is not None:
            raise ValueError("use either options or options_sql, not both")
        if self.type == "daterange":
            if (
                self.default is not None
                and not isinstance(self.default, DateRange)
                and self.default not in DATERANGE_PRESETS
            ):
                raise ValueError(
                    f"daterange default must be one of {', '.join(DATERANGE_PRESETS)} "
                    "or {from, to}"
                )
        elif isinstance(self.default, DateRange):
            raise ValueError("{from, to} defaults are only allowed for daterange filters")
        if (
            self.type == "number"
            and self.default is not None
            and (isinstance(self.default, bool) or not isinstance(self.default, int | float))
        ):
            raise ValueError("number filter default must be a number")
        return self

    @property
    def param_names(self) -> tuple[str, ...]:
        """SQL parameters this filter provides."""
        if self.type == "daterange":
            return (f"{self.name}_from", f"{self.name}_to")
        return (self.name,)


# --------------------------------------------------------------------------- widgets
class WidgetBase(StrictModel):
    """Fields shared by every widget."""

    queryable: ClassVar[bool] = True

    id: Annotated[str, Field(pattern=WIDGET_ID_PATTERN)] | None = Field(
        None,
        description="Stable id used in the API (default: slug of the title, or widget_<n>).",
    )
    title: str | None = Field(None, description="Heading of the widget card.")
    description: str | None = Field(None, description="Help text shown under the title.")
    width: Annotated[int, Field(ge=1, le=12)] = Field(
        12, description="Grid columns out of 12 (collapses to full width on small screens)."
    )
    height: Annotated[int, Field(ge=60, le=2000)] | None = Field(
        None, description="Body height in pixels (default depends on the widget type)."
    )


class DataWidget(WidgetBase):
    """A widget backed by a read-only SQL query."""

    sql: str | None = Field(None, description="Query; filters are available as :name parameters.")
    sql_file: str | None = Field(
        None,
        description="Path of a .sql file relative to the project root "
        "(e.g. queries/top_customers.sql). Use instead of sql.",
    )

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.sql is None) == (self.sql_file is None):
            raise ValueError("exactly one of sql or sql_file is required")
        if self.sql is not None and not self.sql.strip():
            raise ValueError("sql must not be empty")
        return self


class KpiWidget(DataWidget):
    """A single big number, optionally compared with a previous value."""

    type: Literal["kpi"] = "kpi"
    width: Annotated[int, Field(ge=1, le=12)] = Field(3, description="Grid columns out of 12.")
    value: str | None = Field(None, description="Column with the value (default: first column).")
    format: Literal["number", "currency", "percent"] = Field(
        "number", description="Number formatting; percent expects a ratio (0.25 = 25%)."
    )
    currency: str = Field("USD", description="ISO currency code for format: currency.")
    decimals: Annotated[int, Field(ge=0, le=10)] | None = Field(
        None, description="Fixed number of decimals (default: automatic)."
    )
    prefix: str | None = Field(None, description="Text before the value.")
    suffix: str | None = Field(None, description="Text after the value.")
    compare: str | None = Field(
        None, description="Column with a reference value; the UI shows the relative change."
    )


class ChartWidget(DataWidget):
    """Fields shared by x/y charts."""

    width: Annotated[int, Field(ge=1, le=12)] = Field(6, description="Grid columns out of 12.")
    x: str | None = Field(None, description="Column for the x axis (default: first column).")
    y: str | list[str] | None = Field(
        None, description="Column(s) plotted as series (default: all other columns)."
    )
    series: str | None = Field(
        None,
        description="Column whose distinct values become separate series (long → wide pivot); "
        "requires a single y column.",
    )

    @model_validator(mode="after")
    def _check_series(self) -> Self:
        if self.series is not None:
            if isinstance(self.y, list) and len(self.y) != 1:
                raise ValueError("series requires exactly one y column")
            if self.series == self.x:
                raise ValueError("series and x must be different columns")
        return self

    @property
    def y_columns(self) -> list[str] | None:
        if self.y is None:
            return None
        return [self.y] if isinstance(self.y, str) else list(self.y)


class LineWidget(ChartWidget):
    """Line chart, typically over time."""

    type: Literal["line"] = "line"
    smooth: bool = Field(False, description="Draw smoothed lines.")


class BarWidget(ChartWidget):
    """Bar chart."""

    type: Literal["bar"] = "bar"
    stack: bool = Field(False, description="Stack series on top of each other.")
    horizontal: bool = Field(False, description="Draw horizontal bars (categories on y).")


class AreaWidget(ChartWidget):
    """Filled line chart."""

    type: Literal["area"] = "area"
    stack: bool = Field(False, description="Stack series on top of each other.")
    smooth: bool = Field(False, description="Draw smoothed lines.")


class PieWidget(DataWidget):
    """Pie / donut chart of parts of a whole."""

    type: Literal["pie"] = "pie"
    width: Annotated[int, Field(ge=1, le=12)] = Field(6, description="Grid columns out of 12.")
    label: str | None = Field(None, description="Column with slice names (default: first).")
    value: str | None = Field(None, description="Column with slice sizes (default: second).")
    donut: bool = Field(True, description="Draw as a donut (ring) instead of a full pie.")


class TableWidget(DataWidget):
    """Paginated result table."""

    type: Literal["table"] = "table"
    columns: list[str] | None = Field(
        None, description="Columns to show, in this order (default: all)."
    )
    page_size: Annotated[int, Field(ge=1, le=1000)] = Field(25, description="Rows per page.")


class MarkdownWidget(WidgetBase):
    """Static Markdown text (not queryable)."""

    queryable: ClassVar[bool] = False

    type: Literal["markdown"] = "markdown"
    content: str = Field(..., description="Markdown text (rendered sanitized, no raw HTML).")


Widget = Annotated[
    KpiWidget | LineWidget | BarWidget | AreaWidget | PieWidget | TableWidget | MarkdownWidget,
    Field(discriminator="type"),
]
WIDGET_TYPES: tuple[str, ...] = ("kpi", "line", "bar", "area", "pie", "table", "markdown")


# --------------------------------------------------------------------------- dashboard
class DashboardSpec(StrictModel):
    """Root model of ``dashboards/<id>.yml``."""

    title: str = Field(..., min_length=1, description="Dashboard title.")
    description: str | None = Field(None, description="Subtitle shown under the title.")
    refresh: Annotated[str, Field(pattern=DURATION_PATTERN)] | None = Field(
        None,
        description="Auto-refresh interval in the UI and result cache TTL, e.g. 30s, 5m, 1h.",
    )
    filters: list[FilterSpec] = Field(default_factory=list, description="Filter bar inputs.")
    widgets: list[Widget] = Field(default_factory=list, description="Widgets in grid order.")

    @model_validator(mode="before")
    @classmethod
    def _assign_widget_ids(cls, data: Any) -> Any:
        """Give every widget a unique id (explicit, slug of title, or ``widget_<n>``)."""
        if not isinstance(data, dict) or not isinstance(data.get("widgets"), list):
            return data
        explicit = {
            w["id"] for w in data["widgets"] if isinstance(w, dict) and isinstance(w.get("id"), str)
        }
        used: set[str] = set()
        widgets: list[Any] = []
        for index, widget in enumerate(data["widgets"], start=1):
            if not isinstance(widget, dict) or widget.get("id") is not None:
                widgets.append(widget)
                if isinstance(widget, dict) and isinstance(widget.get("id"), str):
                    used.add(widget["id"])
                continue
            title = widget.get("title")
            base = slugify(title) if isinstance(title, str) else ""
            base = base or f"widget_{index}"
            candidate, n = base, 2
            while candidate in used or candidate in explicit:
                candidate = f"{base}_{n}"
                n += 1
            used.add(candidate)
            widgets.append({**widget, "id": candidate})
        return {**data, "widgets": widgets}

    @field_validator("refresh")
    @classmethod
    def _positive_refresh(cls, value: str | None) -> str | None:
        if value is not None and parse_duration(value) < 1:
            raise ValueError("refresh must be at least 1s")
        return value

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [f.name for f in self.filters]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate filter names: {', '.join(dupes)}")
        ids = [w.id for w in self.widgets]
        dupes = sorted({i for i in ids if i is not None and ids.count(i) > 1})
        if dupes:
            raise ValueError(f"duplicate widget ids: {', '.join(dupes)}")
        params = [p for f in self.filters for p in f.param_names]
        clashes = sorted({p for p in params if params.count(p) > 1})
        if clashes:
            raise ValueError(f"filters provide the same parameter twice: {', '.join(clashes)}")
        return self

    @property
    def refresh_seconds(self) -> int | None:
        return parse_duration(self.refresh) if self.refresh else None

    def widget(
        self, widget_id: str
    ) -> (
        KpiWidget
        | LineWidget
        | BarWidget
        | AreaWidget
        | (PieWidget | TableWidget | MarkdownWidget)
        | None
    ):
        return next((w for w in self.widgets if w.id == widget_id), None)

    def filter(self, name: str) -> FilterSpec | None:
        return next((f for f in self.filters if f.name == name), None)
