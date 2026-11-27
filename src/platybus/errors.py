"""Error hierarchy shared by every Platybus module.

Every error carries a stable machine-readable ``code`` and an HTTP ``status_code`` so the
API layer can map it to ``{"error": {"code", "message"}}`` without knowing the concrete
class, and the CLI can print a readable message instead of a traceback.
Messages must never contain secrets: mask URLs with ``platybus.config.secrets.mask()``.
"""

from __future__ import annotations


class PlatybusError(Exception):
    """Base class for all expected (user-facing) Platybus errors."""

    code: str = "platybus_error"
    status_code: int = 500
    #: CLI exit code: 1 = user/config error, 2 = runtime failure.
    exit_code: int = 2

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


class ConfigError(PlatybusError):
    """Invalid or missing project configuration (YAML, env vars, specs)."""

    code = "config_error"
    status_code = 400
    exit_code = 1


class ProjectNotFoundError(ConfigError):
    """No ``platybus.yml`` found in the given directory or its parents."""

    code = "project_not_found"


class NotFoundError(PlatybusError):
    """A named object (connection, table, pipeline, run, dashboard) does not exist."""

    code = "not_found"
    status_code = 404
    exit_code = 1


class AlreadyExistsError(PlatybusError):
    """A named object already exists and overwriting was not requested."""

    code = "already_exists"
    status_code = 409
    exit_code = 1


class InvalidRequestError(PlatybusError):
    """The request is well-formed but semantically invalid."""

    code = "invalid_request"
    status_code = 400
    exit_code = 1


class StorageError(PlatybusError):
    """Object store operation failed."""

    code = "storage_error"


class CatalogError(PlatybusError):
    """Lake catalog (DuckLake) operation failed."""

    code = "catalog_error"


class QueryError(PlatybusError):
    """A SQL query failed (syntax error, missing table, runtime error)."""

    code = "query_error"
    status_code = 400
    exit_code = 1


class QueryTimeoutError(QueryError):
    """A SQL query exceeded its time budget and was interrupted."""

    code = "query_timeout"
    status_code = 408


class QueryCancelledError(QueryError):
    """A SQL query was cancelled by the user."""

    code = "query_cancelled"
    status_code = 499


class ConnectorError(PlatybusError):
    """An external system could not be reached or read."""

    code = "connector_error"
    status_code = 502


class PipelineError(PlatybusError):
    """A pipeline step (extract, model, check) failed."""

    code = "pipeline_error"


class CheckFailedError(PipelineError):
    """One or more data quality checks failed with severity ``error``."""

    code = "check_failed"


class DeployError(PlatybusError):
    """Starting, stopping or inspecting a deployment failed."""

    code = "deploy_error"


class AssistantNotConfiguredError(InvalidRequestError):
    """The project assistant is disabled or has no usable LLM provider."""

    code = "assistant_not_configured"


class AssistantError(PlatybusError):
    """The LLM provider failed (network, authentication, rate limit, bad response)."""

    code = "assistant_error"
    status_code = 502
