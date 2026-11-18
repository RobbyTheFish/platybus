"""Generate the dbt profile that points dbt-duckdb at the project's stores.

dbt runs in its own process with its own in-memory DuckDB. The project's stores are
attached there exactly as the core engine attaches them: the statements of
:meth:`platybus.stores.StoreBackend.attach_sql` are replayed on the worker's connection
by a dbt-duckdb plugin (:mod:`platybus_dbt.attach`). So every store type that implements
``attach_sql()`` works without the dbt plugin knowing anything about it.

The statements contain credentials. They never touch the disk: ``profiles.yml`` only
names the plugin and the primary store, and the statements travel to the worker over
its stdin (as an environment variable of the dbt process).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from platybus.config.loader import Project
from platybus.errors import ConfigError, PlatybusError
from platybus.log import get_logger
from platybus.stores import StoreBackend, StoreCapabilities, create_store, store_spec
from platybus_dbt.settings import DbtSettings

log = get_logger(__name__)

ENGINE_NAME = "dbt"
PROFILE_NAME = "platybus"
TARGET_NAME = "platybus"
#: Schema of models that sit directly under ``models/`` (same as the ``sql`` engine).
DEFAULT_SCHEMA = "main"
#: dbt-duckdb plugin that attaches the stores inside the worker (``attach.py``, which the
#: worker registers under this name: see ``_worker.ATTACH_MODULE``).
ATTACH_PLUGIN = "platybus_dbt_attach"
#: Environment variable of the dbt process carrying the attach statements (JSON, secret).
ENV_ATTACH = "PLATYBUS_DBT_ATTACH"


@dataclass(frozen=True)
class AttachedStore:
    """One store the dbt worker attaches."""

    name: str
    type: str
    capabilities: StoreCapabilities
    #: The primary store must attach; a broken secondary one is skipped.
    required: bool


@dataclass(frozen=True)
class DbtProfile:
    """Rendered ``profiles.yml`` plus the secrets the dbt process needs."""

    text: str
    #: Environment variables the dbt process needs (secret values; never logged).
    env: dict[str, str] = field(default_factory=dict, repr=False)
    #: Values to redact from anything dbt reports.
    secrets: list[str] = field(default_factory=list, repr=False)
    lake: str = "lake"
    #: Stores attached in the worker, primary first.
    stores: tuple[AttachedStore, ...] = ()

    @property
    def primary(self) -> AttachedStore | None:
        return self.stores[0] if self.stores else None

    @property
    def capabilities(self) -> dict[str, StoreCapabilities]:
        return {store.name: store.capabilities for store in self.stores}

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


def supports_dbt(store_type: str) -> bool:
    """Whether the store type declares the dbt engine as usable (``StoreSpec.transforms``)."""
    transforms = store_spec(store_type).transforms
    return transforms is None or ENGINE_NAME in transforms


def _statements(store: StoreBackend) -> list[str]:
    # No ``prepare()`` here (it may create an S3 bucket): the core engine has attached
    # the stores, and so prepared them, before anything asks dbt to build.
    try:
        return list(store.attach_sql())
    except NotImplementedError:
        raise ConfigError(
            f"store type '{store.type}' cannot be attached by the dbt engine "
            "(it does not implement attach_sql())"
        ) from None


def _is_single_writer(store: StoreBackend) -> bool:
    """DuckLake on a SQLite catalog takes one writer at a time."""
    table_format = getattr(store, "format", None)
    return store.type == "ducklake" and getattr(table_format, "backend", None) == "sqlite"


def build_profile(project: Project, settings: DbtSettings) -> DbtProfile:
    """Profile for the project's stores: the primary one is dbt's target database."""
    primary_name = project.default_store
    primary = create_store(project, primary_name)
    if not supports_dbt(primary.type):
        allowed = ", ".join(store_spec(primary.type).transforms or ())
        raise ConfigError(
            f"the dbt engine cannot build models in the '{primary.type}' store "
            f"'{primary_name}' (dbt runs in its own process and this store type only "
            f"supports: {allowed}); switch to the sql engine "
            "(`platybus plugins use --transform sql`) or make another store the default"
        )
    attached = [AttachedStore(primary.name, primary.type, primary.capabilities, required=True)]
    payload: list[dict[str, Any]] = [
        {"name": primary.name, "required": True, "statements": _statements(primary)}
    ]
    secrets = list(primary.secrets())
    for name in project.stores:
        if name == primary_name:
            continue
        # Other stores are attached so models can read them (wh.schema.table); one that
        # is misconfigured, or cannot be shared with a second process, is left out.
        try:
            store = create_store(project, name)
            if not supports_dbt(store.type):
                continue
            statements = _statements(store)
        except PlatybusError as exc:
            log.debug("store not offered to dbt", store=name, error=exc.message)
            continue
        attached.append(AttachedStore(store.name, store.type, store.capabilities, required=False))
        payload.append({"name": store.name, "required": False, "statements": statements})
        secrets.extend(store.secrets())

    # A SQLite catalog takes one writer at a time: parallel dbt threads fail their
    # commits with "database is locked", so lite mode always builds sequentially.
    threads = 1 if _is_single_writer(primary) else settings.threads
    placeholder: dict[str, Any] = {"path": ":memory:", "alias": primary.name}
    if primary.type == "ducklake":
        # Tells dbt-duckdb to use its DuckLake-compatible statements for this database.
        placeholder["is_ducklake"] = True
    output: dict[str, Any] = {
        "type": "duckdb",
        "path": ":memory:",
        "database": primary.name,
        "schema": DEFAULT_SCHEMA,
        "threads": threads,
        "settings": {"TimeZone": "UTC"},
        # The plugin attaches the stores before dbt-duckdb processes `attach:`.
        "plugins": [{"module": ATTACH_PLUGIN}],
        # dbt-duckdb only accepts a `database` that is listed here. The entry itself is a
        # no-op (ATTACH IF NOT EXISTS) because the plugin has attached the alias already.
        "attach": [placeholder],
    }
    document = {PROFILE_NAME: {"target": TARGET_NAME, "outputs": {TARGET_NAME: output}}}
    header = (
        "# Generated by Platybus (platybus-dbt) from the project's stores - do not edit.\n"
        "# No connection details are stored here: Platybus hands the attach statements of\n"
        f"# the stores ({', '.join(s.name for s in attached)}) to the dbt process in memory.\n"
    )
    text = header + yaml.safe_dump(document, sort_keys=False, default_flow_style=False)
    unique_secrets = list(dict.fromkeys(s for s in secrets if s))
    env = {ENV_ATTACH: json.dumps({"stores": payload, "redact": unique_secrets})}
    return DbtProfile(
        text=text, env=env, secrets=unique_secrets, lake=primary.name, stores=tuple(attached)
    )


def capabilities_map(stores: Mapping[str, StoreCapabilities]) -> dict[str, dict[str, bool]]:
    """Capabilities as plain data (what the generated macros embed)."""
    return {
        name: {"views": caps.views, "replace_table": caps.replace_table, "merge": caps.merge}
        for name, caps in sorted(stores.items())
    }
