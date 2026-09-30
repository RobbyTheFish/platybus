# SQLite connector

Scheme: `sqlite://` · strategy: *attach* (DuckDB `sqlite` extension).

The database file is attached **read-only** under the connection name; tables are in
schema `main`: `<name>.main.<table>`.

## URL

SQLAlchemy convention (three slashes, then the path):

| URL | File |
|---|---|
| `sqlite:///data/legacy.sqlite` | `data/legacy.sqlite` relative to the **project root** |
| `sqlite:////srv/data/legacy.sqlite` | absolute POSIX path `/srv/data/legacy.sqlite` |
| `sqlite:///C:/data/legacy.sqlite` | absolute Windows path |

Relative paths in `connections.yml` are resolved against the project root (the directory
with `platybus.yml`), regardless of the directory the CLI is started from. Inline URLs
passed directly to a connector resolve against the current directory. No query options.

## Example

```yaml
# connections.yml
legacy: sqlite:///data/legacy.sqlite
```

```bash
platybus connect add legacy sqlite:///data/legacy.sqlite
platybus connect list
platybus sql "select * from legacy.main.orders limit 10"
```

## Reading in pipelines

- `table: orders` → `select * from "legacy"."main"."orders"`.
- `query:` is SQLite SQL executed by DuckDB against the attached file (unqualified table
  names are qualified with `<name>.main`), so column types are preserved.

## Limitations

- Read-only; the file must exist (it is never created).
- SQLite's dynamic typing: DuckDB infers column types from declared types.
