from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config import load_project
from platybus.config.schema import json_schemas
from platybus.errors import ConfigError, NotFoundError, ProjectNotFoundError


def test_default_template_is_valid(project_dir: Path) -> None:
    project = load_project(project_dir)
    assert project.name == "demo"
    assert project.config.server.port == 8765
    assert project.connections == {}
    assert project.state_dir == project_dir / ".platybus"


def test_find_root_from_subdir(project_dir: Path) -> None:
    assert load_project(project_dir / "models" / "marts").root == project_dir


def test_missing_project(tmp_path: Path) -> None:
    with pytest.raises(ProjectNotFoundError):
        load_project(tmp_path)


def test_invalid_yaml_has_location(project_dir: Path) -> None:
    (project_dir / "platybus.yml").write_text("name: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"platybus\.yml:\d+:\d+: invalid YAML"):
        load_project(project_dir)


def test_unknown_key_rejected(project_dir: Path) -> None:
    (project_dir / "platybus.yml").write_text("name: x\nserver: {prot: 1}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"server\.prot"):
        load_project(project_dir)


def test_env_interpolation_in_project(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project_dir / "platybus.yml").write_text(
        "name: x\nserver: {token: '${PB_TOKEN}'}\n", encoding="utf-8"
    )
    (project_dir / ".env").write_text("PB_TOKEN=abc\n", encoding="utf-8")
    monkeypatch.delenv("PB_TOKEN", raising=False)
    assert load_project(project_dir).config.server.token == "abc"


def test_connections_shorthand_and_lazy_env(project_dir: Path) -> None:
    (project_dir / "connections.yml").write_text(
        "shop: postgres://bob:${PG_PW}@db/shop\n"
        "ext:\n  url: s3://bucket/x\n  description: partner\n",
        encoding="utf-8",
    )
    project = load_project(project_dir)  # PG_PW unset: loading must still work
    shop = project.connection("shop")
    assert shop.scheme == "postgres"
    assert shop.masked_url == "postgres://bob:***@db/shop"
    assert shop.resolve_url({"PG_PW": "pw"}) == "postgres://bob:pw@db/shop"
    with pytest.raises(ConfigError, match="PG_PW"):
        shop.resolve_url({}, name="shop")
    assert project.connection("ext").description == "partner"
    with pytest.raises(NotFoundError):
        project.connection("nope")


def test_invalid_connection_name(project_dir: Path) -> None:
    (project_dir / "connections.yml").write_text("Bad-Name: postgres://h/db\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"connections.yml"):
        load_project(project_dir)


def test_json_schemas_exported() -> None:
    schemas = json_schemas()
    assert {"platybus", "connections"} <= set(schemas)
    assert schemas["platybus"]["required"] == ["name"]
