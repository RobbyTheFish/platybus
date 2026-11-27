from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from platybus.assistant.service import config_view
from platybus.assistant.settings import SECRET_PLACEHOLDER, replace_section, save_config
from platybus.config import Project, load_project
from platybus.config.env import read_dotenv
from platybus.errors import ConfigError

KEY = "sk-ant-test-key-123456"


def test_secret_goes_to_dotenv_and_is_masked(
    project_dir: Path, project: Project, llm: object
) -> None:
    project = save_config(
        project,
        {"enabled": True, "provider": "fake", "settings": {"api_key": KEY, "base_url": "http://x"}},
    )
    text = (project_dir / "platybus.yml").read_text("utf-8")
    assert KEY not in text
    section = yaml.safe_load(text)["assistant"]
    assert section["settings"] == {
        "api_key": "${PLATYBUS_ASSISTANT_API_KEY:-}",
        "base_url": "http://x",
    }
    assert read_dotenv(project_dir / ".env")["PLATYBUS_ASSISTANT_API_KEY"] == KEY
    assert project.config.assistant.settings["api_key"] == KEY

    view = config_view(project)
    assert view["settings"] == {"api_key": SECRET_PLACEHOLDER, "base_url": "http://x"}
    assert KEY not in str(view)
    assert view["enabled"] and view["configured"] and view["problems"] == []
    assert view["effective_model"] == "fake-model"

    # The placeholder (or leaving the key out) keeps the stored secret.
    for settings in (
        {"api_key": SECRET_PLACEHOLDER, "base_url": "http://y"},
        {"base_url": "http://y"},
    ):
        project = save_config(project, {"settings": settings})
        assert project.config.assistant.settings == {"api_key": KEY, "base_url": "http://y"}
    # An empty value clears it.
    project = save_config(project, {"settings": {"api_key": "", "base_url": "http://y"}})
    assert "api_key" not in project.config.assistant.settings
    assert config_view(project)["settings"] == {"base_url": "http://y"}


def test_save_keeps_the_rest_of_the_file(project_dir: Path, project: Project) -> None:
    path = project_dir / "platybus.yml"
    original = path.read_text("utf-8")
    assert "\nassistant:\n" in original  # the template's commented section
    updated = save_config(load_project(project_dir), {"max_steps": 9, "row_limit": 20})
    text = path.read_text("utf-8")
    assert updated.config.assistant.max_steps == 9
    assert updated.config.assistant.row_limit == 20
    assert updated.config.vars["currency"] == "USD"
    before, after = original.split("\nassistant:\n")
    assert text.startswith(before)  # comments above the section are kept
    assert text.endswith(after[after.index("\nvars:") :])  # and everything after it
    assert text.count("\nassistant:") == 1


def test_invalid_values_are_not_written(project_dir: Path, project: Project) -> None:
    before = (project_dir / "platybus.yml").read_text("utf-8")
    with pytest.raises(ConfigError):
        save_config(project, {"max_steps": 0})
    with pytest.raises(ConfigError, match="unknown"):
        save_config(project, {"nope": 1})
    assert (project_dir / "platybus.yml").read_text("utf-8") == before


def test_replace_section() -> None:
    doc = "name: x\nassistant:\n  enabled: true\n  settings:\n    a: 1\n\n# next\nvars: {}\n"
    assert replace_section(doc, "assistant:\n  enabled: false\n") == (
        "name: x\nassistant:\n  enabled: false\n\n# next\nvars: {}\n"
    )
    assert replace_section("name: x\n", "assistant: {}\n") == "name: x\n\nassistant: {}\n"


def test_problems_explain_what_is_missing(project: Project, llm: object) -> None:
    view = config_view(save_config(project, {"provider": "nope"}))
    assert not view["configured"]
    assert "not installed" in view["problems"][0]
