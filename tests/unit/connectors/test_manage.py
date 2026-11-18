from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from platybus.config import Project, load_project
from platybus.connectors import manage
from platybus.errors import AlreadyExistsError, ConfigError, NotFoundError

FILE = """\
# External systems.
# shop: postgres://example   (commented example)

legacy: sqlite:///data/legacy.sqlite  # inline comment

# Partner data
partner:
  url: s3://partner/exports?region=eu-1
  # nested comment
  description: Partner exports

fx: https://example.com/fx.csv
"""


def test_add_entry_appends_and_keeps_comments() -> None:
    text = manage.add_entry(FILE, "shop", "postgres://u:${PG_PASSWORD}@db:5432/shop")
    assert text.startswith(FILE)
    assert text.endswith("shop: postgres://u:${PG_PASSWORD}@db:5432/shop\n")
    data = yaml.safe_load(text)
    assert data["shop"] == "postgres://u:${PG_PASSWORD}@db:5432/shop"


def test_add_entry_with_description_and_quoting() -> None:
    text = manage.add_entry("", "x", "https://h/a b.csv", 'say "hi": ok')
    expected = {"x": {"url": "https://h/a b.csv", "description": 'say "hi": ok'}}
    assert yaml.safe_load(text) == expected
    assert manage.add_entry("{}\n", "y", "file:///d") == "y: file:///d\n"


def test_replace_entry_in_place() -> None:
    text = manage.add_entry(FILE, "partner", "s3://other/x")
    lines = text.splitlines()
    assert "partner: s3://other/x" in lines
    assert "# Partner data" in lines and "# nested comment" not in lines
    assert lines.index("partner: s3://other/x") < lines.index("fx: https://example.com/fx.csv")


def test_remove_entry_keeps_other_comments() -> None:
    text = manage.remove_entry(FILE, "partner")
    assert "partner" not in yaml.safe_load(text)
    assert "# Partner data" in text  # comment above the entry stays
    assert "fx: https://example.com/fx.csv" in text
    assert "legacy: sqlite:///data/legacy.sqlite  # inline comment" in text
    text2 = manage.remove_entry(FILE, "fx")
    assert text2.rstrip().endswith("description: Partner exports")
    with pytest.raises(NotFoundError):
        manage.remove_entry(FILE, "nope")
    # a commented-out example is not an entry
    with pytest.raises(NotFoundError):
        manage.remove_entry(FILE, "shop")


def test_add_and_remove_connection_on_disk(project: Project, project_dir: Path) -> None:
    path = project_dir / "connections.yml"
    path.write_bytes(FILE.replace("\n", "\r\n").encode())
    result = manage.add_connection(
        project, "shop", "postgres://u:${PG_PASSWORD}@db/shop", description="Shop DB"
    )
    assert not result.replaced
    assert any("PG_PASSWORD" in w for w in result.warnings)
    raw = path.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")  # CRLF preserved
    assert b"${PG_PASSWORD}" in raw
    names = [c.name for c in manage.list_connections(project)]
    assert names == ["fx", "legacy", "partner", "shop"]
    assert manage.get_connection(project, "shop").description == "Shop DB"
    with pytest.raises(AlreadyExistsError):
        manage.add_connection(project, "shop", "postgres://h/db")
    assert manage.add_connection(project, "shop", "postgres://h/db2", force=True).replaced
    manage.remove_connection(project, "shop")
    assert "shop" not in {c.name for c in manage.list_connections(project)}
    assert path.read_bytes().startswith(b"# External systems.\r\n")


@pytest.mark.parametrize(
    ("name", "url", "match"),
    [
        ("Bad-Name", "postgres://h/db", "invalid connection name"),
        ("lake", "postgres://h/db", "reserved"),
        ("x", "kafka://b/t", "no connector for scheme"),
        ("x", "not a url", "expected a URL"),
        ("x", "postgres://h/db?bogus=1", "does not support"),
    ],
)
def test_add_connection_validation(project: Project, name: str, url: str, match: str) -> None:
    with pytest.raises(ConfigError, match=match):
        manage.add_connection(project, name, url)


def test_connection_cannot_take_a_store_name(project_dir: Path) -> None:
    """Stores and connections are attached by name: they share one namespace."""
    (project_dir / "stores.yml").write_text(
        "default: lake\nstores:\n  lake: {type: ducklake}\n  wh: {type: duckdb}\n",
        encoding="utf-8",
    )
    project = load_project(project_dir)
    with pytest.raises(ConfigError, match="already the name of a store"):
        manage.add_connection(project, "wh", "postgres://h/db")
    assert not project.connections_file.is_file() or "wh" not in (
        project.connections_file.read_text(encoding="utf-8")
    )


def test_literal_secret_warning(project: Project) -> None:
    result = manage.add_connection(project, "shop", "postgres://u:hunter2@h/db")
    assert any("literal secret" in w for w in result.warnings)
    assert "hunter2" not in result.info.url
