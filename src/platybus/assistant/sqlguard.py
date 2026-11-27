"""Read-only SQL for the assistant and MCP clients.

The statement type comes from DuckDB's own parser (:func:`platybus.engine.statement_types`):
only one ``SELECT`` (DuckDB parses ``WITH``, ``DESCRIBE``, ``SHOW``, ``SUMMARIZE``, ``FROM x``
and ``VALUES`` as SELECT) or one ``EXPLAIN`` without ``ANALYZE`` is allowed. A SELECT can
still call functions with side effects or that read local files, so the statement is also
tokenized (sqlglot, DuckDB dialect) and refused when it calls such a function or reads a
local path. This is defense in depth: tool output is also masked and size-limited.
"""

from __future__ import annotations

import re

from sqlglot.dialects.duckdb import DuckDB
from sqlglot.errors import SqlglotError
from sqlglot.tokenizer_core import Token, TokenType

from platybus.engine import statement_types
from platybus.errors import InvalidRequestError, QueryError

#: Functions a read-only caller may not use: they run SQL from a string, write, change
#: settings, expose environment/settings/secrets, or read arbitrary files.
_DENIED = re.compile(
    r"""^(?:
        query | query_table | json_execute_serialized_sql | .*_execute.* | .*_query
      | getenv | current_setting | duckdb_secrets | duckdb_settings | which_secret
      | read_text | read_blob | glob
      | checkpoint | force_checkpoint | nextval | setval | setseed
      | install | load | pragma_.* | enable_.* | disable_.*
      | ducklake_(?:expire_snapshots|cleanup_old_files|delete_orphaned_files
                  |merge_adjacent_files|rewrite_data_files|flush_inlined_data
                  |set_option|set_commit_message|add_data_files)
    )$""",
    re.IGNORECASE | re.VERBOSE,
)
#: Functions that read files: allowed for object-store / web URLs, refused for local paths.
_FILE_READERS = re.compile(
    r"^(?:read_.*|.*_scan|parquet_.*|sniff_csv|st_read.*|iceberg_.*|delta_.*)$", re.IGNORECASE
)
_REMOTE = re.compile(r"^(?:s3a?|gcs?|r2|az|azure|abfss?|https?|hf)://", re.IGNORECASE)
_EXPLAIN_ANALYZE = re.compile(r"^\s*(?:ANALY[SZ]E)\b", re.IGNORECASE)
_NAME_TOKENS = frozenset({TokenType.VAR, TokenType.IDENTIFIER})


def _is_local(path: str) -> bool:
    return not _REMOTE.match(path.strip())


def _tokens(sql: str) -> list[Token]:
    try:
        return list(DuckDB().tokenize(sql))
    except SqlglotError as exc:
        raise InvalidRequestError(f"cannot parse SQL: {exc}") from None


def _scan(sql: str) -> None:
    tokens = _tokens(sql)
    if tokens and tokens[0].token_type == TokenType.COMMAND and tokens[0].text.upper() == "EXPLAIN":
        rest = tokens[1].text if len(tokens) > 1 else ""
        if _EXPLAIN_ANALYZE.match(rest):
            raise InvalidRequestError("EXPLAIN ANALYZE executes the statement: use EXPLAIN")
        _scan(rest)
        return
    for index, token in enumerate(tokens):
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        if following is not None and following.token_type == TokenType.L_PAREN:
            name = token.text.strip('"').lower()
            if _DENIED.match(name):
                raise InvalidRequestError(f"function {name}() is not allowed in read-only SQL")
            if _FILE_READERS.match(name):
                argument = tokens[index + 2] if index + 2 < len(tokens) else None
                if (
                    argument is not None
                    and argument.token_type == TokenType.STRING
                    and _is_local(argument.text)
                ):
                    raise InvalidRequestError(
                        f"{name}() may only read object-store or web URLs here, not local files"
                    )
                if argument is not None and argument.token_type == TokenType.L_BRACKET:
                    raise InvalidRequestError(f"{name}() with a list of files is not allowed here")
        if (
            token.token_type == TokenType.STRING
            and index > 0
            and tokens[index - 1].token_type in (TokenType.FROM, TokenType.JOIN, TokenType.COMMA)
            and _is_local(token.text)
            and _in_from_clause(tokens, index)
        ):
            raise InvalidRequestError("reading local files is not allowed here")


def _in_from_clause(tokens: list[Token], index: int) -> bool:
    """Whether the string at ``index`` is a table reference (``FROM 'x.csv'``)."""
    previous = tokens[index - 1].token_type
    if previous in (TokenType.FROM, TokenType.JOIN):
        return True
    # ", 'file.csv'" right after a FROM item: walk back to the clause keyword.
    for token in reversed(tokens[:index]):
        if token.token_type in (TokenType.FROM, TokenType.JOIN):
            return True
        if token.token_type in (TokenType.SELECT, TokenType.WHERE, TokenType.L_PAREN):
            return False
    return False


def check_read_only(sql: str) -> str:
    """Validate ``sql`` as one read-only statement; returns its DuckDB statement type."""
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise InvalidRequestError("empty SQL")
    try:
        types = statement_types(text)
    except QueryError as exc:
        raise InvalidRequestError(exc.message) from None
    if len(types) != 1:
        raise InvalidRequestError("run one statement at a time")
    kind = types[0]
    if kind not in ("SELECT", "EXPLAIN"):
        raise InvalidRequestError(
            f"only read-only queries are allowed (SELECT, WITH, DESCRIBE, SHOW, EXPLAIN); "
            f"got {kind}"
        )
    _scan(text)
    return kind
