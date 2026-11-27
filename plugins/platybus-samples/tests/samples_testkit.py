"""Shared data of the sample dataset tests."""

from __future__ import annotations

from platybus.stores import BaseStore, StoreCapabilities, StoreContext
from platybus.stores.builtin import DuckDBStore

#: Smallest size of every dataset and the row counts it gives (deterministic).
SMALLEST: dict[str, tuple[dict[str, object], dict[str, int]]] = {
    "tpch": (
        {"scale": 0.01},
        {
            "region": 5,
            "nation": 25,
            "supplier": 100,
            "customer": 1500,
            "part": 2000,
            "partsupp": 8000,
            "orders": 15000,
            "lineitem": 60175,
        },
    ),
    "jaffle_shop": (
        {"customers": 10, "orders": 50},
        {"customers": 10, "orders": 50, "payments": 56},
    ),
    "web_events": ({"days": 1, "users": 10}, {"users": 10, "sessions": 5, "events": 31}),
    "taxi_trips": ({"rows": 100}, {"zones": 24, "trips": 100}),
}


class LimitedStore(DuckDBStore):
    """A DuckDB file that pretends to lack REPLACE, views and MERGE (like Iceberg)."""

    type = "limited"
    capabilities = StoreCapabilities(replace_table=False, views=False, merge=False)


def limited_store(context: StoreContext) -> BaseStore:
    return LimitedStore(context.name, context.state_dir / "limited.duckdb")
