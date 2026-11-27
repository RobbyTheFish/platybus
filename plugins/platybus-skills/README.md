# platybus-skills

Skills for the Platybus project assistant, offered in the skills marketplace:

| Skill | What it teaches the assistant |
|---|---|
| `sql-analyst` | Explore the catalog and answer questions with careful, read-only DuckDB SQL |
| `dashboard-builder` | Design native YAML dashboards and save them to `dashboards/` |
| `data-quality` | Profile tables, find nulls, duplicates, orphans and stale data |
| `pipeline-debugging` | Diagnose failed pipeline runs from run steps, logs and the server log |
| `dbt-modeling` | Plan staging/marts models and tests for the dbt (or `sql`) transform engine |

A skill is a folder with a `SKILL.md` file (YAML front matter + Markdown instructions).
Skills are text only: they never contain executable code. Install one into a project with
`platybus skills install sql-analyst` or from the UI.

A plugin for [Platybus](https://github.com/RobbyTheFish/platybus). Documentation:
<https://robbythefish.github.io/platybus/skills/>.

License: MIT.
