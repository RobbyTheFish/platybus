"""Graph helpers for the model DAG: cycle detection, topological order, selection.

Graphs are ``node -> set of parents`` (the models a node depends on).

Selection syntax (dbt-like):

- ``name`` or ``schema.name`` — one model; globs work: ``staging.*``, ``stg_*``;
- ``+sel`` — the selection plus everything upstream of it;
- ``sel+`` — the selection plus everything downstream of it;
- ``tag:x`` — models tagged ``x``.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Callable, Iterable, Mapping

from platybus.errors import ConfigError

Graph = Mapping[str, set[str]]


def find_cycle(graph: Graph) -> list[str] | None:
    """A cycle as ``[a, b, ..., a]``, or ``None`` if the graph is acyclic."""
    white, grey, black = 0, 1, 2
    color = dict.fromkeys(graph, white)
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = grey
        stack.append(node)
        for parent in sorted(graph.get(node, ())):
            state = color.get(parent, black)
            if state == grey:
                return [*stack[stack.index(parent) :], parent]
            if state == white:
                found = visit(parent)
                if found:
                    return found
        stack.pop()
        color[node] = black
        return None

    for node in sorted(graph):
        if color[node] == white:
            found = visit(node)
            if found:
                return found
    return None


def topological_order(graph: Graph) -> list[str]:
    """Parents before children; ties broken alphabetically (deterministic)."""
    remaining = {node: set(parents) & set(graph) for node, parents in graph.items()}
    order: list[str] = []
    while remaining:
        ready = sorted(n for n, parents in remaining.items() if not parents)
        if not ready:
            raise ConfigError(f"models form a cycle: {find_cycle(graph)}")
        for node in ready:
            order.append(node)
            del remaining[node]
        for parents in remaining.values():
            parents.difference_update(ready)
    return order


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


def _children(graph: Graph) -> dict[str, set[str]]:
    children: dict[str, set[str]] = {n: set() for n in graph}
    for node, parents in graph.items():
        for parent in parents:
            children.setdefault(parent, set()).add(node)
    return children


def match_selector(
    selector: str,
    graph: Graph,
    *,
    name_of: Callable[[str], str],
    tags_of: Callable[[str], Iterable[str]],
) -> set[str]:
    """Nodes matched by one selector (see module docstring)."""
    text = selector.strip()
    if not text:
        raise ConfigError("empty model selector")
    upstream = text.startswith("+")
    downstream = text.endswith("+") and len(text) > 1
    core = text.removeprefix("+").removesuffix("+") if downstream else text.removeprefix("+")
    if not core:
        raise ConfigError(f"invalid model selector {selector!r}")
    if core.startswith("tag:"):
        tag = core[4:]
        base = {n for n in graph if tag in set(tags_of(n))}
    else:
        base = {
            n
            for n in graph
            if fnmatch.fnmatchcase(n, core) or fnmatch.fnmatchcase(name_of(n), core)
        }
    if not base:
        raise ConfigError(f"selector {selector!r} matches no models")
    result = set(base)
    if upstream:
        result |= _closure(base, graph)
    if downstream:
        result |= _closure(base, _children(graph))
    return result


def select(
    graph: Graph,
    include: Iterable[str] | None,
    exclude: Iterable[str] = (),
    *,
    name_of: Callable[[str], str],
    tags_of: Callable[[str], Iterable[str]],
) -> list[str]:
    """Selected nodes in topological order (``include=None`` selects everything)."""
    if include is None:
        chosen = set(graph)
    else:
        chosen = set()
        for selector in include:
            chosen |= match_selector(selector, graph, name_of=name_of, tags_of=tags_of)
    for selector in exclude:
        chosen -= match_selector(selector, graph, name_of=name_of, tags_of=tags_of)
    return [n for n in topological_order(graph) if n in chosen]
