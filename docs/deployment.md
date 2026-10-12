# Deployment

Platybus runs in two modes with the same API and UI:

| | lite | full |
|---|---|---|
| Command | `platybus up --lite` | `platybus up` |
| Needs | Python only | Docker with the compose plugin (Docker Desktop on Windows/macOS) |
| Object store | local dir `.platybus/data` | SeaweedFS container (S3 API), bucket `platybus` |
| Catalog DB | SQLite `.platybus/catalog.sqlite` | Postgres 16 container |
| Processes | one (API + scheduler + UI) | `platybus` container + `seaweedfs` + `postgres` |
| Use | laptop, demos, tests, CI | single VM, "prod-like" |

## Full mode

```bash
platybus init my-lake && cd my-lake
platybus up                     # pulls images, starts the stack, waits for /api/health
platybus status                 # services table
platybus logs platybus -f       # follow the server logs
platybus down                   # stop (data is kept)
```

With pre-pulled images the stack is healthy in about 15–30 s. The first `up` also pulls
the images (~200 MB compressed for Platybus, plus SeaweedFS and Postgres).

### What runs where

`platybus up` renders `.platybus/compose.yml` (rewritten on every `up`, don't edit it) and
runs `docker compose -p platybus-<project> up -d`. The compose project name comes from
the project name, so several projects can run side by side (on different ports).

| Service | Image | Role | Host port |
|---|---|---|---|
| `platybus` | `ghcr.io/yaroslav-ozerov/platybus:<version>` | API, scheduler, web UI | `127.0.0.1:8765` → 8765 |
| `seaweedfs` | `chrislusf/seaweedfs` (pinned) | S3 API on `seaweedfs:8333` | not published |
| `seaweedfs-init` | same | one-shot: creates the `platybus` bucket, then exits | — |
| `postgres` | `postgres:16-alpine` | DuckLake catalog (db/user `platybus`) | not published |

- The project directory is mounted into the `platybus` container at `/project`, so models,
  pipelines and dashboards you edit on the host are what the server sees.
- Lake data is Parquet under `s3://platybus/lake/`; the catalog is in Postgres.
- The host CLI talks to the server over HTTP (`.platybus/server.json`), e.g.
  `platybus sql "select ..."` runs inside the container. See
  [ADR 0003](adr/0003-cli-routes-through-running-server.md).
- Bind address and port come from `server.host` / `server.port` in `platybus.yml`, or
  `platybus up --host 0.0.0.0 --port 9000`. Set `server.token` before exposing it:
  without a token the API only answers requests whose `Host` is `localhost` / `127.0.0.1`
  (or is listed in `server.allowed_hosts`) and replies `421 untrusted_host` otherwise.
  This blocks DNS-rebinding attacks against a local, unauthenticated API.

### Volumes

| Volume | Contents |
|---|---|
| `platybus-<project>_seaweedfs-data` | object store (lake Parquet files, staging, exports) |
| `platybus-<project>_postgres-data` | DuckLake catalog |

`platybus down` keeps both. **`platybus down --volumes` deletes them — all tables and their
history are gone for good.**

### Credentials

On the first `up`, random credentials (S3 access key/secret, Postgres password) are
generated into `.platybus/full.env` and reused afterwards. They are passed to compose with
`--env-file`; `compose.yml` only contains `${PLATYBUS_*}` references and nothing is
printed or logged (`platybus logs` also redacts them).

- `.platybus/` is in the project's `.gitignore`; never commit `full.env`.
- Keep `full.env` as long as the volumes exist: Postgres applies its password only when the
  data volume is first created. If you lose the file, run `platybus down --volumes` and
  start over (or restore the old values).
- SeaweedFS accepts only these credentials (anonymous S3 access is denied).

The project's `.env` (if present) is passed to the `platybus` container too, so
`${ENV}` references in `connections.yml` / `platybus.yml` resolve there as well.

### External S3 or Postgres

Set the URLs in `platybus.yml` and the corresponding built-in service is not started:

```yaml
storage:
  url: s3://my-bucket/lake?endpoint=https://s3.example.com&region=eu-1&key_id=${S3_KEY}&secret=${S3_SECRET}
catalog:
  url: postgres://lake:${CATALOG_PASSWORD}@db.example.com:5432/lake
```

Put the referenced variables in `.env`. The URLs are resolved **inside the container**:
`localhost` there is the container itself — use a real host name, or
`host.docker.internal` for services on the Docker host (Docker Desktop).

### Images

- `platybus up --image registry/platybus:tag` or `PLATYBUS_IMAGE=...` picks the image.
  The default is the GHCR image matching the installed version (`:main` for dev builds).
- From a source checkout, `platybus up --build` builds `docker/Dockerfile` locally.
- Build by hand: `docker build -f docker/Dockerfile -t platybus:dev .` (the web UI is
  built in the image when `web/` exists; otherwise the image serves only the API).

### Upgrading

```bash
uv tool upgrade platybus
platybus up          # re-renders compose.yml with the new image tag and recreates the container
```

Data volumes and `full.env` are reused. Check release notes for catalog migrations before
upgrading across DuckDB/DuckLake versions (DuckDB is pinned to a minor line, ADR 0001).

### Troubleshooting

- `Docker is not installed` / `daemon is not running` — install or start Docker, or use
  `platybus up --lite`.
- `did not become healthy` — `platybus status` and `platybus logs platybus`.
- Port in use — `platybus up --port 8800`.
