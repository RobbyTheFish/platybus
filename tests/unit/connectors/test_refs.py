from __future__ import annotations

import pytest

from platybus.config.connections import ConnectionConfig
from platybus.connectors.refs import extract_refs, referenced_connections

CONNS = {
    "shop": ConnectionConfig(url="postgres://u:${PW}@db/shop", description=None),
    "crm": ConnectionConfig(url="mysql://u@crm/crm", description=None),
    "partner": ConnectionConfig(url="s3://partner-bucket/exports?region=eu", description=None),
    "fx": ConnectionConfig(url="https://example.com/fx.csv", description=None),
    "bad": ConnectionConfig(url="kafka://broker/topic", description=None),
}


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("select 1", []),
        ("select * from shop.public.orders", ["shop"]),
        ('select * from "shop".orders o join crm.crm.users u on o.id = u.id', ["shop", "crm"]),
        ("select * from raw.orders shop where shop.id > 1", []),
        ("select 'shop.public.orders' as s", []),
        ("select * from postgres_query('shop', 'select 1')", ["shop"]),
        ("select * from read_parquet('s3://partner-bucket/exports/x.parquet')", ["partner"]),
        ("select * from read_parquet('s3://partner-bucket-2/x.parquet')", []),
        ("select * from read_csv('https://example.com/fx.csv')", []),
        ("create table raw.x as select * from shop.public.orders; select 1", ["shop"]),
    ],
)
def test_referenced_connections(sql: str, expected: list[str]) -> None:
    names, exact = referenced_connections(CONNS, sql)
    assert sorted(names) == sorted(expected)
    assert exact


def test_exclude_and_regex_fallback() -> None:
    assert referenced_connections(CONNS, "select * from shop.t", exclude=frozenset({"shop"})) == (
        [],
        True,
    )
    refs = extract_refs("select * from shop.public.orders where ((")
    names, exact = referenced_connections(CONNS, "select * from shop.public.orders where ((")
    assert "shop" in refs.qualifiers
    assert (names, exact) == (["shop"], refs.parsed)
