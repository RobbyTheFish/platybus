"""Which Spark result types reach DuckDB as they are, and which are converted first.

Types are read from the JSON form of a Spark schema (``StructType.jsonValue()``): simple
types are strings (``"integer"``, ``"decimal(10,2)"``, ``"timestamp_ntz"``), complex types
are objects (``{"type": "array", "elementType": ...}``). Working on that form keeps this
module free of ``pyspark`` imports and testable without it.

Everything Arrow carries in a shape DuckDB and every store can hold is kept, including
nested ``STRUCT``/``ARRAY``/``MAP``. The rest is converted in Spark, before the result
leaves the cluster:

- ``VARIANT`` (Spark 4), and nested types that contain one, become JSON text (``to_json``);
- intervals, ``NULL``-typed columns and types this module does not know become ``STRING``.
"""

from __future__ import annotations

import re
from typing import Any

#: Simple types Arrow carries as they are (``decimal(p,s)``, ``char(n)``, ``varchar(n)``
#: and ``time(p)`` are matched by prefix).
KEPT_SIMPLE = frozenset(
    {
        "boolean",
        "byte",
        "short",
        "integer",
        "long",
        "float",
        "double",
        "string",
        "binary",
        "date",
        "timestamp",
        "timestamp_ntz",
    }
)
_PARAMETRIZED = re.compile(r"^(decimal|char|varchar|time)\(\s*\d+(\s*,\s*\d+)?\s*\)$")


def _simple_kept(name: str) -> bool:
    return name in KEPT_SIMPLE or bool(_PARAMETRIZED.match(name))


def contains_variant(spark_type: Any) -> bool:
    """True when ``spark_type`` is or contains ``VARIANT``."""
    if isinstance(spark_type, str):
        return spark_type == "variant"
    if isinstance(spark_type, dict):
        kind = spark_type.get("type")
        if kind == "array":
            return contains_variant(spark_type.get("elementType"))
        if kind == "map":
            return contains_variant(spark_type.get("keyType")) or contains_variant(
                spark_type.get("valueType")
            )
        if kind == "struct":
            return any(contains_variant(f.get("type")) for f in spark_type.get("fields", []))
    return False


def is_kept(spark_type: Any) -> bool:
    """True when a column of this type reaches DuckDB without conversion."""
    if isinstance(spark_type, str):
        return _simple_kept(spark_type)
    if isinstance(spark_type, dict):
        kind = spark_type.get("type")
        if kind == "array":
            return is_kept(spark_type.get("elementType"))
        if kind == "map":
            return is_kept(spark_type.get("keyType")) and is_kept(spark_type.get("valueType"))
        if kind == "struct":
            return all(is_kept(f.get("type")) for f in spark_type.get("fields", []))
    return False


def conversion(spark_type: Any) -> str | None:
    """``"json"``, ``"string"`` or ``None`` (keep) for a result column of this type."""
    if is_kept(spark_type):
        return None
    if contains_variant(spark_type) or isinstance(spark_type, dict):
        return "json"
    return "string"


def sql_type(spark_type: Any) -> str:
    """The type as Spark SQL writes it, for ``CAST(:cursor AS <type>)`` (simple types)."""
    if not isinstance(spark_type, str):
        raise ValueError(f"not a simple Spark type: {spark_type!r}")
    return {"timestamp_ntz": "TIMESTAMP_NTZ", "long": "BIGINT", "integer": "INT"}.get(
        spark_type, spark_type.upper()
    )


def type_family(spark_type: Any) -> str:
    """``"timestamp"``, ``"timestamp_ntz"``, ``"date"``, ``"number"`` or ``"other"``."""
    if not isinstance(spark_type, str):
        return "other"
    if spark_type in ("timestamp", "timestamp_ntz", "date"):
        return spark_type
    if spark_type in ("byte", "short", "integer", "long", "float", "double") or (
        spark_type.startswith("decimal(")
    ):
        return "number"
    return "other"
