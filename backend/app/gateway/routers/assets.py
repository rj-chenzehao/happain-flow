"""Owner-only asset APIs and admission for the local WeKnora console."""

import asyncio
import logging
import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.gateway import asset_preview
from app.gateway import weknora_bridge as weknora
from app.gateway.asset_library import CHUNK_SIZE, MAX_ASSET_SIZE, AssetLibrary, LibraryError, stream_bundle
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.authz import require_permission
from app.gateway.deps import get_config, get_current_user_from_request
from app.gateway.persistent_writes import run_drained_write
from app.gateway.routers.uploads import _get_upload_limits
from app.gateway.upload_ingestion import ThreadUploadIngestionService, UnsafeFilenameError, UnsafeUploadDestinationError
from deerflow.config.app_config import AppConfig
from deerflow.config.paths import get_paths, make_safe_user_id
from deerflow.projects.documents import read_file_chunks
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import ThreadId

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/assets", tags=["assets"])
bridge = weknora.bridge
preview_jobs: dict[Path, asyncio.Task] = {}
AssetId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
ParentId = Annotated[str, Field(pattern=r"^(?:[a-f0-9]{32})?$")]
WeKnoraId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


async def owner(request: Request) -> str:
    expected = os.getenv("HAPPAIN_ASSETS_OWNER_ID", "").strip()
    if not expected:
        raise HTTPException(404, "assets_disabled")
    user = await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION or user.system_role != "admin" or str(user.id) != expected:
        raise HTTPException(403, "assets_access_denied")
    return expected


AssetOwner = Annotated[str, Depends(owner)]


async def library(user: AssetOwner) -> AssetLibrary:
    paths = await run_file_io(get_paths)
    return AssetLibrary(paths.user_dir(make_safe_user_id(user)) / "assets")


Library = Annotated[AssetLibrary, Depends(library)]


async def storage(action, *args, write=False):
    try:
        if write:
            return await run_drained_write("Mutate assets", action, (LibraryError,), *args)
        return await run_file_io(action, *args)
    except LibraryError as exc:
        raise HTTPException(exc.status, exc.code) from None
    except Exception as exc:
        logger.error("Asset storage failed (%s)", type(exc).__name__)
        raise HTTPException(503, "asset_storage_unavailable") from None


class FolderInput(BaseModel):
    name: str = Field(max_length=255)
    parent: ParentId = ""


class UploadInput(FolderInput):
    size: int = Field(ge=0, le=MAX_ASSET_SIZE)


class FinishInput(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    parent: ParentId | None = None


class Mutation(BaseModel):
    ids: list[AssetId] = Field(min_length=1, max_length=128)
    operation: Literal["move", "trash", "restore", "rename"]
    name: str | None = Field(default=None, max_length=255)
    parent: ParentId | None = None


@router.get("/status")
async def status(_user: AssetOwner):
    return {
        "max_size": MAX_ASSET_SIZE,
        "chunk_size": CHUNK_SIZE,
        "frame_origin": weknora.FRAME_ORIGIN,
        "weknora_configured": await run_file_io(weknora.configured),
    }


@router.get("/entries")
async def entries(store: Library, parent: ParentId = "", q: str = Query("", max_length=255), trash: bool = False, offset: int = Query(0, ge=0)):
    return await storage(store.list, parent, q.strip(), trash, offset)


@router.post("/folders", status_code=201)
async def create_folder(body: FolderInput, store: Library):
    return await storage(store.folder, body.parent, body.name, write=True)


@router.post("/entries/operations", status_code=204)
async def mutate_entries(body: Mutation, store: Library):
    if body.operation == "rename" and (len(body.ids) != 1 or body.name is None):
        raise HTTPException(422, "invalid_rename")
    await storage(store.mutate, list(dict.fromkeys(body.ids)), body.operation, body.parent, body.name, write=True)


@router.post("/uploads", status_code=201)
async def start_upload(body: UploadInput, store: Library):
    return await storage(store.create_upload, body.parent, body.name, body.size, write=True)


@router.get("/uploads")
async def list_uploads(store: Library):
    return await storage(store.uploads)


@router.get("/uploads/{upload_id}")
async def upload_status(upload_id: AssetId, store: Library):
    return await storage(store.uploads, upload_id)


@router.patch("/uploads/{upload_id}")
async def send_part(
    upload_id: AssetId,
    request: Request,
    store: Library,
    offset: Annotated[int, Header(alias="Upload-Offset", ge=0)],
    digest: Annotated[str, Header(alias="X-Chunk-SHA256", pattern=r"^[a-f0-9]{64}$")],
):
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "invalid_chunk_type")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > CHUNK_SIZE:
            raise HTTPException(413, "chunk_size")
        content.extend(chunk)
    return await storage(store.append, upload_id, offset, digest, content, write=True)


@router.post("/uploads/{upload_id}/complete")
async def finish_upload(upload_id: AssetId, body: FinishInput, store: Library):
    return await storage(store.finish, upload_id, body.name, body.parent, write=True)


@router.delete("/uploads/{upload_id}", status_code=204)
async def cancel_upload(upload_id: AssetId, store: Library):
    await storage(store.cancel, upload_id, write=True)


INLINE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".ogv": "video/ogg",
    ".pdf": "application/pdf",
}
CONTENT_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
FILE_HEADERS = {**CONTENT_HEADERS, "Content-Security-Policy": "frame-ancestors 'self'; default-src 'none'"}


@router.get("/download")
async def download_bundle(store: Library, ids: Annotated[list[AssetId], Query(min_length=1, max_length=128)]):
    snapshot = await storage(store.bundle, list(dict.fromkeys(ids)))
    return StreamingResponse(
        stream_bundle(snapshot),
        media_type="application/zip",
        headers={**CONTENT_HEADERS, "Content-Disposition": 'attachment; filename="assets.zip"'},
    )


@router.get("/entries/{entry_id}")
async def entry_details(entry_id: AssetId, store: Library):
    row, _path = await storage(store.content, entry_id)
    return row


@router.api_route("/entries/{entry_id}/content", methods=["GET", "HEAD"])
async def file_content(entry_id: AssetId, store: Library, download: bool = False):
    row, path = await storage(store.content, entry_id)
    mime = INLINE_TYPES.get(Path(row["name"]).suffix.lower())
    inline = not download and mime is not None
    return FileResponse(path, media_type=mime if inline else "application/octet-stream", filename=row["name"], content_disposition_type="inline" if inline else "attachment", headers=FILE_HEADERS)


@router.get("/entries/{entry_id}/text")
async def text_preview(entry_id: AssetId, store: Library):
    _row, path = await storage(store.content, entry_id)

    def read_sample():
        with path.open("rb") as file:
            data = file.read(1024**2 + 1)
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            decoded = data[: 1024**2].decode("utf-16", errors="replace")
        else:
            if b"\x00" in data:
                raise LibraryError(415, "preview_unsupported")
            decoded = data[: 1024**2].decode("utf-8-sig", errors="replace")
        return {"content": decoded, "truncated": len(data) > 1024**2}

    return await storage(read_sample)


@router.get("/entries/{entry_id}/preview")
async def converted_preview(entry_id: AssetId, store: Library):
    row, _original = await storage(store.content, entry_id)
    spec = asset_preview.derivative(store.root, row)
    if spec is None:
        raise HTTPException(415, "preview_unsupported")
    target, media_type, _kind, _ext = spec
    if await storage(target.is_file):
        return FileResponse(target, media_type=media_type, headers=FILE_HEADERS)
    failed = await storage(target.with_suffix(target.suffix + ".failed").is_file)
    return {"status": "failed" if failed else "pending", "active": target in preview_jobs}


@router.post("/entries/{entry_id}/preview", status_code=202)
async def start_preview(entry_id: AssetId, store: Library):
    row, original = await storage(store.content, entry_id)
    spec = asset_preview.derivative(store.root, row)
    if spec is None:
        raise HTTPException(415, "preview_unsupported")
    target, _media_type, kind, ext = spec
    if await storage(target.is_file) or target in preview_jobs:
        return {"status": "pending"}
    executable = await storage(asset_preview.converter, kind)
    if not executable:
        raise HTTPException(503, "libreoffice_required" if kind == "office" else "ffmpeg_required")
    if target in preview_jobs:
        return {"status": "pending"}
    if len(preview_jobs) >= 2:
        raise HTTPException(429, "preview_busy")

    async def run():
        try:
            await await_drained(run_file_io(asset_preview.convert, original, target, kind, ext, executable))
        except Exception as exc:
            logger.error("Asset preview worker failed (%s)", type(exc).__name__)
        finally:
            preview_jobs.pop(target, None)

    job = asyncio.create_task(run())
    preview_jobs[target] = job
    return {"status": "pending"}


@router.post("/entries/{entry_id}/attach/{thread_id}")
# The ordinary upload route also accepts a new draft before its first message.
@require_permission("threads", "write", owner_check=True, require_existing=False)
async def attach_to_thread(entry_id: AssetId, thread_id: ThreadId, request: Request, store: Library, user: Annotated[str, Depends(owner)], config: AppConfig = Depends(get_config)):
    row, path = await storage(store.content, entry_id)
    limits = _get_upload_limits(config)
    if row["size"] > min(limits.max_file_size, limits.max_total_size):
        raise HTTPException(413, "attachment_too_large")
    ingestion = ThreadUploadIngestionService(request=request, thread_id=thread_id, user_id=user, app_config=config)
    try:
        await ingestion.open()
        try:
            info = await ingestion.ingest_chunks(read_file_chunks(path), display_name=row["name"])
        except BaseException:
            await await_drained(ingestion.cleanup_written())
            raise
        await ingestion.finalize()
    except (UnsafeFilenameError, UnsafeUploadDestinationError, ValueError) as exc:
        raise HTTPException(422, "attachment_unavailable") from exc
    finally:
        await await_drained(ingestion.aclose())
    return {"filename": info["filename"], "size_bytes": info["size"], "virtual_path": info["virtual_path"], "artifact_url": info["artifact_url"]}


@router.get("/weknora/bases")
async def weknora_bases(user: AssetOwner):
    return await bridge.get_bases(user)


@router.get("/weknora/documents/{document_id}")
async def weknora_document(document_id: WeKnoraId, user: AssetOwner):
    return await bridge.get_document(user, document_id)


@router.post("/entries/{entry_id}/weknora/{base_id}", status_code=202)
async def import_to_weknora(entry_id: AssetId, base_id: WeKnoraId, store: Library, user: AssetOwner):
    row, path = await storage(store.content, entry_id)
    if row["size"] > 50 * 1024**2:
        raise HTTPException(413, "weknora_file_too_large")
    token = await bridge.token(user)
    boundary = "happain-assets-" + uuid4().hex
    filename = row["name"].replace('"', "%22")
    prefix = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
    trailer = f"\r\n--{boundary}--\r\n".encode()

    async def body():
        yield prefix
        async for chunk in read_file_chunks(path):
            yield chunk
        yield trailer

    try:
        async with weknora.client(timeout=90) as remote:
            response = await remote.post(
                f"/api/v1/knowledge-bases/{quote(base_id, safe='')}/knowledge/file",
                content=body(),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Content-Length": str(len(prefix) + row["size"] + len(trailer)),
                },
            )
            if not response.is_success:
                if response.status_code >= 500:
                    raise HTTPException(502, "weknora_import_uncertain")
                raise HTTPException(response.status_code if response.status_code in {400, 403, 404, 409, 413, 415, 422} else 502, "weknora_import_rejected")
            data = response.json()["data"]
            return {"document_id": data["id"], "state": data.get("parse_status", "unknown")}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError) as exc:
        raise HTTPException(502, "weknora_import_uncertain") from exc


async def trusted_frame(request: Request):
    if request.headers.get("host") != "localhost:2027" or not await run_file_io(weknora.trusted_proxy, request.headers.get("x-happain-frame", "")):
        raise HTTPException(403)


FrameAdmission = Annotated[None, Depends(trusted_frame)]


@router.get("/weknora/frame-admission", include_in_schema=False)
async def frame_admission(_proxy: FrameAdmission, user: AssetOwner):
    try:
        token = await bridge.token(user)
    except HTTPException:
        raise HTTPException(403, "weknora_session_unavailable") from None
    return Response(status_code=204, headers={"X-WeKnora-Upstream": token, "Cache-Control": "no-store"})


@router.get("/weknora/frame-bootstrap", include_in_schema=False)
async def frame_bootstrap(_proxy: FrameAdmission, _user: AssetOwner):
    marker = weknora.BROWSER_MARKER
    js = f'localStorage.setItem("weknora_token", "{marker}"); localStorage.setItem("weknora_refresh_token", "{marker}");'
    js += 'if (location.pathname === "/login") location.replace("/platform/knowledge-bases");'
    return Response(js, media_type="application/javascript", headers=CONTENT_HEADERS)


@router.get("/weknora/frame-refresh", include_in_schema=False)
async def frame_refresh(_proxy: FrameAdmission, user: AssetOwner):
    # The ingress accepts a same-origin POST. This private GET never returns upstream tokens.
    await bridge.token(user, force_refresh=True)
    return JSONResponse({"success": True, "access_token": weknora.BROWSER_MARKER, "refresh_token": weknora.BROWSER_MARKER}, headers=CONTENT_HEADERS)
