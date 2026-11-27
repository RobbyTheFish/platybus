"""Iceberg on Apache Polaris: a real catalog with OAuth2 client credentials (Docker).

Polaris (official image, in-memory metastore) over SeaweedFS. The test bootstraps the
realm's root credentials, creates a catalog whose storage is the SeaweedFS bucket
(``stsUnavailable``: no credential vending) and a dedicated principal that only has
``CATALOG_MANAGE_CONTENT`` on it; Platybus connects as that principal.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest
from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network

from platybus.config import load_project
from platybus.engine import Engine
from platybus.errors import CatalogError
from platybus.etl import run_pipeline
from platybus.sandbox.base import SANDBOX_PASSWORD, SANDBOX_REGION, SANDBOX_USER
from platybus.scaffold import create_project
from platybus_iceberg import IcebergSettings, IcebergStore
from tests.integration.conftest import raw_duckdb, wait_until
from tests.integration.icebergstack import (
    HOST,
    attached,
    seaweedfs,
    start,
    use_iceberg_primary,
    wipe,
)

pytestmark = pytest.mark.integration

POLARIS_IMAGE = "apache/polaris:1.9.0"
S3_PORT = 28435
POLARIS_PORT = 28491
MANAGEMENT_PORT = 28492
ROOT_ID, ROOT_SECRET = "root", "polaris-root-secret"
CATALOG = "platybus_test"
NO_PURGE_CATALOG = "platybus_nopurge"
S3_LOCATION = "s3://platybus/polaris/"
API = f"{HOST}:{POLARIS_PORT}/api"


def call(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:  # noqa: S310
            text = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"{method} {path}: HTTP {exc.code}: {detail}") from None
    result: dict[str, Any] = json.loads(text) if text else {}
    return result


def oauth_token(client_id: str, client_secret: str) -> str:
    response = call(
        "POST",
        "/catalog/v1/oauth/tokens",
        form={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "PRINCIPAL_ROLE:ALL",
        },
    )
    return str(response["access_token"])


def _healthy() -> None:
    url = f"{HOST}:{MANAGEMENT_PORT}/q/health"
    with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310
        assert json.loads(resp.read())["status"] == "UP"


def _create_catalog(root: str, name: str, *, purge: bool) -> None:
    properties = {"default-base-location": f"{S3_LOCATION}{name}/"}
    if purge:
        properties["polaris.config.drop-with-purge.enabled"] = "true"
    call(
        "POST",
        "/management/v1/catalogs",
        token=root,
        body={
            "catalog": {
                "name": name,
                "type": "INTERNAL",
                "properties": properties,
                "storageConfigInfo": {
                    "storageType": "S3",
                    "allowedLocations": [f"{S3_LOCATION}{name}/"],
                    # how clients reach the storage, and how Polaris itself does
                    "endpoint": f"{HOST}:{S3_PORT}",
                    "endpointInternal": "http://s3:8333",
                    "pathStyleAccess": True,
                    "stsUnavailable": True,
                },
            }
        },
    )


def _grant_writer(root: str, catalog: str) -> None:
    call("POST", f"/management/v1/catalogs/{catalog}/catalog-roles", token=root,
         body={"catalogRole": {"name": "writer"}})  # fmt: skip
    call(
        "PUT",
        f"/management/v1/catalogs/{catalog}/catalog-roles/writer/grants",
        token=root,
        body={"grant": {"type": "catalog", "privilege": "CATALOG_MANAGE_CONTENT"}},
    )
    call(
        "PUT",
        f"/management/v1/principal-roles/etl/catalog-roles/{catalog}",
        token=root,
        body={"catalogRole": {"name": "writer"}},
    )


@pytest.fixture(scope="module")
def principal() -> Iterator[tuple[str, str]]:
    """Polaris + SeaweedFS; yields the client id and secret of the ``platybus`` principal."""
    network = Network()
    network.create()
    polaris = (
        DockerContainer(POLARIS_IMAGE)
        .with_envs(
            POLARIS_BOOTSTRAP_CREDENTIALS=f"POLARIS,{ROOT_ID},{ROOT_SECRET}",
            **{"polaris.realm-context.realms": "POLARIS", "quarkus.otel.sdk.disabled": "true"},
            # Polaris' own S3 client (it writes table metadata)
            AWS_ACCESS_KEY_ID=SANDBOX_USER,
            AWS_SECRET_ACCESS_KEY=SANDBOX_PASSWORD,
            AWS_REGION=SANDBOX_REGION,
        )
        .with_network(network)
        .with_bind_ports(8181, POLARIS_PORT)
        .with_bind_ports(8182, MANAGEMENT_PORT)
    )
    try:
        with seaweedfs(network, S3_PORT):
            try:
                start(polaris)
                wait_until(_healthy, timeout=120, what="polaris")
                root = wait_until(lambda: oauth_token(ROOT_ID, ROOT_SECRET), what="polaris token")
                _create_catalog(root, CATALOG, purge=True)
                _create_catalog(root, NO_PURGE_CATALOG, purge=False)
                created = call(
                    "POST",
                    "/management/v1/principals",
                    token=root,
                    body={"principal": {"name": "platybus"}},
                )
                credentials = created["credentials"]
                call("POST", "/management/v1/principal-roles", token=root,
                     body={"principalRole": {"name": "etl"}})  # fmt: skip
                call(
                    "PUT",
                    "/management/v1/principals/platybus/principal-roles",
                    token=root,
                    body={"principalRole": {"name": "etl"}},
                )
                _grant_writer(root, CATALOG)
                _grant_writer(root, NO_PURGE_CATALOG)
                yield str(credentials["clientId"]), str(credentials["clientSecret"])
            finally:
                polaris.stop()
    finally:
        network.remove()


def polaris_settings(principal: tuple[str, str], **extra: Any) -> dict[str, Any]:
    client_id, client_secret = principal
    return {
        "uri": f"{API}/catalog",
        "warehouse": CATALOG,
        "client_id": client_id,
        "client_secret": client_secret,
        "s3_endpoint": f"{HOST}:{S3_PORT}",
        "s3_access_key_id": SANDBOX_USER,
        "s3_secret_access_key": SANDBOX_PASSWORD,
        **extra,
    }


@pytest.fixture
def polaris(principal: tuple[str, str]) -> Iterator[dict[str, Any]]:
    """Store settings for the test catalog, empty before and after the test."""
    values = polaris_settings(principal)
    wipe(values)
    yield values
    wipe(values)


def test_oauth2_project_rebuilds_atomically(polaris: dict[str, Any], tmp_path: Path) -> None:
    root = tmp_path / "p"
    create_project(root)
    use_iceberg_primary(root, polaris)
    project = load_project(root)
    with Engine.open(project) as engine:
        facts = engine.primary.describe()
        assert facts["auth"] == "oauth2"
        assert polaris["client_secret"] not in json.dumps(facts)
        for _ in range(2):
            result = run_pipeline(engine, project, "demo")
            assert result.status == "success", result.error
            assert engine.execute("SELECT count(*) FROM marts.sales_daily").rows() == [(5,)]
        # the second run replaced the tables in one commit each (pyiceberg, same OAuth2
        # principal): the history of the first load is still there
        snapshots = engine.snapshots("raw.orders")
        assert len(snapshots) >= 3
        first = snapshots[-1].version
        assert engine.execute(
            f"SELECT count(*) FROM raw.orders AT (VERSION => {first})"
        ).rows() == [(10,)]
        assert engine.execute("SELECT count(*) FROM staging.stg_orders").rows() == [(9,)]


def test_static_token(polaris: dict[str, Any]) -> None:
    token = oauth_token(polaris["client_id"], polaris["client_secret"])
    values = {k: v for k, v in polaris.items() if k not in ("client_id", "client_secret")}
    con = attached({**values, "token": token})
    try:
        con.execute("CREATE SCHEMA ice.tok")
        con.execute("CREATE TABLE ice.tok.t AS SELECT 1 AS id")
        assert con.execute("SELECT id FROM ice.tok.t").fetchall() == [(1,)]
    finally:
        con.close()


def test_wrong_secret_is_a_redacted_catalog_error(principal: tuple[str, str]) -> None:
    values = polaris_settings(principal, client_secret="wrong-secret-never-shown")
    store = IcebergStore("ice", IcebergSettings.model_validate(values))
    con = raw_duckdb()
    try:
        with pytest.raises(CatalogError) as info:
            store.attach(con)
    finally:
        con.close()
    assert "cannot attach Iceberg catalog" in str(info.value)
    assert "wrong-secret-never-shown" not in str(info.value)


def test_purge_needs_polaris_configuration(principal: tuple[str, str]) -> None:
    """Polaris refuses purging drops unless the catalog enables it; purge can be turned off."""
    values = polaris_settings(principal, warehouse=NO_PURGE_CATALOG)
    con = attached(values)
    try:
        con.execute("CREATE SCHEMA ice.np")
        con.execute("CREATE TABLE ice.np.t AS SELECT 1 AS id")
        with pytest.raises(duckdb.Error, match="DROP_WITH_PURGE_ENABLED"):
            con.execute("DROP TABLE ice.np.t")
    finally:
        con.close()
    values = {**values, "purge_dropped_tables": False}
    con = attached(values)
    try:
        con.execute("DROP TABLE ice.np.t")
        con.execute("DROP SCHEMA ice.np")
    finally:
        con.close()
