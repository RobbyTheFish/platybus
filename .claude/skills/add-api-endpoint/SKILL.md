---
name: add-api-endpoint
description: Add or change a Platybus HTTP API endpoint (FastAPI) and keep the typed web client in sync. Use when the UI needs new data or an action, or when an API change is requested.
---

# Add an API endpoint

1. Router in `src/platybus/server/routers/<area>.py`, request/response models in
   `src/platybus/server/schemas/<area>.py` (Pydantic, explicit field types, no `dict[str, Any]`
   in public responses).
2. Handler stays thin: validate → call service → return schema. Long work (pipeline runs)
   returns `202` with a run id; clients poll `/api/runs/{id}`.
3. Paths: `/api/<plural-noun>` and `/api/<plural-noun>/{id}`; actions as
   `POST /api/<noun>/{id}:<verb>` (e.g. `/api/pipelines/orders:run`).
4. Errors: raise `PlatybusError` subclasses; the global handler maps them to
   `{"error": {"code", "message"}}` with proper status codes. Never leak secrets or stack traces.
5. Regenerate the TS client: `uv run platybus dev openapi > web/openapi.json && cd web && npm run gen:api`.
6. Tests: `tests/unit/server/test_<area>.py` with `httpx.AsyncClient`/`TestClient` on a lite
   fixture project; cover happy path, validation error (422) and not-found (404).
7. If the UI uses it, add a TanStack Query hook in `web/src/api/hooks/`.
