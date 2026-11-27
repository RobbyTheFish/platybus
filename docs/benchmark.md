# Benchmark

How fast is Platybus on a laptop, and how much does it eat? The benchmark loads
[TPC-H](https://www.tpc.org/tpch/) through the `tpch` [sample dataset](datasets.md) into a
fresh project on the default **DuckLake** store (lite mode: Parquet files on local disk, SQLite
catalog), then runs the 22 TPC-H queries against the lake.

## Summary

| | SF 0.1 | SF 1 |
|---|---:|---:|
| Rows loaded | 866,602 | 8,661,245 |
| Load (generate + write to DuckLake) | 5.9 s | 26.7 s |
| 22 queries, total (median of 3 runs) | 1.64 s | 3.05 s |
| Slowest query (median) | Q08, 0.14 s | Q21, 0.31 s |
| Peak memory (RSS) of the process | 389 MB | 1,748 MB |
| Disk size of the project | 29 MB | 311 MB |

Machine: a laptop with an AMD Ryzen 7 7435HS (8 cores / 16 threads) and 15.8 GB RAM,
Windows 11 (build 26200); Python 3.13, DuckDB 1.5.6, Platybus 0.1.0.
Default engine settings (all threads, no memory limit). Times are wall clock, measured in the
process, with each result fetched to Python.

What this means in practice:

- **Memory.** The peak comes from generating the data: DuckDB's `dbgen` builds the tables
  before they are copied into the lake. Querying SF 1 does not raise it further. A project of
  a few million rows runs comfortably in 2 GB; DuckDB spills to disk when
  `engine.memory_limit` is set lower.
- **Disk.** DuckLake stores compressed Parquet: SF 1 (about 1 GB as CSV) takes 311 MB.
- **Queries.** All 22 queries at SF 1 take about 3.05 seconds in total. At small scales each
  query pays a fixed cost of tens of milliseconds for reading DuckLake metadata from the
  catalog, which is why SF 0.1 is only about two times faster than SF 1.

## Reproduce

```bash
uv sync --all-packages --all-extras
uv run --with psutil python scripts/benchmark.py --scale 1      # about a minute, ~2 GB RAM
uv run --with psutil python scripts/benchmark.py --scale 0.1    # a quick run
uv run python scripts/benchmark.py --scale 0.1 --runs 5 --json result.json --markdown result.md
```

The script creates a throwaway project in a temporary directory (`--workdir DIR` keeps it),
loads `tpch` at the requested scale (0.01, 0.1 or 1), takes the query text from DuckDB's
`tpch_queries()` and runs every query `--runs` times (default 3), reporting the median.
`psutil` is optional; without it memory is read with `resource` (Linux, macOS) or the
Windows API. The first run needs network access once to install the DuckDB `tpch`
extension. A smoke test runs the script at scale 0.01 as part of the unit tests.

## Detailed results

### Scale factor 1

| Metric | Value |
|---|---|
| Rows loaded | 8,661,245 |
| Load time (generate + write to DuckLake) | 26.7 s |
| 22 queries, total (median of 3 runs) | 3.05 s |
| 22 queries, first run | 3.18 s |
| Peak RSS after load | 1,748 MB |
| Peak RSS overall | 1,748 MB |
| Disk size of the project | 311 MB |

| Query | Rows | Median, s | Runs, s |
|---:|---:|---:|---|
| Q01 | 4 | 0.106 | 0.103, 0.114, 0.106 |
| Q02 | 100 | 0.123 | 0.177, 0.120, 0.123 |
| Q03 | 10 | 0.146 | 0.146, 0.127, 0.155 |
| Q04 | 5 | 0.103 | 0.095, 0.103, 0.106 |
| Q05 | 5 | 0.145 | 0.141, 0.156, 0.145 |
| Q06 | 1 | 0.062 | 0.055, 0.082, 0.062 |
| Q07 | 4 | 0.167 | 0.171, 0.167, 0.153 |
| Q08 | 2 | 0.202 | 0.202, 0.209, 0.183 |
| Q09 | 175 | 0.244 | 0.221, 0.258, 0.244 |
| Q10 | 20 | 0.227 | 0.227, 0.177, 0.246 |
| Q11 | 1048 | 0.074 | 0.072, 0.077, 0.074 |
| Q12 | 2 | 0.099 | 0.099, 0.080, 0.112 |
| Q13 | 42 | 0.158 | 0.158, 0.134, 0.186 |
| Q14 | 1 | 0.082 | 0.082, 0.077, 0.110 |
| Q15 | 1 | 0.064 | 0.064, 0.060, 0.093 |
| Q16 | 18314 | 0.110 | 0.110, 0.101, 0.134 |
| Q17 | 1 | 0.119 | 0.119, 0.113, 0.138 |
| Q18 | 57 | 0.167 | 0.167, 0.152, 0.254 |
| Q19 | 1 | 0.127 | 0.116, 0.127, 0.132 |
| Q20 | 186 | 0.130 | 0.137, 0.119, 0.130 |
| Q21 | 100 | 0.312 | 0.411, 0.312, 0.275 |
| Q22 | 7 | 0.087 | 0.111, 0.084, 0.087 |

### Scale factor 0.1

| Metric | Value |
|---|---|
| Rows loaded | 866,602 |
| Load time (generate + write to DuckLake) | 5.9 s |
| 22 queries, total (median of 3 runs) | 1.64 s |
| 22 queries, first run | 1.75 s |
| Peak RSS after load | 389 MB |
| Peak RSS overall | 389 MB |
| Disk size of the project | 29 MB |

| Query | Rows | Median, s | Runs, s |
|---:|---:|---:|---|
| Q01 | 4 | 0.040 | 0.043, 0.040, 0.034 |
| Q02 | 44 | 0.106 | 0.148, 0.106, 0.087 |
| Q03 | 10 | 0.070 | 0.084, 0.070, 0.059 |
| Q04 | 5 | 0.048 | 0.048, 0.048, 0.048 |
| Q05 | 5 | 0.099 | 0.099, 0.097, 0.117 |
| Q06 | 1 | 0.037 | 0.051, 0.035, 0.037 |
| Q07 | 4 | 0.105 | 0.105, 0.097, 0.112 |
| Q08 | 2 | 0.138 | 0.138, 0.125, 0.141 |
| Q09 | 175 | 0.095 | 0.095, 0.087, 0.104 |
| Q10 | 20 | 0.096 | 0.086, 0.100, 0.096 |
| Q11 | 2541 | 0.067 | 0.074, 0.062, 0.067 |
| Q12 | 2 | 0.058 | 0.058, 0.057, 0.058 |
| Q13 | 37 | 0.079 | 0.079, 0.080, 0.074 |
| Q14 | 1 | 0.043 | 0.041, 0.044, 0.043 |
| Q15 | 1 | 0.036 | 0.036, 0.032, 0.036 |
| Q16 | 2762 | 0.066 | 0.069, 0.066, 0.066 |
| Q17 | 1 | 0.068 | 0.068, 0.063, 0.069 |
| Q18 | 5 | 0.074 | 0.076, 0.066, 0.074 |
| Q19 | 1 | 0.046 | 0.062, 0.046, 0.046 |
| Q20 | 9 | 0.091 | 0.108, 0.091, 0.085 |
| Q21 | 47 | 0.121 | 0.126, 0.104, 0.121 |
| Q22 | 7 | 0.054 | 0.054, 0.040, 0.054 |
