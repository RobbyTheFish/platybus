from __future__ import annotations

from pathlib import Path

import pytest

from platybus.config.env import build_environ, interpolate, interpolate_tree, read_dotenv
from platybus.errors import ConfigError


def test_interpolate_required_and_default() -> None:
    env = {"A": "1"}
    assert interpolate("x${A}y", env) == "x1y"
    assert interpolate("${B:-fallback}", env) == "fallback"
    assert interpolate("${B:-}", env) == ""


def test_interpolate_missing_raises() -> None:
    with pytest.raises(ConfigError, match=r"\$\{MISSING\} is not set"):
        interpolate("pw=${MISSING}", {})


def test_interpolate_escape() -> None:
    assert interpolate("$${A}", {"A": "1"}) == "${A}"


def test_interpolate_tree() -> None:
    data = {"a": ["${X}", 1, {"b": "${X}-2"}], "c": None}
    assert interpolate_tree(data, {"X": "v"}) == {"a": ["v", 1, {"b": "v-2"}], "c": None}


def test_read_dotenv(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        '# comment\nA=1\nexport B="two words"\nC=3 # trailing\n\n', encoding="utf-8"
    )
    assert read_dotenv(tmp_path / ".env") == {"A": "1", "B": "two words", "C": "3"}


def test_read_dotenv_invalid(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("not a pair\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\.env:1"):
        read_dotenv(tmp_path / ".env")


def test_real_env_wins_over_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("PLATYBUS_TEST_X=file\n", encoding="utf-8")
    monkeypatch.setenv("PLATYBUS_TEST_X", "env")
    assert build_environ(tmp_path)["PLATYBUS_TEST_X"] == "env"
