from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from platybus.assistant import service
from platybus.assistant import skills as skills_service
from platybus.assistant.settings import save_config
from platybus.config import Project
from platybus.errors import AlreadyExistsError, ConfigError, InvalidRequestError, NotFoundError

SKILL = """---
name: churn-analysis
title: Churn analysis
description: Find churned customers.
version: 1.2.0
tags: [churn]
author: Someone
---

Look at marts.customers and compute churn.
"""
INDEX_URL = "https://skills.example.com/index.json"


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, httpx.Response]]:
    """Serve a remote marketplace through httpx.MockTransport (no network)."""
    routes: dict[str, httpx.Response] = {
        INDEX_URL: httpx.Response(
            200,
            json={
                "skills": [
                    {
                        "name": "churn-analysis",
                        "title": "Churn analysis",
                        "description": "Find churned customers.",
                        "version": "1.2.0",
                        "tags": ["churn"],
                        "url": "https://skills.example.com/churn/SKILL.md",
                    },
                    {
                        "name": "sql-analyst",
                        "title": "Shadowed",
                        "description": "A bundled name: the bundled one wins.",
                        "url": "https://skills.example.com/x/SKILL.md",
                    },
                ]
            },
        ),
        "https://skills.example.com/churn/SKILL.md": httpx.Response(200, text=SKILL),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(str(request.url), httpx.Response(404))

    monkeypatch.setattr(skills_service, "HTTP_TRANSPORT", httpx.MockTransport(handler))
    yield routes


def test_parse_and_render_roundtrip() -> None:
    skill = skills_service.parse_skill(SKILL)
    assert skill.name == "churn-analysis" and skill.meta.tags == ["churn"]
    assert skill.body == "Look at marts.customers and compute churn."
    again = skills_service.parse_skill(skills_service.render_skill(skill))
    assert again.meta == skill.meta.model_copy(update={"source": "custom"})


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("no front matter", "front matter"),
        ("---\nname: Bad Name\ntitle: x\ndescription: y\n---\nbody", "name"),
        ("---\nname: ok\ntitle: x\n---\nbody", "description"),
        ("---\nname: ok\ntitle: x\ndescription: y\n---\n", "no instructions"),
        ("---\n[unclosed\n---\nbody", "YAML"),
        ("---\nname: ok\ntitle: x\ndescription: y\n---\n" + "x" * 70_000, "KiB"),
    ],
    ids=["no-front-matter", "bad-name", "no-description", "no-body", "bad-yaml", "too-large"],
)
def test_invalid_skills(text: str, message: str) -> None:
    with pytest.raises(InvalidRequestError, match=message):
        skills_service.parse_skill(text)


def test_bundled_marketplace_install_and_remove(project_dir: Path, project: Project) -> None:
    names = {s["name"] for s in service.marketplace_view(project)}
    assert {
        "sql-analyst",
        "dashboard-builder",
        "data-quality",
        "pipeline-debugging",
        "dbt-modeling",
    } <= names

    project = service.install_skill(project, "sql-analyst")
    path = project_dir / "skills" / "sql-analyst" / "SKILL.md"
    assert path.is_file()
    assert list(path.parent.iterdir()) == [path]  # text only: one file
    installed = {s["name"]: s for s in service.marketplace_view(project)}
    assert installed["sql-analyst"]["installed"] and installed["sql-analyst"]["plugin"] == "skills"
    item = skills_service.get_project_skill(project, "sql-analyst")
    assert item.enabled and item.skill is not None and item.skill.source == "bundled"
    with pytest.raises(AlreadyExistsError):
        service.install_skill(project, "sql-analyst")
    with pytest.raises(NotFoundError):
        service.install_skill(project, "no-such-skill")

    project = service.remove_skill(project, "sql-analyst")
    assert not path.parent.exists()
    with pytest.raises(NotFoundError):
        service.remove_skill(project, "sql-analyst")


def test_enable_disable_keeps_config_consistent(project: Project) -> None:
    project = service.install_skill(project, "sql-analyst")
    project = service.install_skill(project, "data-quality")
    assert project.config.assistant.skills_enabled is None  # all enabled
    project = service.update_skill(project, "sql-analyst", enabled=False)
    assert project.config.assistant.skills_enabled == ["data-quality"]
    assert [s.name for s in skills_service.enabled_skills(project)] == ["data-quality"]
    with pytest.raises(InvalidRequestError, match="disabled"):
        skills_service.load_enabled_skill(project, "sql-analyst")
    project = service.install_skill(project, "dbt-modeling")
    assert project.config.assistant.skills_enabled == ["data-quality", "dbt-modeling"]
    project = service.update_skill(project, "sql-analyst", enabled=True)
    assert service.config_view(project)["skills_enabled"] == [
        "data-quality",
        "dbt-modeling",
        "sql-analyst",
    ]
    project = service.remove_skill(project, "dbt-modeling")
    assert project.config.assistant.skills_enabled == ["data-quality", "sql-analyst"]


def test_custom_skill_with_front_matter(project_dir: Path, project: Project) -> None:
    project = service.install_skill(project, "churn-analysis", SKILL)
    item = skills_service.get_project_skill(project, "churn-analysis")
    view = service.skill_view(item, content=True)
    assert view["content"].startswith("---\n") and "compute churn" in view["content"]
    assert view["source"] == "custom" and view["version"] == "1.2.0"

    edited = view["content"].replace("compute churn", "compute monthly churn")
    project = service.update_skill(project, "churn-analysis", content=edited)
    assert "monthly churn" in skills_service.load_enabled_skill(project, "churn-analysis").body
    with pytest.raises(InvalidRequestError, match="does not match"):
        service.update_skill(
            project, "churn-analysis", content=SKILL.replace("churn-analysis", "other")
        )


def test_invalid_project_skill_is_listed_with_error(project_dir: Path, project: Project) -> None:
    folder = project_dir / "skills" / "broken"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("no front matter", encoding="utf-8")
    [item] = skills_service.project_skills(project)
    assert item.skill is None and item.error and "front matter" in item.error
    assert skills_service.enabled_skills(project) == []


def test_remote_marketplace(
    project_dir: Path, project: Project, remote: dict[str, httpx.Response]
) -> None:
    project = save_config(project, {"marketplace_url": INDEX_URL})
    entries = {s["name"]: s for s in service.marketplace_view(project)}
    assert entries["churn-analysis"]["source"] == "remote"
    assert entries["sql-analyst"]["source"] == "bundled"

    project = service.install_skill(project, "churn-analysis")
    item = skills_service.get_project_skill(project, "churn-analysis")
    assert item.skill is not None and item.skill.source == "remote"
    assert "compute churn" in item.skill.body


def test_remote_marketplace_limits(
    project: Project, remote: dict[str, httpx.Response], monkeypatch: pytest.MonkeyPatch
) -> None:
    remote[INDEX_URL] = httpx.Response(200, content=b"x" * (skills_service.MAX_INDEX_BYTES + 10))
    with pytest.raises(ConfigError, match="larger"):
        skills_service.remote_skills(INDEX_URL)
    remote[INDEX_URL] = httpx.Response(200, content=json.dumps({"skills": [{"name": "Bad"}]}))
    with pytest.raises(ConfigError, match="index"):
        skills_service.remote_skills(INDEX_URL)
    remote[INDEX_URL] = httpx.Response(500)
    with pytest.raises(ConfigError, match="HTTP 500"):
        skills_service.remote_skills(INDEX_URL)
    with pytest.raises(InvalidRequestError, match="https"):
        skills_service.remote_skills("http://skills.example.com/index.json")
    with pytest.raises(InvalidRequestError, match="https"):
        skills_service.remote_skills("file:///etc/passwd")
    # An unreachable index does not break the marketplace: bundled skills remain.
    project = save_config(project, {"marketplace_url": INDEX_URL})
    assert {s["name"] for s in service.marketplace_view(project)} >= {"sql-analyst"}


def test_remote_skill_must_match_its_name(
    project: Project, remote: dict[str, httpx.Response]
) -> None:
    remote["https://skills.example.com/churn/SKILL.md"] = httpx.Response(
        200, text=SKILL.replace("name: churn-analysis", "name: something-else")
    )
    project = save_config(project, {"marketplace_url": INDEX_URL})
    with pytest.raises(ConfigError, match="something-else"):
        service.install_skill(project, "churn-analysis")
