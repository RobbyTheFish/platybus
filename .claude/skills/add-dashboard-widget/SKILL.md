---
name: add-dashboard-widget
description: Add a new dashboard widget type (chart, KPI, table, map, etc.) to Platybus dashboards-as-code. Use when asked to support a new visualization in dashboards YAML or the UI.
---

# Add a dashboard widget type

A widget type exists in three places that must stay consistent:

1. **Spec** — `src/platybus/config/dashboards.py`: add a Pydantic model to the
   `Widget` discriminated union (`type: Literal["<name>"]`), with field docs. Regenerate
   JSON Schema: `uv run platybus dev schema`.
2. **Backend** — `src/platybus/dashboards/`: if the widget needs special query shaping
   (pivot, top-N, binning), implement it here, not in the frontend.
3. **Frontend** — `web/src/dashboards/widgets/<Name>Widget.tsx`, registered in
   `widgets/index.ts`. Use ECharts via the shared `<Chart>` wrapper; colors come from
   theme tokens (light + dark), never hard-coded hex values.

Then:

- Add the widget to `examples/jaffle-shop/dashboards/` so it is visible in the demo.
- Tests: spec validation (unit), a backend shaping test if applicable, a Vitest render test.
- Document the YAML fields in `docs/dashboards.md` with a minimal example.
