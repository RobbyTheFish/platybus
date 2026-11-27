# The web UI

The UI is a console for the [hub](hub.md): a list of projects, a wizard to create one, and
inside each project the services of its three planes — ingestion, transform, store. Every
choice it offers comes from what is installed (`GET /api/services`); everything it changes is
written as code into the project directory, so the UI and the files stay interchangeable.

`platybus up` serves it at <http://localhost:8765>. With `platybus up --lite` inside a project
directory the server runs that one project directly (*single mode*): `/` opens the project,
and there is no project picker, no "Create project" and no deletion.

## Layout

- **Top bar** — the project picker (searchable by id, name, store type and labels; "New
  project", "All projects"), links to the hub pages, the API-token button when the server
  needs a token, and the light/dark switch.
- **Left navigation** inside a project, grouped by plane. On a phone it is a drawer behind the
  menu button.

| Address | Page |
|---|---|
| `/` | Projects: id, name, primary store, engine, status (with the error of a broken project), labels; search; delete (type the id to confirm) |
| `/new` | Create-project wizard |
| `/sandbox` | Local test containers: state, start/stop, endpoints, logs |
| `/services` | Read-only catalog: store types and capabilities, engines, connectors, dashboards, datasets, templates |
| `/p/<id>` | Overview: stores, sources, ingestion jobs with their last run, models and engine, recent runs, quick actions |
| `/p/<id>/sources` | Sources (connections): add from a connector form, test, browse objects, delete |
| `/p/<id>/ingestion` · `/ingestion/new` · `/ingestion/<name>/edit` | Ingestion jobs and their editor |
| `/p/<id>/models` · `/models/<schema>/<name>` | Models, engine switch, run selected models; one model's SQL (editable) and compiled SQL |
| `/p/<id>/pipelines` · `/runs` · `/runs/<run>` | Pipelines, run history, a run's steps and log |
| `/p/<id>/stores` | Stores: type, primary, status, capabilities, location; add, test, make primary, remove |
| `/p/<id>/catalog?store=<name>` | Schemas and tables of a store; columns, preview; snapshots when the store keeps them |
| `/p/<id>/sql` | SQL editor |
| `/p/<id>/dashboards` | Dashboards (native and web views) |
| `/p/<id>/data` | Sample datasets with their load options |
| `/p/<id>/files?path=…` | The project's files in a Monaco editor |
| `/p/<id>/settings` · `/settings/plugins` | Name, description, labels; plugins; danger zone |

Every address is a deep link and survives a refresh. Old single-project addresses
(`/sql`, `/catalog`, `/connections`, `/plugins`, …) redirect to the hub's default project.

## Creating a project

1. **Basics** — name; the id is suggested from it (3–63 lowercase letters, digits, hyphens;
   permanent) and can be edited; description; labels; template (empty or demo pipeline).
2. **Store** — store types as cards grouped into *lakehouse* and *warehouse*, each with
   plain-language capability badges (snapshots and time travel, merge, views, table replace).
   A zero-configuration type is preselected. The settings form is generated from the type's
   schema; "Use sandbox" appears when the type ships a sandbox preset. The store name is its
   catalog name in SQL.
3. **Transform** — engines the store type cannot run are disabled, with the reason.
4. **Ingestion** — optional sources (connector forms, sandbox presets) and an optional sample
   dataset with its options.
5. **Review** — then **Create project**.

If the server rejects the request, the wizard goes back to the step the error belongs to and
shows the message there (field errors next to the field). Going back and forth — also with
the browser's back/forward buttons — keeps what was typed. The draft is also kept in the
tab's `sessionStorage`, so a reload restores it ("Start over" discards it); passwords and other
secret fields are never stored and have to be typed again. Creating the project or "Cancel"
clears the draft.
The result screen shows the store check, each source check (an unreachable source is a
warning: it is saved anyway), the sample load or its error, and the next steps.

## Ingestion jobs

An ingestion job is a pipeline with `extract` steps. The editor:

1. picks a **source**;
2. lists its objects (tables of a database, files of a folder or bucket) by prefix — tick them,
   or add a query, a path/glob or a table by name;
3. gives each selection a **target** (`raw.<table>` by default) and a **mode**: `full`
   (replace), `append`, `incremental` (needs a cursor column; a key makes it an upsert) or
   `merge` (needs key columns) — checked before saving, and server errors land on the load
   they are about;
4. sets a **schedule** (presets or a cron expression, UTC);
5. names the job and saves it with `PUT /api/projects/<id>/pipelines/<name>`, then offers
   **Run now**.

Editing reopens the job from its saved spec; parts the editor does not show (models, checks,
retries, connector options) are kept. "Edit YAML" opens the file itself.

## Files

The tree shows the editable project files; `?path=` opens one. Ctrl/Cmd+S saves. Problems the
server finds are listed above the editor. `platybus.yml`, `stores.yml` and `connections.yml`
are only saved when they stay valid — a rejected save keeps your text in the editor. With
unsaved changes, switching to another file asks first, and so does leaving the page — through
the navigation, a link, the browser's back/forward buttons — or closing the tab.

## Sandbox

When the server has the sandbox runner, the Sandbox page starts and stops the local
containers (the first start pulls images and can take minutes; the page polls until they run)
and shows their endpoints and logs. Store and connector forms offer "Use sandbox" where a
preset exists and say when the needed services are not running. Sandbox services use fixed,
publicly known credentials and listen on 127.0.0.1 only. A server without the runner says so.

## Behaviour notes

- Every request inside a project goes to `/api/projects/<id>/…`, and every cached response is
  keyed by the project id: switching projects never shows another project's data.
- A project whose stores or config cannot be opened shows the error on every page and still
  opens Files and Stores, where it can be fixed.
- Secrets typed into forms are sent once and never shown again.
- On 401 the UI asks for the API token (stored in the browser).

## Development

```bash
cd web && npm ci
PLATYBUS_API=http://127.0.0.1:8765 npm run dev   # Vite proxies /api to a running server
npm run lint && npm run typecheck && npm test
npm run build                                    # bundle into src/platybus/server/static/
```

The app runs on a data router (`createBrowserRouter`; the route table is `web/src/routes.tsx`),
so a page can hold navigation with `useBlocker`. Page tests render in a memory data router
(`renderApp` in `web/src/test/utils.tsx`).

The API types are generated from the server: `uv run platybus dev openapi --out
web/openapi.json && cd web && npm run gen:api`. The sandbox endpoints are typed by hand in
`web/src/api/sandbox.ts` until they are part of the OpenAPI document.

### End-to-end tests

Playwright specs in `web/e2e/` drive the production UI against a real hub in Chromium:

```bash
uv sync --all-packages --all-extras
cd web && npm ci
npx playwright install chromium     # once; on Linux CI: --with-deps chromium
npm run build                       # the hub serves src/platybus/server/static/
npm run e2e                         # HTML report in web/playwright-report/
```

The global setup creates a hub in a temporary directory (`platybus hub init`), starts it with
`platybus up -d --port 8820` and waits for `/api/hub`; the teardown runs `platybus down` and
removes the directory. Port 8820 must be free. Each spec creates its own project with a
unique id (through the wizard, or the API for its setup) and deletes it at the end, so specs
are independent. They cover: the create-project wizard (demo template, DuckLake, SQL engine,
the `jaffle_shop` sample; the draft surviving a reload), running the demo pipeline and its
success in Runs, the catalog and a SQL query, an ingestion job from a `file` source with a
local CSV, editing and saving a file (with the unsaved-changes guard), renaming a project and
deleting it by typing its id. Traces and screenshots of failures land in `web/test-results/`;
CI uploads them with the report.
