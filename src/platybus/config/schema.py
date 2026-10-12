"""JSON Schema export for editor support (``platybus dev schema``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from platybus.config.connections import ConnectionsFile
from platybus.config.pipelines import PipelineSpec
from platybus.config.project import PlatybusConfig

#: file stem -> model. Plugins add their own spec models (e.g. ``dashboard``).
SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "platybus": PlatybusConfig,
    "connections": ConnectionsFile,
    "pipeline": PipelineSpec,
}


def json_schemas(
    extra: Mapping[str, type[BaseModel]] | None = None,
) -> dict[str, dict[str, Any]]:
    """JSON Schema (draft 2020-12) for every public config file (+ plugin spec models)."""
    result: dict[str, dict[str, Any]] = {}
    for name, model in {**SCHEMA_MODELS, **(extra or {})}.items():
        schema = model.model_json_schema(mode="validation")
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema.setdefault("title", f"{name}.yml")
        result[name] = schema
    return result
