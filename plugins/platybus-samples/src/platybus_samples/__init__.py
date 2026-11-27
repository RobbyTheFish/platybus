"""Platybus plugin: sample datasets generated locally (no downloads).

- ``tpch`` - the TPC-H benchmark schema (DuckDB ``tpch`` extension), scale 0.01 / 0.1 / 1.
- ``jaffle_shop`` - customers / orders / payments of dbt's demo shop.
- ``web_events`` - a synthetic clickstream: users, sessions, events.
- ``taxi_trips`` - synthetic taxi rides and zones.

Every dataset is deterministic (same options, same rows) and is written with the
store-aware SQL helpers, so it loads into any store type.
"""

from platybus.plugins import Plugin
from platybus_samples import jaffle, taxi, tpch, web_events

DATASETS = (tpch.DATASET, jaffle.DATASET, web_events.DATASET, taxi.DATASET)

plugin = Plugin(
    name="samples",
    kind="datasets",
    title="Sample datasets",
    description="TPC-H, jaffle shop, web events and taxi trips, generated locally and "
    "sized by options.",
    datasets=DATASETS,
)

__all__ = ["DATASETS", "plugin"]
