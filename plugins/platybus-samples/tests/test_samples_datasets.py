"""Loading every sample dataset into different store types."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from samples_testkit import SMALLEST

from platybus.config import Project
from platybus.datasets import dataset_spec, dataset_specs, load_dataset
from platybus.engine import Engine
from platybus.errors import InvalidRequestError, PipelineError
from platybus_samples import jaffle

REPO = Path(__file__).resolve().parents[3]


def _counts(engine: Engine, schema: str, tables: list[str]) -> dict[str, int]:
    return {t: int(engine.execute(f"select count(*) from {schema}.{t}").scalar()) for t in tables}


def test_specs_are_registered() -> None:
    keys = {spec.key for spec in dataset_specs()}
    assert {"tpch", "jaffle_shop", "web_events", "taxi_trips"} <= keys
    for key in SMALLEST:
        spec = dataset_spec(key)
        assert spec.options_model is not None and spec.size and spec.default_schema
        assert spec.tables and all(t.description for t in spec.tables)
        assert set(SMALLEST[key][1]) == {t.name for t in spec.tables}
        spec.options_model.model_validate({})  # defaults are valid


@pytest.mark.parametrize("key", list(SMALLEST))
def test_load_smallest_into_each_store(
    key: str, store_project: Project, store_engine: Engine
) -> None:
    options, expected = SMALLEST[key]
    result = load_dataset(store_engine, store_project, key, options=options)
    assert result.store == store_engine.primary.name
    assert result.schema == dataset_spec(key).default_schema
    assert result.tables == expected
    assert _counts(store_engine, result.schema, list(expected)) == expected
    # reloading replaces the tables (no duplicates), into a schema of the caller's choice
    again = load_dataset(store_engine, store_project, key, schema="again", options=options)
    assert again.tables == expected
    load_dataset(store_engine, store_project, key, schema="again", options=options)
    assert _counts(store_engine, "again", list(expected)) == expected


@pytest.mark.parametrize("key", ["jaffle_shop", "web_events", "taxi_trips"])
def test_loads_are_deterministic(key: str, project: Project, engine: Engine) -> None:
    options, expected = SMALLEST[key]
    digests = []
    for schema in ("one", "two"):
        load_dataset(engine, project, key, schema=schema, options=options)
        digests.append(
            {
                t: engine.execute(
                    f"select sum(hash(columns(*))) from (select * from {schema}.{t})"
                ).rows()[0]
                for t in expected
            }
        )
    assert digests[0] == digests[1]


def test_options_are_sized(project: Project, engine: Engine) -> None:
    web = load_dataset(engine, project, "web_events", options={"days": "7", "users": "50"})
    assert web.tables == {"users": 50, "sessions": 89, "events": 365}
    taxi = load_dataset(engine, project, "taxi_trips", options={"rows": 2500})
    assert taxi.tables["trips"] == 2500
    sane = engine.execute(
        "select bool_and(dropoff_at > pickup_at), bool_and(fare_amount > 0), "
        "bool_and(tip_amount = 0 or payment_type in ('card', 'app')), "
        "count(distinct pickup_zone_id) > 10 from taxi.trips"
    ).rows()[0]
    assert sane == (True, True, True, True)
    orphans = engine.execute(
        "select count(*) from web.events e anti join web.sessions s using (session_id)"
    ).scalar()
    assert orphans == 0


@pytest.mark.parametrize(
    ("key", "options", "message"),
    [
        ("tpch", {"scale": 0.5}, "scale must be one of 0.01, 0.1, 1"),
        ("tpch", {"scale": "big"}, "scale"),
        ("tpch", {"sf": 1}, "sf"),
        ("jaffle_shop", {"orders": 0}, "orders"),
        ("web_events", {"days": 400}, "days"),
        ("web_events", {"days": 365, "users": 200_000}, "days x users must be at most"),
        ("taxi_trips", {"rows": 10**9}, "rows"),
    ],
)
def test_invalid_options(
    key: str, options: dict[str, object], message: str, project: Project, engine: Engine
) -> None:
    with pytest.raises(InvalidRequestError, match=message) as info:
        load_dataset(engine, project, key, options=options)
    assert info.value.status_code == 400


def test_jaffle_default_size_matches_the_example_seeds() -> None:
    rows = jaffle.generate()
    seeds = REPO / "examples" / "jaffle-shop" / "seeds"
    with (seeds / "raw_orders.csv").open(encoding="utf-8") as fh:
        orders = [tuple(r) for r in csv.reader(fh)][1:]
    assert orders == [(str(i), str(u), d.isoformat(), s) for i, u, d, s in rows.orders]
    with (seeds / "raw_payments.csv").open(encoding="utf-8") as fh:
        payments = [tuple(r) for r in csv.reader(fh)][1:]
    assert payments == [tuple(str(v) for v in p) for p in rows.payments]


def test_tpch_without_the_extension(
    project: Project, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from platybus.errors import CatalogError
    from platybus_samples import tpch

    def broken(con: object, name: str) -> None:
        raise CatalogError("cannot install DuckDB extension 'tpch': offline")

    monkeypatch.setattr(tpch, "load_extension", broken)
    with pytest.raises(PipelineError, match="needs the DuckDB 'tpch' extension"):
        load_dataset(engine, project, "tpch")
