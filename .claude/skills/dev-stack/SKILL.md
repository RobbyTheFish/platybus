---
name: dev-stack
description: Run Platybus locally to verify a change end-to-end — lite mode (no Docker) or full mode (docker compose), load the demo project, and check API/UI. Use when asked to run, start, demo or smoke-test the platform.
---

# Run the dev stack

## Lite mode (default for verification)

```bash
uv sync --all-extras
uv run platybus init .tmp/demo --example jaffle-shop --force
cd .tmp/demo
uv run platybus up --lite --port 8765        # run in background
uv run platybus run jaffle                   # load demo data + build models
curl -s localhost:8765/api/health
curl -s -X POST localhost:8765/api/sql -H 'content-type: application/json' \
     -d '{"sql":"select count(*) from marts.orders"}'
```

For UI work also run `cd web && npm run dev` (Vite on :5173, proxies `/api` to :8765)
and open it in the browser pane. Check both light and dark theme.

## Full mode (only when touching deploy/, storage S3 paths or Postgres catalog)

```bash
cd .tmp/demo && uv run platybus up           # docker compose: seaweedfs, postgres, platybus
uv run platybus status
uv run platybus logs platybus --tail 100
uv run platybus down --volumes               # clean up when done
```

## Notes

- `.tmp/` is gitignored; never run demos in the repo root.
- If port 8765 is busy, pass `--port`. On Windows use PowerShell equivalents of `curl -d`
  (`Invoke-RestMethod`) or Git Bash.
- Always stop background servers when finished.
