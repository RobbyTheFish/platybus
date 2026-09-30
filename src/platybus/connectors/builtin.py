"""Imports every built-in connector module so it registers itself.

Add one import line per connector module (``from platybus.connectors import postgres``).
"""

from __future__ import annotations

from platybus.connectors import file, http, mysql, postgres, s3, sqlite

__all__ = ["file", "http", "mysql", "postgres", "s3", "sqlite"]
