"""``connections.yml`` — external systems addressed by URL.

The file maps a connection name to a URL string or to an object::

    shop: postgres://analyst:${PG_PASSWORD}@db.local:5432/shop
    partner:
      url: s3://partner-bucket/exports?endpoint=https://s3.example.com&region=eu-1
      description: Partner exports

URLs keep their ``${ENV}`` references; they are resolved only when the connection is
used, so a missing secret for one connection never breaks the others.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, RootModel, field_validator, model_validator

from platybus.config.base import StrictModel
from platybus.config.env import interpolate_url
from platybus.config.project import IDENT_PATTERN
from platybus.config.secrets import mask


class ConnectionConfig(StrictModel):
    """One external connection."""

    url: str = Field(..., min_length=3, description="Connection URL; use ${ENV} for secrets.")
    description: str | None = Field(None, description="Free-text description.")

    @field_validator("url")
    @classmethod
    def _has_scheme(cls, value: str) -> str:
        if "://" not in value and not value.startswith("sqlite:"):
            raise ValueError("expected a URL like scheme://..., e.g. postgres://host/db")
        return value

    @property
    def scheme(self) -> str:
        return self.url.split(":", 1)[0].lower()

    @property
    def masked_url(self) -> str:
        return mask(self.url)

    def resolve_url(self, environ: Mapping[str, str], *, name: str = "connection") -> str:
        """URL with ``${ENV}`` references substituted (credentials percent-encoded)."""
        return interpolate_url(self.url, environ, where=f"connections.yml: {name}")


ConnectionName = Annotated[str, Field(pattern=IDENT_PATTERN, max_length=63)]


class ConnectionsFile(RootModel[dict[ConnectionName, ConnectionConfig]]):
    """Root model of ``connections.yml``."""

    root: dict[ConnectionName, ConnectionConfig] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _expand_shorthand(cls, data: Any) -> Any:
        if data is None:
            return {}
        if isinstance(data, dict):
            return {k: {"url": v} if isinstance(v, str) else v for k, v in data.items()}
        return data
