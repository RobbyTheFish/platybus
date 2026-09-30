"""Object storage: ``ObjectStore`` protocol, local and S3 implementations."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote, urlsplit

from platybus.config.secrets import mask
from platybus.errors import ConfigError
from platybus.storage.base import ObjectInfo, ObjectStore, S3Settings
from platybus.storage.local import LocalStore
from platybus.storage.s3 import S3Store, parse_s3_url


def file_url_to_path(url: str) -> Path:
    """Convert ``file:///abs/path`` (or ``file:///C:/dir`` on Windows) to a ``Path``."""
    parts = urlsplit(url)
    path = unquote(parts.path)
    if parts.netloc and parts.netloc not in ("", "localhost"):
        path = f"//{parts.netloc}{path}"
    if len(path) >= 3 and path[0] == "/" and path[2] == ":":  # /C:/dir -> C:/dir
        path = path[1:]
    return Path(path)


def open_store(url: str, environ: Mapping[str, str]) -> ObjectStore:
    """Create an object store from a URL: ``file://...``, a plain path or ``s3://...``."""
    scheme = url.split("://", 1)[0].lower() if "://" in url else ""
    if scheme in ("s3", "s3a"):
        return S3Store(parse_s3_url(url, environ))
    if scheme == "file":
        return LocalStore(file_url_to_path(url))
    if scheme == "":
        return LocalStore(Path(url))
    raise ConfigError(f"unsupported storage URL {mask(url)!r} (expected file:// or s3://)")


__all__ = [
    "LocalStore",
    "ObjectInfo",
    "ObjectStore",
    "S3Settings",
    "S3Store",
    "file_url_to_path",
    "open_store",
    "parse_s3_url",
]
