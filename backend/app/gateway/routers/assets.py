"""Private file management and content reads for the workbench."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.gateway.asset_library import AssetContent, AssetLibrary, media_headers, require_asset_library
from app.gateway.asset_objects import MAX_ASSET_BYTES
from app.gateway.creator_access import AssetOwner
from deerflow.utils.file_io import await_drained

router = APIRouter(prefix="/api/assets", tags=["assets"])


async def asset_library(request: Request, _owner: AssetOwner) -> AssetLibrary:
    return await require_asset_library(request)


Library = Annotated[AssetLibrary, Depends(asset_library)]
AssetKind = Literal["file", "folder", "image", "video", "audio", "document", "other"]


class _AssetStreamingResponse(StreamingResponse):
    def __init__(self, content: AssetContent, headers: dict[str, str]):
        self.asset_content = content
        super().__init__(content.chunks, status_code=content.status, headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.asset_content.close()


class FolderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=255)
    parent_id: str | None = Field(default=None, max_length=36)


class AssetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=255)
    parent_id: str | None = Field(default=None, max_length=36)


@router.get("/status")
async def status(request: Request, _owner: AssetOwner):
    return {"available": getattr(request.app.state, "asset_library", None) is not None}


@router.get("")
async def list_assets(
    owner: AssetOwner,
    library: Library,
    parent_id: Annotated[str | None, Query(max_length=36)] = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
    kind: AssetKind | None = None,
    source: Annotated[str | None, Query(max_length=32)] = None,
    include_folders: bool = False,
    trash: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return await library.list(owner, parent_id=parent_id or None, q=q, kind=kind, source=source, trash=trash, offset=offset, limit=limit, include_folders=include_folders)


@router.post("", status_code=201)
async def upload_asset(
    request: Request,
    owner: AssetOwner,
    library: Library,
    name: Annotated[str, Query(max_length=255)],
    parent_id: Annotated[str | None, Query(max_length=36)] = None,
    request_id: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_-]{16,128}$")] = None,
):
    length = request.headers.get("content-length", "")
    if length.isdecimal() and (len(length) > 10 or int(length) > MAX_ASSET_BYTES):
        raise HTTPException(413, "asset_file_too_large")
    return await library.import_file(owner, name, request.stream(), parent_id=parent_id or None, source_ref=request_id)


@router.post("/folders", status_code=201)
async def create_folder(body: FolderCreate, owner: AssetOwner, library: Library):
    return await await_drained(library.create_folder(owner, body.name, body.parent_id))


@router.get("/{asset_id}")
async def get_asset(asset_id: str, owner: AssetOwner, library: Library):
    return await library.get(owner, asset_id)


@router.patch("/{asset_id}")
async def update_asset(asset_id: str, body: AssetUpdate, owner: AssetOwner, library: Library):
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes and changes["name"] is None:
        raise HTTPException(422, "asset_name_invalid")
    return await await_drained(library.update(owner, asset_id, changes))


@router.delete("/{asset_id}", status_code=204)
async def delete_asset(asset_id: str, owner: AssetOwner, library: Library, permanent: bool = False):
    if permanent:
        await await_drained(library.purge(owner, asset_id))
    else:
        await await_drained(library.trash(owner, asset_id))
    return Response(status_code=204)


@router.post("/{asset_id}/restore")
async def restore_asset(asset_id: str, owner: AssetOwner, library: Library):
    return await await_drained(library.restore(owner, asset_id))


@router.get("/{asset_id}/content")
@router.head("/{asset_id}/content", include_in_schema=False)
async def get_asset_content(asset_id: str, request: Request, owner: AssetOwner, library: Library, download: bool = False):
    content = await library.open_file(owner, asset_id, byte_range=request.headers.get("range"))
    headers = content.headers | media_headers(content.item, download=download)
    if request.method == "HEAD":
        await content.close()
        return Response(status_code=content.status, headers=headers)
    return _AssetStreamingResponse(content, headers)
