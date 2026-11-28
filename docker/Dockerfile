# syntax=docker/dockerfile:1.7
# Platybus image for full mode (`platybus up`). Build from the repository root:
#   docker build -f docker/Dockerfile -t platybus:dev .
#
# Stages: web (Vite build of web/, optional) -> builder (uv, venv) -> runtime (slim).

ARG PYTHON_VERSION=3.12

# --------------------------------------------------------------------------- web UI
# The bundle is platform-independent: build it natively instead of under QEMU (Node and
# esbuild crash with SIGILL when emulated for arm64).
FROM --platform=$BUILDPLATFORM node:22-alpine AS web
WORKDIR /src
# `web*` may match nothing (the UI lives in a separate milestone); pyproject.toml always
# matches so COPY never fails. Without web/package.json the stage produces an empty
# static dir and the API serves no UI.
COPY pyproject.toml web* ./web/
RUN mkdir -p /src/src/platybus/server/static \
    && if [ -f web/package.json ]; then \
         cd web \
         && if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi \
         && npm run build; \
       else \
         echo "web/ not found: building the image without the web UI"; \
       fi

# --------------------------------------------------------------------------- builder
FROM ghcr.io/astral-sh/uv:0.12 AS uv
FROM python:${PYTHON_VERSION}-slim AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Which plugins the image carries: one extra of the `platybus` package (pyproject.toml),
# e.g. "all" (default) or "standard".
ARG PLATYBUS_EXTRA=all
# Dependencies first (cached until uv.lock or a plugin changes). Plugins are workspace
# members, so their pyproject files are needed to resolve the lock.
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY plugins ./plugins
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-workspace --package platybus --extra ${PLATYBUS_EXTRA}
COPY src ./src
# Bundled demo projects (`platybus init --example`), force-included into the wheel.
COPY examples ./examples
COPY --from=web /src/src/platybus/server/static ./src/platybus/server/static
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package platybus --extra ${PLATYBUS_EXTRA} \
    # Test suites and C headers are not needed at runtime (~tens of MB).
    && rm -rf /app/.venv/lib/python*/site-packages/pyarrow/tests \
              /app/.venv/lib/python*/site-packages/pyarrow/include

# --------------------------------------------------------------------------- runtime
FROM python:${PYTHON_VERSION}-slim AS runtime
LABEL org.opencontainers.image.title="platybus" \
      org.opencontainers.image.description="Compact data platform: S3 storage, lakehouse tables, ETL and dashboards" \
      org.opencontainers.image.source="https://github.com/RobbyTheFish/platybus" \
      org.opencontainers.image.licenses="MIT"
RUN groupadd --gid 1000 platybus \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin platybus \
    && mkdir /project && chown platybus:platybus /project
COPY --from=builder /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLATYBUS_LOG_FORMAT=json \
    PLATYBUS_LOG_LEVEL=INFO
USER platybus
WORKDIR /home/platybus
# DuckDB downloads extensions on first use; bake them into the runtime user's home so
# the container starts without network access to extensions.duckdb.org.
RUN python -c "import duckdb; duckdb.connect().execute('INSTALL ducklake; INSTALL postgres; INSTALL httpfs; INSTALL sqlite; INSTALL mysql')"
EXPOSE 8765
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=6 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)"]
ENTRYPOINT ["platybus", "server", "--project", "/project", "--mode", "full", "--no-state", "--host", "0.0.0.0", "--port", "8765"]
