"""Object store protocol shared by the local and S3 implementations."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class ObjectInfo:
    """Metadata of one stored object. ``key`` is relative to the store root, ``/``-separated."""

    key: str
    size: int
    last_modified: datetime | None = None


@dataclass(frozen=True)
class S3Settings:
    """Connection settings DuckDB needs to reach an S3 store (``CREATE SECRET``)."""

    bucket: str
    prefix: str
    endpoint: str | None
    region: str
    key_id: str | None
    secret: str | None
    session_token: str | None
    url_style: str  # "path" | "vhost"
    use_ssl: bool

    @property
    def endpoint_host(self) -> str | None:
        """Endpoint without scheme, as DuckDB's ``ENDPOINT`` option expects."""
        if not self.endpoint:
            return None
        return self.endpoint.split("://", 1)[-1].rstrip("/")


@runtime_checkable
class ObjectStore(Protocol):
    """Minimal object store API.

    Keys are always ``/``-separated and relative to the store root, independent of the
    operating system.
    """

    #: Root URI, e.g. ``file:///home/me/lake/.platybus/data/`` or ``s3://platybus/``.
    uri: str

    def put(self, key: str, data: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def list(self, prefix: str = "") -> Iterator[ObjectInfo]: ...

    def ensure(self) -> None:
        """Create the root directory / verify the bucket is reachable."""
        ...

    def location(self, key: str = "") -> str:
        """Path or URL of ``key`` that DuckDB can read and write directly."""
        ...

    @property
    def s3(self) -> S3Settings | None:
        """S3 settings for DuckDB, or ``None`` for non-S3 stores."""
        ...


def normalize_key(key: str) -> str:
    """Validate and normalize an object key (no absolute paths, no ``..``)."""
    parts = [p for p in key.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"invalid object key: {key!r}")
    return "/".join(parts)
