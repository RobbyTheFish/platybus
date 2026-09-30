"""Secret masking.

Anything that may contain credentials (connection URLs, DSNs, error messages from
drivers) must pass through :func:`mask` before it is logged, printed or returned
over the API.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MASK = "***"

#: Query-string / DSN keys whose values are always masked (compared lower-case).
SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "pass",
        "secret",
        "secret_key",
        "secret_access_key",
        "aws_secret_access_key",
        "session_token",
        "token",
        "access_token",
        "api_key",
        "apikey",
        "key",
        "sig",
        "signature",
        "credentials",
        "private_key",
    }
)

_USERINFO_RE = re.compile(r"(?P<prefix>[a-zA-Z][a-zA-Z0-9+.\-]*://[^:/@\s]*:)(?P<pw>[^@\s]*)@")
_KV_RE = re.compile(
    r"(?P<key>\b(?:" + "|".join(sorted(SENSITIVE_KEYS, key=len, reverse=True)) + r"))"
    r"(?P<sep>\s*[=:]\s*)(?P<q>['\"]?)(?P<value>[^\s'\"&;,]+)(?P=q)",
    re.IGNORECASE,
)


def _mask_url(url: str) -> str:
    parts = urlsplit(url)
    netloc = parts.netloc
    if "@" in netloc:
        userinfo, _, host = netloc.rpartition("@")
        if ":" in userinfo:
            user = userinfo.split(":", 1)[0]
            netloc = f"{user}:{MASK}@{host}"
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if any(k.lower() in SENSITIVE_KEYS for k, _ in pairs):
            query = urlencode(
                [(k, MASK if k.lower() in SENSITIVE_KEYS else v) for k, v in pairs], safe="*/:"
            )
    if netloc == parts.netloc and query == parts.query:
        return url  # nothing to mask: keep the URL byte-for-byte (e.g. sqlite:///rel.db)
    masked = urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))
    if url.startswith(f"{parts.scheme}://") and not masked.startswith(f"{parts.scheme}://"):
        masked = masked.replace(f"{parts.scheme}:", f"{parts.scheme}://", 1)
    return masked


def mask(value: str | None) -> str:
    """Return ``value`` with passwords, tokens and keys replaced by ``***``.

    Handles URLs (``postgres://user:pw@host/db?sslkey=...``), libpq-style DSNs
    (``host=x password=y``) and free text such as driver error messages.

    >>> mask("postgres://bob:hunter2@db:5432/shop")
    'postgres://bob:***@db:5432/shop'
    """
    if not value:
        return ""
    text = value
    if "://" in text and " " not in text.strip():
        with contextlib.suppress(ValueError):
            text = _mask_url(text.strip())
    text = _USERINFO_RE.sub(lambda m: f"{m.group('prefix')}{MASK}@", text)
    return _KV_RE.sub(
        lambda m: f"{m.group('key')}{m.group('sep')}{m.group('q')}{MASK}{m.group('q')}", text
    )


def redact(text: str, secrets: Iterable[str]) -> str:
    """Mask ``text`` and additionally replace every known secret value in it.

    Use for messages from third-party drivers, which may echo credentials in
    unpredictable formats.
    """
    result = text
    for secret in sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True):
        result = result.replace(secret, MASK)
    return mask(result)
