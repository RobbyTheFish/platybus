"""Object store on the local filesystem (lite mode, ``file://`` URLs)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from platybus.errors import NotFoundError, StorageError
from platybus.storage.base import ObjectInfo, S3Settings, normalize_key


class LocalStore:
    """Stores objects as files under ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.uri = self.root.as_uri().rstrip("/") + "/"

    def __repr__(self) -> str:
        return f"LocalStore({str(self.root)!r})"

    def _path(self, key: str) -> Path:
        try:
            return self.root / normalize_key(key)
        except ValueError as exc:
            raise StorageError(str(exc)) from exc

    def ensure(self) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"cannot create store directory {self.root}: {exc}") from exc

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise NotFoundError(f"object '{key}' not found") from None

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def list(self, prefix: str = "") -> Iterator[ObjectInfo]:
        if not self.root.is_dir():
            return
        norm = normalize_key(prefix) if prefix else ""
        base = self.root / norm if norm and (self.root / norm).is_dir() else self.root
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            key = path.relative_to(self.root).as_posix()
            if norm and not key.startswith(norm):
                continue
            stat = path.stat()
            yield ObjectInfo(
                key=key,
                size=stat.st_size,
                last_modified=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            )

    def location(self, key: str = "") -> str:
        path = self._path(key) if key else self.root
        text = path.as_posix()
        return text + "/" if key.endswith("/") or not key else text

    @property
    def s3(self) -> S3Settings | None:
        return None
