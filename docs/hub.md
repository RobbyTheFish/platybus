# The hub: projects and their services

Platybus is a hub for data projects. One installation — one server, one UI — hosts many
*projects*; inside a project you switch on and configure three kinds of services:

| Plane | What it is | Provided by |
|---|---|---|
| **Store** | Where tables live: a lakehouse format or a warehouse | [store types](stores/README.md) |
| **Ingestion** | Sources (connections) and ingestion jobs that load them | [connector plugins](connectors/README.md), [pipelines](pipelines.md) |
| **Transform** | The engine that builds models | [dbt](plugins/dbt.md) or [SQL models](models.md) |

It works like a cloud console: create a project, pick its services from a catalog of
what is installed, and everything you configure is written as code into the project
directory. Design notes: [ADR 0005](adr/0005-hub-projects-stores.md).

## Quick start

```bash
platybus hub init my-hub && cd my-hub
platybus up                       # the hub: http://127.0.0.1:8765 → "Create project"
```

Or from the command line:

```bash
platybus projects create shop --store ducklake --template demo
platybus -P shop run demo
platybus -P shop sql "select * from marts.sales_daily"
```

`--template demo` adds a small runnable pipeline; the default `empty` template creates
only the skeleton. `--store` takes any installed store type (`platybus stores types`),
`--sandbox` points it at the local [sandbox](sandbox.md) containers, `--dataset` loads a
[sample dataset](datasets.md).

## Layout on disk

```
my-hub/
├── hub.yml                # hub settings: server host/port/token
├── projects/
│   └── shop/              # an ordinary project directory (see below)
└── .platybus/             # hub state: server.json, logs (gitignored)
```

```
projects/shop/
├── platybus.yml           # id (name), title, description, labels, engine, scheduler
├── stores.yml             # stores: where tables live          (UI: Store)
├── connections.yml        # sources, addressed by URL          (UI: Ingestion → Sources)
├── plugins.yml            # transform engine, dashboard providers (UI: Settings)
├── pipelines/*.yml        # ingestion jobs and transform runs
├── models/<schema>/*.sql  # models
├── dashboards/*.yml       # dashboards
├── seeds/*.csv
├── .env                   # secrets typed into the UI (gitignored)
└── .platybus/             # local data and state (gitignored)
```

A project directory is self-contained: `platybus up --lite` inside it serves that one
project without a hub, and projects kept elsewhere can be registered in `hub.yml`:

```yaml
# hub.yml
projects:
  legacy: ../old-lake      # id -> path
default_project: shop      # project behind the un-scoped /api/* shortcuts
```

## Project ids

An id is 3–63 characters: lowercase letters, digits and hyphens, starting with a letter
and not ending with a hyphen (the shape of a Google Cloud project id). It is the
directory name, the `name:` in `platybus.yml` and part of every API path, so it cannot
be changed afterwards. The display name (`title`), description and labels can.

## Creating a project

"Create project" (the UI wizard, `POST /api/projects`, or `platybus projects create`)
does the whole setup in one step:

1. creates the directory from a template;
2. writes the primary store to `stores.yml` — secrets go to `.env`;
3. records the transform engine (picking one the store type supports);
4. adds the sources you entered;
5. opens the project and checks the store and the sources;
6. loads a sample dataset, if you chose one.

If the store cannot be opened the project is not created at all. An unreachable source
or a failed sample load is reported, and the project is kept.

## API layout

| Path | Scope |
|---|---|
| `/api/health`, `/api/hub` | the server |
| `/api/projects`, `/api/projects/{id}` | projects: list, create, describe, update, delete |
| `/api/services` | the catalog: store types, transform engines, connectors, dashboards, datasets, templates |
| `/api/sandbox`, `/api/datasets` | local sandbox containers, sample datasets |
| `/api/projects/{id}/...` | everything inside a project: `sql`, `catalog`, `stores`, `connections`, `pipelines`, `runs`, `models`, `files`, `datasets/{name}:load`, `plugins`, `dashboards` |

The un-scoped paths (`/api/sql`, `/api/pipelines`, …) still work as shortcuts for the
default project — the only project, or `default_project` in `hub.yml`. They are handy
with a single project and are not part of the OpenAPI document (`/api/docs`).

## Working on a project from the CLI

Commands address a project by, in order: `--project/-P` (or `PLATYBUS_PROJECT`) — an id
of the hub you are in, or a project directory; the project containing the working
directory; the hub's default project.

```bash
platybus -P shop stores                      # from the hub directory
cd projects/shop && platybus run demo        # or from inside the project
```

When the hub server is running, project commands go through it, so that one process
owns the stores. If a server is recorded but does not answer, commands fail instead of
opening the stores themselves; `--local` overrides that.

## Deleting a project

Deleting removes the project directory: pipelines, models and local data
(`.platybus/`). Data in external stores — a Postgres warehouse, an Iceberg catalog, an
S3 bucket — is left untouched. The UI asks you to type the id; the CLI needs `--yes`;
the API needs `?purge=true`. Projects registered from outside the hub cannot be deleted
through the hub.

## Limits

- The hub server is one process on one machine; projects are opened on first use,
  except those with scheduled pipelines, which open at start-up.
- There are no users or roles yet: `server.token` protects the whole API, and without a
  token the API only answers on localhost ([deployment.md](deployment.md)).
- Full mode (`platybus up` with docker compose) deploys a single project; a hub runs as
  a local process next to the sandbox or your own infrastructure.
