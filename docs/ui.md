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
  project", "All projects"), links to the hub pages (Sandbox, Services, Marketplace), inside a
  project the **Ask assistant** toggle (Ctrl/Cmd+I), the API-token button when the server
  needs a token, and the light/dark switch.
- **Left navigation** inside a project, grouped by plane. On a phone it is a drawer behind the
  menu button.

| Address | Page |
|---|---|
| `/` | Projects: id, name, primary store, engine, status (with the error of a broken project), labels; search; delete (type the id to confirm) |
| `/new` | Create-project wizard |
| `/sandbox` | Local test containers: state, start/stop, endpoints, logs |
| `/services` | Read-only catalog: store types and capabilities, engines, connectors, dashboards, datasets, templates |
| `/marketplace?project=<id>` | Skills marketplace: search, tag filter, install into a project |
| `/p/<id>` | Overview: stores, sources, ingestion jobs with their last run, models and engine, recent runs, quick actions |
| `/p/<id>/sources` | Sources (connections): add from a connector form, test, browse objects, delete |
| `/p/<id>/ingestion` · `/ingestion/new` · `/ingestion/<name>/edit` | Ingestion jobs and their editor |
| `/p/<id>/models` · `/models/<schema>/<name>` | Models, engine switch, run selected models; one model's SQL (editable) and compiled SQL |
| `/p/<id>/pipelines` · `/runs` · `/runs/<run>` | Pipelines, run history, a run's steps and log |
| `/p/<id>/stores` | Stores: type, primary, status, capabilities, location; add, test, make primary, remove |
| `/p/<id>/catalog?store=<name>` | Schemas and tables of a store; columns, preview; snapshots when the store keeps them |
| `/p/<id>/sql` | SQL editor |
| `/p/<id>/dashboards` | Dashboards (native and web views) |
| `/p/<id>/assistant` · `/assistant/<conversation>` | Assistant: conversations and the chat |
| `/p/<id>/skills` | The project's assistant skills: enable, edit, remove, create |
| `/p/<id>/data` | Sample datasets with their load options |
| `/p/<id>/files?path=…` | The project's files in a Monaco editor |
| `/p/<id>/settings` · `/settings/plugins` · `/settings/assistant` | Name, description, labels; plugins; assistant provider and MCP server; danger zone |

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

## Assistant

The assistant answers questions about the project's data and operations with tools: it browses
the catalog, runs **read-only** SQL, reads run logs and the server log, lists pipelines and
dashboards, and — when the project allows it — creates or updates native dashboards.

- **Conversations** are listed on the left of `/p/<id>/assistant` (newest first): open one, rename
  it, or delete it (asks first). "New chat" starts an empty one; the first message creates the
  conversation, titled from that message, and puts its id in the address.
- **The thread** shows the reply as it streams. Text is Markdown; raw HTML in it is shown as
  text and images are not loaded. Each tool call is a collapsed line (tool name, a hint of its
  input, *running* / *ok* / *failed*) that opens to show the full input; its result follows:
  - `table` — a compact result grid with the row count ("First 50 of 1,204 rows" when cut),
    the SQL behind it and **Open in SQL editor** (prefills the editor, does not run);
  - `dashboard` — a card linking to the dashboard;
  - `log` — a monospace log viewer;
  - `json` — pretty-printed JSON.
- **Composer** — Enter sends, Shift+Enter starts a new line. While a reply streams, **Stop**
  aborts it; the server keeps what was produced so far. The thread follows new content unless
  you scrolled up to read; "Latest" jumps back down. An empty conversation offers starter
  prompts.
- **Not set up** — when the project has no usable provider (`configured: false`, or the server
  answers `assistant_not_configured`), the page says so and links to Settings → Assistant.

**Side panel.** Inside a project, **Ask assistant** in the top bar (or Ctrl/Cmd+I, also from
inside the SQL editor; Escape closes it) opens the same chat beside the current page, so you can
ask while looking at the catalog, a query or a dashboard. It keeps its conversation while you
move between pages of the project; a conversation picker, "New chat" and "Open full page" sit in
its header. On a phone it covers the page.

Replies stream over `fetch` (`POST …/conversations/<cid>/messages`, `text/event-stream`), not
`EventSource`, so the request can carry a body and be aborted.

### Settings → Assistant

`/p/<id>/settings/assistant`:

- **Provider** — cards for the providers that installed plugins offer
  (`GET /api/assistant/providers`), each saying whether it needs an API key. The **model** field
  suggests the provider's models and accepts any other id.
- **Provider settings** — a form generated from the provider's settings schema. API keys are
  write-only: a stored key shows as "stored — leave empty to keep" and is sent back as the masked
  placeholder (`********`), which keeps it; a typed key is sent once, saved to `.env`, and the
  field is emptied again. Keys are never written to browser storage.
- **Behaviour** — enable the assistant, allow dashboard writes (off: read-only), max steps (tool
  calls per reply), row limit (rows a SQL call returns), and an optional marketplace URL.
- **Test connection** checks the saved settings against the provider (save changes first).
- **Problems** the server finds (missing key, unknown model…) are listed on top.

### MCP server

The same page describes the project's MCP server, for clients such as Claude Desktop or Cursor:
the Streamable HTTP URL (`/mcp/<id>`), the stdio command (`platybus mcp --project <id>`), the
tools with a *read-only* or *writes* badge, and ready-to-paste client config snippets (a tab per
client, with Copy). MCP clients go through the same Host check and bearer token as the API.

## Skills

A skill is a folder `skills/<name>/SKILL.md` in the project: YAML front matter (`name`,
`title`, `description`, `version`, `tags`, optional `author`) and Markdown instructions for the
assistant. Skills are text only — nothing in them runs. The assistant sees the list of enabled
skills and loads one's instructions when a task needs it.

`/p/<id>/skills` lists the installed skills with their source and tags:

- the switch enables or disables a skill for the assistant;
- **Edit** opens `SKILL.md` in the Monaco editor (Markdown; Ctrl/Cmd+S saves);
- **Remove** deletes the skill folder (asks first);
- **New skill** asks for a name (lowercase letters, digits, hyphens) and starts from a template.

## Marketplace

`/marketplace` (top bar, next to Sandbox and Services) lists installable skills: the ones bundled
with installed plugins and, when a project sets a marketplace URL, those of that remote index.
Cards show the source (`bundled · <plugin>` or `remote`), version, tags and author. Search
matches name, title, description, tags and author; the tag chips narrow the list to one tag.

The **Project** select (also `?project=<id>`; the Skills page links here with its project) decides
which project the "Installed in …" badges refer to. **Install into project…** asks for the target
project and copies the skill into its `skills/` folder.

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
npm --prefix web ci
npm --prefix web run lint
npm --prefix web run typecheck
npm --prefix web test
npm --prefix web run build                      # bundle into src/platybus/server/static/
```

Start Vite in a separate terminal when working on the UI:

```bash
PLATYBUS_API=http://127.0.0.1:8765 npm --prefix web run dev  # proxies /api to a running server
```

The app runs on a data router (`createBrowserRouter`; the route table is `web/src/routes.tsx`),
so a page can hold navigation with `useBlocker`. Page tests render in a memory data router
(`renderApp` in `web/src/test/utils.tsx`).

The API types are generated from the server: `uv run platybus dev openapi --out
web/openapi.json && cd web && npm run gen:api`. Sandbox types are aliased from the generated
OpenAPI schema in `web/src/api/sandbox.ts`. Assistant and skills clients remain hand-written in
`web/src/api/assistant.ts` and `web/src/api/skills.ts`, although their REST routes are included
in OpenAPI. Only the actual `/mcp/{project_id}` protocol endpoint is not part of the OpenAPI
document. Streamed replies are parsed by `web/src/assistant/sse.ts`.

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
deleting it by typing its id, and the assistant streaming tool calls through a mocked
OpenAI-compatible provider to run SQL and save a dashboard. Traces and screenshots of failures
land in `web/test-results/`;
CI uploads them with the report.
