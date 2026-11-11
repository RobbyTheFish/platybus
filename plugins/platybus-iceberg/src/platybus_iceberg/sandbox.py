"""Sandbox service: an Iceberg REST catalog next to the sandbox S3 store.

The catalog is Apache's ``iceberg-rest-fixture`` (the reference REST server over a JDBC
catalog). Its table registry is a SQLite file on a named volume, so tables survive a
sandbox restart; data and metadata files live in the sandbox bucket.
"""

from __future__ import annotations

from platybus.sandbox.base import (
    SANDBOX_BUCKET,
    SANDBOX_PASSWORD,
    SANDBOX_REGION,
    SANDBOX_USER,
    SandboxService,
)
from platybus.sandbox.builtin import S3_ENDPOINT, S3_INTERNAL_ENDPOINT
from platybus.stores.base import SandboxPreset

ICEBERG_PORT = 18181
ICEBERG_IMAGE = "apache/iceberg-rest-fixture:1.10.1"
#: How the host (and so a locally running hub) reaches the catalog.
ICEBERG_ENDPOINT = f"http://127.0.0.1:{ICEBERG_PORT}"
#: Warehouse location inside the sandbox bucket.
ICEBERG_WAREHOUSE = f"s3://{SANDBOX_BUCKET}/iceberg/"
#: The image runs as user ``iceberg``; its (empty) home is the one writable directory a
#: named volume can be mounted on without changing ownership.
_CATALOG_DIR = "/home/iceberg"

ICEBERG_SERVICE = SandboxService(
    name="iceberg",
    title="Iceberg REST catalog",
    kind="catalog",
    image=ICEBERG_IMAGE,
    ports={ICEBERG_PORT: 8181},
    environment={
        "CATALOG_WAREHOUSE": ICEBERG_WAREHOUSE,
        "CATALOG_IO__IMPL": "org.apache.iceberg.aws.s3.S3FileIO",
        # The catalog writes table metadata itself, over the sandbox network.
        "CATALOG_S3_ENDPOINT": S3_INTERNAL_ENDPOINT,
        "CATALOG_S3_PATH__STYLE__ACCESS": "true",
        "CATALOG_URI": f"jdbc:sqlite:{_CATALOG_DIR}/iceberg_catalog.db",
        "AWS_ACCESS_KEY_ID": SANDBOX_USER,
        "AWS_SECRET_ACCESS_KEY": SANDBOX_PASSWORD,
        "AWS_REGION": SANDBOX_REGION,
    },
    healthcheck=("CMD-SHELL", "curl --fail --silent http://localhost:8181/v1/config || exit 1"),
    depends_on=("s3",),
    volumes={"iceberg-catalog": _CATALOG_DIR},
    description="Apache Iceberg REST catalog (reference implementation) with its warehouse "
    f"in the sandbox bucket ({ICEBERG_WAREHOUSE}). No authentication.",
    endpoints={
        "uri": ICEBERG_ENDPOINT,
        "warehouse": ICEBERG_WAREHOUSE,
        "s3_endpoint": S3_ENDPOINT,
    },
)

#: Store settings that connect an ``iceberg`` store to the sandbox from the host.
ICEBERG_PRESET = SandboxPreset(
    services=("s3", "iceberg"),
    settings={
        "uri": ICEBERG_ENDPOINT,
        "warehouse": ICEBERG_WAREHOUSE,
        "s3_endpoint": S3_ENDPOINT,
        "s3_region": SANDBOX_REGION,
        "s3_access_key_id": SANDBOX_USER,
        "s3_secret_access_key": SANDBOX_PASSWORD,
        "s3_url_style": "path",
    },
)
