# Skills

A skill is a reusable set of instructions for the [assistant](assistant.md): how to analyse
data with SQL, how to build a dashboard, how to debug a pipeline. Skills are **text only**
— a `SKILL.md` file, never executable code. The assistant sees the name and description of
every enabled skill and loads the full instructions with the `load_skill` tool when a task
matches (MCP clients get skills as prompts and `skill://<name>` resources).

## Format

`skills/<name>/SKILL.md` in the project:

```markdown
---
name: churn-analysis              # lower-case letters, digits, dashes; = folder name
title: Churn analysis
description: Find churned customers and explain why they left.   # shown to the model
version: 0.1.0
tags: [churn, customers]
author: Data team                 # optional
---

# Churn analysis

1. Customers are in marts.customers; orders in marts.orders ...
```

Limits: 64 KiB per file. Invalid files are listed with their error and are not offered to
the assistant.

## Marketplace

The marketplace lists:

- **bundled** skills of installed plugins — `platybus-skills` ships `sql-analyst`,
  `dashboard-builder`, `data-quality`, `pipeline-debugging` and `dbt-modeling`;
- **remote** skills from `assistant.marketplace_url`, a JSON index:

```json
{
  "skills": [
    {
      "name": "churn-analysis",
      "title": "Churn analysis",
      "description": "Find churned customers.",
      "version": "1.0.0",
      "tags": ["churn"],
      "author": "Data team",
      "url": "https://example.com/skills/churn-analysis/SKILL.md"
    }
  ]
}
```

Remote URLs must use HTTPS (plain HTTP only for localhost); the index is limited to 1 MiB
and 500 entries, a `SKILL.md` to 64 KiB, each fetch to 10 seconds, and redirects are not
followed. Everything is validated before it is written, and the installed skill's name must
match the index entry.

Installing copies the single `SKILL.md` into `skills/<name>/` — commit it with the
project, edit it freely.

## Managing skills

```bash
platybus skills                      # installed skills and whether they are enabled
platybus skills marketplace          # bundled + remote skills
platybus skills install sql-analyst
platybus skills disable sql-analyst  # keep the file, hide it from the assistant
platybus skills enable sql-analyst
platybus skills remove sql-analyst
```

`assistant.skills_enabled` in `platybus.yml` is the single source of truth for which
skills are enabled: unset means every installed skill and `[]` means none. Enabling a skill
while the setting is unset is a no-op. Disabling one writes the explicit list; subsequent
enable/disable operations (CLI, UI or API) update that list.

API: `GET /api/skills/marketplace?project={id}`, `GET|POST /api/projects/{id}/skills`
(`{name}` installs from the marketplace, `{name, content}` creates a custom skill from a
full `SKILL.md`), `GET|PATCH|DELETE /api/projects/{id}/skills/{name}` (`content` is the
whole `SKILL.md`; `PATCH {enabled}` toggles it).

## Writing skills for plugins

A plugin bundles skills with `Plugin.skills = ("my_package", "skills")`: a package resource
directory holding one folder per skill. See [plugins](plugins/README.md).
