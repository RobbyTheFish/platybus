"""Platybus plugin: skills for the project assistant, offered in the skills marketplace.

Each skill is a folder in ``skills/`` with one ``SKILL.md`` (YAML front matter + Markdown
instructions). Skills are text only; installing one copies the file into the project.
"""

from platybus.plugins import Plugin

SKILLS = ("sql-analyst", "dashboard-builder", "data-quality", "pipeline-debugging", "dbt-modeling")

plugin = Plugin(
    name="skills",
    kind="assistant",
    title="Assistant skills",
    description="Bundled assistant skills: SQL analysis, dashboard building, data quality, "
    "pipeline debugging and dbt modeling.",
    skills=("platybus_skills", "skills"),
)

__all__ = ["SKILLS", "plugin"]
