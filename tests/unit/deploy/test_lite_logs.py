from __future__ import annotations

import pytest

from platybus.config import Project
from platybus.deploy.lite import log_path, tail_log
from platybus.errors import NotFoundError


def _write_log(project: Project, lines: list[str]) -> None:
    path = log_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def test_tail_log_last_lines(project: Project) -> None:
    _write_log(project, [f"line {i}" for i in range(10)])
    assert list(tail_log(project, lines=3)) == ["line 7", "line 8", "line 9"]
    assert list(tail_log(project, lines=0)) == []


def test_tail_log_follow_picks_up_new_lines(project: Project) -> None:
    _write_log(project, ["a"])
    polls = {"n": 0}

    def stop() -> bool:
        polls["n"] += 1
        if polls["n"] == 1:
            with log_path(project).open("a", encoding="utf-8") as handle:
                handle.write("b\n")
        return polls["n"] > 3

    lines = list(tail_log(project, lines=10, follow=True, poll=0.01, should_stop=stop))
    assert lines == ["a", "b"]


def test_tail_log_missing(project: Project) -> None:
    with pytest.raises(NotFoundError, match="no server log"):
        list(tail_log(project))
