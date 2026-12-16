"""Owner-only access to the embedded WeKnora console."""

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.gateway import weknora_bridge as weknora
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_current_user_from_request
from deerflow.utils.file_io import run_file_io

router = APIRouter(prefix="/api/assets", tags=["weknora"])
bridge = weknora.bridge
CONTENT_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}


async def owner(request: Request) -> str:
    expected = os.getenv("HAPPAIN_ASSETS_OWNER_ID", "").strip()
    if not expected:
        raise HTTPException(404, "assets_disabled")
    user = await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION or user.system_role != "admin" or str(user.id) != expected:
        raise HTTPException(403, "assets_access_denied")
    return expected


AssetOwner = Annotated[str, Depends(owner)]


@router.get("/status")
async def status(_user: AssetOwner):
    return JSONResponse({"frame_origin": weknora.FRAME_ORIGIN}, headers=CONTENT_HEADERS)


@router.get("/weknora/session")
async def session(user: AssetOwner):
    await bridge.token(user)
    return Response(status_code=204, headers=CONTENT_HEADERS)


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
