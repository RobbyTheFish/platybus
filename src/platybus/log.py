"""structlog configuration.

Human-readable console output by default; JSON lines when ``PLATYBUS_LOG_FORMAT=json``
(set in the full-mode container). Log level comes from ``PLATYBUS_LOG_LEVEL``.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

import structlog

_configured = False


class _Stderr:
    """Resolves ``sys.stderr`` on every write (it may be swapped/closed, e.g. in tests)."""

    def write(self, text: str) -> int:
        return sys.stderr.write(text)

    def flush(self) -> None:
        sys.stderr.flush()


def configure_logging(level: str | None = None, *, json: bool | None = None) -> None:
    """Configure structlog and stdlib logging once per process (idempotent)."""
    global _configured
    level_name = (level or os.environ.get("PLATYBUS_LOG_LEVEL") or "WARNING").upper()
    if json is None:
        json = os.environ.get("PLATYBUS_LOG_FORMAT", "").lower() == "json"
    numeric = logging.getLevelNamesMapping().get(level_name, logging.WARNING)

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if json
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        logger_factory=structlog.PrintLoggerFactory(file=_Stderr()),  # type: ignore[arg-type]
        cache_logger_on_first_use=False,
    )
    logging.basicConfig(level=numeric, stream=sys.stderr, format="%(name)s: %(message)s")
    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Module logger; configures logging with defaults on first use."""
    if not _configured:
        configure_logging()
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(name)
    return logger
