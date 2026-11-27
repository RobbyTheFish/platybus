"""TPC-H benchmark of a Platybus project on the default DuckLake store.

Creates a throwaway project, loads TPC-H through the ``tpch`` sample dataset
(``platybus-samples``), runs the 22 TPC-H queries against the lake and reports load time,
per-query and total time, peak memory (RSS) and disk size.

    uv run python scripts/benchmark.py                 # scale factor 1
    uv run python scripts/benchmark.py --scale 0.1     # a quick run
    uv run python scripts/benchmark.py --json out.json --markdown out.md

``psutil`` is used for memory and machine facts when installed
(``uv run --with psutil python scripts/benchmark.py``); otherwise the standard library
(``resource``) or the Windows API is used. See docs/benchmark.md for results.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCALES = (0.01, 0.1, 1.0)
QUERY_COUNT = 22


# --------------------------------------------------------------------------- machine facts
def peak_rss_bytes() -> int | None:
    """Peak resident set size of this process so far, in bytes (``None`` if unknown)."""
    try:
        import psutil  # type: ignore[import-untyped]

        info = psutil.Process().memory_info()
        peak = getattr(info, "peak_wset", None)  # Windows
        if peak:
            return int(peak)
    except ImportError:
        pass
    if sys.platform == "win32":
        return _windows_peak_rss()
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak) if sys.platform == "darwin" else int(peak) * 1024


def _windows_peak_rss() -> int | None:
    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    windll = ctypes.windll  # type: ignore[attr-defined,unused-ignore]
    windll.kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    windll.psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(Counters),
        ctypes.c_ulong,
    ]
    handle = windll.kernel32.GetCurrentProcess()
    if not windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return None
    return int(counters.PeakWorkingSetSize)


def total_memory_bytes() -> int | None:
    try:
        import psutil

        return int(psutil.virtual_memory().total)
    except ImportError:
        pass
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = Status()
        status.dwLength = ctypes.sizeof(Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined,unused-ignore]
            return int(status.ullTotalPhys)
        return None
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def cpu_model() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            )
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    elif sys.platform == "darwin":
        sysctl = shutil.which("sysctl")
        if sysctl:
            out = subprocess.run(  # noqa: S603 - fixed arguments
                [sysctl, "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                check=False,
            )
            if out.stdout.strip():
                return out.stdout.strip()
    else:
        cpuinfo = Path("/proc/cpuinfo")
        if cpuinfo.exists():
            for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def machine_info() -> dict[str, Any]:
    """CPU, memory and software versions; deliberately no host or user names."""
    import duckdb

    import platybus

    physical: int | None = None
    try:
        import psutil

        physical = psutil.cpu_count(logical=False)
    except ImportError:
        pass
    memory = total_memory_bytes()
    return {
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "arch": platform.machine(),
        "cpu": cpu_model(),
        "cores_physical": physical,
        "cores_logical": os.cpu_count(),
        "memory_gb": round(memory / 2**30, 1) if memory else None,
        "python": platform.python_version(),
        "duckdb": duckdb.__version__,
        "platybus": platybus.__version__,
    }


def dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# --------------------------------------------------------------------------- benchmark
@dataclass
class QueryTiming:
    query: int
    rows: int
    seconds: list[float]

    @property
    def median(self) -> float:
        return statistics.median(self.seconds)


@dataclass
class BenchmarkResult:
    scale: float
    runs: int
    machine: dict[str, Any]
    load_seconds: float
    rows_loaded: int
    tables: dict[str, int]
    queries: list[QueryTiming] = field(default_factory=list)
    query_total_seconds: float = 0.0
    first_run_total_seconds: float = 0.0
    peak_rss_load_bytes: int | None = None
    peak_rss_bytes: int | None = None
    disk_bytes: int = 0

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        for timing, entry in zip(self.queries, data["queries"], strict=True):
            entry["median"] = round(timing.median, 4)
        return data


@contextmanager
def throwaway_project(workdir: Path | None) -> Iterator[Path]:
    """A fresh project directory, removed afterwards unless ``workdir`` was given."""
    if workdir is not None:
        if workdir.exists():
            shutil.rmtree(workdir)
        yield workdir
        return
    tmp = Path(tempfile.mkdtemp(prefix="platybus-bench-"))
    try:
        yield tmp / "bench"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def tpch_queries(con: Any) -> list[tuple[int, str]]:
    from platybus.catalog import load_extension

    load_extension(con, "tpch")
    rows = con.execute("SELECT query_nr, query FROM tpch_queries() ORDER BY query_nr").fetchall()
    return [(int(nr), str(sql)) for nr, sql in rows]


def run_benchmark(
    scale: float = 1.0,
    *,
    runs: int = 3,
    workdir: Path | None = None,
    progress: Any = None,
) -> BenchmarkResult:
    """Load TPC-H at ``scale`` into a throwaway DuckLake project and time the 22 queries."""
    from platybus.config import load_project
    from platybus.datasets import load_dataset
    from platybus.engine import Engine
    from platybus.scaffold import create_project
    from platybus.sqlutil import quote_ident

    if scale not in SCALES:
        raise ValueError(f"scale must be one of {', '.join(f'{s:g}' for s in SCALES)}")
    if runs < 1:
        raise ValueError("runs must be at least 1")
    say = progress or (lambda _msg: None)
    os.environ.setdefault("PLATYBUS_TRANSFORM", "sql")  # no dbt needed to load and query
    with throwaway_project(workdir) as root:
        create_project(root, name="bench", template="empty", transform="sql")
        project = load_project(root)
        with Engine.open(project) as engine:
            say(f"loading TPC-H sf={scale:g} into store '{engine.primary.name}'")
            started = time.perf_counter()
            loaded = load_dataset(engine, project, "tpch", options={"scale": scale})
            load_seconds = time.perf_counter() - started
            result = BenchmarkResult(
                scale=scale,
                runs=runs,
                machine=machine_info(),
                load_seconds=round(load_seconds, 3),
                rows_loaded=sum(loaded.tables.values()),
                tables=dict(loaded.tables),
                peak_rss_load_bytes=peak_rss_bytes(),
            )
            say(f"loaded {result.rows_loaded:,} rows in {load_seconds:.1f}s")
            schema = f"{quote_ident(loaded.store)}.{quote_ident(loaded.schema)}"
            with engine.connection() as con:
                queries = tpch_queries(con)
                if len(queries) != QUERY_COUNT:
                    raise RuntimeError(f"expected {QUERY_COUNT} TPC-H queries, got {len(queries)}")
                con.execute(f"USE {schema}")
                timings = {nr: QueryTiming(nr, 0, []) for nr, _ in queries}
                for run in range(runs):
                    for nr, sql in queries:
                        t0 = time.perf_counter()
                        rows = con.execute(sql).fetchall()
                        elapsed = time.perf_counter() - t0
                        timings[nr].seconds.append(round(elapsed, 4))
                        timings[nr].rows = len(rows)
                    run_total = sum(t.seconds[run] for t in timings.values())
                    say(f"run {run + 1}/{runs}: 22 queries in {run_total:.2f}s")
            result.queries = list(timings.values())
            result.query_total_seconds = round(sum(t.median for t in result.queries), 3)
            result.first_run_total_seconds = round(sum(t.seconds[0] for t in result.queries), 3)
            result.peak_rss_bytes = peak_rss_bytes()
        result.disk_bytes = dir_size(root)
    return result


# --------------------------------------------------------------------------- reporting
def _mb(value: int | None) -> str:
    return "n/a" if value is None else f"{value / 2**20:,.0f} MB"


def to_markdown(result: BenchmarkResult) -> str:
    m = result.machine
    cores = f"{m['cores_logical']} logical"
    if m.get("cores_physical"):
        cores = f"{m['cores_physical']} physical / {cores}"
    lines = [
        f"### TPC-H scale factor {result.scale:g}",
        "",
        f"Machine: {m['cpu']} ({cores}), {m['memory_gb']} GB RAM, {m['os']}, {m['arch']}; "
        f"Python {m['python']}, DuckDB {m['duckdb']}, Platybus {m['platybus']}.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Rows loaded | {result.rows_loaded:,} |",
        f"| Load time (generate + write to DuckLake) | {result.load_seconds:.1f} s |",
        f"| 22 queries, total (median of {result.runs} runs) | "
        f"{result.query_total_seconds:.2f} s |",
        f"| 22 queries, first run | {result.first_run_total_seconds:.2f} s |",
        f"| Peak RSS after load | {_mb(result.peak_rss_load_bytes)} |",
        f"| Peak RSS overall | {_mb(result.peak_rss_bytes)} |",
        f"| Disk size of the project | {_mb(result.disk_bytes)} |",
        "",
        "| Query | Rows | Median, s | Runs, s |",
        "|---:|---:|---:|---|",
    ]
    for t in result.queries:
        runs = ", ".join(f"{s:.3f}" for s in t.seconds)
        lines.append(f"| Q{t.query:02d} | {t.rows} | {t.median:.3f} | {runs} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument(
        "--scale", type=float, default=1.0, help="TPC-H scale factor: 0.01, 0.1 or 1"
    )
    parser.add_argument("--runs", type=int, default=3, help="query runs (median is reported)")
    parser.add_argument(
        "--workdir", type=Path, help="keep the project here (deleted and recreated first)"
    )
    parser.add_argument("--json", type=Path, help="write the full result as JSON")
    parser.add_argument("--markdown", type=Path, help="write the result as a Markdown section")
    args = parser.parse_args(argv)

    def say(msg: str) -> None:
        sys.stderr.write(f"[bench] {msg}\n")
        sys.stderr.flush()

    result = run_benchmark(args.scale, runs=args.runs, workdir=args.workdir, progress=say)
    report = to_markdown(result)
    sys.stdout.write(report)
    if args.json:
        args.json.write_text(json.dumps(result.to_json(), indent=2) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(report, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
