"""Generate the dbt profile that points dbt-duckdb at the project's lake.

The profile mirrors what :class:`platybus.catalog.ducklake.DuckLakeFormat` does for the
core engine: an in-memory DuckDB with the DuckLake catalog attached under the catalog
name, ``DATA_PATH`` on the object store and inlining disabled. Secrets (catalog password,
S3 keys) are never written to disk: the file refers to them with ``env_var()`` and the
values are handed to the dbt process through its environment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import yaml

from platybus.catalog.ducklake import postgres_url_to_dsn, sqlite_url_to_path
from platybus.config.loader import Project
from platybus.config.runtime import LAKE_PREFIX, resolve_runtime
from platybus.config.secrets import mask
from platybus.errors import ConfigError
from platybus.storage import open_store
from platybus_dbt.settings import DbtSettings

PROFILE_NAME = "platybus"
TARGET_NAME = "platybus"
#: Schema of models that sit directly under ``models/`` (same as the ``sql`` engine).
DEFAULT_SCHEMA = "main"

ENV_CATALOG_DSN = "PLATYBUS_DBT_CATALOG_DSN"
ENV_S3_KEY_ID = "PLATYBUS_DBT_S3_KEY_ID"
ENV_S3_SECRET = "PLATYBUS_DBT_S3_SECRET"  # noqa: S105 - the name of a variable
ENV_S3_SESSION_TOKEN = "PLATYBUS_DBT_S3_SESSION_TOKEN"  # noqa: S105


def _env_var(name: str) -> str:
    return "{{ env_var('" + name + "') }}"


@dataclass(frozen=True)
class DbtProfile:
    """Rendered ``profiles.yml`` plus the secrets it refers to."""

    text: str
    #: Environment variables the dbt process needs (secret values; never logged).
    env: dict[str, str] = field(default_factory=dict, repr=False)
    #: Values to redact from anything dbt reports.
    secrets: list[str] = field(default_factory=list, repr=False)
    lake: str = "lake"

    def write(self, directory: Path) -> Path:
        """Write ``profiles.yml`` into ``directory`` (only when it changed)."""
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "profiles.yml"
        try:
            current: str | None = path.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current != self.text:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(self.text, encoding="utf-8", newline="\n")
            tmp.replace(path)
        return path


def build_profile(project: Project, settings: DbtSettings) -> DbtProfile:
    """Profile for the project's resolved storage and catalog."""
    primary = project.stores.get(project.default_store)
    if primary is not None and (primary.type != "ducklake" or primary.settings):
        # This profile only knows the project's default DuckLake; building against any
        # other store would silently write the models somewhere else.
        raise ConfigError(
            f"the dbt engine does not support the '{primary.type}' store "
            f"'{project.default_store}' yet; switch to the sql engine "
            "(`platybus plugins use --transform sql`)"
        )
    runtime = resolve_runtime(project)
    store = open_store(runtime.storage_url, project.environ)
    env: dict[str, str] = {}
    secrets: list[str] = []
    extensions = ["ducklake"]

    scheme = runtime.catalog_url.split(":", 1)[0].lower()
    threads = settings.threads
    if scheme == "sqlite":
        # A SQLite catalog takes one writer at a time: parallel dbt threads fail their
        # commits with "database is locked", so lite mode always builds sequentially.
        threads = 1
        extensions.append("sqlite")
        catalog = Path(sqlite_url_to_path(runtime.catalog_url)).as_posix()
        attach_path = f"ducklake:sqlite:{catalog}"
    elif scheme in ("postgres", "postgresql"):
        extensions.append("postgres")
        env[ENV_CATALOG_DSN] = postgres_url_to_dsn(runtime.catalog_url)
        password = urlsplit(runtime.catalog_url).password
        if password:
            secrets.append(unquote(password))
        attach_path = f"ducklake:postgres:{_env_var(ENV_CATALOG_DSN)}"
    else:
        raise ConfigError(
            f"unsupported catalog URL {mask(runtime.catalog_url)!r} "
            "(expected sqlite:/// or postgres://)"
        )

    output: dict[str, Any] = {
        "type": "duckdb",
        "path": ":memory:",
        "database": runtime.catalog_name,
        "schema": DEFAULT_SCHEMA,
        "threads": threads,
        "extensions": extensions,
        "settings": {"TimeZone": "UTC"},
    }

    s3 = store.s3
    if s3 is not None:
        extensions.append("httpfs")
        secret: dict[str, Any] = {
            "type": "s3",
            "name": f"platybus_store_{runtime.catalog_name}",
            "region": s3.region,
            "url_style": s3.url_style,
            "use_ssl": s3.use_ssl,
            "scope": f"s3://{s3.bucket}",
        }
        if s3.endpoint_host:
            secret["endpoint"] = s3.endpoint_host
        if s3.key_id and s3.secret:
            env[ENV_S3_KEY_ID] = s3.key_id
            env[ENV_S3_SECRET] = s3.secret
            secrets.append(s3.secret)
            secret["key_id"] = _env_var(ENV_S3_KEY_ID)
            secret["secret"] = _env_var(ENV_S3_SECRET)
            if s3.session_token:
                env[ENV_S3_SESSION_TOKEN] = s3.session_token
                secrets.append(s3.session_token)
                secret["session_token"] = _env_var(ENV_S3_SESSION_TOKEN)
        output["secrets"] = [secret]

    output["attach"] = [
        {
            "path": attach_path,
            "alias": runtime.catalog_name,
            "is_ducklake": True,
            # Same options as the core engine: data always lands as Parquet in the store.
            "options": {
                "data_path": store.location(LAKE_PREFIX),
                "data_inlining_row_limit": 0,
            },
        }
    ]
    document = {PROFILE_NAME: {"target": TARGET_NAME, "outputs": {TARGET_NAME: output}}}
    header = (
        "# Generated by Platybus (platybus-dbt) from platybus.yml - do not edit.\n"
        "# Secrets are not stored here: they are passed to dbt as environment variables.\n"
    )
    text = header + yaml.safe_dump(document, sort_keys=False, default_flow_style=False)
    return DbtProfile(text=text, env=env, secrets=secrets, lake=runtime.catalog_name)
