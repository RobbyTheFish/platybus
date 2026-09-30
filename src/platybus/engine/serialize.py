"""Serialize Arrow results to JSON-friendly rows, CSV and Parquet."""

from __future__ import annotations

import base64
import io
import math
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

ExportFormat = Literal["json", "csv", "parquet"]


def json_value(value: Any) -> Any:
    """Convert one Python value from Arrow into something ``json.dumps`` accepts."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        # Arrow maps come back as lists of (key, value) tuples
        return [json_value(v) for v in value]
    return str(value)


def to_json_rows(table: pa.Table) -> list[list[Any]]:
    """Row-major list of JSON-ready values."""
    columns = [[json_value(v) for v in col.to_pylist()] for col in table.columns]
    return [list(row) for row in zip(*columns, strict=True)] if columns else []


def _csv_safe(table: pa.Table) -> pa.Table:
    """Cast types the Arrow CSV writer cannot handle (nested, binary) to strings."""
    arrays = []
    for col in table.columns:
        t = col.type
        if pa.types.is_nested(t) or pa.types.is_binary(t) or pa.types.is_large_binary(t):
            arrays.append(
                pa.array([None if v is None else str(json_value(v)) for v in col.to_pylist()])
            )
        else:
            arrays.append(col)
    return pa.table(arrays, names=table.column_names)


def to_csv_bytes(table: pa.Table) -> bytes:
    sink = io.BytesIO()
    pacsv.write_csv(_csv_safe(table), sink)
    return sink.getvalue()


def to_parquet_bytes(table: pa.Table) -> bytes:
    sink = io.BytesIO()
    pq.write_table(table, sink)
    return sink.getvalue()
