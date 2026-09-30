"""S3-compatible object store (SeaweedFS, AWS S3, any external S3) via ``obstore``.

URL format::

    s3://bucket/optional/prefix?endpoint=http://localhost:8333&region=us-east-1
       &key_id=${S3_KEY_ID}&secret=${S3_SECRET}&url_style=path

Credentials fall back to ``AWS_ACCESS_KEY_ID`` / ``AWS_SECRET_ACCESS_KEY`` /
``AWS_SESSION_TOKEN`` from the environment.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

import obstore
from obstore.store import S3Store as _ObS3Store

if TYPE_CHECKING:
    from obstore.store import ClientConfig

from platybus.config.secrets import mask
from platybus.errors import ConfigError, NotFoundError, StorageError
from platybus.storage.base import ObjectInfo, S3Settings, normalize_key

_KNOWN_PARAMS = {"endpoint", "region", "key_id", "secret", "session_token", "url_style", "use_ssl"}


def parse_s3_url(url: str, environ: Mapping[str, str]) -> S3Settings:
    """Parse an ``s3://`` store URL into :class:`S3Settings`."""
    parts = urlsplit(url)
    if parts.scheme not in ("s3", "s3a") or not parts.netloc:
        raise ConfigError(f"invalid S3 URL {mask(url)!r}: expected s3://bucket/prefix")
    params = dict(parse_qsl(parts.query))
    unknown = set(params) - _KNOWN_PARAMS
    if unknown:
        raise ConfigError(f"unknown S3 URL option(s): {', '.join(sorted(unknown))}")
    endpoint = params.get("endpoint")
    use_ssl_default = not (endpoint or "").startswith("http://")
    use_ssl = params.get("use_ssl", str(use_ssl_default)).lower() in ("1", "true", "yes")
    return S3Settings(
        bucket=parts.netloc,
        prefix=normalize_key(parts.path),
        endpoint=endpoint,
        region=params.get("region") or environ.get("AWS_REGION") or "us-east-1",
        key_id=params.get("key_id") or environ.get("AWS_ACCESS_KEY_ID"),
        secret=params.get("secret") or environ.get("AWS_SECRET_ACCESS_KEY"),
        session_token=params.get("session_token") or environ.get("AWS_SESSION_TOKEN"),
        url_style=params.get("url_style", "path" if endpoint else "vhost"),
        use_ssl=use_ssl,
    )


class S3Store:
    """Object store backed by an S3 bucket (optionally under a prefix)."""

    def __init__(self, settings: S3Settings) -> None:
        self.settings = settings
        prefix = f"{settings.prefix}/" if settings.prefix else ""
        self.uri = f"s3://{settings.bucket}/{prefix}"
        kwargs: dict[str, Any] = {"region": settings.region}
        if settings.endpoint:
            kwargs["endpoint"] = settings.endpoint
        if settings.key_id and settings.secret:
            kwargs["access_key_id"] = settings.key_id
            kwargs["secret_access_key"] = settings.secret
            if settings.session_token:
                kwargs["session_token"] = settings.session_token
        else:
            kwargs["skip_signature"] = True
        kwargs["virtual_hosted_style_request"] = settings.url_style == "vhost"
        client_options: ClientConfig | None = {"allow_http": True} if not settings.use_ssl else None
        self._store = _ObS3Store(
            settings.bucket,
            prefix=settings.prefix or None,
            client_options=client_options,
            **kwargs,
        )

    def __repr__(self) -> str:
        return f"S3Store({self.uri!r})"

    @staticmethod
    def _key(key: str) -> str:
        try:
            return normalize_key(key)
        except ValueError as exc:
            raise StorageError(str(exc)) from exc

    def _fail(self, action: str, key: str, exc: Exception) -> StorageError:
        return StorageError(f"S3 {action} failed for '{key}' in {self.uri}: {mask(str(exc))}")

    def ensure(self) -> None:
        try:
            next(iter(obstore.list(self._store, chunk_size=1)), None)
        except Exception as exc:
            raise StorageError(
                f"S3 bucket {self.settings.bucket!r} is not reachable: {mask(str(exc))}"
            ) from exc

    def put(self, key: str, data: bytes) -> None:
        try:
            obstore.put(self._store, self._key(key), data)
        except Exception as exc:
            raise self._fail("put", key, exc) from exc

    def get(self, key: str) -> bytes:
        try:
            return bytes(obstore.get(self._store, self._key(key)).bytes())
        except FileNotFoundError:
            raise NotFoundError(f"object '{key}' not found") from None
        except Exception as exc:
            if type(exc).__name__ == "NotFoundError":
                raise NotFoundError(f"object '{key}' not found") from None
            raise self._fail("get", key, exc) from exc

    def exists(self, key: str) -> bool:
        try:
            obstore.head(self._store, self._key(key))
        except FileNotFoundError:
            return False
        except Exception as exc:
            if type(exc).__name__ == "NotFoundError":
                return False
            raise self._fail("head", key, exc) from exc
        return True

    def delete(self, key: str) -> None:
        try:
            obstore.delete(self._store, self._key(key))
        except Exception as exc:
            raise self._fail("delete", key, exc) from exc

    def list(self, prefix: str = "") -> Iterator[ObjectInfo]:
        norm = self._key(prefix) if prefix else None
        try:
            for batch in obstore.list(self._store, prefix=norm):
                for meta in batch:
                    yield ObjectInfo(
                        key=str(meta["path"]),
                        size=int(meta["size"]),
                        last_modified=meta.get("last_modified"),
                    )
        except Exception as exc:
            raise self._fail("list", prefix, exc) from exc

    def location(self, key: str = "") -> str:
        return self.uri + (self._key(key) + ("/" if key.endswith("/") else "") if key else "")

    @property
    def s3(self) -> S3Settings | None:
        return self.settings
