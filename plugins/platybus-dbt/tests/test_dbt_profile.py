"""Profile generation, plugin settings and project layout (no dbt process)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from dbt_testkit import load_dbt_project, write

from platybus.config import Project
from platybus.errors import ConfigError
from platybus.plugins.registry import active_transform_name, get_plugin
from platybus.scaffold import create_project
from platybus_dbt.engine import DbtContext
from platybus_dbt.layout import (
    GENERATED_MACROS_FILE,
    GENERATED_SOURCES_FILE,
    fingerprint,
    resolve_layout,
    sync_generated,
    synthesized_sources,
    template_macro,
)
from platybus_dbt.profile import build_profile
from platybus_dbt.settings import DbtSettings, load_settings


def make_project(root: Path, config: str = "") -> Project:
    root.mkdir(parents=True, exist_ok=True)
    write(root, "platybus.yml", f"name: demo\n{config}")
    return load_dbt_project(root)


def output(text: str) -> dict[str, Any]:
    document = yaml.safe_load(text)
    assert document["platybus"]["target"] == "platybus"
    result: dict[str, Any] = document["platybus"]["outputs"]["platybus"]
    return result


# ---------------------------------------------------------------------- profile
def test_profile_for_lite_runtime(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p")
    profile = build_profile(project, load_settings(project))
    out = output(profile.text)

    assert out["type"] == "duckdb"
    assert out["path"] == ":memory:"
    assert out["database"] == "lake"
    assert out["schema"] == "main"
    assert out["threads"] == 1
    assert out["extensions"] == ["ducklake", "sqlite"]
    assert out["settings"] == {"TimeZone": "UTC"}
    assert "secrets" not in out
    (attach,) = out["attach"]
    catalog = (project.state_dir / "catalog.sqlite").resolve().as_posix()
    assert attach["path"] == f"ducklake:sqlite:{catalog}"
    assert attach["alias"] == "lake"
    assert attach["is_ducklake"] is True
    data_path = (project.state_dir / "data" / "lake").resolve().as_posix() + "/"
    assert attach["options"] == {"data_path": data_path, "data_inlining_row_limit": 0}
    assert "\\" not in attach["path"] + data_path  # forward slashes on Windows too
    assert profile.env == {}
    assert profile.secrets == []
    assert profile.lake == "lake"


def test_profile_for_postgres_catalog_and_s3_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PG_PASSWORD", "pg-s3cret word")
    monkeypatch.setenv("S3_KEY", "AKIAEXAMPLEKEY")
    monkeypatch.setenv("S3_SECRET", "s3-very-secret")
    project = make_project(
        tmp_path / "p",
        "storage:\n"
        "  url: s3://bucket/pre?endpoint=http://seaweed:8333&key_id=${S3_KEY}&secret=${S3_SECRET}\n"
        "catalog:\n"
        "  url: postgres://lake:${PG_PASSWORD}@db:5432/lakedb\n"
        "  name: warehouse\n"
        "plugins:\n  settings:\n    dbt: {threads: 6}\n",
    )
    profile = build_profile(project, load_settings(project))
    out = output(profile.text)

    assert out["database"] == "warehouse"
    assert out["threads"] == 6
    assert out["extensions"] == ["ducklake", "postgres", "httpfs"]
    (attach,) = out["attach"]
    assert attach["path"] == "ducklake:postgres:{{ env_var('PLATYBUS_DBT_CATALOG_DSN') }}"
    assert attach["alias"] == "warehouse"
    assert attach["options"] == {"data_path": "s3://bucket/pre/lake/", "data_inlining_row_limit": 0}
    (secret,) = out["secrets"]
    assert secret == {
        "type": "s3",
        "name": "platybus_store_warehouse",
        "region": "us-east-1",
        "url_style": "path",
        "use_ssl": False,
        "scope": "s3://bucket",
        "endpoint": "seaweed:8333",
        "key_id": "{{ env_var('PLATYBUS_DBT_S3_KEY_ID') }}",
        "secret": "{{ env_var('PLATYBUS_DBT_S3_SECRET') }}",
    }
    # secrets travel in the environment of the dbt process, never in the file
    assert profile.env == {
        "PLATYBUS_DBT_CATALOG_DSN": "dbname=lakedb host=db port=5432 user=lake "
        "password='pg-s3cret word'",
        "PLATYBUS_DBT_S3_KEY_ID": "AKIAEXAMPLEKEY",
        "PLATYBUS_DBT_S3_SECRET": "s3-very-secret",
    }
    for value in ("pg-s3cret", "AKIAEXAMPLEKEY", "s3-very-secret"):
        assert value not in profile.text
    assert sorted(profile.secrets) == ["pg-s3cret word", "s3-very-secret"]
    assert "s3-very-secret" not in repr(profile)

    context = DbtContext(project)
    path = context.profile.write(context.layout.work_dir)
    assert path == project.state_dir / "dbt" / "profiles.yml"
    on_disk = path.read_text(encoding="utf-8")
    assert "s3-very-secret" not in on_disk and "pg-s3cret" not in on_disk
    assert context.env["PLATYBUS_DBT_S3_SECRET"] == "s3-very-secret"
    assert context.safe("boom: s3-very-secret / pg-s3cret word") == "boom: *** / ***"
    assert context.lake == "warehouse"


def test_profile_for_aws_s3_with_session_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAENVKEY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "env-secret-value")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "env-session-token")
    project = make_project(tmp_path / "p", "storage:\n  url: s3://bucket?region=eu-west-1\n")
    profile = build_profile(project, load_settings(project))
    (secret,) = output(profile.text)["secrets"]
    assert secret["region"] == "eu-west-1"
    assert secret["url_style"] == "vhost"
    assert secret["use_ssl"] is True
    assert "endpoint" not in secret
    assert secret["session_token"] == "{{ env_var('PLATYBUS_DBT_S3_SESSION_TOKEN') }}"
    assert profile.env["PLATYBUS_DBT_S3_SESSION_TOKEN"] == "env-session-token"
    assert "env-session-token" not in profile.text
    assert output(profile.text)["attach"][0]["options"]["data_path"] == "s3://bucket/lake/"


def test_profile_rejects_unknown_catalog(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p", "catalog:\n  url: mysql://u:pw@h/db\n")
    with pytest.raises(ConfigError, match="unsupported catalog URL") as err:
        build_profile(project, load_settings(project))
    assert "pw" not in err.value.message


def test_profile_file_is_rewritten_only_on_change(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p")
    profile = build_profile(project, load_settings(project))
    path = profile.write(tmp_path / "out")
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    profile.write(tmp_path / "out")
    assert path.stat().st_mtime_ns == 1_000_000_000
    # A SQLite catalog takes one writer: `threads` is ignored there, the file stays as is.
    build_profile(project, DbtSettings(threads=3)).write(tmp_path / "out")
    assert path.stat().st_mtime_ns == 1_000_000_000
    assert output(path.read_text(encoding="utf-8"))["threads"] == 1

    renamed = make_project(tmp_path / "p", "catalog:\n  name: warehouse\n")
    build_profile(renamed, load_settings(renamed)).write(tmp_path / "out")
    assert path.stat().st_mtime_ns != 1_000_000_000
    assert output(path.read_text(encoding="utf-8"))["database"] == "warehouse"


# ---------------------------------------------------------------------- settings
def test_settings_defaults_and_validation(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p")
    settings = load_settings(project)
    assert settings == DbtSettings()
    assert (settings.threads, settings.tests, settings.target_path) == (1, True, None)
    assert settings.extra_args == []
    assert settings.keep_alive == 300
    assert get_plugin("dbt", "transform").settings_model is DbtSettings

    custom = make_project(
        tmp_path / "c",
        "plugins:\n  settings:\n    dbt:\n      tests: false\n      target_path: build/dbt\n"
        "      extra_args: ['--fail-fast']\n      keep_alive: 0\n",
    )
    settings = load_settings(custom)
    assert (settings.tests, settings.extra_args, settings.keep_alive) == (False, ["--fail-fast"], 0)
    assert DbtContext(custom).target == (custom.root / "build" / "dbt").resolve()

    bad = make_project(tmp_path / "b", "plugins:\n  settings:\n    dbt: {threads: 0, nope: 1}\n")
    with pytest.raises(ConfigError, match=r"plugins.settings.dbt") as err:
        load_settings(bad)
    assert "threads" in err.value.message and "nope" in err.value.message


def test_engine_selection_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """YAML wins over PLATYBUS_TRANSFORM, which wins over the default order."""
    monkeypatch.delenv("PLATYBUS_TRANSFORM")
    from platybus.config import load_project

    root = tmp_path / "p"
    root.mkdir()
    write(root, "platybus.yml", "name: demo\n")
    assert active_transform_name(load_project(root)) == "dbt"  # installed, first by default
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "sql")
    assert active_transform_name(load_project(root)) == "sql"
    write(root, "platybus.yml", "name: demo\nplugins: {transform: dbt}\n")
    assert active_transform_name(load_project(root)) == "dbt"
    # the project's .env counts as environment, the real environment overrides it
    write(root, "platybus.yml", "name: demo\n")
    monkeypatch.delenv("PLATYBUS_TRANSFORM")
    write(root, ".env", "PLATYBUS_TRANSFORM=sql\n")
    assert active_transform_name(load_project(root)) == "sql"
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "dbt")
    assert active_transform_name(load_project(root)) == "dbt"


# ---------------------------------------------------------------------- layout
def test_init_adds_the_dbt_project_files(tmp_path: Path) -> None:
    result = create_project(tmp_path / "my-shop")  # '-' is fine: dbt gets its own name
    written = {p.relative_to(result.root).as_posix() for p in result.files}
    assert {
        "dbt_project.yml",
        "macros/generate_schema_name.sql",
        "models/sources.yml",
        "models/staging/stg_orders.sql",
    } <= written
    dbt_project = yaml.safe_load((result.root / "dbt_project.yml").read_text(encoding="utf-8"))
    assert dbt_project["name"] == "platybus_project"
    assert dbt_project["profile"] == "platybus"
    assert dbt_project["seed-paths"] == []  # seeds/ belongs to pipeline `seeds:`
    sources = yaml.safe_load((result.root / "models" / "sources.yml").read_text(encoding="utf-8"))
    assert sources["sources"] == [{"name": "raw", "tables": [{"name": "orders"}]}]

    # The jaffle-shop example carries the same macro as the template.
    shop = create_project(tmp_path / "shop", example="jaffle-shop").root
    assert (shop / "macros" / "generate_schema_name.sql").read_text(encoding="utf-8") == (
        template_macro()
    )
    assert yaml.safe_load((shop / "dbt_project.yml").read_text(encoding="utf-8"))["name"] == (
        "jaffle_shop"
    )


def test_native_layout_and_vars_targets(tmp_path: Path) -> None:
    create_project(tmp_path / "p")
    project = load_dbt_project(tmp_path / "p")
    layout = resolve_layout(project)
    assert not layout.generated
    assert layout.project_dir == project.root
    assert layout.name == "platybus_project"
    assert layout.work_dir == project.state_dir / "dbt"
    assert project.root / "models" in layout.watched
    assert project.root / "macros" in layout.watched
    assert project.root / "seeds" not in layout.watched  # seed-paths: [] in the template

    default = DbtContext(project)
    assert default.target == project.state_dir / "dbt" / "target"
    assert default.variables == {"currency": "USD"}
    # pipeline vars get their own artifacts; the same values share the default ones
    assert DbtContext(project, {"currency": "USD"}).target == default.target
    other = DbtContext(project, {"currency": "EUR"})
    assert other.target.parent == default.target.parent
    assert other.target.name.startswith("target-") and other.target != default.target
    assert DbtContext(project, {"currency": "EUR"}).target == other.target
    assert other.fingerprint() != default.fingerprint()

    args = other.args("build", "--full-refresh")
    assert args[:2] == ["build", "--full-refresh"]
    assert args[args.index("--project-dir") + 1] == str(project.root)
    assert args[args.index("--profiles-dir") + 1] == str(project.state_dir / "dbt")
    assert args[args.index("--target-path") + 1] == str(other.target)
    assert args[args.index("--vars") + 1] == '{"currency": "EUR"}'


def test_fingerprint_follows_dbt_files(tmp_path: Path) -> None:
    create_project(tmp_path / "p")
    project = load_dbt_project(tmp_path / "p")
    layout = resolve_layout(project)
    before = fingerprint(layout, "x")
    assert fingerprint(layout, "x") == before
    assert fingerprint(layout, "y") != before

    model = project.root / "models" / "staging" / "stg_orders.sql"
    stat = model.stat()
    os.utime(model, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    touched = fingerprint(layout, "x")
    assert touched != before
    write(project.root, "models/marts/new_model.sql", "select 1 as id")
    added = fingerprint(layout, "x")
    assert added != touched
    # files dbt does not read do not invalidate the manifest
    write(project.root, "pipelines/other.yml", "name: other\n")
    write(project.root, "seeds/more.csv", "id\n1\n")
    assert fingerprint(layout, "x") == added

    started = time.perf_counter()
    for _ in range(20):
        fingerprint(layout, "x")
    assert time.perf_counter() - started < 1.0


def test_broken_dbt_project_file(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p")
    write(project.root, "dbt_project.yml", "- not\n- a mapping\n")
    with pytest.raises(ConfigError, match=r"dbt_project.yml: expected a mapping"):
        resolve_layout(project)
    write(project.root, "dbt_project.yml", "name: [unclosed\n")
    with pytest.raises(ConfigError, match=r"dbt_project.yml: invalid YAML"):
        resolve_layout(project)


def test_generated_project_for_sql_style_projects(tmp_path: Path) -> None:
    project = make_project(tmp_path / "p")
    root = project.root
    layout = resolve_layout(project)
    assert layout.generated
    assert layout.project_dir == project.state_dir / "dbt" / "project"
    assert not layout.has_models  # nothing to parse: dbt is not started at all
    assert DbtContext(project).manifest().models == {}

    write(root, "models/staging/stg_orders.sql", "select * from {{ source('raw', 'orders') }}")
    write(
        root,
        "models/marts/sales.sql",
        "select * from {{ ref('staging.stg_orders') }} o\n"
        'join {{ source("raw", "customers") }} c using (customer_id)\n'
        "join {{ source('crm', 'accounts') }} a using (customer_id)",
    )
    write(root, "models/top.sql", "select 1 as id")
    assert layout.has_models
    sync_generated(layout)

    generated = layout.project_dir
    dbt_project = yaml.safe_load((generated / "dbt_project.yml").read_text(encoding="utf-8"))
    assert dbt_project["name"] == "platybus_project"
    assert dbt_project["profile"] == "platybus"
    assert dbt_project["seed-paths"] == []
    assert (
        (generated / "models" / "marts" / "sales.sql")
        .read_text(encoding="utf-8")
        .startswith("select * from {{ ref('staging.stg_orders') }}")
    )
    sources = yaml.safe_load(
        (generated / "models" / GENERATED_SOURCES_FILE).read_text(encoding="utf-8")
    )
    assert sources["sources"] == [
        {"name": "crm", "schema": "crm", "tables": [{"name": "accounts"}]},
        {"name": "raw", "schema": "raw", "tables": [{"name": "customers"}, {"name": "orders"}]},
    ]
    macros = (generated / "macros" / GENERATED_MACROS_FILE).read_text(encoding="utf-8")
    assert "macro generate_schema_name" in macros and "macro ref()" in macros
    assert not (root / "dbt_project.yml").exists()  # the user's project is left alone
    assert not (root / "macros").exists()

    # The mirror follows the project: edits, removals, the user's own sources and macros.
    write(root, "models/marts/sales.sql", "select 2 as id")
    (root / "models" / "top.sql").unlink()
    write(
        root,
        "models/sources.yml",
        "version: 2\nsources:\n  - name: raw\n    tables:\n      - name: orders\n",
    )
    write(
        root,
        "macros/naming.sql",
        "{% macro generate_schema_name(custom_schema_name, node) %}x{% endmacro %}\n"
        "{%- macro ref() -%}{{ return(builtins.ref(*varargs)) }}{%- endmacro -%}\n",
    )
    sync_generated(layout)
    assert (generated / "models" / "marts" / "sales.sql").read_text(encoding="utf-8") == (
        "select 2 as id"
    )
    assert not (generated / "models" / "top.sql").exists()
    assert (generated / "models" / "sources.yml").is_file()
    assert not (generated / "models" / GENERATED_SOURCES_FILE).exists()  # all declared now
    assert (generated / "macros" / "naming.sql").is_file()
    assert not (generated / "macros" / GENERATED_MACROS_FILE).exists()  # both are user-defined

    shutil_removed = root / "models" / "staging"
    (shutil_removed / "stg_orders.sql").unlink()
    shutil_removed.rmdir()
    sync_generated(layout)
    assert not (generated / "models" / "staging").exists()


def test_synthesized_sources_skip_declared_tables(tmp_path: Path) -> None:
    models = tmp_path / "models"
    write(models, "a.sql", "select * from {{ source('raw', 'orders') }}, {{source('raw','items')}}")
    write(models, "b.sql", "select * from {{ source( 'raw' , 'orders' ) }} -- source(x, y)")
    write(models, "s.yml", "sources:\n  - name: raw\n    tables:\n      - name: items\n")
    write(models, "broken.yml", "sources: [unclosed\n")
    text = synthesized_sources(models)
    assert text is not None
    assert yaml.safe_load(text)["sources"] == [
        {"name": "raw", "schema": "raw", "tables": [{"name": "orders"}]}
    ]
    write(models, "t.yaml", "sources:\n  - name: raw\n    tables:\n      - name: orders\n")
    assert synthesized_sources(models) is None
