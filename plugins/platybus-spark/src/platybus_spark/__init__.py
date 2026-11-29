"""Platybus plugin: Apache Spark connector (Spark Connect) and a sandbox Spark."""

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus.stores import SandboxPreset
from platybus_spark.connector import SparkConnector
from platybus_spark.sandbox import SPARK_DATABASE, SPARK_PORT, SPARK_SERVICE

plugin = Plugin(
    name="spark",
    kind="connector",
    title="Apache Spark",
    description="Extract from Apache Spark through Spark Connect: queries run in Spark, "
    "rows stream back as Arrow.",
    connectors=(
        ConnectorSpec(
            cls=SparkConnector,
            key="spark",
            title="Apache Spark",
            description=(
                "Source for ingestion jobs through a Spark Connect server (sc://host:15002): "
                "table: database.table or catalog.database.table, or query: in Spark SQL. Not "
                "queryable as a catalog: load the data first."
            ),
            fields=(
                FormField(
                    "host",
                    "Spark Connect host",
                    "host",
                    required=True,
                    placeholder="spark-connect.example.com",
                ),
                FormField(
                    "port",
                    "Port",
                    "port",
                    kind="number",
                    placeholder="15002",
                    help="The Spark Connect server port (15002 by default), not the master's 7077.",
                ),
                FormField(
                    "database",
                    "Database",
                    "query:database",
                    help="Default database for unqualified table names.",
                ),
                FormField(
                    "catalog",
                    "Catalog",
                    "query:catalog",
                    placeholder="spark_catalog",
                    help="Default catalog, e.g. an Iceberg or Unity catalog configured in Spark.",
                ),
                FormField(
                    "use_ssl",
                    "Use TLS",
                    "query:use_ssl",
                    kind="checkbox",
                    help="Connect over TLS (implied when a token is set).",
                ),
                FormField(
                    "token",
                    "Token",
                    "query:token",
                    kind="password",
                    secret=True,
                    help="Bearer token for a Connect server behind an authenticating proxy.",
                ),
                FormField("user_id", "User id", "query:user_id", placeholder="platybus"),
            ),
            sandbox=SandboxPreset(
                services=(SPARK_SERVICE.name,),
                settings={
                    "host": "127.0.0.1",
                    "port": str(SPARK_PORT),
                    "database": SPARK_DATABASE,
                },
            ),
        ),
    ),
    sandbox=(SPARK_SERVICE,),
)

__all__ = ["SparkConnector", "plugin"]
