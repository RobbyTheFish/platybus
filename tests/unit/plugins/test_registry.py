from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.config.env import interpolate_url
from platybus.errors import ConfigError, InvalidRequestError, NotFoundError
from platybus.plugins import (
    ConnectorSpec,
    FormField,
    NoTransform,
    Plugin,
    active_transform_name,
    connector_spec,
    connector_specs,
    dashboard_plugins,
    get_plugin,
    load_plugins,
    load_transform,
    register_plugin,
    unregister_plugin,
)
from platybus.plugins.forms import build_url, clean_values

PACKAGES = {"sql": "sqlmodels", "native": "dashboards"}
BUNDLED = {
    "postgres",
    "clickhouse",
    "mysql",
    "sqlite",
    "files",
    "sql",
    "native",
    "superset",
    "redash",
}


def test_bundled_plugins_are_discovered() -> None:
    plugins = load_plugins()
    assert set(plugins) >= BUNDLED
    for name in BUNDLED:
        assert plugins[name].ok, plugins[name].error
        assert plugins[name].package == f"platybus-{PACKAGES.get(name, name)}"
    assert get_plugin("postgres").kind == "connector"
    assert get_plugin("sql", "transform").transform is not None


def test_get_plugin_errors() -> None:
    with pytest.raises(NotFoundError, match="not installed"):
        get_plugin("nope")
    with pytest.raises(ConfigError, match="connector plugin, not transform"):
        get_plugin("postgres", "transform")


def test_connector_specs_cover_registered_schemes() -> None:
    keys = {s.key for s in connector_specs()}
    assert {"postgres", "mysql", "sqlite", "s3", "gs", "https", "file"} <= keys
    assert connector_spec("postgresql").key == "postgres"  # lookup by scheme alias
    with pytest.raises(NotFoundError, match="unknown connector"):
        connector_spec("kafka")


def test_register_plugin_for_tests() -> None:
    plugin = Plugin(name="fake_dash", kind="dashboards", title="Fake")
    register_plugin(plugin)
    try:
        assert get_plugin("fake_dash") is plugin
    finally:
        unregister_plugin("fake_dash")
    assert "fake_dash" not in load_plugins()


def test_transform_selection(project_dir: Path, project: Project) -> None:
    # nothing configured: dbt if installed, else the installed engine
    assert active_transform_name(project) in {"dbt", "sql"}
    (project_dir / "platybus.yml").write_text(
        "name: demo\nplugins: {transform: sql}\n", encoding="utf-8"
    )
    configured = load_project(project_dir)
    assert active_transform_name(configured) == "sql"
    assert [m.id for m in load_transform(configured).models()] == [
        "staging.stg_orders",
        "marts.sales_daily",
    ]


def test_transform_from_environment(project_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PLATYBUS_TRANSFORM applies only when the YAML files do not choose an engine."""
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "sql")
    assert active_transform_name(load_project(project_dir)) == "sql"
    monkeypatch.setenv("PLATYBUS_TRANSFORM", "spark")
    assert active_transform_name(load_project(project_dir)) == "spark"
    with pytest.raises(NotFoundError, match="plugin 'spark' is not installed"):
        load_transform(load_project(project_dir))
    # plugins.transform (platybus.yml or plugins.yml) wins over the environment
    (project_dir / "plugins.yml").write_text("transform: sql\n", encoding="utf-8")
    assert active_transform_name(load_project(project_dir)) == "sql"
    (project_dir / "plugins.yml").unlink()
    # the project's .env is part of its environment; the real environment overrides it
    monkeypatch.delenv("PLATYBUS_TRANSFORM")
    (project_dir / ".env").write_text("PLATYBUS_TRANSFORM=sql\n", encoding="utf-8")
    assert active_transform_name(load_project(project_dir)) == "sql"
    (project_dir / ".env").write_text("PLATYBUS_TRANSFORM=\n", encoding="utf-8")
    assert active_transform_name(load_project(project_dir)) in {"dbt", "sql"}


def test_unknown_transform_plugin(project_dir: Path) -> None:
    (project_dir / "platybus.yml").write_text(
        "name: demo\nplugins: {transform: spark}\n", encoding="utf-8"
    )
    with pytest.raises(NotFoundError, match="plugin 'spark' is not installed"):
        load_transform(load_project(project_dir))


def test_no_transform_stand_in() -> None:
    none = NoTransform("no transform plugin")
    assert none.models() == []
    assert none.select(None) == []
    assert none.model_id("marts.x") is None
    assert none.render_sql("select 1", lake="lake", where="check") == "select 1"
    with pytest.raises(ConfigError):
        none.select(["marts.*"])
    with pytest.raises(ConfigError, match="templated SQL"):
        none.render_sql("select * from {{ ref('x') }}", lake="lake", where="check")


def test_dashboard_plugins_order_and_override(project_dir: Path, project: Project) -> None:
    names = [p.name for p in dashboard_plugins(project)]
    assert names[0] == "native" and {"superset", "redash"} <= set(names)
    (project_dir / "plugins.yml").write_text("dashboards: [superset, native]\n", encoding="utf-8")
    assert [p.name for p in dashboard_plugins(load_project(project_dir))] == ["superset", "native"]


# ---------------------------------------------------------------------- forms
def _spec(key: str) -> ConnectorSpec:
    return connector_spec(key)


def test_build_url_database() -> None:
    spec = _spec("postgres")
    values = clean_values(
        spec,
        {
            "host": "db.local",
            "database": "shop",
            "username": "ana lyst",
            "password": "${SHOP_PASSWORD}",
            "sslmode": "require",
        },
    )
    assert values["port"] == "5432"  # default applied
    assert (
        build_url(spec, values)
        == "postgres://ana%20lyst:${SHOP_PASSWORD}@db.local:5432/shop?sslmode=require"
    )


def test_build_url_store_and_files() -> None:
    s3 = _spec("s3")
    url = build_url(
        s3,
        clean_values(
            s3,
            {
                "bucket": "lake",
                "prefix": "exports/2026",
                "endpoint": "http://s3:8333",
                "secret": "${K}",
            },
        ),
    )
    assert url == "s3://lake/exports/2026?endpoint=http://s3:8333&secret=${K}"
    sqlite = _spec("sqlite")
    assert (
        build_url(sqlite, clean_values(sqlite, {"path": "data\\app.db"})) == "sqlite:///data/app.db"
    )
    file = _spec("file")
    assert build_url(file, clean_values(file, {"path": "data/in", "format": "csv"})) == (
        "file://./data/in?format=csv"
    )
    assert build_url(file, clean_values(file, {"path": "C:/data"})) == "file:///C:/data"
    http = _spec("https")
    assert (
        build_url(http, clean_values(http, {"url": "https://x.io/a.csv"})) == "https://x.io/a.csv"
    )


def test_clean_values_validation() -> None:
    spec = _spec("postgres")
    with pytest.raises(InvalidRequestError, match="'Host' is required"):
        clean_values(spec, {"database": "x"})
    with pytest.raises(InvalidRequestError, match="unknown field"):
        clean_values(spec, {"host": "h", "database": "d", "nope": 1})
    with pytest.raises(InvalidRequestError, match="must be a number"):
        clean_values(spec, {"host": "h", "database": "d", "port": "abc"})
    with pytest.raises(InvalidRequestError, match="must be one of"):
        clean_values(spec, {"host": "h", "database": "d", "sslmode": "maybe"})


def test_generic_builder_without_host() -> None:
    class _C:  # minimal stand-in: only the scheme is used by the builder
        scheme = ("demo",)
        strategy = "attach"

    spec = ConnectorSpec(cls=_C, key="demo", title="Demo", fields=(FormField("p", "Path", "path"),))  # type: ignore[arg-type]
    assert build_url(spec, {"p": "rel/x.db"}) == "demo:///rel/x.db"


# ---------------------------------------------------------------------- env in URLs
def test_interpolate_url_encodes_credentials_only() -> None:
    env = {"PW": "p@ss/w0rd", "EP": "http://h:9000", "H": "db.local", "U": "postgres://a:b@h/d"}
    assert (
        interpolate_url("postgres://bob:${PW}@${H}:5432/shop", env)
        == "postgres://bob:p%40ss%2Fw0rd@db.local:5432/shop"
    )
    assert (
        interpolate_url("s3://b/p?endpoint=${EP}&secret=${PW}", env)
        == "s3://b/p?endpoint=http%3A%2F%2Fh%3A9000&secret=p%40ss%2Fw0rd"
    )
    assert interpolate_url("${U}", env) == "postgres://a:b@h/d"  # whole URL: verbatim
    assert interpolate_url("postgres://u:${X:-d@f}@h/db", {}) == "postgres://u:d%40f@h/db"
    with pytest.raises(ConfigError, match="MISSING"):
        interpolate_url("postgres://u:${MISSING}@h/db", {})


def test_special_password_reaches_the_connector(project_dir: Path) -> None:
    """Regression: a password with '@' and '/' used to change the parsed host."""
    from platybus.connectors import resolve_connector

    (project_dir / "connections.yml").write_text(
        "shop: postgres://bob:${PG_PW}@db.example:5432/shop\n", encoding="utf-8"
    )
    (project_dir / ".env").write_text("PG_PW=p@ss/w0rd\n", encoding="utf-8")
    connector = resolve_connector(load_project(project_dir), "shop")
    assert connector.url.host == "db.example"
    assert connector.url.password == "p@ss/w0rd"
