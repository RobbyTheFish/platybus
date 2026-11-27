"""Apache Iceberg store: tables in an Iceberg REST catalog, data files in S3.

DuckDB's ``iceberg`` extension attaches the catalog and reads and writes the tables
natively; Platybus only builds the ``ATTACH`` and adapts ETL to what the extension
supports (see :data:`CAPABILITIES`).
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import duckdb
from pydantic import Field, model_validator

from platybus.catalog.base import Snapshot
from platybus.catalog.ducklake import load_extension
from platybus.config.base import StrictModel
from platybus.config.secrets import mask, redact
from platybus.errors import CatalogError
from platybus.log import get_logger
from platybus.sqlutil import quote_ident, quote_literal, quote_qualified
from platybus.stores.base import BaseStore, StoreBackend, StoreCapabilities, StoreContext
from platybus_iceberg.overwrite import TableOverwriter
from platybus_iceberg.overwrite import supported as overwrite_supported
from platybus_iceberg.types import storable_select

log = get_logger(__name__)

#: What DuckDB-Iceberg supports (probed with DuckDB 1.5): no ``CREATE OR REPLACE TABLE``,
#: no views; ``MERGE INTO``, snapshots and time travel work.
CAPABILITIES = StoreCapabilities(replace_table=False, views=False, merge=True, snapshots=True)

EXTENSIONS = ("iceberg", "httpfs")

#: ``snapshots()`` without a table walks the catalog; these caps keep it cheap.
MAX_TABLES_SCANNED = 50
MAX_SNAPSHOTS = 500

AccessDelegation = Literal["none", "vended_credentials"]


class IcebergSettings(StrictModel):
    """Settings of an ``iceberg`` store: a REST catalog plus the object storage behind it."""

    uri: str = Field(
        ...,
        min_length=1,
        title="Catalog URI",
        description="Endpoint of the Iceberg REST catalog, e.g. https://catalog.example.com/api "
        "(the part before /v1/...).",
    )
    warehouse: str = Field(
        "",
        title="Warehouse",
        description="Warehouse to open, exactly as the catalog expects it: a name "
        "(Polaris, Lakekeeper) or a location such as s3://bucket/prefix/. "
        "May be empty for a single-warehouse catalog.",
    )
    token: str | None = Field(
        None,
        title="Bearer token",
        description="Static bearer token for the catalog. Leave empty when using OAuth2 "
        "client credentials or no authentication. Tokens are not refreshed.",
    )
    client_id: str | None = Field(
        None,
        title="OAuth2 client id",
        description="Client id for the OAuth2 client-credentials flow (with the client secret).",
    )
    client_secret: str | None = Field(
        None, title="OAuth2 client secret", description="Client secret for the OAuth2 flow."
    )
    oauth2_server_uri: str | None = Field(
        None,
        title="OAuth2 token endpoint",
        description="Token endpoint of the identity provider. "
        "Empty = the catalog's own <uri>/v1/oauth/tokens.",
    )
    scope: str | None = Field(
        None, title="OAuth2 scope", description="Scope to request, e.g. PRINCIPAL_ROLE:ALL."
    )
    sigv4: bool = Field(
        False,
        title="AWS SigV4",
        description="Sign catalog requests with AWS Signature V4 using the S3 credentials "
        "below (AWS Glue, S3 Tables).",
    )
    s3_endpoint: str | None = Field(
        None,
        title="S3 endpoint",
        description="Endpoint of an S3-compatible storage as this machine reaches it, e.g. "
        "http://127.0.0.1:9000. Empty = AWS S3. The scheme decides whether TLS is used.",
    )
    s3_region: str = Field("us-east-1", title="S3 region", description="Region of the bucket.")
    s3_access_key_id: str | None = Field(
        None, title="S3 access key id", description="Access key for the data files."
    )
    s3_secret_access_key: str | None = Field(
        None, title="S3 secret access key", description="Secret key for the data files."
    )
    s3_session_token: str | None = Field(
        None, title="S3 session token", description="Session token of temporary credentials."
    )
    s3_url_style: Literal["path", "vhost"] | None = Field(
        None,
        title="S3 URL style",
        description="path for MinIO / SeaweedFS style endpoints, vhost for AWS. "
        "Empty = path when an endpoint is set, otherwise vhost.",
    )
    s3_scope: str | None = Field(
        None,
        title="S3 credentials scope",
        description="s3://bucket/prefix the S3 credentials apply to. Empty = the bucket of the "
        "warehouse when it is an s3:// location, otherwise every S3 path.",
    )
    access_delegation: AccessDelegation | None = Field(
        None,
        title="Access delegation",
        description="vended_credentials = ask the catalog for storage credentials; none = use "
        "the S3 settings above. Empty = none when S3 credentials or an endpoint are set, "
        "otherwise vended_credentials.",
    )
    read_only: bool = Field(False, title="Read-only", description="Attach the catalog read-only.")
    purge_dropped_tables: bool = Field(
        True,
        title="Purge dropped tables",
        description="Ask the catalog to delete the files of a dropped table. Full reloads "
        "re-create tables, so without it every reload leaves the old files in the bucket.",
    )

    @model_validator(mode="after")
    def _check(self) -> IcebergSettings:
        if any(c.isspace() for c in self.uri):
            raise ValueError("uri must not contain whitespace")
        if self.token and (self.client_id or self.client_secret):
            raise ValueError("set either token or client_id + client_secret, not both")
        if bool(self.client_id) != bool(self.client_secret):
            raise ValueError("client_id and client_secret must be set together")
        if (self.oauth2_server_uri or self.scope) and not self.client_id:
            raise ValueError("oauth2_server_uri and scope need client_id + client_secret")
        if self.sigv4 and (self.token or self.client_id):
            raise ValueError("sigv4 cannot be combined with token or client credentials")
        if bool(self.s3_access_key_id) != bool(self.s3_secret_access_key):
            raise ValueError("s3_access_key_id and s3_secret_access_key must be set together")
        if self.s3_session_token and not self.s3_access_key_id:
            raise ValueError("s3_session_token needs s3_access_key_id + s3_secret_access_key")
        if self.s3_scope and not self.s3_scope.startswith("s3://"):
            raise ValueError("s3_scope must look like s3://bucket/prefix")
        return self

    @property
    def auth(self) -> str:
        """How catalog requests are authorized: none | token | oauth2 | sigv4."""
        if self.sigv4:
            return "sigv4"
        if self.token:
            return "token"
        if self.client_id:
            return "oauth2"
        return "none"

    @property
    def has_s3(self) -> bool:
        """Whether DuckDB gets its own S3 secret for the data files."""
        return bool(self.s3_endpoint or self.s3_access_key_id)

    @property
    def delegation(self) -> AccessDelegation:
        if self.access_delegation is not None:
            return self.access_delegation
        return "none" if self.has_s3 else "vended_credentials"


def _split_endpoint(endpoint: str) -> tuple[str, bool]:
    """``http://host:9000/`` -> (``host:9000``, use_ssl=False); no scheme means TLS."""
    if "://" not in endpoint:
        return endpoint.strip("/"), True
    parts = urlsplit(endpoint)
    return parts.netloc + parts.path.rstrip("/"), parts.scheme.lower() != "http"


class IcebergStore(BaseStore):
    """An Iceberg REST catalog attached through DuckDB's ``iceberg`` extension."""

    type = "iceberg"
    capabilities = CAPABILITIES

    def __init__(self, name: str, settings: IcebergSettings) -> None:
        super().__init__(name)
        self.settings = settings
        #: Atomic rebuilds of existing tables (``None``: DROP + RENAME swap instead).
        self.overwriter: TableOverwriter | None = (
            TableOverwriter(settings, self.secrets()) if overwrite_supported(settings) else None
        )

    # ------------------------------------------------------------------ attach
    @property
    def secret_name(self) -> str:
        return f"platybus_store_{self.name}"

    @property
    def s3_scope(self) -> str | None:
        """Paths the S3 secret applies to (``None`` = every S3 path)."""
        settings = self.settings
        if settings.s3_scope:
            return settings.s3_scope
        if settings.warehouse.startswith(("s3://", "s3a://", "s3n://")):
            bucket = urlsplit(settings.warehouse).netloc
            if bucket:
                return f"s3://{bucket}/"
        return None

    def storage_secret_sql(self) -> str | None:
        """``CREATE SECRET`` for the data files (``None`` when credentials are vended)."""
        settings = self.settings
        if not settings.has_s3:
            return None
        options = ["TYPE s3", f"REGION {quote_literal(settings.s3_region)}"]
        if settings.s3_access_key_id and settings.s3_secret_access_key:
            options.append(f"KEY_ID {quote_literal(settings.s3_access_key_id)}")
            options.append(f"SECRET {quote_literal(settings.s3_secret_access_key)}")
            if settings.s3_session_token:
                options.append(f"SESSION_TOKEN {quote_literal(settings.s3_session_token)}")
        url_style = settings.s3_url_style
        if settings.s3_endpoint:
            host, use_ssl = _split_endpoint(settings.s3_endpoint)
            options.append(f"ENDPOINT {quote_literal(host)}")
            options.append(f"USE_SSL {'true' if use_ssl else 'false'}")
            url_style = url_style or "path"
        if url_style:
            options.append(f"URL_STYLE {quote_literal(url_style)}")
        scope = self.s3_scope
        if scope:
            options.append(f"SCOPE {quote_literal(scope)}")
        return f"CREATE OR REPLACE SECRET {quote_ident(self.secret_name)} ({', '.join(options)})"

    def attach_statement(self) -> str:
        settings = self.settings
        options = ["TYPE iceberg", f"ENDPOINT {quote_literal(settings.uri.rstrip('/'))}"]
        if settings.sigv4:
            options.append("AUTHORIZATION_TYPE 'sigv4'")
        elif settings.token:
            options.append("AUTHORIZATION_TYPE 'oauth2'")
            options.append(f"TOKEN {quote_literal(settings.token)}")
        elif settings.client_id and settings.client_secret:
            options.append("AUTHORIZATION_TYPE 'oauth2'")
            options.append(f"CLIENT_ID {quote_literal(settings.client_id)}")
            options.append(f"CLIENT_SECRET {quote_literal(settings.client_secret)}")
            if settings.oauth2_server_uri:
                options.append(f"OAUTH2_SERVER_URI {quote_literal(settings.oauth2_server_uri)}")
            if settings.scope:
                options.append(f"OAUTH2_SCOPE {quote_literal(settings.scope)}")
        else:
            options.append("AUTHORIZATION_TYPE 'none'")
        options.append(f"ACCESS_DELEGATION_MODE {quote_literal(settings.delegation)}")
        if settings.purge_dropped_tables and not settings.read_only:
            options.append("PURGE_REQUESTED true")
        # Explicit on purpose: DuckDB attaches a warehouse given as s3://... read-only.
        options.append(f"READ_ONLY {'true' if settings.read_only else 'false'}")
        return (
            f"ATTACH IF NOT EXISTS {quote_literal(settings.warehouse)} "
            f"AS {quote_ident(self.name)} ({', '.join(options)})"
        )

    def _setup_sql(self) -> list[str]:
        secret = self.storage_secret_sql()
        return [*([secret] if secret else []), self.attach_statement()]

    def attach_sql(self) -> list[str]:
        return [
            *(f"INSTALL {ext}" for ext in EXTENSIONS),
            *(f"LOAD {ext}" for ext in EXTENSIONS),
            *self._setup_sql(),
        ]

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        for ext in EXTENSIONS:
            load_extension(con, ext)
        try:
            for statement in self._setup_sql():
                con.execute(statement)
        except duckdb.Error as exc:
            raise CatalogError(
                f"cannot attach Iceberg catalog {mask(self.settings.uri)}: "
                f"{redact(str(exc), self.secrets())}"
            ) from None
        log.debug("iceberg catalog attached", store=self.name, uri=mask(self.settings.uri))

    # ------------------------------------------------------------------ facts
    def describe(self) -> dict[str, str]:
        settings = self.settings
        facts = {
            "catalog": "iceberg-rest",
            "uri": mask(settings.uri),
            "warehouse": mask(settings.warehouse),
            "location": mask(settings.warehouse or settings.uri),
            "auth": settings.auth,
            "access_delegation": settings.delegation,
        }
        if settings.s3_endpoint:
            facts["s3_endpoint"] = mask(settings.s3_endpoint)
        return facts

    def secrets(self) -> list[str]:
        settings = self.settings
        candidates = (
            settings.token,
            settings.client_secret,
            settings.s3_secret_access_key,
            settings.s3_session_token,
        )
        return [value for value in candidates if value]

    # ------------------------------------------------------------------ writes
    def _exists(self, con: duckdb.DuckDBPyConnection, schema: str, name: str) -> bool:
        row = con.execute(
            "SELECT 1 FROM duckdb_tables() WHERE database_name = ? AND schema_name = ? "
            "AND table_name = ?",
            [self.name, schema, name],
        ).fetchone()
        return row is not None

    def create_table_as(
        self, con: duckdb.DuckDBPyConnection, schema: str, name: str, select_sql: str
    ) -> None:
        """(Re)create ``schema.name`` from a query (:class:`platybus.stores.base.TableWriter`).

        Columns of types Iceberg cannot hold are cast (see :mod:`platybus_iceberg.types`).
        A new table is created by DuckDB. An existing one is replaced atomically by one
        catalog commit that keeps its snapshot history (:mod:`platybus_iceberg.overwrite`),
        evolving its schema when the query's columns changed. Only where that path is
        unavailable (SigV4 catalogs) is the table swapped by DROP + RENAME.
        """
        select = storable_select(con, select_sql)
        target = quote_qualified(self.name, schema, name)
        if not self._exists(con, schema, name):
            con.execute(f"CREATE TABLE {target} AS\n{select}\n")
            return
        if self.overwriter is not None:
            self.overwriter.overwrite(con, schema, name, select)
            return
        self._swap(con, schema, name, select)

    def _swap(self, con: duckdb.DuckDBPyConnection, schema: str, name: str, select: str) -> None:
        """Build the table under a temporary name, then DROP + RENAME it into place.

        A failing query leaves the old table intact, but the swap is two catalog calls
        (not atomic) and the new table starts a new snapshot history.
        """
        target = quote_qualified(self.name, schema, name)
        staging_name = f"{name}__pb_{uuid.uuid4().hex[:8]}"
        staging = quote_qualified(self.name, schema, staging_name)
        try:
            con.execute(f"CREATE TABLE {staging} AS\n{select}\n")
            con.execute(f"DROP TABLE IF EXISTS {target}")
            con.execute(f"ALTER TABLE {staging} RENAME TO {quote_ident(name)}")
        except duckdb.Error:
            with contextlib.suppress(duckdb.Error):
                con.execute(f"DROP TABLE IF EXISTS {staging}")
            raise

    # ------------------------------------------------------------------ snapshots
    def _table_snapshots(
        self, con: duckdb.DuckDBPyConnection, schema: str, name: str
    ) -> list[Snapshot]:
        result = con.execute(
            f"SELECT * FROM iceberg_snapshots({quote_qualified(self.name, schema, name)})"
        )
        columns = [str(d[0]) for d in result.description or []]
        snapshots: list[Snapshot] = []
        for row in result.fetchall():
            record: dict[str, Any] = dict(zip(columns, row, strict=True))
            snapshot_id = int(record["snapshot_id"])
            stamp = record.get("timestamp_ms")
            if isinstance(stamp, datetime) and stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=UTC)  # Iceberg snapshot times are UTC
            operation = str(record.get("operation") or "commit")
            snapshots.append(
                Snapshot(
                    snapshot_id=snapshot_id,
                    snapshot_time=stamp if isinstance(stamp, datetime) else datetime.now(UTC),
                    schema_version=int(record.get("sequence_number") or 0),
                    changes={operation: [f"{schema}.{name}"]},
                    version=str(snapshot_id),
                )
            )
        return snapshots

    def snapshots(self, con: duckdb.DuckDBPyConnection, table: str | None = None) -> list[Snapshot]:
        """Snapshots, newest first.

        Iceberg snapshots belong to a table, so pass ``table`` (``schema.table``) to get
        the versions usable in ``FROM schema.table AT (VERSION => <version>)``. Without a
        table this returns a recent-activity feed: the snapshots of up to
        :data:`MAX_TABLES_SCANNED` tables merged by time (``changes`` names the table each
        one belongs to), at most :data:`MAX_SNAPSHOTS` entries. ``schema_version`` carries
        the table's sequence number.
        """
        if table is not None:
            schema, _, name = table.rpartition(".")
            if not schema or not name or not self._exists(con, schema, name):
                return []
            found = self._table_snapshots(con, schema, name)
        else:
            rows = con.execute(
                "SELECT schema_name, table_name FROM duckdb_tables() WHERE database_name = ? "
                "ORDER BY schema_name, table_name LIMIT ?",
                [self.name, MAX_TABLES_SCANNED],
            ).fetchall()
            found = []
            for schema, name in rows:
                if schema in self.hidden_schemas:
                    continue
                try:
                    found.extend(self._table_snapshots(con, str(schema), str(name)))
                except duckdb.Error as exc:  # e.g. dropped by another writer meanwhile
                    log.debug("snapshots skipped", table=f"{schema}.{name}", error=str(exc))
        found.sort(key=lambda s: (s.snapshot_time, s.schema_version), reverse=True)
        return found[:MAX_SNAPSHOTS]


def iceberg_store(context: StoreContext) -> StoreBackend:
    settings = IcebergSettings.model_validate(dict(context.settings))
    return IcebergStore(context.name, settings)
