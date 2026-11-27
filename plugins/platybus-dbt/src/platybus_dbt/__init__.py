"""Platybus plugin: dbt (dbt-core + dbt-duckdb) as the transform engine.

The Platybus project root is the dbt project (``dbt_project.yml``, ``models/``,
``macros/``); dbt runs in a separate worker process against the same stores the
server uses. See docs/plugins/dbt.md.
"""

from platybus.plugins import Plugin
from platybus_dbt.engine import DbtTransformEngine, DbtTransformProject
from platybus_dbt.settings import DbtSettings
from platybus_dbt.worker import shutdown_workers

plugin = Plugin(
    name="dbt",
    kind="transform",
    title="dbt",
    description="Build models with dbt-core and dbt-duckdb in the project's primary store: "
    "the full dbt feature set (macros, packages, tests, incremental strategies).",
    transform=DbtTransformEngine,
    settings_model=DbtSettings,
    template=("platybus_dbt", "template"),
    release=shutdown_workers,
)

__all__ = [
    "DbtSettings",
    "DbtTransformEngine",
    "DbtTransformProject",
    "plugin",
    "shutdown_workers",
]
