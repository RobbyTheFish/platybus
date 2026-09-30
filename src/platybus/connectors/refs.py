"""Find which connections a SQL text refers to (for lazy attachment by the engine).

- database connections (``attaches_catalog``) are referenced by name as a catalog or
  qualifier: ``shop.public.orders``, ``shop.orders``, ``postgres_query('shop', ...)``;
- bucket connections (``s3://``, ``gs://``) are referenced by a string literal starting
  with their ``scheme://bucket`` (``read_parquet('s3://partner/exports/*.parquet')``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import sqlglot
import sqlglot.errors
from sqlglot import exp

from platybus.config.connections import ConnectionConfig
from platybus.connectors.registry import connector_class
from platybus.errors import ConfigError

#: Schemes whose attach step creates a secret needed by path-based reads.
BUCKET_SCHEMES = frozenset({"s3", "gs", "gcs"})
_QUALIFIER_RE = re.compile(r'(?<![\w."])"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\.')
_LITERAL_RE = re.compile(r"'((?:[^']|'')*)'")


@dataclass(frozen=True)
class SqlRefs:
    """Names and literals found in a SQL text."""

    qualifiers: frozenset[str]
    literals: tuple[str, ...]
    #: False when sqlglot could not parse the SQL (regex fallback, less precise).
    parsed: bool
    function_args: frozenset[str] = field(default_factory=frozenset)


def extract_refs(sql: str) -> SqlRefs:
    """Catalog/schema qualifiers of table references and string literals in ``sql``."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError):
        statements = None
    if statements is None:
        qualifiers = {m.group(1).lower() for m in _QUALIFIER_RE.finditer(sql)}
        literals = tuple(m.group(1).replace("''", "'") for m in _LITERAL_RE.finditer(sql))
        return SqlRefs(frozenset(qualifiers), literals, parsed=False)
    names: set[str] = set()
    literals_list: list[str] = []
    func_args: set[str] = set()
    for stmt in statements:
        for table in stmt.find_all(exp.Table):
            for part in (table.catalog, table.db):
                if part:
                    names.add(part.lower())
        for lit in stmt.find_all(exp.Literal):
            if lit.is_string:
                literals_list.append(str(lit.this))
        for func in stmt.find_all(exp.Anonymous):
            fname = str(func.name).lower()
            if fname.endswith(("_query", "_execute", "_scan")) and func.expressions:
                first = func.expressions[0]
                if isinstance(first, exp.Literal) and first.is_string:
                    func_args.add(str(first.this).lower())
    return SqlRefs(frozenset(names), tuple(literals_list), True, frozenset(func_args))


def _bucket_prefix(conn: ConnectionConfig) -> str | None:
    if "${" in conn.url.split("?", 1)[0]:
        return None
    parts = urlsplit(conn.url)
    if not parts.netloc:
        return None
    scheme = "gs" if parts.scheme.lower() == "gcs" else parts.scheme.lower()
    return f"{scheme}://{parts.netloc}"


def referenced_connections(
    connections: Mapping[str, ConnectionConfig],
    sql: str,
    *,
    exclude: frozenset[str] = frozenset(),
) -> tuple[list[str], bool]:
    """Names of connections referenced by ``sql`` and whether detection was exact.

    Only connections that need an attach step are returned (databases and buckets).
    """
    if not connections:
        return [], True
    refs: SqlRefs | None = None
    found: list[str] = []
    for name, conn in connections.items():
        if name in exclude:
            continue
        try:
            cls = connector_class(conn.scheme)
        except ConfigError:
            continue
        is_catalog = bool(getattr(cls, "attaches_catalog", False))
        is_bucket = conn.scheme in BUCKET_SCHEMES
        if not (is_catalog or is_bucket):
            continue
        # Cheap pre-filter before parsing: the name/bucket must occur in the text.
        needle = name if is_catalog else _bucket_prefix(conn)
        if not needle or needle.lower() not in sql.lower():
            continue
        if refs is None:
            refs = extract_refs(sql)
        if is_catalog:
            hit = name in refs.qualifiers or name in refs.function_args
        else:
            low = needle.lower()
            hit = any(
                lit.lower().startswith(low + "/") or lit.lower() == low for lit in refs.literals
            )
        if hit:
            found.append(name)
    return found, refs.parsed if refs is not None else True
