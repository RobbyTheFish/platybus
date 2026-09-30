"""S3 and Google Cloud Storage connectors (strategy *attach*, DuckDB ``httpfs``).

URLs::

    s3://bucket/prefix?endpoint=https://s3.example.com&region=eu-1
        &key_id=${S3_KEY_ID}&secret=${S3_SECRET}&url_style=path
    gs://bucket/prefix?key_id=${GCS_HMAC_KEY_ID}&secret=${GCS_HMAC_SECRET}

:meth:`attach` creates a DuckDB secret scoped to ``bucket/prefix``; afterwards any
``read_parquet('s3://bucket/prefix/...')`` in SQL is authenticated. GCS uses HMAC keys
(interoperability credentials).
"""

from __future__ import annotations

from typing import ClassVar
from urllib.parse import urlencode, urlsplit, urlunsplit

import duckdb

from platybus.connectors.base import ConnectionCheck, ParsedUrl
from platybus.connectors.common import ensure_extension, run_check
from platybus.connectors.files import FileSourceConnector
from platybus.connectors.registry import register
from platybus.errors import ConfigError
from platybus.sqlutil import quote_ident, quote_literal
from platybus.storage.base import S3Settings
from platybus.storage.s3 import parse_s3_url

#: Options of the connector itself (not part of the store settings).
READ_OPTIONS = frozenset({"format"})
GCS_OPTIONS = frozenset({"key_id", "secret", "format"})


def secret_name(connection: str) -> str:
    return f"platybus_conn_{connection}"


class _BucketConnector(FileSourceConnector):
    """Common parts of bucket-addressed object stores."""

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        if not url.host:
            raise ConfigError(f"{url.masked}: bucket is missing ({url.scheme}://bucket/prefix)")
        self.bucket = url.host
        self.prefix = url.path.strip("/")

    @property
    def base_location(self) -> str:
        base = f"{self.url.scheme}://{self.bucket}"
        return f"{base}/{self.prefix}" if self.prefix else base

    def secret_sql(self) -> str | None:
        raise NotImplementedError

    def attach(self, con: duckdb.DuckDBPyConnection) -> None:
        ensure_extension(con, "httpfs")
        sql = self.secret_sql()
        if sql:
            con.execute(sql)

    def test(self, con: duckdb.DuckDBPyConnection) -> ConnectionCheck:
        def probe() -> str:
            self.attach(con)
            rows = con.execute(
                f"SELECT file FROM glob({quote_literal(self.base_location + '/*')}) LIMIT 5"
            ).fetchall()
            more = "+" if len(rows) == 5 else ""
            return f"reachable: {self.base_location} ({len(rows)}{more} objects at top level)"

        return run_check(self.url, probe)

    def list_objects(self, con: duckdb.DuckDBPyConnection, prefix: str = "") -> list[str]:
        return self.glob_keys(con, prefix)


@register
class S3Connector(_BucketConnector):
    """Objects in an S3-compatible bucket (AWS, SeaweedFS, MinIO, R2, ...)."""

    scheme: ClassVar[tuple[str, ...]] = ("s3",)

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        parts = urlsplit(url.raw)
        store_params = [(k, v) for k, v in url.params.items() if k not in READ_OPTIONS]
        store_url = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(store_params), "")
        )
        # Connection URLs are explicit: no fallback to AWS_* variables of the process.
        self.settings: S3Settings = parse_s3_url(store_url, {})
        if bool(self.settings.key_id) != bool(self.settings.secret):
            raise ConfigError(f"{url.masked}: set both key_id and secret (or neither)")

    def secret_sql(self) -> str:
        s3 = self.settings
        options = [
            "TYPE s3",
            f"REGION {quote_literal(s3.region)}",
            f"URL_STYLE {quote_literal(s3.url_style)}",
            f"USE_SSL {'true' if s3.use_ssl else 'false'}",
            f"SCOPE {quote_literal(self.base_location)}",
        ]
        if s3.endpoint_host:
            options.append(f"ENDPOINT {quote_literal(s3.endpoint_host)}")
        if s3.key_id and s3.secret:
            options.append(f"KEY_ID {quote_literal(s3.key_id)}")
            options.append(f"SECRET {quote_literal(s3.secret)}")
            if s3.session_token:
                options.append(f"SESSION_TOKEN {quote_literal(s3.session_token)}")
        return (
            f"CREATE OR REPLACE SECRET {quote_ident(secret_name(self.name))} ({', '.join(options)})"
        )


@register
class GCSConnector(_BucketConnector):
    """Objects in a Google Cloud Storage bucket (HMAC keys)."""

    scheme: ClassVar[tuple[str, ...]] = ("gs", "gcs")

    def __init__(self, name: str, url: ParsedUrl) -> None:
        super().__init__(name, url)
        url.require_known_options(set(GCS_OPTIONS))
        if bool(url.option("key_id")) != bool(url.option("secret")):
            raise ConfigError(f"{url.masked}: set both key_id and secret (or neither)")

    @property
    def base_location(self) -> str:
        base = f"gs://{self.bucket}"  # DuckDB understands gs:// (gcs:// is an alias here)
        return f"{base}/{self.prefix}" if self.prefix else base

    def secret_sql(self) -> str | None:
        key_id, secret = self.url.option("key_id"), self.url.option("secret")
        if not (key_id and secret):
            return None
        options = [
            "TYPE gcs",
            f"KEY_ID {quote_literal(key_id)}",
            f"SECRET {quote_literal(secret)}",
            f"SCOPE {quote_literal(self.base_location)}",
        ]
        return (
            f"CREATE OR REPLACE SECRET {quote_ident(secret_name(self.name))} ({', '.join(options)})"
        )
