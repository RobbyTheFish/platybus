"""Docker-backed fixtures (testcontainers): Postgres, MySQL and SeaweedFS (S3).

Containers are session-scoped and removed at the end of the run (testcontainers also
runs its Ryuk reaper for crashed sessions).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pytest
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

_HERE = Path(__file__).parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Everything under tests/integration needs Docker: mark it ``integration``."""
    for item in items:
        if _HERE in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)


PG_USER, PG_PASSWORD, PG_DB = "platybus", "pb-pg-secret", "shop"
MY_USER, MY_PASSWORD, MY_DB = "reader", "pb-my-secret", "crm"
S3_KEY, S3_SECRET, S3_BUCKET = "platybus", "pb-s3-secret", "platybus"


def wait_until(probe: Callable[[], Any], *, timeout: float = 90, what: str = "service") -> Any:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return probe()
        except Exception as exc:
            last = exc
            time.sleep(1)
    raise TimeoutError(f"{what} did not become ready: {last}")


@dataclass(frozen=True)
class DbServer:
    host: str
    port: int
    user: str
    password: str
    database: str

    def url(self, scheme: str, password: str | None = None, db: str | None = None) -> str:
        pw = self.password if password is None else password
        return f"{scheme}://{self.user}:{pw}@{self.host}:{self.port}/{db or self.database}"


@dataclass(frozen=True)
class S3Server:
    endpoint: str
    key_id: str
    secret: str
    bucket: str

    def url(self, prefix: str = "", *, key_id: str | None = None, secret: str | None = None) -> str:
        path = f"/{prefix.strip('/')}" if prefix else ""
        return (
            f"s3://{self.bucket}{path}?endpoint={self.endpoint}&region=us-east-1"
            f"&key_id={key_id or self.key_id}&secret={secret or self.secret}&url_style=path"
        )


def _start(container: DockerContainer) -> DockerContainer:
    try:
        container.start()
    except Exception as exc:  # pragma: no cover - environment problem
        pytest.skip(f"cannot start {container.image}: {exc}")
    return container


def raw_duckdb() -> duckdb.DuckDBPyConnection:
    """A standalone DuckDB connection for seeding test data (tests only)."""
    return duckdb.connect()


@pytest.fixture(scope="session")
def postgres_server(_postgres: tuple[DockerContainer, DbServer]) -> DbServer:
    return _postgres[1]


@pytest.fixture(scope="session")
def postgres_database(_postgres: tuple[DockerContainer, DbServer]) -> Callable[[str], DbServer]:
    """Factory: create a dedicated database (one per test module) on the shared server."""

    def create(name: str) -> DbServer:
        container, s = _postgres
        res = container.exec(
            ["psql", "-U", PG_USER, "-d", PG_DB, "-c", f'create database "{name}"']
        )
        assert res.exit_code == 0, res.output
        return DbServer(s.host, s.port, s.user, s.password, name)

    return create


@pytest.fixture(scope="session")
def _postgres() -> Iterator[tuple[DockerContainer, DbServer]]:
    container = (
        DockerContainer("postgres:16-alpine")
        .with_env("POSTGRES_USER", PG_USER)
        .with_env("POSTGRES_PASSWORD", PG_PASSWORD)
        .with_env("POSTGRES_DB", PG_DB)
        .with_exposed_ports(5432)
    )
    _start(container)
    try:
        server = DbServer(
            container.get_container_host_ip(),
            int(container.get_exposed_port(5432)),
            PG_USER,
            PG_PASSWORD,
            PG_DB,
        )

        def ready() -> None:
            res = container.exec(["pg_isready", "-U", PG_USER, "-d", PG_DB, "-h", "127.0.0.1"])
            if res.exit_code != 0:
                raise RuntimeError(res.output.decode(errors="replace"))
            con = raw_duckdb()
            try:
                con.execute("LOAD postgres")
                con.execute(
                    f"ATTACH 'host={server.host} port={server.port} user={PG_USER} "
                    f"password={PG_PASSWORD} dbname={PG_DB}' AS pg (TYPE postgres)"
                )
            finally:
                con.close()

        wait_until(ready, what="postgres")
        # lake: DuckLake catalog tests; jaffle_shop: tests/integration/etl
        for database in ("lake", "jaffle_shop"):
            res = container.exec(
                ["psql", "-U", PG_USER, "-d", PG_DB, "-c", f"create database {database}"]
            )
            assert res.exit_code == 0, res.output
        yield container, server
    finally:
        container.stop()


@pytest.fixture(scope="session")
def mysql_server() -> Iterator[DbServer]:
    container = (
        DockerContainer("mysql:8.4")
        .with_env("MYSQL_ROOT_PASSWORD", "pb-root-secret")
        .with_env("MYSQL_DATABASE", MY_DB)
        .with_env("MYSQL_USER", MY_USER)
        .with_env("MYSQL_PASSWORD", MY_PASSWORD)
        .with_exposed_ports(3306)
    )
    _start(container)
    try:
        server = DbServer(
            container.get_container_host_ip(),
            int(container.get_exposed_port(3306)),
            MY_USER,
            MY_PASSWORD,
            MY_DB,
        )

        def ready() -> None:
            con = raw_duckdb()
            try:
                con.execute("LOAD mysql")
                con.execute(
                    f"ATTACH 'host={server.host} port={server.port} user={MY_USER} "
                    f"password={MY_PASSWORD} database={MY_DB}' AS my (TYPE mysql)"
                )
                con.execute("SELECT * FROM mysql_query('my', 'select 1')").fetchall()
            finally:
                con.close()

        wait_until(ready, timeout=180, what="mysql")
        yield server
    finally:
        container.stop()


@pytest.fixture(scope="session")
def s3_server() -> Iterator[S3Server]:
    container = (
        DockerContainer("chrislusf/seaweedfs:latest")
        .with_command("server -s3 -dir=/data -master.volumeSizeLimitMB=64")
        .with_env("AWS_ACCESS_KEY_ID", S3_KEY)
        .with_env("AWS_SECRET_ACCESS_KEY", S3_SECRET)
        .with_exposed_ports(8333)
        .waiting_for(LogMessageWaitStrategy("Start Seaweed S3 API Server"))
    )
    _start(container)
    try:
        endpoint = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(8333)}"
        server = S3Server(endpoint, S3_KEY, S3_SECRET, S3_BUCKET)

        def make_bucket() -> None:
            res = container.exec(
                ["sh", "-c", f"echo 's3.bucket.create -name {S3_BUCKET}' | weed shell"]
            )
            listing = container.exec(["sh", "-c", "echo 's3.bucket.list' | weed shell"])
            if res.exit_code != 0 or S3_BUCKET not in listing.output.decode(errors="replace"):
                raise RuntimeError(res.output.decode(errors="replace"))

        wait_until(make_bucket, what="seaweedfs bucket")

        from platybus.storage import S3Store, parse_s3_url

        store = S3Store(parse_s3_url(server.url(), {}))
        wait_until(store.ensure, what="seaweedfs s3 api")
        yield server
    finally:
        container.stop()
