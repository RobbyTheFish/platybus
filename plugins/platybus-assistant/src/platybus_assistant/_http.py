"""Shared helpers of the provider adapters."""

from __future__ import annotations

from collections.abc import Callable

import httpx2

#: Builds the HTTP client of the SDKs (tests install one with an ``httpx2.MockTransport``).
HTTP_CLIENT_FACTORY: Callable[[], httpx2.Client] | None = None


def http_client() -> httpx2.Client | None:
    return HTTP_CLIENT_FACTORY() if HTTP_CLIENT_FACTORY is not None else None


def short(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."
