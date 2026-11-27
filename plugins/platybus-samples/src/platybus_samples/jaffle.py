"""Jaffle shop: the customers / orders / payments of dbt's classic demo, synthetic.

At the default size the rows are exactly the seed CSVs of ``examples/jaffle-shop``
(``scripts/generate_jaffle_seeds.py`` writes those files with :func:`generate`).
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import accumulate

import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field

from platybus.datasets import DatasetContext, DatasetSpec, DatasetTable
from platybus.etl.sql import create_table_as
from platybus.sqlutil import quote_ident

SEED = 20260101
START = date(2026, 1, 1)
END = date(2026, 9, 30)

FIRST_NAMES = [
    "Michael", "Shawn", "Kathleen", "Jimmy", "Katherine", "Sarah", "Martin", "Frank",
    "Jennifer", "Henry", "Fred", "Amy", "Kathleen", "Steve", "Teresa", "Amanda", "Kimberly",
    "Johnny", "Virginia", "Anna", "Willie", "Sean", "Mildred", "David", "Victor", "Aaron",
    "Irene", "Mary", "Jacqueline", "Adam", "Nancy", "Norma", "Laura", "Lillian", "Olga",
    "Gerald", "Harold", "Rose", "Emily", "Paula", "Ruth", "Diana", "Roger", "Eugene",
]  # fmt: skip
LAST_INITIALS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
METHODS = [("credit_card", 0.55), ("bank_transfer", 0.2), ("coupon", 0.15), ("gift_card", 0.1)]


@dataclass(frozen=True)
class JaffleRows:
    customers: list[tuple[int, str, str]]
    orders: list[tuple[int, int, date, str]]
    payments: list[tuple[int, int, str, int]]


def _status(order_date: date, rng: random.Random) -> str:
    age = (END - order_date).days
    if age <= 3:
        return rng.choice(["placed", "placed", "shipped"])
    if age <= 10:
        return rng.choice(["shipped", "completed", "completed", "return_pending"])
    return rng.choices(["completed", "returned", "return_pending"], weights=[92, 6, 2])[0]


def _method(rng: random.Random) -> str:
    return rng.choices([m for m, _ in METHODS], weights=[w for _, w in METHODS])[0]


def generate(customers: int = 100, orders: int = 1000, seed: int = SEED) -> JaffleRows:
    """Deterministic rows: ``orders`` orders of ``customers`` customers (2026-01..09),
    1-2 payments per order, amounts in cents."""
    rng = random.Random(seed)  # noqa: S311 - synthetic demo data, not crypto
    days = (END - START).days
    customer_rows = [
        (i, rng.choice(FIRST_NAMES), f"{rng.choice(LAST_INITIALS)}.")
        for i in range(1, customers + 1)
    ]
    # Some customers order a lot, some never: a skewed choice. Precomputed cumulative
    # weights give the same draws as `weights=` without O(customers) work per order.
    ids = [c[0] for c in customer_rows]
    cum_weights = list(accumulate(rng.paretovariate(2.5) for _ in customer_rows))
    picked = []
    for _ in range(orders):
        customer_id = rng.choices(ids, cum_weights=cum_weights)[0]
        picked.append((customer_id, START + timedelta(days=rng.randint(0, days))))
    picked.sort(key=lambda o: (o[1], o[0]))

    order_rows = []
    payment_rows = []
    payment_id = 0
    for order_id, (customer_id, order_date) in enumerate(picked, start=1):
        order_rows.append((order_id, customer_id, order_date, _status(order_date, rng)))
        total = rng.randint(5, 60) * 100 + rng.choice([0, 0, 50, 99])
        parts = [total] if rng.random() < 0.85 else [total // 2, total - total // 2]
        for amount in parts:
            payment_id += 1
            payment_rows.append((payment_id, order_id, _method(rng), amount))
    return JaffleRows(customer_rows, order_rows, payment_rows)


class JaffleOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customers: int = Field(100, ge=1, le=100_000, description="Number of customers.")
    orders: int = Field(1000, ge=1, le=500_000, description="Number of orders.")


def _tables(rows: JaffleRows) -> dict[str, pa.Table]:
    c, o, p = rows.customers, rows.orders, rows.payments
    return {
        "customers": pa.table(
            {
                "id": pa.array([r[0] for r in c], pa.int32()),
                "first_name": [r[1] for r in c],
                "last_name": [r[2] for r in c],
            }
        ),
        "orders": pa.table(
            {
                "id": pa.array([r[0] for r in o], pa.int32()),
                "user_id": pa.array([r[1] for r in o], pa.int32()),
                "order_date": pa.array([r[2] for r in o], pa.date32()),
                "status": [r[3] for r in o],
            }
        ),
        "payments": pa.table(
            {
                "id": pa.array([r[0] for r in p], pa.int32()),
                "order_id": pa.array([r[1] for r in p], pa.int32()),
                "payment_method": [r[2] for r in p],
                "amount": pa.array([r[3] for r in p], pa.int32()),
            }
        ),
    }


def load(ctx: DatasetContext) -> dict[str, int]:
    rows = generate(int(ctx.options.get("customers", 100)), int(ctx.options.get("orders", 1000)))
    counts: dict[str, int] = {}
    with ctx.engine.connection() as con:
        for name, table in _tables(rows).items():
            view = f"_jaffle_{name}_{uuid.uuid4().hex[:8]}"
            con.register(view, table)
            try:
                create_table_as(
                    con, ctx.store, ctx.schema, name, f"SELECT * FROM {quote_ident(view)}"
                )
            finally:
                con.unregister(view)
            counts[name] = table.num_rows
    return counts


DATASET = DatasetSpec(
    key="jaffle_shop",
    title="Jaffle shop",
    description="The customers, orders and payments of dbt's classic demo shop "
    "(synthetic, 2026-01..09; amounts in cents). The default size matches the seeds of "
    "examples/jaffle-shop.",
    load=load,
    tables=(
        DatasetTable("customers", "Customers: id, first and last name."),
        DatasetTable("orders", "Orders: customer (user_id), date and status."),
        DatasetTable("payments", "Payments of orders: method and amount in cents."),
    ),
    default_schema="jaffle_shop",
    options_model=JaffleOptions,
    size="~2.3k rows by default",
)
