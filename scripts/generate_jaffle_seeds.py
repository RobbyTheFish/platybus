"""Generate the deterministic seed CSVs of ``examples/jaffle-shop``.

Classic jaffle-shop columns (https://github.com/dbt-labs/jaffle_shop), synthetic data:
~100 customers, ~1000 orders between 2026-01-01 and 2026-09-30, 1-2 payments per order
(amounts in cents). The rows come from the ``jaffle_shop`` sample dataset
(``platybus_samples.jaffle.generate``), so the dataset at its default size and these
seeds are the same data.

Usage: uv run python scripts/generate_jaffle_seeds.py
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

from platybus_samples.jaffle import generate

OUT = Path(__file__).resolve().parents[1] / "examples" / "jaffle-shop" / "seeds"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = generate()
    _write("raw_customers.csv", ("id", "first_name", "last_name"), rows.customers)
    _write(
        "raw_orders.csv",
        ("id", "user_id", "order_date", "status"),
        ((i, u, d.isoformat(), s) for i, u, d, s in rows.orders),
    )
    _write("raw_payments.csv", ("id", "order_id", "payment_method", "amount"), rows.payments)


def _write(name: str, header: tuple[str, ...], rows: Iterable[tuple[object, ...]]) -> None:
    with (OUT / name).open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


if __name__ == "__main__":
    main()
