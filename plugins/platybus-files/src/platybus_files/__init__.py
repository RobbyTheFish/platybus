"""Platybus plugin: file sources — S3, Google Cloud Storage, HTTP(S) and local files."""

from collections.abc import Mapping

from platybus.plugins import ConnectorSpec, FormField, Plugin
from platybus_files.file import FileConnector
from platybus_files.http import HttpConnector
from platybus_files.s3 import GCSConnector, S3Connector

_FORMAT = FormField(
    "format",
    "File format",
    "query:format",
    kind="select",
    options=("csv", "parquet", "json"),
    help="Leave empty to infer it from the file extension.",
)


def _file_url(values: Mapping[str, str]) -> str:
    path = values["path"].replace("\\", "/")
    absolute = path.startswith("/") or (len(path) > 1 and path[1] == ":")
    url = f"file:///{path.lstrip('/')}" if absolute else f"file://./{path.removeprefix('./')}"
    return url + (f"?format={values['format']}" if values.get("format") else "")


plugin = Plugin(
    name="files",
    kind="connector",
    title="Files (S3, GCS, HTTP, local)",
    description="Read CSV, Parquet and JSON files from object stores, URLs and local folders.",
    connectors=(
        ConnectorSpec(
            cls=S3Connector,
            key="s3",
            title="S3-compatible storage",
            description="AWS S3, SeaweedFS, MinIO and other S3 APIs.",
            fields=(
                FormField("bucket", "Bucket", "host", required=True),
                FormField("prefix", "Prefix", "path", placeholder="exports/2026"),
                FormField(
                    "endpoint",
                    "Endpoint",
                    "query:endpoint",
                    placeholder="https://s3.example.com",
                    help="Leave empty for AWS S3.",
                ),
                FormField("region", "Region", "query:region", placeholder="us-east-1"),
                FormField("key_id", "Access key ID", "query:key_id"),
                FormField(
                    "secret", "Secret access key", "query:secret", kind="password", secret=True
                ),
                FormField(
                    "url_style",
                    "URL style",
                    "query:url_style",
                    kind="select",
                    options=("path", "vhost"),
                ),
                _FORMAT,
            ),
        ),
        ConnectorSpec(
            cls=GCSConnector,
            key="gs",
            title="Google Cloud Storage",
            description="Buckets accessed with HMAC keys.",
            fields=(
                FormField("bucket", "Bucket", "host", required=True),
                FormField("prefix", "Prefix", "path"),
                FormField("key_id", "HMAC key ID", "query:key_id"),
                FormField("secret", "HMAC secret", "query:secret", kind="password", secret=True),
                _FORMAT,
            ),
        ),
        ConnectorSpec(
            cls=HttpConnector,
            key="https",
            title="HTTP(S) files",
            description="A CSV, Parquet or JSON file (or a base URL) served over HTTP.",
            fields=(
                FormField(
                    "url",
                    "URL",
                    "url",
                    required=True,
                    placeholder="https://example.com/data/rates.csv",
                ),
            ),
        ),
        ConnectorSpec(
            cls=FileConnector,
            key="file",
            title="Local files",
            description="A folder or file on the server's disk.",
            fields=(
                FormField(
                    "path",
                    "Path",
                    "path",
                    required=True,
                    placeholder="data/exports",
                    help="Absolute, or relative to the project directory.",
                ),
                _FORMAT,
            ),
            build_url=_file_url,
        ),
    ),
)

__all__ = ["FileConnector", "GCSConnector", "HttpConnector", "S3Connector", "plugin"]
