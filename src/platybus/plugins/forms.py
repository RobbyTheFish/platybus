"""Turn "add connection" form values into a connection URL.

Field ``part`` values: ``host``, ``port``, ``username``, ``password``, ``path``,
``query:<param>`` and ``url`` (the whole URL as typed). Values may be ``${ENV}``
placeholders, which are kept verbatim (they are encoded when the URL is resolved).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from urllib.parse import quote

from platybus.errors import InvalidRequestError
from platybus.plugins.base import ConnectorSpec, FormField

_PLACEHOLDER = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*(?::-[^}]*)?\}$")


def _enc(value: str, safe: str = "") -> str:
    return value if _PLACEHOLDER.match(value) else quote(value, safe=safe)


def clean_values(spec: ConnectorSpec, values: Mapping[str, object]) -> dict[str, str]:
    """Validate form values against the spec's fields; returns non-empty strings."""
    known = {f.name: f for f in spec.fields}
    unknown = set(values) - set(known)
    if unknown:
        raise InvalidRequestError(f"{spec.key}: unknown field(s): {', '.join(sorted(unknown))}")
    result: dict[str, str] = {}
    for f in spec.fields:
        raw = values.get(f.name)
        text = "" if raw is None else str(raw).strip()
        if isinstance(raw, bool):
            text = "true" if raw else ""
        if not text and f.default is not None and f.kind != "checkbox":
            text = f.default
        if not text:
            if f.required:
                raise InvalidRequestError(f"{spec.key}: '{f.label}' is required")
            continue
        if f.kind == "number" and not text.isdigit() and not _PLACEHOLDER.match(text):
            raise InvalidRequestError(f"{spec.key}: '{f.label}' must be a number")
        if f.kind == "select" and f.options and text not in f.options:
            raise InvalidRequestError(
                f"{spec.key}: '{f.label}' must be one of {', '.join(f.options)}"
            )
        result[f.name] = text
    return result


def _by_part(fields: tuple[FormField, ...], values: Mapping[str, str]) -> dict[str, str]:
    return {f.part: values[f.name] for f in fields if f.name in values}


def build_url(spec: ConnectorSpec, values: Mapping[str, str]) -> str:
    """Connection URL for cleaned form ``values`` (see :func:`clean_values`)."""
    if spec.build_url is not None:
        return spec.build_url(values)
    parts = _by_part(spec.fields, values)
    if "url" in parts:
        return parts["url"]
    scheme = spec.scheme
    netloc = ""
    if parts.get("username"):
        netloc = _enc(parts["username"])
        if parts.get("password"):
            netloc += ":" + _enc(parts["password"])
        netloc += "@"
    host = parts.get("host", "")
    netloc += f"[{host}]" if ":" in host and not host.startswith("[") else host
    if parts.get("port"):
        netloc += f":{parts['port']}"
    path = parts.get("path", "")
    url = f"{scheme}://{netloc}"
    if path and netloc:
        url += "/" + _enc(path.lstrip("/"), safe="/")
    elif path:
        # no host (sqlite:///rel/x.db, sqlite:///C:/x.db): the path is kept as typed
        url += "/" + path
    query = [
        f"{part.split(':', 1)[1]}={_enc(value, safe=':/')}"
        for part, value in parts.items()
        if part.startswith("query:")
    ]
    if query:
        url += "?" + "&".join(query)
    return url
