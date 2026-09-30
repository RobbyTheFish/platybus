# AGENTS.md — guide for coding agents

Platybus is a compact data platform: S3 object store + DuckDB/DuckLake lakehouse
tables + declarative ETL + dashboards, deployed with one command (`platybus up`).

Read first: [docs/PLAN.md](docs/PLAN.md) (roadmap, RU), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
(module boundaries), [docs/adr/](docs/adr/) (decisions). Check which milestone is current
in PLAN.md §6 and do not build features from later milestones unless asked.

## Stack

Python 3.12+, uv, Typer, Pydantic v2, DuckDB (+ducklake), Jinja2, sqlglot, FastAPI,
APScheduler; UI: React + Vite + TypeScript + ECharts in `web/`. Infra: SeaweedFS, Postgres.

## Commands

```bash
uv sync --all-extras                 # install deps
uv run ruff check . && uv run ruff format --check .
uv run mypy src
uv run pytest -m "not integration"   # fast unit tests, no Docker
uv run pytest -m integration         # needs Docker (testcontainers)
uv run platybus up --lite            # run the platform locally
cd web && npm ci && npm run dev      # UI dev server (proxies /api to :8765)
cd web && npm run lint && npm run typecheck && npm test
```

## Layout

- `src/platybus/<module>/` — see module table in ARCHITECTURE.md; respect dependency direction.
- `tests/unit`, `tests/integration`, `tests/e2e` mirror `src/platybus`.
- `src/platybus/templates/` — files copied by `platybus init`; keep them runnable.
- `examples/` — demo projects; must work with `platybus up --lite`.

## Conventions

- `cli/` and `server/` are thin adapters; logic lives in service modules.
- All DuckDB access goes through `engine`; never open ad-hoc connections elsewhere.
- Public config is Pydantic models in `config/`; changing them = update JSON Schema,
  templates and docs in the same change.
- Type hints everywhere, mypy strict. No `print` — use `structlog` or Rich (CLI only).
- Paths via `pathlib`; code must work on Windows, macOS, Linux.
- Secrets: only from env/`${ENV}`; mask with `platybus.config.secrets.mask()` before logging
  or returning over API. Never commit `.env`, credentials, or real connection URLs.
- SQL identifiers from user input must be quoted via the engine helper, never f-string-injected.
- Tests: every bug fix gets a regression test; new connectors get integration tests.
- Commits: Conventional Commits (`feat(etl): ...`, `fix(connectors): ...`).
- Architecture-changing decisions get an ADR (`docs/adr/NNNN-*.md`, use the template).

## Definition of done

1. ruff, mypy, unit tests green; integration tests green if the area has them.
2. Docs updated (user docs / README / templates) when behaviour or config changes.
3. PLAN.md milestone checkbox or notes updated if a milestone item is completed.
