from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config import Project
from platybus.connectors import (
    BaseConnector,
    Connector,
    connector_class,
    create_connector,
    registered_schemes,
    resolve_connector,
)
from platybus.errors import ConfigError, NotFoundError

EXPECTED = {
    "file",
    "gcs",
    "gs",
    "http",
    "https",
    "mariadb",
    "mysql",
    "postgres",
    "postgresql",
    "s3",
    "sqlite",
}


def test_all_schemes_registered() -> None:
    # Test modules may register fake schemes (tests/unit/etl); built-ins must all be present.
    assert set(registered_schemes()) >= EXPECTED
    for scheme in EXPECTED:
        cls = connector_class(scheme)
        assert issubclass(cls, BaseConnector)
        assert cls.strategy in ("attach", "read")


def test_unknown_scheme_lists_supported() -> None:
    with pytest.raises(ConfigError, match=r"supported: .*\bfile\b"):
        connector_class("kafka")


def test_connectors_satisfy_protocol() -> None:
    conn = create_connector("x", "https://example.com/a.csv")
    assert isinstance(conn, Connector)


def test_resolve_named_connection_and_env(project_dir: Path, project: Project) -> None:
    (project_dir / "connections.yml").write_text(
        "shop: postgres://bob:${PG_PW}@db:5432/shop\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="PG_PW"):
        resolve_connector(project, "shop")
    project.environ["PG_PW"] = "hunter2"
    conn = resolve_connector(project, "shop")
    assert conn.url.password == "hunter2"
    assert "hunter2" not in repr(conn)
    with pytest.raises(NotFoundError):
        resolve_connector(project, "missing")


def test_relative_local_paths_resolve_against_project(
    project_dir: Path, project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project_dir / "connections.yml").write_text(
        "legacy: sqlite:///data/x.sqlite\nfiles: file://./exports\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)  # cwd elsewhere: paths still relative to the project
    legacy = resolve_connector(project, "legacy")
    files = resolve_connector(project, "files")
    assert Path(legacy.path) == (project_dir / "data" / "x.sqlite").resolve()  # type: ignore[attr-defined]
    assert Path(files.path) == (project_dir / "exports").resolve()  # type: ignore[attr-defined]


def test_inline_url(project: Project) -> None:
    conn = resolve_connector(project, "https://example.com/fx.csv")
    assert conn.name == "inline_https"
