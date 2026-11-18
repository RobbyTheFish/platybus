"""Helpers for projects whose primary store is PostgreSQL (sql and dbt integration tests)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import duckdb
from fastapi.testclient import TestClient

from tests.integration.conftest import DbServer, raw_duckdb

WH = "wh"
PASSWORD_VAR = "WH_PASSWORD"


def store_settings(server: DbServer) -> dict[str, Any]:
    return {
        "type": "postgres",
        "host": server.host,
        "port": server.port,
        "database": server.database,
        "user": server.user,
    }


def use_postgres_primary(root: Path, server: DbServer, *, with_lake: bool = True) -> None:
    """Make PostgreSQL database ``server.database`` the project's primary store ``wh``.

    The password goes to ``.env``, as ``platybus stores add`` would do. A DuckLake
    store ``lake`` stays as a secondary store (federated queries).
    """
    settings = store_settings(server)
    lines = ["default: wh", "stores:", "  wh:"]
    lines += [f"    {key}: {value}" for key, value in settings.items()]
    lines.append(f"    password: ${{{PASSWORD_VAR}}}")
    if with_lake:
        lines += ["  lake:", "    type: ducklake"]
    (root / "stores.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    env = root / ".env"
    previous = env.read_text(encoding="utf-8") if env.is_file() else ""
    env.write_text(previous + f"{PASSWORD_VAR}={server.password}\n", encoding="utf-8")


def pg_connect(server: DbServer) -> duckdb.DuckDBPyConnection:
    """A plain DuckDB connection with the database attached as ``pg`` (another client)."""
    con = raw_duckdb()
    con.execute("LOAD postgres")
    con.execute(
        f"ATTACH 'host={server.host} port={server.port} user={server.user} "
        f"password={server.password} dbname={server.database}' AS pg (TYPE postgres)"
    )
    return con


def pg_query(server: DbServer, sql: str) -> list[tuple[Any, ...]]:
    """Run ``sql`` in Postgres itself (``postgres_query``): what any Postgres client sees."""
    con = pg_connect(server)
    try:
        return con.execute("SELECT * FROM postgres_query('pg', ?)", [sql]).fetchall()
    finally:
        con.close()


def assert_no_secret(root: Path, secret: str) -> None:
    """Nothing Platybus or dbt wrote under the project holds ``secret`` (``.env`` aside)."""
    leaks = []
    for path in root.rglob("*"):
        if not path.is_file() or path.name == ".env" or path.suffix in {".parquet", ".sqlite"}:
            continue
        try:
            if secret in path.read_text(encoding="utf-8", errors="replace"):
                leaks.append(path.relative_to(root).as_posix())
        except OSError:
            continue
    assert not leaks, f"secret found in {leaks}"


def wait_run(api: TestClient, base: str, run_id: str, timeout: float = 300) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail: dict[str, Any] = api.get(f"{base}/runs/{run_id}").json()
        if detail["status"] not in ("queued", "running"):
            return detail
        time.sleep(0.5)
    raise TimeoutError(f"run {run_id} did not finish")
