# Google Cloud Storage connector

Schemes: `gs://`, `gcs://` · strategy: *attach* (DuckDB `httpfs` + a GCS secret).

Uses GCS **HMAC keys** (Cloud Storage → Settings → Interoperability).

## URL

```
gs://BUCKET/PREFIX?key_id=${GCS_HMAC_KEY_ID}&secret=${GCS_HMAC_SECRET}
```

| Option | Description |
|---|---|
| `key_id`, `secret` | HMAC key pair (both or neither; neither = public buckets only). |
| `format` | Default file format: `csv`, `parquet` or `json`. |

The secret `platybus_conn_<name>` is scoped to `gs://BUCKET/PREFIX`.

## Example

```yaml
# connections.yml
events: gs://analytics-exports/events?key_id=${GCS_HMAC_KEY_ID}&secret=${GCS_HMAC_SECRET}
```

```bash
platybus sql "select count(*) from read_parquet('gs://analytics-exports/events/*.parquet')"
```

## Limitations

- Service-account JSON keys are not supported (DuckDB httpfs needs HMAC keys).
- Listing is capped at 10 000 keys.
