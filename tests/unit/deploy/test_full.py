from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from platybus.config import Project, load_project
from platybus.config.env import read_dotenv
from platybus.deploy import full
from platybus.deploy.state import read_state
from platybus.errors import DeployError, InvalidRequestError


def _render(project: Project, **kwargs: Any) -> dict[str, Any]:
    options: dict[str, Any] = {"host": "127.0.0.1", "port": 8765, "image": "platybus:test"}
    options.update(kwargs)
    data: dict[str, Any] = yaml.safe_load(full.render_compose(project, **options))
    return data


# --------------------------------------------------------------------------- naming
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("demo", "platybus-demo"),
        ("My_Lake", "platybus-my_lake"),
        ("sales-2026", "platybus-sales-2026"),
        ("__x__", "platybus-x"),
        ("___", "platybus-project"),
    ],
)
def test_compose_project_name(name: str, expected: str) -> None:
    assert full.compose_project_name(name) == expected


def test_port_mapping_ipv6() -> None:
    assert full.port_mapping("127.0.0.1", 8803) == "127.0.0.1:8803:8765"
    assert full.port_mapping("::", 9000) == "[::]:9000:8765"


# --------------------------------------------------------------------------- rendering
def test_render_compose_default_services(project: Project) -> None:
    data = _render(project, port=8803)
    assert data["name"] == "platybus-demo"
    assert set(data["services"]) == {"seaweedfs", "seaweedfs-init", "postgres", "platybus"}
    assert set(data["volumes"]) == {"seaweedfs-data", "postgres-data"}

    app = data["services"]["platybus"]
    assert app["image"] == "platybus:test"
    assert "build" not in app
    assert app["ports"] == ["127.0.0.1:8803:8765"]
    assert app["volumes"] == ["..:/project"]
    assert app["environment"]["PLATYBUS_MODE"] == "full"
    storage = app["environment"]["PLATYBUS_STORAGE_URL"]
    assert storage.startswith("s3://platybus/?endpoint=http://seaweedfs:8333")
    assert "url_style=path" in storage
    assert "${PLATYBUS_S3_SECRET" in storage
    catalog = app["environment"]["PLATYBUS_CATALOG_URL"]
    assert catalog.startswith("postgres://platybus:${PLATYBUS_PG_PASSWORD")
    assert catalog.endswith("@postgres:5432/platybus")
    assert app["depends_on"] == {
        "seaweedfs-init": {"condition": "service_completed_successfully"},
        "postgres": {"condition": "service_healthy"},
    }
    assert "env_file" not in app  # no project .env

    init = data["services"]["seaweedfs-init"]
    assert init["depends_on"] == {"seaweedfs": {"condition": "service_healthy"}}
    assert init["environment"]["BUCKET"] == "platybus"
    assert data["services"]["seaweedfs"]["image"] == full.SEAWEEDFS_IMAGE
    assert data["services"]["postgres"]["image"] == full.POSTGRES_IMAGE
    for svc in ("seaweedfs", "postgres", "platybus"):
        assert "healthcheck" in data["services"][svc]
    # Infra services are not published on the host.
    assert "ports" not in data["services"]["seaweedfs"]
    assert "ports" not in data["services"]["postgres"]


def test_render_compose_contains_no_secrets(project: Project) -> None:
    creds = full.load_credentials(project)
    text = full.render_compose(project, host="127.0.0.1", port=8765, image="img")
    for secret in (creds.s3_key_id, creds.s3_secret, creds.pg_password):
        assert secret not in text


def test_render_compose_env_file_and_build(project: Project, project_dir: Path) -> None:
    (project_dir / ".env").write_text("TOKEN=x\n", encoding="utf-8")
    data = _render(project, build_context=Path("/src/platybus"))
    app = data["services"]["platybus"]
    assert app["env_file"] == ["../.env"]
    assert app["build"] == {"context": "/src/platybus", "dockerfile": "docker/Dockerfile"}


def test_render_compose_external_storage_and_catalog(project_dir: Path) -> None:
    config = project_dir / "platybus.yml"
    text = config.read_text(encoding="utf-8")
    text = text.replace(
        "storage:\n  url:", "storage:\n  url: s3://ext/lake?endpoint=https://s3.example.com #"
    ).replace("catalog:\n  url:", "catalog:\n  url: postgres://u:${PGPW:-x}@db:5432/lake #")
    config.write_text(text, encoding="utf-8")
    project = load_project(project_dir)
    assert project.config.storage.url
    data = _render(project)
    assert set(data["services"]) == {"platybus"}
    assert "volumes" not in data
    app = data["services"]["platybus"]
    assert app["environment"] == {"PLATYBUS_MODE": "full"}
    assert "depends_on" not in app


# --------------------------------------------------------------------------- credentials
def test_credentials_generated_once_and_reused(project: Project) -> None:
    first = full.load_credentials(project)
    path = full.env_path(project)
    stored = read_dotenv(path)
    assert stored["PLATYBUS_S3_SECRET"] == first.s3_secret
    assert len(first.s3_key_id) == 20
    assert len(first.pg_password) >= 32
    assert "***" in repr(first)
    assert first.s3_secret not in repr(first)
    mtime = path.stat().st_mtime_ns
    second = full.load_credentials(project)
    assert second == first
    assert path.stat().st_mtime_ns == mtime  # not rewritten


def test_credentials_fill_missing_keys(project: Project) -> None:
    path = full.env_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("PLATYBUS_PG_PASSWORD=keepme\n", encoding="utf-8")
    creds = full.load_credentials(project)
    assert creds.pg_password == "keepme"
    assert read_dotenv(path)["PLATYBUS_S3_KEY_ID"] == creds.s3_key_id


# --------------------------------------------------------------------------- docker checks
def test_docker_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full.shutil, "which", lambda _: None)
    with pytest.raises(DeployError, match="Docker is not installed"):
        full.docker_executable()


def test_docker_daemon_not_running(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full.shutil, "which", lambda _: "/usr/bin/docker")

    def fake_run(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 1, "", "Cannot connect to the Docker daemon")

    monkeypatch.setattr(full.subprocess, "run", fake_run)
    with pytest.raises(DeployError, match="daemon is not running"):
        full.docker_executable()


def test_compose_command(project: Project) -> None:
    full.load_credentials(project)
    argv = full.compose_command(project, "docker", "ps")
    assert argv[:4] == ["docker", "compose", "-p", "platybus-demo"]
    assert argv[argv.index("-f") + 1] == str(full.compose_path(project))
    assert argv[argv.index("--env-file") + 1] == str(full.env_path(project))
    assert argv[-1] == "ps"


# --------------------------------------------------------------------------- status
PS_NDJSON = "\n".join(
    json.dumps(item)
    for item in [
        {
            "Service": "platybus",
            "State": "running",
            "Health": "healthy",
            "ExitCode": 0,
            "Publishers": [
                {"URL": "127.0.0.1", "TargetPort": 8765, "PublishedPort": 8803, "Protocol": "tcp"}
            ],
        },
        {
            "Service": "seaweedfs-init",
            "State": "exited",
            "Health": "",
            "ExitCode": 0,
            "Publishers": None,
        },
        {
            "Service": "postgres",
            "State": "running",
            "Health": "starting",
            "ExitCode": 0,
            "Publishers": [{"URL": "", "TargetPort": 5432, "PublishedPort": 0}],
        },
    ]
)


def test_parse_ps_ndjson() -> None:
    services = full.parse_ps_output(PS_NDJSON)
    assert [s.service for s in services] == ["platybus", "postgres", "seaweedfs-init"]
    app, pg, init = services
    assert app.ports == ["127.0.0.1:8803->8765"]
    assert app.ok and app.describe() == "running (healthy)"
    assert not pg.ok and pg.describe() == "running (starting)"
    assert pg.ports == []
    assert init.ok and init.describe() == "completed"
    assert init.to_dict()["ok"] is True


def test_parse_ps_json_array_and_failures() -> None:
    output = json.dumps(
        [{"Service": "seaweedfs-init", "State": "exited", "ExitCode": 1}, {"Name": "x"}]
    )
    services = full.parse_ps_output(output)
    assert services[0].describe() == "exited (1)"
    assert not services[0].ok
    assert services[1].service == "x"
    assert full.parse_ps_output("") == []


def test_services_status_not_deployed(project: Project) -> None:
    assert full.services_status(project) == []


# --------------------------------------------------------------------------- lifecycle
class FakeCompose:
    def __init__(self, returncode: int = 0) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.returncode = returncode

    def __call__(
        self, project: Project, docker: str, *args: str, **_: Any
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return subprocess.CompletedProcess(list(args), self.returncode, "", "")


@pytest.fixture
def fake_docker(monkeypatch: pytest.MonkeyPatch) -> FakeCompose:
    fake = FakeCompose()
    monkeypatch.setattr(full, "docker_executable", lambda: "docker")
    monkeypatch.setattr(full, "_run", fake)
    return fake


def test_up_renders_starts_and_records_state(
    project: Project, fake_docker: FakeCompose, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(full, "check_health", lambda url, **_: {"project": "demo", "mode": "full"})
    state = full.up(project, host="127.0.0.1", port=8803, image="platybus:test")
    assert state.mode == "full"
    assert state.url == "http://127.0.0.1:8803"
    assert fake_docker.calls == [("up", "--detach", "--remove-orphans")]
    assert full.compose_path(project).is_file()
    assert full.env_path(project).is_file()
    saved = read_state(project)
    assert saved is not None
    assert saved.mode == "full"
    assert saved.compose_file == str(full.compose_path(project))


def test_up_uses_image_env(
    project_dir: Path, fake_docker: FakeCompose, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PLATYBUS_IMAGE", "registry.local/platybus:9")
    project = load_project(project_dir)
    monkeypatch.setattr(full, "check_health", lambda url, **_: {"project": "demo", "mode": "full"})
    full.up(project, host="127.0.0.1", port=8803)
    text = full.compose_path(project).read_text(encoding="utf-8")
    assert "image: registry.local/platybus:9" in text
    assert full.resolve_image(project, "x:1") == "x:1"


def test_default_image_is_versioned() -> None:
    assert full.default_image("0.1.0") == "ghcr.io/yaroslav-ozerov/platybus:0.1.0"
    assert full.default_image("0.2.0.dev0") == "ghcr.io/yaroslav-ozerov/platybus:main"


def test_up_compose_failure(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full, "docker_executable", lambda: "docker")
    monkeypatch.setattr(full, "_run", FakeCompose(returncode=1))
    with pytest.raises(DeployError, match="docker compose up failed"):
        full.up(project, host="127.0.0.1", port=8803, image="img")
    assert read_state(project) is None


def test_up_port_taken_by_other_project(
    project: Project, fake_docker: FakeCompose, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(full, "check_health", lambda url, **_: {"project": "other", "mode": "lite"})
    with pytest.raises(DeployError, match="another process"):
        full.up(project, host="127.0.0.1", port=8803, image="img")


def test_up_build_requires_checkout(
    project: Project, fake_docker: FakeCompose, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(full, "source_checkout", lambda: None)
    with pytest.raises(DeployError, match="source checkout"):
        full.up(project, host="127.0.0.1", port=8803, build=True)


def test_up_build_from_checkout(
    project: Project, fake_docker: FakeCompose, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(full, "source_checkout", lambda: tmp_path)
    monkeypatch.setattr(full, "check_health", lambda url, **_: {"project": "demo", "mode": "full"})
    full.up(project, host="127.0.0.1", port=8803, build=True)
    assert fake_docker.calls == [("up", "--detach", "--remove-orphans", "--build")]
    data = yaml.safe_load(full.compose_path(project).read_text(encoding="utf-8"))
    assert data["services"]["platybus"]["build"]["context"] == tmp_path.as_posix()
    assert data["services"]["platybus"]["image"].endswith("-local")


def test_source_checkout_detected_in_repo() -> None:
    root = full.source_checkout()
    assert root is not None
    assert (root / "docker" / "Dockerfile").is_file()


def test_down_with_volumes(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(full, "docker_executable", lambda: "docker")
    monkeypatch.setattr(full, "_compose", lambda p, d, *args, **_: calls.append(args) or "")
    full.write_compose(project, "name: x\n")
    full.down(project, volumes=True)
    assert calls == [("down", "--remove-orphans", "--volumes")]


def test_down_not_deployed_is_noop(project: Project) -> None:
    full.down(project)  # no docker needed


def test_logs_not_deployed(project: Project) -> None:
    with pytest.raises(DeployError, match="not deployed"):
        list(full.logs(project))


def test_logs_unknown_service(project: Project) -> None:
    full.write_compose(project, "name: x\n")
    with pytest.raises(InvalidRequestError, match="unknown service"):
        list(full.logs(project, service="nope"))


def test_logs_redacts_credentials(project: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    creds = full.load_credentials(project)
    full.write_compose(project, "name: x\n")
    monkeypatch.setattr(full, "docker_executable", lambda: "docker")
    seen: dict[str, Any] = {}

    class FakePopen:
        def __init__(self, argv: list[str], **_: Any) -> None:
            seen["argv"] = argv
            self.stdout = iter([f"postgres-1 | pw={creds.pg_password}\n", "ok\n"])

        def poll(self) -> int:
            return 0

        def wait(self) -> int:
            return 0

    monkeypatch.setattr(full.subprocess, "Popen", FakePopen)
    lines = list(full.logs(project, service="postgres", tail=5, follow=True))
    assert creds.pg_password not in "\n".join(lines)
    assert lines[1] == "ok"
    assert seen["argv"][-4:] == ["--tail", "5", "--follow", "postgres"]
