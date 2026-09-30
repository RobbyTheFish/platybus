"""Full mode end to end: real image, docker compose, SeaweedFS and Postgres.

Builds ``docker/Dockerfile`` as ``platybus:test`` (set ``PLATYBUS_TEST_IMAGE`` to reuse an
existing image) and runs a stack on host port ``PLATYBUS_TEST_PORT`` (default 8803).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from platybus.cli import app
from platybus.config import load_project
from platybus.deploy import full
from platybus.deploy.state import check_health

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
PORT = int(os.environ.get("PLATYBUS_TEST_PORT", "8803"))
runner = CliRunner()


def _docker_ok() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    return subprocess.run([docker, "info"], capture_output=True, check=False).returncode == 0


@pytest.fixture(scope="module")
def image() -> str:
    if not _docker_ok():
        pytest.skip("Docker is not available")
    preset = os.environ.get("PLATYBUS_TEST_IMAGE")
    if preset:
        return preset
    tag = "platybus:test"
    subprocess.run(
        ["docker", "build", "-f", "docker/Dockerfile", "-t", tag, "."],
        cwd=REPO,
        check=True,
        timeout=1800,
    )
    return tag


@pytest.fixture
def stack_project(image: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "fullmode"
    result = runner.invoke(app, ["init", str(root), "--name", "fm_it"])
    assert result.exit_code == 0, result.output
    monkeypatch.chdir(root)
    try:
        yield root
    finally:
        down = runner.invoke(app, ["down", "--volumes"])
        assert down.exit_code == 0, down.output


def _sql(query: str) -> list[list[object]]:
    result = runner.invoke(app, ["sql", query, "--json"])
    assert result.exit_code == 0, result.output
    rows: list[list[object]] = json.loads(result.stdout)["rows"]
    return rows


def test_full_mode_end_to_end(stack_project: Path, image: str) -> None:
    started = time.monotonic()
    result = runner.invoke(app, ["up", "--image", image, "--port", str(PORT)])
    startup = time.monotonic() - started
    assert result.exit_code == 0, result.output
    assert startup < 120, f"full mode took {startup:.1f}s to become healthy"

    project = load_project(stack_project)
    assert full.env_path(project).is_file()
    compose_text = full.compose_path(project).read_text(encoding="utf-8")
    for secret in full.load_credentials(project).__dict__.values():
        assert secret not in compose_text

    health = check_health(f"http://127.0.0.1:{PORT}")
    assert health["mode"] == "full"
    assert health["catalog"] == "postgres"
    assert health["storage"] == "s3://platybus/"
    assert health["project"] == "fm_it"

    status = runner.invoke(app, ["status", "--json"])
    assert status.exit_code == 0, status.output
    data = json.loads(status.stdout)
    assert data["running"] is True
    assert data["mode"] == "full"
    by_name = {s["service"]: s for s in data["services"]}
    assert set(by_name) == {"platybus", "postgres", "seaweedfs", "seaweedfs-init"}
    # The Docker healthcheck of `platybus` may not have run yet (HTTP health already passed).
    assert by_name["platybus"]["state"] == "running"
    assert by_name["platybus"]["health"] in ("healthy", "starting")
    assert all(s["ok"] for name, s in by_name.items() if name != "platybus"), by_name

    # The CLI routes through the running server (server.json) into the container.
    _sql("create table raw.t as select 1 as a")
    assert _sql("select a from raw.t") == [[1]]
    parquet = _sql("select count(*) from glob('s3://platybus/lake/**/*.parquet')")
    assert parquet[0][0] >= 1  # type: ignore[operator]

    logs = runner.invoke(app, ["logs", "seaweedfs-init"])
    assert logs.exit_code == 0, logs.output
    assert "bucket platybus ready" in logs.stdout
    for secret in full.load_credentials(project).__dict__.values():
        assert secret not in logs.stdout

    # Restart keeps data and credentials (named volumes survive `down` without --volumes).
    stop = runner.invoke(app, ["down"])
    assert stop.exit_code == 0, stop.output
    again = runner.invoke(app, ["up", "--image", image, "--port", str(PORT)])
    assert again.exit_code == 0, again.output
    assert _sql("select a from raw.t") == [[1]]
