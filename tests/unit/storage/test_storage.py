from __future__ import annotations

from pathlib import Path

import pytest

from platybus.errors import ConfigError, NotFoundError, StorageError
from platybus.storage import LocalStore, S3Store, file_url_to_path, open_store, parse_s3_url


def test_local_store_roundtrip(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "data")
    store.ensure()
    store.put("staging/a/b.csv", b"x,y\n")
    store.put("exports/c.parquet", b"PAR1")
    assert store.get("staging/a/b.csv") == b"x,y\n"
    assert store.exists("staging/a/b.csv")
    assert not store.exists("staging/missing")
    assert [o.key for o in store.list()] == ["exports/c.parquet", "staging/a/b.csv"]
    assert [o.key for o in store.list("staging/")] == ["staging/a/b.csv"]
    store.delete("staging/a/b.csv")
    assert not store.exists("staging/a/b.csv")
    with pytest.raises(NotFoundError):
        store.get("staging/a/b.csv")


def test_local_store_rejects_traversal(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    with pytest.raises(StorageError):
        store.put("../escape.txt", b"x")


def test_local_store_location_uses_forward_slashes(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    assert store.location("lake/").endswith("/lake/")
    assert "\\" not in store.location("lake/")
    assert store.uri.startswith("file:///")
    assert store.s3 is None


def test_file_url_to_path_roundtrip(tmp_path: Path) -> None:
    assert file_url_to_path(tmp_path.resolve().as_uri()) == tmp_path.resolve()


def test_open_store_variants(tmp_path: Path) -> None:
    assert isinstance(open_store(tmp_path.as_uri(), {}), LocalStore)
    assert isinstance(open_store(str(tmp_path), {}), LocalStore)
    assert isinstance(open_store("s3://bucket/prefix?endpoint=http://h:8333", {}), S3Store)
    with pytest.raises(ConfigError):
        open_store("ftp://nope", {})


def test_parse_s3_url_with_endpoint() -> None:
    s = parse_s3_url(
        "s3://lake/data/x?endpoint=http://seaweedfs:8333&key_id=k&secret=s&region=eu-1", {}
    )
    assert (s.bucket, s.prefix, s.region) == ("lake", "data/x", "eu-1")
    assert s.endpoint_host == "seaweedfs:8333"
    assert s.use_ssl is False
    assert s.url_style == "path"
    assert (s.key_id, s.secret) == ("k", "s")


def test_parse_s3_url_env_credentials() -> None:
    s = parse_s3_url(
        "s3://bucket", {"AWS_ACCESS_KEY_ID": "env-k", "AWS_SECRET_ACCESS_KEY": "env-s"}
    )
    assert (s.key_id, s.secret, s.use_ssl, s.url_style) == ("env-k", "env-s", True, "vhost")


def test_parse_s3_url_rejects_unknown_option() -> None:
    with pytest.raises(ConfigError, match="unknown S3 URL option"):
        parse_s3_url("s3://bucket?endpont=x", {})


def test_s3_store_uri_and_location() -> None:
    store = S3Store(parse_s3_url("s3://bucket/root?endpoint=http://h:1", {}))
    assert store.uri == "s3://bucket/root/"
    assert store.location("lake/") == "s3://bucket/root/lake/"
