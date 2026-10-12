"""ClickHouse type names → types that survive ``FORMAT ArrowStream`` and load into DuckDB.

ClickHouse cannot serialize some types to Arrow at all (``UUID``, ``JSON``, intervals,
``Time``) and serializes others in a shape DuckDB reads as the wrong type (``Date`` as
``uint16``, ``DateTime`` as ``uint32``, enums as integers, wide integers and ``IPv6`` as
fixed-size binary, ``Decimal`` wider than 38 digits as ``decimal256``).
:func:`arrow_safe_type` rewrites such a type, recursively inside ``Nullable``, ``Array``,
``Map``, ``Tuple`` and friends, so the connector can ``CAST`` the column on the server.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Types rendered as text (DuckDB ``VARCHAR``).
_TO_STRING = frozenset(
    {
        "UUID",
        "IPv4",
        "IPv6",
        "Int128",
        "UInt128",
        "Int256",
        "UInt256",
        "Decimal256",
        "JSON",
        "Object",
        "Dynamic",
        "Variant",
        "Time",
        "Time64",
        "Nothing",
    }
)
#: DuckDB decimals hold at most 38 digits.
MAX_DECIMAL_PRECISION = 38
_QUOTES = ("'", "`", '"')


@dataclass(frozen=True)
class TypeExpr:
    """A parsed type: ``name`` and raw (unparsed) top-level arguments."""

    name: str
    args: tuple[str, ...] | None

    def render(self) -> str:
        if self.args is None:
            return self.name
        return f"{self.name}({', '.join(self.args)})"


def _scan(text: str) -> list[tuple[int, str, int]]:
    """``(index, char, depth)`` for characters outside quotes (depth = open parentheses)."""
    result: list[tuple[int, str, int]] = []
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in _QUOTES:
            quote = ch
        elif ch == "(":
            result.append((i, ch, depth))
            depth += 1
        elif ch == ")":
            depth -= 1
            result.append((i, ch, depth))
        else:
            result.append((i, ch, depth))
        i += 1
    return result


def split_args(text: str) -> tuple[str, ...]:
    """Split ``a, b(c, d), 'e,f'`` on top-level commas."""
    parts: list[str] = []
    start = 0
    for index, ch, depth in _scan(text):
        if ch == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    tail = text[start:].strip()
    if tail or parts:
        parts.append(tail)
    return tuple(parts)


def parse_type(text: str) -> TypeExpr:
    """``Map(String, Array(UUID))`` → ``TypeExpr("Map", ("String", "Array(UUID)"))``."""
    value = text.strip()
    open_at = value.find("(")
    if open_at < 0 or not value.endswith(")"):
        return TypeExpr(value, None)
    return TypeExpr(value[:open_at].strip(), split_args(value[open_at + 1 : -1]))


def split_element(text: str) -> tuple[str | None, str]:
    """A ``Tuple``/``Nested`` element: ``a Int32`` → ``("a", "Int32")``; unnamed → no name."""
    value = text.strip()
    for index, ch, depth in _scan(value):
        if ch.isspace() and depth == 0:
            return value[:index], value[index + 1 :].strip()
    return None, value


def base_type(text: str) -> TypeExpr:
    """The type without ``Nullable`` / ``LowCardinality`` / ``SimpleAggregateFunction``."""
    expr = parse_type(text)
    while True:
        args = expr.args or ()
        if expr.name in ("Nullable", "LowCardinality") and args:
            expr = parse_type(args[0])
        elif expr.name == "SimpleAggregateFunction" and len(args) == 2:
            expr = parse_type(args[1])
        else:
            return expr


def _rewrite(text: str) -> tuple[str, bool]:
    """``(type, changed)``: the Arrow-safe equivalent of a ClickHouse type."""
    expr = parse_type(text)
    name, args = expr.name, expr.args
    if name in _TO_STRING or name.startswith("Enum"):
        return "String", True
    if name.startswith("Interval"):
        return "Int64", True
    if name == "Date":
        return "Date32", True
    if name == "DateTime":
        return (f"DateTime64(0, {args[0]})" if args else "DateTime64(0)"), True
    if name == "Decimal" and args:
        try:
            precision = int(args[0])
        except ValueError:
            return text, False
        return ("String", True) if precision > MAX_DECIMAL_PRECISION else (expr.render(), False)
    if not args:
        return text, False
    if name == "Nullable":
        inner, changed = _rewrite(args[0])
        return (f"Nullable({inner})", True) if changed else (text, False)
    if name == "LowCardinality":
        inner, changed = _rewrite(args[0])
        return (inner, True) if changed else (text, False)
    if name == "SimpleAggregateFunction" and len(args) == 2:
        inner, changed = _rewrite(args[1])
        return (inner, True) if changed else (text, False)
    if name in ("Array", "Map"):
        rewritten = [_rewrite(a) for a in args]
        if not any(changed for _, changed in rewritten):
            return text, False
        return f"{name}({', '.join(t for t, _ in rewritten)})", True
    if name in ("Tuple", "Nested"):
        elements: list[str] = []
        any_changed = False
        for arg in args:
            label, element_type = split_element(arg)
            inner, changed = _rewrite(element_type)
            any_changed = any_changed or changed
            elements.append(f"{label} {inner}" if label else inner)
        if not any_changed:
            return text, False
        body = f"Tuple({', '.join(elements)})"
        return (f"Array({body})" if name == "Nested" else body), True
    return text, False


def arrow_safe_type(text: str) -> str | None:
    """Type to ``CAST`` a column to before Arrow export, or ``None`` when it is fine as is."""
    rewritten, changed = _rewrite(text)
    return rewritten if changed else None
