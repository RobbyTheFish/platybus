"""Platybus plugin: lightweight SQL + Jinja model engine (no extra dependencies).

Models are ``models/<schema>/<name>.sql`` files using ``ref()``, ``source()``,
``config()``, ``var()`` and ``is_incremental()``; see docs/models.md.
"""

from platybus.plugins import Plugin
from platybus_sqlmodels.engine import SqlTransformEngine, SqlTransformProject
from platybus_sqlmodels.models import Model, ModelSet, load_models

plugin = Plugin(
    name="sql",
    kind="transform",
    title="SQL models",
    description="Built-in style SQL + Jinja models (ref, source, config, incremental). "
    "No extra dependencies; a lightweight alternative to dbt.",
    transform=SqlTransformEngine,
)

__all__ = [
    "Model",
    "ModelSet",
    "SqlTransformEngine",
    "SqlTransformProject",
    "load_models",
    "plugin",
]
