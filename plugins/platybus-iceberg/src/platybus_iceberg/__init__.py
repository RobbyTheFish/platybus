"""Platybus plugin: Apache Iceberg store (REST catalog)."""

from platybus.plugins import Plugin
from platybus.stores.base import StoreSpec
from platybus_iceberg.sandbox import ICEBERG_PRESET, ICEBERG_SERVICE
from platybus_iceberg.store import CAPABILITIES, IcebergSettings, IcebergStore, iceberg_store

plugin = Plugin(
    name="iceberg",
    kind="store",
    title="Apache Iceberg",
    description="Keep tables in Apache Iceberg through a REST catalog (DuckDB iceberg extension).",
    stores=(
        StoreSpec(
            key="iceberg",
            title="Apache Iceberg",
            category="lakehouse",
            factory=iceberg_store,
            description="Open table format: Parquet files in S3, tables registered in an "
            "Iceberg REST catalog (Polaris, Lakekeeper, Nessie, AWS Glue, ...), readable by "
            "Spark, Trino and others. Snapshots and time travel; no views.",
            settings_model=IcebergSettings,
            capabilities=CAPABILITIES,
            transforms=("sql", "dbt"),
            sandbox=ICEBERG_PRESET,
        ),
    ),
    sandbox=(ICEBERG_SERVICE,),
)

__all__ = ["IcebergSettings", "IcebergStore", "plugin"]
