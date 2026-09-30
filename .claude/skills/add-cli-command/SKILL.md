---
name: add-cli-command
description: Add or change a `platybus` CLI command or subcommand (Typer). Use when asked for a new CLI verb, flag, or output format.
---

# Add a CLI command

1. Put the command in `src/platybus/cli/<group>.py`; register the Typer sub-app in
   `src/platybus/cli/__init__.py`. Commands are verbs (`up`, `run`, `sql`), groups are
   nouns (`connect add`, `runs list`).
2. Keep it thin: parse args → call a service function → render. No DuckDB, HTTP or
   file-format logic in the CLI module.
3. Every option has `help=`; the command has a docstring with one example line.
4. Output: Rich tables for humans; support `--json` for anything that lists or reports
   state. Errors → `raise typer.Exit(code)` with a readable message, no tracebacks unless `--debug`.
5. Exit codes: 0 ok, 1 user/config error, 2 runtime failure (pipeline/check failed).
6. Tests in `tests/unit/cli/test_<group>.py` with `typer.testing.CliRunner`, covering
   success, `--json` output shape, and one error path.
7. Update the command reference in `docs/cli.md` and, if user-facing, the README quickstart.
