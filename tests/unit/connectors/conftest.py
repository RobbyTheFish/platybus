from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


def make_sqlite(path: Path) -> Path:
    """A small SQLite database with an ``orders`` table."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute("create table orders (id integer primary key, amount real, status text)")
        con.executemany(
            "insert into orders values (?, ?, ?)",
            [(1, 10.5, "new"), (2, 20.0, "paid"), (3, 7.25, "o'clock")],
        )
        con.execute("create view paid as select * from orders where status = 'paid'")
        con.commit()
    finally:
        con.close()
    return path


@pytest.fixture
def sqlite_db(project_dir: Path) -> Path:
    return make_sqlite(project_dir / "data" / "legacy.sqlite")
