"""Taxi trips: synthetic city taxi rides (times, zones, distance, fare, tip, payment)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from platybus.datasets import DatasetContext, DatasetSpec, DatasetTable
from platybus.sqlutil import quote_literal
from platybus_samples._sql import create_tables, rnd, weighted

#: The trips are spread over this period (90 days).
START = "2026-07-01 00:00:00"
PERIOD_SECONDS = 90 * 86400

#: (zone, borough, relative demand). An invented city: names are generic.
ZONES = [
    ("Central Station", "Downtown", 14), ("Financial District", "Downtown", 12),
    ("Old Town", "Downtown", 9), ("Harbor Front", "Downtown", 7),
    ("Theater District", "Downtown", 8), ("City Hall", "Downtown", 5),
    ("University", "Northside", 6), ("Museum Mile", "Northside", 5),
    ("North Park", "Northside", 3), ("Hillcrest", "Northside", 2),
    ("Riverside", "Westside", 4), ("Arts Quarter", "Westside", 4),
    ("Market Square", "Westside", 4), ("West End", "Westside", 2),
    ("Tech Park", "Eastside", 5), ("Stadium", "Eastside", 3),
    ("Eastgate", "Eastside", 2), ("Lakeside", "Eastside", 2),
    ("Airport", "Airport", 7), ("Airport Cargo", "Airport", 1),
    ("Southport", "Southside", 2), ("Mill District", "Southside", 2),
    ("Greenfield", "Southside", 1), ("Industrial Bay", "Southside", 1),
]  # fmt: skip
PAYMENT_TYPES = [("card", 72), ("cash", 22), ("app", 4), ("no_charge", 1), ("dispute", 1)]


class TaxiOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: int = Field(100_000, ge=100, le=10_000_000, description="Number of trips.")


def _zone(r: str) -> str:
    """Zone id (1-based) chosen by demand for a uniform ``r``."""
    return weighted([(str(i), w) for i, (_, _, w) in enumerate(ZONES, start=1)], r) + "::INTEGER"


def tables(rows: int) -> list[tuple[str, str]]:
    zone_values = ", ".join(
        f"({i}, {quote_literal(name)}, {quote_literal(borough)})"
        for i, (name, borough, _) in enumerate(ZONES, start=1)
    )
    zones_sql = (
        f"SELECT zone_id::INTEGER AS zone_id, zone, borough "
        f"FROM (VALUES {zone_values}) AS z(zone_id, zone, borough) ORDER BY zone_id"
    )
    trips_sql = f"""
WITH t AS (
    SELECT range AS i,
           {rnd("range", 31)} AS r1, {rnd("range", 32)} AS r2, {rnd("range", 33)} AS r3,
           {rnd("range", 34)} AS r4, {rnd("range", 35)} AS r5, {rnd("range", 36)} AS r6,
           {rnd("range", 37)} AS r7, {rnd("range", 38)} AS r8
    FROM range({rows})
), d AS (
    SELECT *,
           {_zone("r1")} AS pickup_zone_id,
           CASE WHEN r2 < 0.25 THEN {_zone("r1")} ELSE {_zone("r3")} END AS dropoff_zone_id,
           -- skewed: most rides are short, a few cross the city
           round(0.4 + 24 * pow(r4, 2.2), 2) AS distance_km,
           {weighted(PAYMENT_TYPES, "r6")} AS payment_type,
           1 + (CASE WHEN r7 < 0.7 THEN 0 WHEN r7 < 0.88 THEN 1 WHEN r7 < 0.95 THEN 2
                     ELSE 2 + floor(r8 * 4) END)::INTEGER AS passenger_count
    FROM t
), f AS (
    SELECT *,
           TIMESTAMP '{START}' + to_seconds((i * {PERIOD_SECONDS} // {rows})
               + floor(r5 * 600)::BIGINT) AS pickup_at,
           (distance_km * 2.2 + 3 + r8 * 12) AS minutes,
           round(3.0 + 1.6 * distance_km + 0.35 * (distance_km * 2.2 + 3 + r8 * 12), 2)
               AS fare
    FROM d
)
SELECT (i + 1)::BIGINT AS trip_id,
       pickup_at,
       pickup_at + to_seconds(floor(minutes * 60)::BIGINT) AS dropoff_at,
       pickup_zone_id,
       dropoff_zone_id,
       passenger_count,
       distance_km::DECIMAL(8, 2) AS distance_km,
       fare::DECIMAL(10, 2) AS fare_amount,
       CASE WHEN payment_type IN ('card', 'app') THEN round(fare * (0.08 + 0.2 * r2), 2)
            ELSE 0 END::DECIMAL(10, 2) AS tip_amount,
       payment_type
FROM f
ORDER BY trip_id
"""
    return [("zones", zones_sql), ("trips", trips_sql)]


def load(ctx: DatasetContext) -> dict[str, int]:
    return create_tables(ctx, tables(int(ctx.options.get("rows", 100_000))))


DATASET = DatasetSpec(
    key="taxi_trips",
    title="Taxi trips",
    description="Synthetic taxi rides in an invented city over 90 days: pickup and dropoff "
    "times and zones, passengers, distance, fare, tip and payment type, plus a zone lookup.",
    load=load,
    tables=(
        DatasetTable("trips", "One row per ride; tips only for card and app payments."),
        DatasetTable("zones", "Pickup / dropoff zones with their borough."),
    ),
    default_schema="taxi",
    options_model=TaxiOptions,
    size="100k trips by default",
)
