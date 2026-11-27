from __future__ import annotations

from dataclasses import replace

import pytest

from platybus.errors import ConfigError, NotFoundError
from platybus.sandbox import registry
from platybus.sandbox.base import SandboxInit
from platybus.sandbox.builtin import BUILTIN_SERVICES, POSTGRES_PORT, S3_PORT
from platybus.sandbox.registry import (
    CORE,
    dependency_closure,
    sandbox_services,
    validate_services,
)
from tests.unit.sandbox.conftest import DB, SOURCE, STORE, entries


def test_builtin_and_plugin_services_are_registered() -> None:
    services = {e.name: e for e in sandbox_services()}
    assert services["s3"].plugin == CORE and services["postgres"].plugin == CORE
    assert services["s3"].service.ports == {S3_PORT: 8333}
    assert services["postgres"].service.ports == {POSTGRES_PORT: 5432}
    # contributed by the clickhouse plugin (installed in the dev workspace)
    assert services["clickhouse"].plugin == "clickhouse"
    assert services["clickhouse"].service.ports == {18123: 8123}
    validate_services(list(services.values()))


def test_builtin_services_are_valid() -> None:
    validate_services(entries(*BUILTIN_SERVICES))


@pytest.mark.parametrize(
    ("services", "message"),
    [
        ((STORE, STORE), "defined twice"),
        ((STORE, replace(SOURCE, name="store-init")), "defined twice"),
        ((replace(SOURCE, name="Bad_Name"),), "invalid name"),
        ((DB,), "unknown service 'store'"),
        ((STORE, replace(SOURCE, ports={18001: 1})), "both publish host port 18001"),
        ((STORE, replace(SOURCE, volumes={"store-data": "/x"})), "volume 'store-data'"),
        ((replace(SOURCE, ports={70000: 1}),), "invalid port"),
        (
            (replace(STORE, depends_on=("db",)), DB),
            "depend on each other: store -> db -> store",
        ),
        ((replace(SOURCE, init=(SandboxInit("x_y", "img", ("true",)),)),), "invalid name"),
    ],
)
def test_validation_errors(services: tuple[object, ...], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        validate_services(entries(*services))  # type: ignore[arg-type]


def test_conflicting_plugin_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    clash = replace(SOURCE, name="other", ports={S3_PORT: 9})
    monkeypatch.setattr(
        registry,
        "_plugin_entries",
        lambda: [*entries(clash, plugin="bad"), *entries(SOURCE, plugin="good")],
    )
    names = {e.name: e.plugin for e in sandbox_services()}
    assert "other" not in names and names["source"] == "good"


def test_dependency_closure() -> None:
    all_entries = entries(STORE, DB, SOURCE)
    assert dependency_closure(all_entries, None) == ["store", "db", "source"]
    assert dependency_closure(all_entries, ["db"]) == ["store", "db"]
    assert dependency_closure(all_entries, ["source", "store"]) == ["store", "source"]
    with pytest.raises(NotFoundError, match="unknown sandbox service 'nope'"):
        dependency_closure(all_entries, ["nope"])
