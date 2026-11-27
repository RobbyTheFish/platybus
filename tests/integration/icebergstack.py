"""Throwaway Iceberg stacks for integration tests (sql engine, dbt engine, Polaris).

SeaweedFS (network alias ``s3``) plus an Iceberg REST catalog on a private Docker
network, published on fixed host ports 28xxx. The containers use the sandbox's own
service specs (image, environment).
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb
import pytest
from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from platybus.config.stores import StoreConfig, StoresFile, dump_stores
from platybus.sandbox.base import SANDBOX_BUCKET, SANDBOX_PASSWORD, SANDBOX_USER
from platybus.sandbox.builtin import S3_SERVICE
from platybus_iceberg import IcebergSettings, IcebergStore
from platybus_iceberg.sandbox import ICEBERG_SERVICE, ICEBERG_WAREHOUSE
from tests.integration.conftest import raw_duckdb, wait_until

S3_PORT = 28433
CATALOG_PORT = 28281
HOST = "http://127.0.0.1"
STORE = "ice"


def _create_bucket(s3: DockerContainer) -> None:
    res = s3.exec(["sh", "-c", f"echo 's3.bucket.create -name {SANDBOX_BUCKET}' | weed shell"])
    listing = s3.exec(["sh", "-c", "echo 's3.bucket.list' | weed shell"])
    if res.exit_code != 0 or SANDBOX_BUCKET not in listing.output.decode(errors="replace"):
        raise RuntimeError(res.output.decode(errors="replace"))


def catalog_ready() -> None:
    with urllib.request.urlopen(f"{HOST}:{CATALOG_PORT}/v1/config", timeout=5) as resp:  # noqa: S310
        json.loads(resp.read())


def start(container: DockerContainer) -> None:
    try:
        container.start()
    except Exception as exc:  # pragma: no cover - environment problem
        pytest.skip(f"cannot start {container.image}: {exc}")


@contextmanager
def seaweedfs(network: Network, port: int = S3_PORT) -> Iterator[DockerContainer]:
    """SeaweedFS with the sandbox bucket, alias ``s3`` on ``network``."""
    s3 = (
        DockerContainer(S3_SERVICE.image)
        .with_command(" ".join(S3_SERVICE.command))
        .with_envs(**S3_SERVICE.environment)
        .with_network(network)
        .with_network_aliases("s3")
        .with_bind_ports(8333, port)
        .waiting_for(LogMessageWaitStrategy("Start Seaweed S3 API Server"))
    )
    try:
        start(s3)
        wait_until(lambda: _create_bucket(s3), what="seaweedfs bucket")
        yield s3
    finally:
        s3.stop()


@contextmanager
def rest_catalog() -> Iterator[DockerContainer]:
    """SeaweedFS + the Iceberg REST fixture, as the sandbox runs them; yields the catalog."""
    network = Network()
    network.create()
    rest = (
        DockerContainer(ICEBERG_SERVICE.image)
        .with_envs(**ICEBERG_SERVICE.environment)
        .with_network(network)
        .with_network_aliases("iceberg")
        .with_bind_ports(8181, CATALOG_PORT)
    )
    try:
        with seaweedfs(network):
            try:
                start(rest)
                wait_until(catalog_ready, timeout=120, what="iceberg rest catalog")
                yield rest
            finally:
                rest.stop()
    finally:
        network.remove()


def settings() -> dict[str, Any]:
    return {
        "uri": f"{HOST}:{CATALOG_PORT}",
        "warehouse": ICEBERG_WAREHOUSE,
        "s3_endpoint": f"{HOST}:{S3_PORT}",
        "s3_access_key_id": SANDBOX_USER,
        "s3_secret_access_key": SANDBOX_PASSWORD,
    }


def attached(values: dict[str, Any] | None = None) -> duckdb.DuckDBPyConnection:
    """A standalone connection with the catalog attached as ``ice`` (tests only)."""
    con = raw_duckdb()
    IcebergStore(STORE, IcebergSettings.model_validate(values or settings())).attach(con)
    return con


def wipe(values: dict[str, Any] | None = None) -> None:
    """Drop every table and namespace of the catalog."""
    con = attached(values)
    try:
        for schema, table in con.execute(
            "SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = ?",
            [STORE],
        ).fetchall():
            con.execute(f'DROP TABLE "{STORE}"."{schema}"."{table}"')
        for (schema,) in con.execute(
            "SELECT schema_name FROM duckdb_schemas() WHERE database_name = ? AND NOT internal",
            [STORE],
        ).fetchall():
            con.execute(f'DROP SCHEMA "{STORE}"."{schema}"')
    finally:
        con.close()


def use_iceberg_primary(root: Path, values: dict[str, Any] | None = None) -> None:
    """Make the catalog the primary store ``ice`` of the project at ``root``."""
    config = StoreConfig.model_validate({"type": "iceberg", **(values or settings())})
    dump_stores(root / "stores.yml", StoresFile(default=STORE, stores={STORE: config}))
