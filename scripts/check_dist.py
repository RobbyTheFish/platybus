"""Check release artifacts in ``dist/`` before they are published.

    uv build --all-packages && uv run python scripts/check_dist.py [--version 0.1.0]

Fails unless every workspace package (the core and each ``plugins/*``) has a wheel and an
sdist with the expected version, and the core wheel contains the built web UI. Without
``--version`` the version in ``src/platybus/__init__.py`` is expected.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_ENTRY = "platybus/server/static/index.html"


def core_version() -> str:
    text = (ROOT / "src" / "platybus" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    if not match:
        raise SystemExit("no __version__ in src/platybus/__init__.py")
    return match.group(1)


def package_names() -> list[str]:
    names = ["platybus"]
    for pyproject in sorted((ROOT / "plugins").glob("*/pyproject.toml")):
        names.append(tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["name"])
    return names


def check(dist: Path, version: str) -> list[str]:
    errors: list[str] = []
    for name in package_names():
        stem = f"{name.replace('-', '_')}-{version}"
        wheel = dist / f"{stem}-py3-none-any.whl"
        sdist = dist / f"{stem}.tar.gz"
        for artifact in (wheel, sdist):
            if not artifact.is_file():
                errors.append(f"missing {artifact.name}")
        if name == "platybus" and wheel.is_file():
            with zipfile.ZipFile(wheel) as zf:
                if UI_ENTRY not in zf.namelist():
                    errors.append(f"{wheel.name} has no web UI ({UI_ENTRY}); build web/ first")
    expected = {f"{n.replace('-', '_')}-{version}" for n in package_names()}
    for artifact in sorted(dist.iterdir()):
        if artifact.name.startswith("."):  # uv writes dist/.gitignore
            continue
        stem = artifact.name.removesuffix(".tar.gz").removesuffix("-py3-none-any.whl")
        if stem not in expected:
            errors.append(f"unexpected artifact {artifact.name} (version or name mismatch)")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--version", help="expected version (a leading 'v' is ignored)")
    args = parser.parse_args(argv)
    version = (args.version or core_version()).removeprefix("v")
    errors = check(args.dist, version)
    for error in errors:
        sys.stderr.write(f"error: {error}\n")
    if not errors:
        sys.stdout.write(f"dist/ OK: {len(package_names())} packages at {version}\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
