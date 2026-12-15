# Local files connector

Scheme: `file://` · strategy: *attach* (DuckDB reads local files directly).

CSV, Parquet and JSON files in a local directory (or a single file).

## URL

| URL | Location |
|---|---|
| `file://./exports` | `exports/` relative to the **project root** |
| `file:///srv/exports` | absolute POSIX directory |
| `file:///C:/data/exports` | absolute Windows directory |
| `file:///srv/exports?format=csv` | with a default format |

| Option | Description |
|---|---|
| `format` | Default format for reads: `csv`, `parquet` or `json`. |

Relative paths in `connections.yml` resolve against the project root; percent-encode
spaces (`file:///C:/My%20Data`).

## Example

```yaml
# connections.yml
drops: file://./drops
```

```bash
platybus connect add drops file://./drops
platybus connect test drops
```

In pipelines:

```yaml
from: drops
path: orders/*.csv
into: raw.orders
```

## Limitations

- In full mode (Docker) the path is resolved inside the container: mount the directory.
- Listing is capped at 10 000 files.
