"""Owner-only music creation through the account's delegated Suno grant."""

import asyncio
import json
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
from langchain_core.tools import ToolException
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field

from app.gateway.routers.assets import AssetOwner
from deerflow.mcp.browser_oauth import browser_grant_fingerprint, get_browser_oauth_server, get_call_token, mcp_client_factory

router = APIRouter(prefix="/api/music-creator", tags=["music-creator"])
MAX_REFERENCE_BYTES = 25 * 1024 * 1024


class Generation(BaseModel):
    title: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=3000)
    request_id: UUID


async def _suno(owner, tool, arguments):
    server = await asyncio.to_thread(get_browser_oauth_server, "suno")
    if server is None:
        raise HTTPException(503, "suno_unavailable")
    try:
        _, epoch = await get_call_token("suno", server, owner)
    except ToolException:
        raise HTTPException(409, "suno_connection_required") from None

    fingerprint = browser_grant_fingerprint(server)

    class CurrentGrant(httpx.Auth):
        async def async_auth_flow(self, request):
            current = await asyncio.to_thread(get_browser_oauth_server, "suno")
            if current is None or browser_grant_fingerprint(current) != fingerprint:
                raise ToolException("Suno grant changed")
            token, _ = await get_call_token("suno", current, owner, expected_epoch=epoch)
            request.headers["Authorization"] = f"Bearer {token}"
            response = yield request
            if response.status_code == 401:
                await get_call_token("suno", current, owner, expected_epoch=epoch, rejected_token=token)

    try:
        async with mcp_client_factory(server)(auth=CurrentGrant(), timeout=65) as client:
            async with streamable_http_client(server.url, http_client=client) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, arguments)
                    if result.isError:
                        raise ValueError("Suno tool failed")
                    return result.structuredContent or json.loads(result.content[0].text)
    except Exception:
        raise HTTPException(502, "suno_request_failed") from None


@router.get("/status")
async def status(_owner: AssetOwner):
    return {"available": True}


@router.post("/analyze")
async def analyze(request: Request, _owner: AssetOwner):
    try:
        from happain_video_creator.audio import analyze as analyze_audio
    except ImportError:
        raise HTTPException(503, "music_analyzer_unavailable") from None

    contents = bytearray()
    async for chunk in request.stream():
        if len(contents) + len(chunk) > MAX_REFERENCE_BYTES:
            raise HTTPException(413, "reference_too_large")
        contents.extend(chunk)
    if not contents:
        raise HTTPException(422, "reference_invalid")
    try:
        directory = await asyncio.to_thread(tempfile.TemporaryDirectory, prefix="happain-music-")
        try:
            path = Path(directory.name) / "reference.audio"
            await asyncio.to_thread(path.write_bytes, contents)
            result = await analyze_audio(path)
        finally:
            await asyncio.to_thread(directory.cleanup)
    except (OSError, RuntimeError, ValueError, TimeoutError):
        raise HTTPException(422, "reference_invalid") from None
    return {key: result.get(key) for key in ("bpm", "duration", "confidence")}


@router.post("/generate")
async def generate(body: Generation, owner: AssetOwner):
    result = await _suno(
        owner,
        "audio-create",
        {"title": body.title, "description": body.description, "instrumental": True, "idempotency_key": str(body.request_id)},
    )
    ids = result.get("clip_ids") if isinstance(result, dict) else None
    if not isinstance(ids, list) or not ids:
        raise HTTPException(502, "suno_request_failed")
    try:
        return {"clip_ids": [str(UUID(value)) for value in ids]}
    except (AttributeError, ValueError, TypeError):
        raise HTTPException(502, "suno_request_failed") from None


@router.get("/clips/{clip_id}")
async def clip(clip_id: UUID, owner: AssetOwner):
    result = await _suno(owner, "audio-retrieve", {"id": str(clip_id)})
    if not isinstance(result, dict):
        raise HTTPException(502, "suno_request_failed")
    song_url = result.get("song_url")
    if isinstance(song_url, str):
        url = urlsplit(song_url)
        if url.scheme != "https" or url.netloc != "suno.com":
            song_url = None
    else:
        song_url = None
    return {"id": str(clip_id), "title": result.get("title"), "status": result.get("status"), "song_url": song_url}
