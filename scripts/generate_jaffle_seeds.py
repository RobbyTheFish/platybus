"""Generate the deterministic seed CSVs of ``examples/jaffle-shop``.

Classic jaffle-shop columns (https://github.com/dbt-labs/jaffle_shop), synthetic data:
~100 customers, ~1000 orders between 2026-01-01 and 2026-09-30, 1-2 payments per order
(amounts in cents).

Usage: uv run python scripts/generate_jaffle_seeds.py
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260101
N_CUSTOMERS = 100
N_ORDERS = 1000
START = date(2026, 1, 1)
END = date(2026, 9, 30)
OUT = Path(__file__).resolve().parents[1] / "examples" / "jaffle-shop" / "seeds"

FIRST_NAMES = [
    "Michael", "Shawn", "Kathleen", "Jimmy", "Katherine", "Sarah", "Martin", "Frank",
    "Jennifer", "Henry", "Fred", "Amy", "Kathleen", "Steve", "Teresa", "Amanda", "Kimberly",
    "Johnny", "Virginia", "Anna", "Willie", "Sean", "Mildred", "David", "Victor", "Aaron",
    "Irene", "Mary", "Jacqueline", "Adam", "Nancy", "Norma", "Laura", "Lillian", "Olga",
    "Gerald", "Harold", "Rose", "Emily", "Paula", "Ruth", "Diana", "Roger", "Eugene",
]  # fmt: skip
LAST_INITIALS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
METHODS = [("credit_card", 0.55), ("bank_transfer", 0.2), ("coupon", 0.15), ("gift_card", 0.1)]


def _status(order_date: date, rng: random.Random) -> str:
    age = (END - order_date).days
    if age <= 3:
        return rng.choice(["placed", "placed", "shipped"])
    if age <= 10:
        return rng.choice(["shipped", "completed", "completed", "return_pending"])
    return rng.choices(["completed", "returned", "return_pending"], weights=[92, 6, 2])[0]


def _method(rng: random.Random) -> str:
    return rng.choices([m for m, _ in METHODS], weights=[w for _, w in METHODS])[0]


def main() -> None:
    rng = random.Random(SEED)  # noqa: S311 - synthetic demo data, not crypto
    OUT.mkdir(parents=True, exist_ok=True)
    days = (END - START).days

    customers = [
        (i, rng.choice(FIRST_NAMES), f"{rng.choice(LAST_INITIALS)}.")
        for i in range(1, N_CUSTOMERS + 1)
    ]
    # Some customers order a lot, some never: skewed choice.
    weights = [rng.paretovariate(2.5) for _ in customers]
    orders = []
    for _ in range(N_ORDERS):
        customer_id = rng.choices([c[0] for c in customers], weights=weights)[0]
        orders.append((customer_id, START + timedelta(days=rng.randint(0, days))))
    orders.sort(key=lambda o: (o[1], o[0]))

    order_rows = []
    payment_rows = []
    payment_id = 0
    for order_id, (customer_id, order_date) in enumerate(orders, start=1):
        order_rows.append((order_id, customer_id, order_date.isoformat(), _status(order_date, rng)))
        total = rng.randint(5, 60) * 100 + rng.choice([0, 0, 50, 99])
        parts = [total] if rng.random() < 0.85 else [total // 2, total - total // 2]
        for amount in parts:
            payment_id += 1
            payment_rows.append((payment_id, order_id, _method(rng), amount))

    _write("raw_customers.csv", ("id", "first_name", "last_name"), customers)
    _write("raw_orders.csv", ("id", "user_id", "order_date", "status"), order_rows)
    _write("raw_payments.csv", ("id", "order_id", "payment_method", "amount"), payment_rows)


def _write(name: str, header: tuple[str, ...], rows: list[tuple[object, ...]]) -> None:
    with (OUT / name).open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


if __name__ == "__main__":
    main()
