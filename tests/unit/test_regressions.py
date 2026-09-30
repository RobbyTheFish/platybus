"""Regression tests for infrastructure fixes found while building M4."""

from __future__ import annotations

import io
import sqlite3
import sys

import pytest

from platybus.catalog.ducklake import sqlite_url_to_path
from platybus.config import Project
from platybus.config.runtime import resolve_runtime
from platybus.engine import Engine
from platybus.log import configure_logging, get_logger


def test_logging_survives_closed_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    first = io.StringIO()
    monkeypatch.setattr(sys, "stderr", first)
    configure_logging("WARNING")
    first.close()  # e.g. a CliRunner capture that has finished
    second = io.StringIO()
    monkeypatch.setattr(sys, "stderr", second)
    get_logger("test").warning("still works")
    assert "still works" in second.getvalue()


def test_lite_catalog_uses_wal(project: Project, engine: Engine) -> None:
    path = sqlite_url_to_path(resolve_runtime(project).catalog_url)
    con = sqlite3.connect(path)
    try:
        assert con.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        con.close()
