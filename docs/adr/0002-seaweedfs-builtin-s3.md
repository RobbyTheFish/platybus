# 0002. SeaweedFS as the built-in S3 in full mode; local FS in lite mode

- Status: accepted
- Date: 2026-09-30

## Context

The platform must ship with an S3-compatible store that starts with one command,
while also allowing any external S3 to be plugged in by URL.

## Decision

- full mode: SeaweedFS (`weed server -s3`) container, Apache-2.0.
- lite mode: plain local directory, accessed through the same `ObjectStore` protocol.
- External stores: `s3://bucket/prefix?endpoint=...&region=...` URL in `platybus.yml`.

## Alternatives considered

- MinIO — AGPL; community edition moved to source-only/maintenance, no official builds.
- Garage — nice and light, but AGPL and fewer S3 features.
- Embedded mock S3 (moto) in lite mode — not a real store, confusing for users.

## Consequences

- + Permissive license, small image, real S3 API for DuckDB `httpfs`.
- − Lite mode does not expose an S3 endpoint to external tools (acceptable; documented).
