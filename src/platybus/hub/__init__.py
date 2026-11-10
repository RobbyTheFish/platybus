"""Hub: one installation hosting many projects."""

from platybus.hub.core import (
    HUB_FILE,
    PROJECT_ID_PATTERN,
    Hub,
    HubConfig,
    ProjectRef,
    set_project_metadata,
    slugify_project_id,
    validate_project_id,
)

__all__ = [
    "HUB_FILE",
    "PROJECT_ID_PATTERN",
    "Hub",
    "HubConfig",
    "ProjectRef",
    "set_project_metadata",
    "slugify_project_id",
    "validate_project_id",
]
