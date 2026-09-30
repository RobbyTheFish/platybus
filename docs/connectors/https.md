# HTTP(S) connector

Schemes: `https://`, `http://` · strategy: *attach* (DuckDB `httpfs`).

Reads CSV, Parquet or JSON files served over HTTP. Parquet is read with range requests.

## URL

The URL points to a file or to a base "directory":

```
https://example.com/data/fx_rates.csv
https://example.com/exports/?format=parquet
https://files.example.com/report.csv?sig=${REPORT_SIG}
```

| Option | Description |
|---|---|
| `format` | `csv`, `parquet` or `json` — consumed by Platybus when the extension does not tell. |

Every other query parameter stays part of the HTTP URL (e.g. signed URLs); parameters
named like secrets (`sig`, `token`, `key`, ...) are masked in output.

## Example

```yaml
# connections.yml
fx: https://example.com/data/fx_rates.csv
```

```bash
platybus connect test fx      # reads only the schema
platybus sql "select * from read_csv_auto('https://example.com/data/fx_rates.csv')"
```

Pipelines can also use inline URLs as the source without a `connections.yml` entry.

## Limitations

- No listing: `list_objects` returns the file name for file URLs and nothing for base URLs.
- `connect test` on a base URL only checks that httpfs is available.
