"""dbt ``manifest.json`` → Platybus models, tests, DAG and selection.

Model ids are ``schema.alias`` — the relation dbt creates in the lake — so they line up
with what the ``sql`` engine calls the same model file and with ``schema.table`` names
used by checks and dashboards.

Selection syntax (the Platybus one, shared with the ``sql`` engine):

- ``name`` or ``schema.name`` — one model; globs work: ``staging.*``, ``stg_*``;
- ``+sel`` — the selection plus everything upstream of it;
- ``sel+`` — the selection plus everything downstream of it;
- ``tag:x`` — models tagged ``x``.
"""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from platybus.errors import ConfigError, NotFoundError
from platybus.plugins.transform import ModelInfo


@dataclass(frozen=True)
class DbtModel:
    """One dbt model node."""

    unique_id: str
    #: dbt model name (what ``ref()`` takes); usually equal to the alias.
    dbt_name: str
    package: str
    fqn: tuple[str, ...]
    raw_code: str
    info: ModelInfo

    @property
    def id(self) -> str:
        return self.info.id

    @property
    def selector(self) -> str:
        """dbt ``--select`` value naming exactly this node."""
        return ".".join(self.fqn)


@dataclass(frozen=True)
class DbtTest:
    """One dbt data test."""

    unique_id: str
    name: str
    fqn: tuple[str, ...]
    severity: str
    #: Id of the model the test is attached to (generic tests), if it is a model.
    attached: str | None
    #: Ids of every model the test reads.
    models: tuple[str, ...]

    @property
    def selector(self) -> str:
        return ".".join(self.fqn)


@dataclass
class Manifest:
    """The parts of a dbt manifest Platybus needs."""

    project_name: str = ""
    lake: str = "lake"
    models: dict[str, DbtModel] = field(default_factory=dict)
    #: Model ids in execution order (parents first, ties alphabetical).
    order: list[str] = field(default_factory=list)
    graph: dict[str, set[str]] = field(default_factory=dict)
    tests: list[DbtTest] = field(default_factory=list)
    #: ``(source name, table name)`` → ``(schema, identifier)`` in the lake.
    sources: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)

    # ------------------------------------------------------------------ lookups
    def infos(self) -> list[ModelInfo]:
        return [self.models[i].info for i in self.order]

    def candidates(self, ref: str) -> list[DbtModel]:
        """Models named ``ref``: an id (``schema.name``), an alias or a dbt model name."""
        exact = self.models.get(ref)
        if exact is not None:
            return [exact]
        if "." in ref:
            return []
        return [m for m in self.models.values() if ref in (m.info.name, m.dbt_name)]

    def resolve(self, ref: str) -> DbtModel | None:
        """The model ``ref`` names, ``None`` if there is none; ambiguity is an error."""
        found = self.candidates(ref)
        if len(found) > 1:
            ids = ", ".join(sorted(m.id for m in found))
            raise ConfigError(f"model name '{ref}' is ambiguous ({ids}); use schema.name")
        return found[0] if found else None

    def get(self, ref: str) -> DbtModel:
        model = self.resolve(ref)
        if model is None:
            raise NotFoundError(f"model '{ref}' not found in the dbt project")
        return model

    # ------------------------------------------------------------------ selection
    def _match(self, selector: str) -> set[str]:
        text = selector.strip()
        if not text:
            raise ConfigError("empty model selector")
        upstream = text.startswith("+")
        downstream = text.endswith("+") and len(text) > 1
        core = text.removeprefix("+")
        if downstream:
            core = core.removesuffix("+")
        if not core:
            raise ConfigError(f"invalid model selector {selector!r}")
        if core.startswith("tag:"):
            tag = core[4:]
            base = {i for i, m in self.models.items() if tag in m.info.tags}
        else:
            base = {
                i
                for i, m in self.models.items()
                if fnmatch.fnmatchcase(i, core)
                or fnmatch.fnmatchcase(m.info.name, core)
                or fnmatch.fnmatchcase(m.dbt_name, core)
            }
        if not base:
            raise ConfigError(f"selector {selector!r} matches no models")
        result = set(base)
        if upstream:
            result |= _closure(base, self.graph)
        if downstream:
            result |= _closure(base, _children(self.graph))
        return result

    def select(self, include: Iterable[str] | None, exclude: Iterable[str] = ()) -> list[DbtModel]:
        """Selected models in execution order (``include=None`` selects everything)."""
        if include is None:
            chosen = set(self.models)
        else:
            chosen = set()
            for selector in include:
                chosen |= self._match(selector)
        for selector in exclude:
            chosen -= self._match(selector)
        return [self.models[i] for i in self.order if i in chosen]

    def tests_for(self, selected: Sequence[str]) -> list[DbtTest]:
        """Tests that belong to a set of models.

        A test attached to a model follows that model; a test without a model of its own
        (singular tests, tests on sources that read models) runs when every model it
        reads is selected.
        """
        chosen = set(selected)
        result: list[DbtTest] = []
        for test in self.tests:
            if test.attached is not None:
                if test.attached in chosen:
                    result.append(test)
            elif test.models and set(test.models) <= chosen:
                result.append(test)
        return result


def _closure(start: Iterable[str], edges: Mapping[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    todo = list(start)
    while todo:
        node = todo.pop()
        for nxt in edges.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def _children(graph: Mapping[str, set[str]]) -> dict[str, set[str]]:
    children: dict[str, set[str]] = {n: set() for n in graph}
    for node, parents in graph.items():
        for parent in parents:
            children.setdefault(parent, set()).add(node)
    return children


def topological_order(graph: Mapping[str, set[str]]) -> list[str]:
    """Parents before children; ties broken alphabetically (deterministic)."""
    remaining = {node: set(parents) & set(graph) for node, parents in graph.items()}
    order: list[str] = []
    while remaining:
        ready = sorted(n for n, parents in remaining.items() if not parents)
        if not ready:
            raise ConfigError(f"dbt models form a cycle: {', '.join(sorted(remaining))}")
        for node in ready:
            order.append(node)
            del remaining[node]
        for parents in remaining.values():
            parents.difference_update(ready)
    return order


# ---------------------------------------------------------------------- parsing
def _strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)
    return (str(value),)


def _posix(path: Any) -> str:
    return PurePosixPath(str(path or "").replace("\\", "/")).as_posix()


def parse_manifest(data: Mapping[str, Any], *, lake: str) -> Manifest:
    """Build a :class:`Manifest` from the parsed ``manifest.json`` document."""
    nodes: Mapping[str, Mapping[str, Any]] = data.get("nodes") or {}
    metadata: Mapping[str, Any] = data.get("metadata") or {}
    manifest = Manifest(project_name=str(metadata.get("project_name") or ""), lake=lake)

    source_ids: dict[str, str] = {}
    for unique_id, source in (data.get("sources") or {}).items():
        schema = str(source.get("schema") or source.get("source_name") or "")
        identifier = str(source.get("identifier") or source.get("name") or "")
        manifest.sources[(str(source.get("source_name")), str(source.get("name")))] = (
            schema,
            identifier,
        )
        source_ids[unique_id] = f"{schema}.{identifier}"

    model_ids: dict[str, str] = {}
    raw_models: dict[str, Mapping[str, Any]] = {}
    for unique_id, node in nodes.items():
        if node.get("resource_type") != "model":
            continue
        alias = str(node.get("alias") or node.get("name"))
        model_id = f"{node.get('schema')}.{alias}"
        if model_id in raw_models:
            other = raw_models[model_id]
            raise ConfigError(
                f"dbt models {other.get('original_file_path')} and "
                f"{node.get('original_file_path')} both build {model_id}"
            )
        model_ids[unique_id] = model_id
        raw_models[model_id] = node

    for model_id, node in raw_models.items():
        config: Mapping[str, Any] = node.get("config") or {}
        parents: list[str] = list((node.get("depends_on") or {}).get("nodes") or [])
        depends_on = sorted({model_ids[p] for p in parents if p in model_ids})
        sources = sorted({source_ids[p] for p in parents if p in source_ids})
        info = ModelInfo(
            name=str(node.get("alias") or node.get("name")),
            schema=str(node.get("schema")),
            materialized=str(config.get("materialized") or "view"),
            path=_posix(node.get("original_file_path")),
            depends_on=tuple(depends_on),
            tags=_strings(node.get("tags") or config.get("tags")),
            unique_key=_strings(config.get("unique_key")),
            sources=tuple(sources),
        )
        manifest.models[model_id] = DbtModel(
            unique_id=str(node.get("unique_id")),
            dbt_name=str(node.get("name")),
            package=str(node.get("package_name") or ""),
            fqn=_strings(node.get("fqn")),
            raw_code=str(node.get("raw_code") or ""),
            info=info,
        )
        manifest.graph[model_id] = set(depends_on)
    manifest.order = topological_order(manifest.graph)

    for unique_id, node in sorted(nodes.items()):
        if node.get("resource_type") != "test":
            continue
        parents = list((node.get("depends_on") or {}).get("nodes") or [])
        attached = node.get("attached_node")
        manifest.tests.append(
            DbtTest(
                unique_id=unique_id,
                name=str(node.get("name")),
                fqn=_strings(node.get("fqn")),
                severity=str((node.get("config") or {}).get("severity") or "error").lower(),
                attached=model_ids.get(attached) if isinstance(attached, str) else None,
                models=tuple(sorted({model_ids[p] for p in parents if p in model_ids})),
            )
        )
    return manifest


def load_manifest(path: Path, *, lake: str) -> Manifest:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read the dbt manifest {path.name}: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"dbt manifest {path.name} is not a JSON object")
    return parse_manifest(data, lake=lake)
