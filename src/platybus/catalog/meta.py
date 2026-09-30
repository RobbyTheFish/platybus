"""Platybus service tables in the ``platybus_meta`` schema of the lake.

DuckLake has no primary keys or unique constraints; writers keep rows unique by key.
"""

from __future__ import annotations

META_SCHEMA = "platybus_meta"

#: table -> [(column, DuckDB type)]
META_TABLES: dict[str, list[tuple[str, str]]] = {
    # One row per pipeline run; status: queued | running | success | failed | cancelled.
    "runs": [
        ("run_id", "VARCHAR"),
        ("pipeline", "VARCHAR"),
        ("trigger", "VARCHAR"),
        ("status", "VARCHAR"),
        ("started_at", "TIMESTAMPTZ"),
        ("finished_at", "TIMESTAMPTZ"),
        ("error", "VARCHAR"),
        ("stats", "VARCHAR"),  # JSON document with per-step statistics
        ("log", "VARCHAR"),
    ],
    # High-water mark per incremental extract target.
    "watermarks": [
        ("pipeline", "VARCHAR"),
        ("target", "VARCHAR"),
        ("cursor_column", "VARCHAR"),
        ("value", "VARCHAR"),
        ("value_type", "VARCHAR"),
        ("updated_at", "TIMESTAMPTZ"),
    ],
}
