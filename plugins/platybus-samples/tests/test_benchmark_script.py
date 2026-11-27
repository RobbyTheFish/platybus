"""Smoke test of scripts/benchmark.py (TPC-H on DuckLake) at the smallest scale."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "benchmark.py"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("platybus_benchmark_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bench() -> ModuleType:
    return _load_script()


def test_benchmark_smoke(
    bench: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "result.json"
    code = bench.main(
        ["--scale", "0.01", "--runs", "1", "--workdir", str(tmp_path / "bench"), "--json", str(out)]
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["scale"] == 0.01
    assert data["rows_loaded"] == 86_805
    assert len(data["queries"]) == 22
    assert all(q["rows"] > 0 and len(q["seconds"]) == 1 for q in data["queries"])
    assert data["disk_bytes"] > 0
    assert data["load_seconds"] > 0 and data["query_total_seconds"] > 0
    machine = data["machine"]
    assert machine["cores_logical"] and machine["duckdb"] and machine["platybus"]
    report = capsys.readouterr().out
    assert "TPC-H scale factor 0.01" in report and "| Q22 |" in report


def test_benchmark_rejects_unknown_scale(bench: ModuleType) -> None:
    with pytest.raises(ValueError, match="scale must be one of"):
        bench.run_benchmark(0.5)


def test_peak_rss_is_reported(bench: ModuleType) -> None:
    peak = bench.peak_rss_bytes()
    assert peak is None or peak > 1_000_000
