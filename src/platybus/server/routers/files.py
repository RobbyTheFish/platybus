"""``/files`` — browse and edit the code of a project (pipelines, models, dashboards)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from platybus import projectfiles
from platybus.server.context import AppContext, get_context
from platybus.server.providers import reload_project
from platybus.server.schemas.common import ErrorResponse
from platybus.server.schemas.hub import FileContentModel, FileEntryModel, FileWrite

router = APIRouter(prefix="/files", tags=["files"])
Ctx = Annotated[AppContext, Depends(get_context)]
_ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}
#: Saving one of these changes how the project is configured: re-read it.
_CONFIG_FILES = {"platybus.yml", "connections.yml", "plugins.yml"}


def _entry(entry: projectfiles.FileEntry) -> FileEntryModel:
    return FileEntryModel(
        path=entry.path,
        kind=entry.kind,  # type: ignore[arg-type]
        size=entry.size,
        modified_at=entry.modified_at,
    )


def _content(content: projectfiles.FileContent) -> FileContentModel:
    return FileContentModel(
        path=content.path,
        content=content.content,
        size=content.size,
        modified_at=content.modified_at,
        problems=content.problems,
    )


def _after_change(ctx: AppContext, path: str) -> None:
    if path in _CONFIG_FILES:
        reload_project(ctx)
    if path == "stores.yml" and ctx.hub is not None:
        ctx.hub.reopen(ctx.project.name)  # attach the stores as configured now
        return
    if path.startswith("pipelines/"):
        scheduler = ctx.services.get("scheduler")
        if scheduler is not None and hasattr(scheduler, "sync_jobs"):
            scheduler.sync_jobs()


@router.get("", response_model=list[FileEntryModel], responses=_ERRORS)
def list_files(
    ctx: Ctx,
    folder: Annotated[str, Query(description="Folder to list; empty = project root.")] = "",
    recursive: Annotated[bool, Query(description="Whole tree instead of one folder.")] = False,
) -> list[FileEntryModel]:
    """Editable files of the project: conventional folders and top-level config files."""
    entries = (
        projectfiles.tree(ctx.project)
        if recursive and not folder
        else projectfiles.list_files(ctx.project, folder)
    )
    return [_entry(e) for e in entries]


@router.get("/content", response_model=FileContentModel, responses=_ERRORS)
def read_file(
    ctx: Ctx, path: Annotated[str, Query(description="File path relative to the project.")]
) -> FileContentModel:
    """Read a text file (YAML, SQL, CSV, Markdown) with its validation problems."""
    return _content(projectfiles.read_file(ctx.project, path))


@router.put("/content", response_model=FileContentModel, responses=_ERRORS)
def write_file(body: FileWrite, ctx: Ctx) -> FileContentModel:
    """Create or overwrite a file.

    ``platybus.yml``, ``stores.yml`` and ``connections.yml`` must stay valid (400
    otherwise); other files are saved and their problems returned.
    """
    result = projectfiles.write_file(ctx.project, body.path, body.content, create=body.create)
    _after_change(ctx, result.path)
    return _content(result)


@router.delete("/content", status_code=204, responses=_ERRORS)
def delete_file(
    ctx: Ctx, path: Annotated[str, Query(description="File or empty folder to delete.")]
) -> Response:
    """Delete a file (or an empty folder) inside the project folders."""
    projectfiles.delete_file(ctx.project, path)
    _after_change(ctx, path.replace("\\", "/").strip("/"))
    return Response(status_code=204)
