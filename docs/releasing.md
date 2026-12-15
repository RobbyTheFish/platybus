# Releasing

The core package `platybus` and every `platybus-*` plugin are released together with one
version. Plugins depend on `platybus>=<that version>`.

## How a release happens

1. Commits on `main` follow [Conventional Commits](https://www.conventionalcommits.org/).
   [release-please](https://github.com/googleapis/release-please)
   (`.github/workflows/release-please.yml`) keeps a release PR open that bumps the version in
   `src/platybus/__init__.py` and every `plugins/*/pyproject.toml` (lines marked
   `x-release-please-version`) and adds the changes to `CHANGELOG.md`. Before 1.0 a `feat`
   bumps the minor version and a `fix` the patch version. Release Please does not update
   `uv.lock`: run `uv lock` in the release PR and include the result before merging, because
   the Docker build uses `uv sync --locked`.
2. Merging the release PR tags `vX.Y.Z`, creates the GitHub release and dispatches
   `.github/workflows/release.yml` on the tag.
3. `release.yml` builds the web UI, builds a wheel and an sdist of every package
   (`uv build --all-packages`), checks them with `scripts/check_dist.py` and `twine check`,
   builds and pushes the multi-arch image `ghcr.io/robbythefish/platybus:X.Y.Z` (and
   `:X.Y`, `:latest`) through `.github/workflows/docker.yml`, creates the GitHub release
   with the files attached and the notes taken from the version's section of
   `CHANGELOG.md`, and then (with `PYPI_PUBLISH=true`) uploads that release to PyPI through
   `.github/workflows/publish-pypi.yml`. With `PYPI_AUTH=token` this uploads package by
   package, skips what is already there and waits out PyPI's rate limit for new projects.
   The Trusted Publishing branch skips existing packages but has no repository-controlled
   per-package retry loop and cannot be called through the reusable release workflow; use a
   manual top-level `publish-pypi.yml` run for Trusted Publishing instead.

Pushing a `v*` tag by hand runs the same `release.yml` — this is how `v0.1.0` was released:

```bash
git tag -a v0.1.0 -m "Platybus 0.1.0" && git push origin v0.1.0
```

The GitHub release does not wait for PyPI or the image, so it is created even when those
steps are switched off or fail.

## Workflows

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml` | push to `main`, pull requests (not for docs-only changes) | ruff, mypy, web lint / types / unit tests, Python unit tests on Linux, macOS and Windows × Python 3.12 and 3.13, Playwright e2e |
| `integration.yml` | by hand | Docker integration tests (sandbox, Iceberg REST, full mode) |
| `docs.yml` | docs changes on `main`, pull requests | builds the site; deploys it when GitHub Pages uses the *GitHub Actions* source |
| `docker.yml` | push to `main`, Dockerfile-related pull requests, releases | multi-arch image `ghcr.io/robbythefish/platybus` (`:main`, `:sha-…`, versions) |
| `release-please.yml` | push to `main` with `RELEASE_PLEASE=true` | the release PR |
| `release.yml` | a pushed `v*` tag | packages, GitHub release, image, PyPI with `PYPI_PUBLISH=true` |
| `publish-pypi.yml` | from `release.yml`, or by hand | uploads a GitHub release to PyPI (safe to rerun) |

Dependabot (`.github/dependabot.yml`) opens one grouped pull request a month with action
updates.

## Check a release locally

```bash
cd web && npm ci && npm run build && cd ..   # the UI is bundled into the core wheel
uv build --all-packages
uv run python scripts/check_dist.py           # versions, all packages, UI in the wheel
uvx twine check --strict dist/*
```

## One-time setup

Steps that need settings outside the repository are switched on by repository variables
(Settings → Secrets and variables → Actions → Variables), so CI stays green until they are
configured:

| Variable | Turns on | Needs |
|---|---|---|
| `PYPI_PUBLISH=true` | publishing to PyPI in `release.yml` | `PYPI_AUTH=token` and the `PYPI_API_TOKEN` secret; use manual `publish-pypi.yml` for Trusted Publishing |
| `RELEASE_PLEASE=true` | the release PR in `release-please.yml` | Actions allowed to create pull requests |

### Publishing a release that is already out

`v0.1.0` was released before PyPI was set up. `.github/workflows/publish-pypi.yml` uploads
the files of an existing GitHub release: Actions → *Publish to PyPI* → *Run workflow* →
the tag. It checks the files against the tag's own tree and skips packages already on PyPI,
so it is safe to run again — also when the PyPI step of a release failed. API-token mode
also waits when PyPI rate-limits new projects; Trusted Publishing relies on the PyPA action's
single upload with `skip-existing` and has no repository-controlled 429 retry loop.

### PyPI with an API token (quickest)

1. On PyPI: Account settings → API tokens → *Add API token*, scope *Entire account* (the
   projects do not exist yet; after the first upload replace it with project-scoped tokens
   or Trusted Publishing).
2. On GitHub: Settings → Secrets and variables → Actions → *New repository secret*
   `PYPI_API_TOKEN` with the token, and the variables `PYPI_AUTH=token` and
   `PYPI_PUBLISH=true`. Without `PYPI_AUTH=token` the workflow selects Trusted Publishing;
   that mode must be run manually as explained below, not through `release.yml`.

What each setting needs:

- **PyPI Trusted Publishing**: for each package name (`platybus` and every
  `platybus-*` plugin) add a trusted publisher on PyPI — owner `RobbyTheFish`, repository
  `platybus`, workflow `publish-pypi.yml`, environment `pypi`. For names that do not exist yet
  use a *pending* publisher. PyPI does not support Trusted Publishers on reusable workflows,
  so run *Publish to PyPI* manually after `release.yml` has created the GitHub release; do
  not enable the reusable `release.yml` PyPI job for this mode. See
  [PyPI's reusable-workflow limitation](https://docs.pypi.org/trusted-publishers/troubleshooting/#reusable-workflows-on-github).
- **GitHub environment** `pypi` in the repository settings (optionally with required
  reviewers).
- **GitHub Pages**: Settings → Pages → Source: *GitHub Actions*. `docs.yml` checks this
  and deploys the site from then on (no variable needed); it is published at
  <https://robbythefish.github.io/platybus/>.
- **Actions permissions**: allow GitHub Actions to create pull requests (Settings →
  Actions → General), needed by release-please.
- The GHCR package is created on the first push; make it public in its package settings so
  `platybus up` can pull it without logging in.
