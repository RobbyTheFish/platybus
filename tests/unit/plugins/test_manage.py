from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config import Project, load_project
from platybus.config.env import read_dotenv, set_dotenv_value
from platybus.errors import AlreadyExistsError, ConfigError, InvalidRequestError, NotFoundError
from platybus.plugins import DashboardEntry, manage
from platybus.plugins.webview import WebviewProvider, WebviewSettings


def _by_name(project: Project) -> dict[str, manage.PluginInfo]:
    return {p.name: p for p in manage.plugin_infos(project)}


def test_plugin_infos_default_state(project: Project) -> None:
    infos = _by_name(project)
    assert infos["postgres"].active and infos["postgres"].kind == "connector"
    assert infos["native"].active and infos["native"].configured
    # web views need a URL first
    assert not infos["superset"].configured and not infos["superset"].active
    assert infos["superset"].settings_schema is not None
    assert "url" in infos["superset"].settings_schema["properties"]
    assert sum(1 for p in infos.values() if p.kind == "transform" and p.active) == 1


def test_set_selection_writes_plugins_yml(project_dir: Path, project: Project) -> None:
    manage.set_selection(project, transform="sql", dashboards=["native", "redash"])
    text = (project_dir / "plugins.yml").read_text(encoding="utf-8")
    assert text.startswith("# Plugin selection")
    reloaded = load_project(project_dir)
    assert reloaded.config.plugins.transform == "sql"
    assert reloaded.config.plugins.dashboards == ["native", "redash"]
    with pytest.raises(NotFoundError):
        manage.set_selection(project, transform="flink")
    with pytest.raises(ConfigError, match="connector plugin"):
        manage.set_selection(project, dashboards=["postgres"])
    with pytest.raises(InvalidRequestError, match="at least one"):
        manage.set_selection(project, dashboards=[])
    with pytest.raises(InvalidRequestError, match="duplicate"):
        manage.set_selection(project, dashboards=["native", "native"])


def test_set_settings_moves_secrets_to_dotenv(project_dir: Path, project: Project) -> None:
    manage.set_settings(
        project,
        "superset",
        {"url": "http://localhost:8088/", "username": "admin", "password": "s3cr3t pw"},
    )
    text = (project_dir / "plugins.yml").read_text(encoding="utf-8")
    assert "s3cr3t" not in text
    assert "${PLATYBUS_SUPERSET_PASSWORD}" in text
    assert read_dotenv(project_dir / ".env")["PLATYBUS_SUPERSET_PASSWORD"] == "s3cr3t pw"

    reloaded = load_project(project_dir)
    info = _by_name(reloaded)["superset"]
    assert info.configured and info.active
    assert info.settings == {
        "url": "http://localhost:8088/",
        "username": "admin",
        "password": "***",
    }
    assert reloaded.config.plugins.settings["superset"]["password"] == "s3cr3t pw"

    # saving again with the masked/empty secret keeps the stored one
    manage.set_settings(reloaded, "superset", {"url": "http://bi:8088", "password": "***"})
    again = load_project(project_dir)
    assert again.config.plugins.settings["superset"]["url"] == "http://bi:8088"
    assert again.config.plugins.settings["superset"]["password"] == "s3cr3t pw"


def test_set_settings_validation(project: Project) -> None:
    with pytest.raises(ConfigError, match=r"plugins\.settings\.superset"):
        manage.set_settings(project, "superset", {"url": "ftp://nope"})
    with pytest.raises(InvalidRequestError, match="has no settings"):
        manage.set_settings(project, "postgres", {"x": 1})


def test_plugins_yml_overrides_platybus_yml(project_dir: Path) -> None:
    (project_dir / "platybus.yml").write_text(
        "name: demo\nplugins:\n  transform: sql\n  settings:\n    redash: {url: http://a}\n",
        encoding="utf-8",
    )
    (project_dir / "plugins.yml").write_text(
        "settings:\n  superset: {url: http://b}\n", encoding="utf-8"
    )
    cfg = load_project(project_dir).config.plugins
    assert cfg.transform == "sql"
    assert set(cfg.settings) == {"redash", "superset"}


def test_add_connection_from_form(project_dir: Path, project: Project) -> None:
    result = manage.add_connection_from_form(
        project,
        "postgres",
        "shop",
        {"host": "db.local", "database": "shop", "username": "bob", "password": "p@ss/w0rd"},
        description="Orders DB",
    )
    assert result.info.url == "postgres://bob:***@db.local:5432/shop"
    yml = (project_dir / "connections.yml").read_text(encoding="utf-8")
    assert "p@ss" not in yml and "${SHOP_PASSWORD}" in yml
    assert read_dotenv(project_dir / ".env")["SHOP_PASSWORD"] == "p@ss/w0rd"
    # usable right away in the same process, with the password intact
    from platybus.connectors import resolve_connector

    connector = resolve_connector(project, "shop")
    assert (connector.url.host, connector.url.password) == ("db.local", "p@ss/w0rd")
    with pytest.raises(AlreadyExistsError):
        manage.add_connection_from_form(project, "postgres", "shop", {"host": "h", "database": "d"})
    manage.add_connection_from_form(
        project, "postgres", "shop", {"host": "h2", "database": "d"}, force=True
    )


def test_add_connection_from_form_rejects_bad_input(project: Project) -> None:
    with pytest.raises(NotFoundError, match="unknown connector"):
        manage.add_connection_from_form(project, "kafka", "k", {})
    with pytest.raises(InvalidRequestError, match="required"):
        manage.add_connection_from_form(project, "postgres", "pg", {"host": "h"})


def test_set_dotenv_value_roundtrip(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("# keep me\nA=1\n", encoding="utf-8")
    set_dotenv_value(env, "B", "two words")
    set_dotenv_value(env, "A", "it's#1")
    set_dotenv_value(env, "C", 'say "hi"')
    assert read_dotenv(env) == {"A": "it's#1", "B": "two words", "C": 'say "hi"'}
    assert env.read_text(encoding="utf-8").startswith("# keep me\n")
    with pytest.raises(ConfigError):
        set_dotenv_value(env, "bad name", "x")
    with pytest.raises(ConfigError):
        set_dotenv_value(env, "D", "line\nbreak")


# ---------------------------------------------------------------------- web views
class _Tool(WebviewProvider):
    name = "tool"
    default_title = "Tool"

    def __init__(self, settings: WebviewSettings, fail: bool = False) -> None:
        super().__init__(settings)
        self.calls = 0
        self.fail = fail

    def fetch(self) -> list[DashboardEntry]:
        self.calls += 1
        if self.fail:
            raise OSError("connection refused password=hunter2")
        return [DashboardEntry(id="1", title="Sales", url=self.absolute("/d/1"))]


def test_webview_provider_lists_and_caches() -> None:
    tool = _Tool(WebviewSettings(url="http://bi:8088/"))
    assert tool.home_url() == "http://bi:8088"
    assert tool.list_dashboards()[0].url == "http://bi:8088/d/1"
    tool.list_dashboards()
    assert tool.calls == 1  # cached
    tool.stop()
    tool.list_dashboards()
    assert tool.calls == 2


def test_webview_provider_unreachable_falls_back_to_home() -> None:
    entries = _Tool(WebviewSettings(url="http://bi:8088"), fail=True).list_dashboards()
    assert [e.id for e in entries] == ["home"]
    assert entries[0].url == "http://bi:8088"
    assert "cannot list dashboards" in (entries[0].error or "")
    assert "hunter2" not in (entries[0].error or "")


def test_webview_static_dashboards_skip_the_api() -> None:
    settings = WebviewSettings(
        url="http://bi",
        dashboards=[{"title": "KPIs", "path": "/superset/dashboard/7/"}],  # type: ignore[list-item]
    )
    tool = _Tool(settings, fail=True)
    entries = tool.list_dashboards()
    assert (entries[0].title, entries[0].url) == ("KPIs", "http://bi/superset/dashboard/7/")
    assert tool.calls == 0


def test_superset_and_redash_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    import platybus_redash
    import platybus_superset

    def fake_superset(url: str, **kwargs: object) -> object:
        if url.endswith("/security/login"):
            assert kwargs["body"] == {"username": "admin", "password": "pw", "provider": "db"}
            return {"access_token": "tok"}
        assert kwargs["headers"] == {"Authorization": "Bearer tok"}
        return {
            "result": [{"id": 3, "dashboard_title": "Sales", "slug": "sales", "published": True}]
        }

    monkeypatch.setattr(platybus_superset, "http_json", fake_superset)
    superset = platybus_superset.SupersetProvider(
        platybus_superset.SupersetSettings(url="http://bi:8088", username="admin", password="pw")
    )
    entry = superset.list_dashboards()[0]
    assert (entry.title, entry.url) == (
        "Sales",
        "http://bi:8088/superset/dashboard/sales/?standalone=1",
    )
    # without credentials no API call is made: the tool's home page is offered
    anonymous = platybus_superset.SupersetProvider(
        platybus_superset.SupersetSettings(url="http://bi")
    )
    assert [e.id for e in anonymous.list_dashboards()] == ["home"]

    def fake_redash(url: str, **kwargs: object) -> object:
        assert kwargs["headers"] == {"Authorization": "Key k"}
        if url.endswith("/api/dashboards/1"):
            return {"public_url": "http://rd/public/dashboards/abc"}
        if url.endswith("/api/dashboards/2"):
            return {"public_url": None}
        return {
            "results": [
                {"id": 1, "slug": "a", "name": "Shared"},
                {"id": 2, "slug": "b", "name": "Private"},
            ]
        }

    monkeypatch.setattr(platybus_redash, "http_json", fake_redash)
    redash = platybus_redash.RedashProvider(
        platybus_redash.RedashSettings(url="http://rd", api_key="k")
    )
    shared, private = redash.list_dashboards()
    assert shared.url == "http://rd/public/dashboards/abc"
    assert private.url == "http://rd/dashboards/2-b"
    assert "new tab" in (private.description or "")
