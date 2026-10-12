# AGENTS.md — guide for coding agents

Platybus is a compact data platform: S3 object store + DuckDB/DuckLake lakehouse
tables + declarative ETL + dashboards, deployed with one command (`platybus up`).

Read first: [docs/PLAN.md](docs/PLAN.md) (roadmap, RU), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
(module boundaries), [docs/adr/](docs/adr/) (decisions). Check which milestone is current
in PLAN.md §6 and do not build features from later milestones unless asked.

## Current state

MVP milestones M0–M6 are done: storage + DuckLake catalog, engine + HTTP API, URL
connectors, ETL (pipelines, models, checks, scheduler), web UI + dashboards (`web/`),
one-command Docker deployment. Connectors, transform engines and dashboard providers are
**plugins** in `plugins/platybus-*/` (ADR 0004, docs/plugins/README.md); the core never
imports them. Next is M7 (docs site, benchmark, release) — PLAN.md §6.
Build the UI before packaging: `cd web && npm ci && npm run build` (output in
`src/platybus/server/static/`, gitignored, shipped in the wheel).
Track progress by ticking `[x]` items in PLAN.md §6 in the same commit that completes them.

## Prerequisites

- Python 3.12+ via `uv` (uv manages the interpreter; don't rely on system Python).
- Node.js ≥ 20.18 for `web/` (Vite 6; the Docker image builds with Node 22) — needed for UI work.
- Docker (daemon running) — only for `pytest -m integration` and `platybus up` full mode.

## Planned contracts

Skills and docs refer to these names; when you create them, use exactly these names
(or update every reference in the same change):

| Name | Where | Milestone |
|---|---|---|
| `PlatybusError` and subclasses | `src/platybus/errors.py` | M0 |
| `mask()` for secrets | `src/platybus/config/secrets.py` | M0 |
| `platybus dev schema` (JSON Schema export) | `src/platybus/cli/dev.py` | M0 |
| `platybus dev openapi` | `src/platybus/cli/dev.py` | M2 |
| `ParsedUrl`, `ConnectorDependencyError`, registry | `src/platybus/connectors/` | M3 |
| `examples/jaffle-shop`, `platybus init --example` | `examples/`, `cli/init.py` | M4 |
| `docs/cli.md`, `docs/connectors/*.md`, `docs/dashboards.md` | `docs/` | when the feature lands |

## Stack

Python 3.12+, uv, Typer, Pydantic v2, DuckDB (+ducklake), Jinja2, sqlglot, FastAPI,
APScheduler; UI: React + Vite + TypeScript + ECharts in `web/`. Infra: SeaweedFS, Postgres.

## Commands

```bash
uv sync --all-packages --all-extras  # install core + every plugin in plugins/
uv run ruff check . && uv run ruff format --check .
uv run mypy src plugins/*/src
uv run pytest -m "not integration"   # fast unit tests, no Docker
uv run pytest -m integration         # needs Docker (testcontainers)
uv run platybus up --lite            # run the platform locally
cd web && npm ci && npm run dev      # UI dev server (proxies /api to :8765)
cd web && npm run lint && npm run typecheck && npm test
```

## Layout

- `src/platybus/<module>/` — core; see module table in ARCHITECTURE.md; respect dependency direction.
- `plugins/platybus-<name>/` — one uv workspace package per plugin (`src/platybus_<name>/`,
  own `tests/` without `__init__.py`, entry point in group `platybus.plugins`).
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
  Core tests pin `PLATYBUS_TRANSFORM=sql` (tests/conftest.py); dbt has its own suite.
  `TestClient` needs `base_url="http://127.0.0.1"` (the token-less API rejects other hosts).
- New connector / engine / dashboard provider = a new plugin package, not core code.
- Commits: Conventional Commits (`feat(etl): ...`, `fix(connectors): ...`).
- Architecture-changing decisions get an ADR (`docs/adr/NNNN-*.md`, use the template).

## Definition of done

1. ruff, mypy, unit tests green; integration tests green if the area has them.
2. Docs updated (user docs / README / templates) when behaviour or config changes.
3. PLAN.md milestone checkbox or notes updated if a milestone item is completed.
