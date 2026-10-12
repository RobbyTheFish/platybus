"""SQL models: discovery in ``models/**/*.sql`` and sandboxed Jinja rendering.

A model file ``models/<schema>/<name>.sql`` becomes the relation ``<schema>.<name>``;
files directly under ``models/`` go to the ``main`` schema. Templates may call:

- ``ref('name')`` / ``ref('schema.name')`` / ``ref('schema', 'name')`` — another model
  (creates a DAG edge);
- ``source('schema', 'table')`` — a lake table loaded by seeds or extracts;
- ``config(materialized='view'|'table'|'incremental', schema=..., unique_key=..., tags=[...])``;
- ``var('name', default)`` — from ``platybus.yml`` ``vars`` overridden by pipeline ``vars``;
- ``is_incremental()`` and ``this`` — for incremental models.

Rendering uses :class:`jinja2.sandbox.SandboxedEnvironment`: templates cannot reach
Python internals, the filesystem or the network.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import jinja2
from jinja2.sandbox import SandboxedEnvironment

from platybus.config.loader import Project
from platybus.errors import ConfigError, NotFoundError
from platybus.etl.sql import qualified
from platybus_sqlmodels.dag import find_cycle, select, topological_order

Materialized = Literal["view", "table", "incremental"]
MATERIALIZATIONS: tuple[Materialized, ...] = ("view", "table", "incremental")
DEFAULT_SCHEMA = "main"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONFIG_KEYS = {"materialized", "schema", "unique_key", "tags"}
_MISSING = object()


@dataclass
class Model:
    """One SQL model after parsing (refs resolved by :class:`ModelSet`)."""

    name: str
    schema: str
    path: Path
    rel_path: str
    raw_sql: str
    materialized: Materialized = "view"
    unique_key: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    sources: list[tuple[str, str]] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.schema}.{self.name}"


def _environment() -> SandboxedEnvironment:
    return SandboxedEnvironment(
        undefined=jinja2.StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )


_ENV = _environment()


def _as_list(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
        return list(value)
    raise ConfigError(f"config({what}=...) expects a string or a list of strings")


def _split_ref(args: tuple[Any, ...]) -> str:
    if len(args) == 1 and isinstance(args[0], str) and args[0]:
        return args[0]
    if len(args) == 2 and all(isinstance(a, str) and a for a in args):
        return f"{args[0]}.{args[1]}"
    raise ConfigError("ref() expects 'name', 'schema.name' or ('schema', 'name')")


class _Renderer:
    """Callables exposed to a template during one render."""

    def __init__(
        self,
        model: Model,
        variables: Mapping[str, Any],
        resolve_ref: Callable[[str], str],
        *,
        lake: str,
        incremental: bool,
        strict_vars: bool = True,
    ) -> None:
        self.strict_vars = strict_vars
        self.model = model
        self.variables = variables
        self.resolve_ref = resolve_ref
        self.lake = lake
        self.incremental = incremental
        self.config: dict[str, Any] = {}
        self.refs: list[str] = []
        self.sources: list[tuple[str, str]] = []

    def ref(self, *args: Any) -> str:
        target = _split_ref(args)
        if target not in self.refs:
            self.refs.append(target)
        return self.resolve_ref(target)

    def source(self, schema: Any, table: Any) -> str:
        if not (isinstance(schema, str) and isinstance(table, str) and schema and table):
            raise ConfigError("source() expects ('schema', 'table')")
        if (schema, table) not in self.sources:
            self.sources.append((schema, table))
        return qualified(self.lake, schema, table)

    def config_fn(self, **kwargs: Any) -> str:
        unknown = set(kwargs) - _CONFIG_KEYS
        if unknown:
            raise ConfigError(
                f"config() does not support {', '.join(sorted(unknown))} "
                f"(allowed: {', '.join(sorted(_CONFIG_KEYS))})"
            )
        self.config.update(kwargs)
        return ""

    def var(self, name: Any, default: Any = _MISSING) -> Any:
        if not isinstance(name, str):
            raise ConfigError("var() expects a variable name")
        if name in self.variables:
            return self.variables[name]
        if default is _MISSING:
            if not self.strict_vars:
                return None
            raise ConfigError(
                f"var('{name}') is not defined (set it under vars: in platybus.yml or the "
                "pipeline, or pass a default: var('name', default))"
            )
        return default

    def is_incremental(self) -> bool:
        return self.incremental

    def context(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "source": self.source,
            "config": self.config_fn,
            "var": self.var,
            "is_incremental": self.is_incremental,
            "this": qualified(self.lake, self.model.schema, self.model.name),
        }


def render_template(
    model: Model,
    variables: Mapping[str, Any],
    resolve_ref: Callable[[str], str],
    *,
    lake: str,
    incremental: bool = False,
    strict_vars: bool = True,
) -> tuple[str, _Renderer]:
    """Render ``model.raw_sql``; errors become :class:`ConfigError` with the file name."""
    renderer = _Renderer(
        model, variables, resolve_ref, lake=lake, incremental=incremental, strict_vars=strict_vars
    )
    try:
        template = _ENV.from_string(model.raw_sql)
        sql = template.render(renderer.context())
    except jinja2.TemplateSyntaxError as exc:
        raise ConfigError(
            f"{model.rel_path}:{exc.lineno}: Jinja syntax error: {exc.message}"
        ) from None
    except ConfigError as exc:
        raise ConfigError(f"{model.rel_path}: {exc.message}") from None
    except jinja2.TemplateError as exc:
        raise ConfigError(f"{model.rel_path}: {exc}") from None
    return sql, renderer


def clean_sql(sql: str) -> str:
    """Strip whitespace and trailing semicolons so the SQL can be wrapped."""
    text = sql.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def _apply_config(model: Model, config: Mapping[str, Any]) -> None:
    materialized = config.get("materialized", model.materialized)
    if materialized not in MATERIALIZATIONS:
        raise ConfigError(
            f"{model.rel_path}: materialized must be one of {', '.join(MATERIALIZATIONS)}, "
            f"got {materialized!r}"
        )
    model.materialized = materialized
    if "schema" in config:
        schema = config["schema"]
        if not isinstance(schema, str) or not _IDENT.match(schema):
            raise ConfigError(f"{model.rel_path}: config(schema=...) must be an identifier")
        model.schema = schema
    model.unique_key = _as_list(config.get("unique_key"), "unique_key")
    model.tags = _as_list(config.get("tags"), "tags")
    if model.unique_key and model.materialized != "incremental":
        raise ConfigError(f"{model.rel_path}: unique_key is only used by incremental models")


def discover_model_files(project: Project) -> list[Path]:
    root = project.models_dir
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*.sql") if p.is_file())


def parse_model(project: Project, path: Path, variables: Mapping[str, Any]) -> Model:
    rel_path = path.relative_to(project.root).as_posix()
    parts = path.relative_to(project.models_dir).parts
    schema = parts[0] if len(parts) > 1 else DEFAULT_SCHEMA
    name = path.stem
    if not _IDENT.match(name):
        raise ConfigError(f"{rel_path}: model file name must be an identifier (a-z, 0-9, _)")
    if not _IDENT.match(schema):
        raise ConfigError(f"{rel_path}: models/{schema}/ is not a valid schema name")
    model = Model(
        name=name,
        schema=schema,
        path=path,
        rel_path=rel_path,
        raw_sql=path.read_text(encoding="utf-8"),
    )
    # First pass: collect config(), ref() and source() calls; refs render as placeholders.
    _, renderer = render_template(
        model,
        variables,
        lambda target: qualified("__ref__", *_placeholder(target)),
        lake="lake",
        strict_vars=False,
    )
    _apply_config(model, renderer.config)
    model.refs = renderer.refs
    model.sources = renderer.sources
    return model


def _placeholder(target: str) -> tuple[str, str]:
    schema, _, name = target.rpartition(".")
    return schema or DEFAULT_SCHEMA, name


class ModelSet:
    """All models of a project with resolved dependencies (a DAG)."""

    def __init__(self, models: list[Model], variables: Mapping[str, Any]) -> None:
        self.variables = dict(variables)
        self.models: dict[str, Model] = {}
        for model in models:
            if model.id in self.models:
                raise ConfigError(
                    f"model {model.id} is defined twice: "
                    f"{self.models[model.id].rel_path} and {model.rel_path}"
                )
            self.models[model.id] = model
        self._by_name: dict[str, list[Model]] = {}
        for model in self.models.values():
            self._by_name.setdefault(model.name, []).append(model)
        for model in self.models.values():
            model.depends_on = sorted({self.resolve(r, model).id for r in model.refs})
        self.graph: dict[str, set[str]] = {m.id: set(m.depends_on) for m in self.models.values()}
        cycle = find_cycle(self.graph)
        if cycle:
            files = ", ".join(self.models[c].rel_path for c in cycle[:-1])
            raise ConfigError(f"models form a cycle: {' -> '.join(cycle)} ({files})")
        self.order = topological_order(self.graph)

    def __iter__(self) -> Iterator[Model]:
        return iter(self.models[m] for m in self.order)

    def __len__(self) -> int:
        return len(self.models)

    def resolve(self, target: str, from_model: Model | None = None) -> Model:
        """Model for ``ref(target)`` (``name`` or ``schema.name``)."""
        where = f"{from_model.rel_path}: " if from_model else ""
        if "." in target:
            model = self.models.get(target)
            if model is None:
                raise ConfigError(
                    f"{where}ref('{target}') refers to an unknown model "
                    "(use source('schema', 'table') for tables loaded by seeds or extracts)"
                )
            return model
        candidates = self._by_name.get(target, [])
        if not candidates:
            raise ConfigError(
                f"{where}ref('{target}') refers to an unknown model "
                "(use source('schema', 'table') for tables loaded by seeds or extracts)"
            )
        if len(candidates) > 1:
            ids = ", ".join(sorted(m.id for m in candidates))
            raise ConfigError(
                f"{where}ref('{target}') is ambiguous ({ids}); use ref('schema.name')"
            )
        return candidates[0]

    def get(self, ref: str) -> Model:
        """Model by ``schema.name`` or unique ``name`` (for CLI/API lookups)."""
        try:
            return self.resolve(ref)
        except ConfigError as exc:
            if "ambiguous" in exc.message:
                raise
            raise NotFoundError(f"model '{ref}' not found in models/") from None

    def select(self, include: Iterable[str] | None, exclude: Iterable[str] = ()) -> list[Model]:
        """Models matched by selectors, in execution (topological) order."""
        ids = select(
            self.graph,
            include,
            exclude,
            name_of=lambda n: self.models[n].name,
            tags_of=lambda n: self.models[n].tags,
        )
        return [self.models[i] for i in ids]

    def compile(self, model: Model, *, lake: str, incremental: bool = False) -> str:
        """Render ``model`` to executable DuckDB SQL with fully-qualified lake names."""

        def _ref(target: str) -> str:
            dep = self.resolve(target, model)
            return qualified(lake, dep.schema, dep.name)

        sql, _ = render_template(model, self.variables, _ref, lake=lake, incremental=incremental)
        return clean_sql(sql)

    def render_sql(self, sql: str, *, lake: str, where: str) -> str:
        """Render a free-standing SQL snippet (custom checks) with ref/source/var."""
        stub = Model(
            name="check", schema=DEFAULT_SCHEMA, path=Path(where), rel_path=where, raw_sql=sql
        )

        def _ref(target: str) -> str:
            dep = self.resolve(target, stub)
            return qualified(lake, dep.schema, dep.name)

        rendered, _ = render_template(stub, self.variables, _ref, lake=lake)
        return clean_sql(rendered)

    def sql_refs(self, sql: str, *, where: str) -> list[Model]:
        """Models referenced with ``ref()`` by a free-standing SQL snippet."""
        stub = Model(
            name="check", schema=DEFAULT_SCHEMA, path=Path(where), rel_path=where, raw_sql=sql
        )
        _, renderer = render_template(
            stub, self.variables, lambda t: t, lake="lake", strict_vars=False
        )
        return [self.resolve(r, stub) for r in renderer.refs]


def project_vars(project: Project, overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {**project.config.vars, **(overrides or {})}


def load_models(project: Project, variables: Mapping[str, Any] | None = None) -> ModelSet:
    """Parse every model in ``models/`` and build the dependency graph."""
    merged = project_vars(project, variables)
    models = [parse_model(project, path, merged) for path in discover_model_files(project)]
    return ModelSet(models, merged)
