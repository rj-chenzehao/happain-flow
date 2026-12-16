from __future__ import annotations

import asyncio
import logging
import os
import re
from functools import wraps
from uuid import UUID

from deerflow_extension_api import resolve_principal
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .contracts import DecisionInput, ProjectInput, TemplateInput, ThesisError
from .store import public_project
from .workflow import ThesisWorkflow

logger = logging.getLogger(__name__)
ARTIFACT_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,50}\Z")
ARTIFACT_VERSION = re.compile(r"(?:plan|prototype|delivery)-[1-9][0-9]{0,6}\Z")


def session_owner(request: Request) -> str:
    principal = resolve_principal(request)
    allowed = os.environ.get("HAPPAIN_THESIS_OWNER_ID", "").strip()
    if not allowed or not principal or not principal.is_admin or principal.is_internal or principal.user_id != allowed:
        raise HTTPException(403, "thesis_access_denied")
    # Gateway's auth middleware stamps this value after session validation.
    if getattr(request.state, "auth_source", None) != "session":
        raise HTTPException(403, "thesis_access_denied")
    return principal.user_id


def errors(handler):
    @wraps(handler)
    async def wrapped(*args, **kwargs):
        try:
            return await handler(*args, **kwargs)
        except ThesisError as exc:
            raise HTTPException(exc.status, exc.code) from exc
        except Exception as exc:
            logger.warning("Thesis route %s failed (%s)", handler.__name__, type(exc).__name__)
            raise HTTPException(502, "thesis_request_failed") from exc

    return wrapped


async def drained(function, *args):
    task = asyncio.create_task(function(*args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


def build_router(workflow: ThesisWorkflow) -> APIRouter:
    router = APIRouter(prefix="/api/extensions/happain.thesis", tags=["thesis-projects"])

    @router.get("/status")
    @errors
    async def status(_owner: str = Depends(session_owner)):
        return {"available": workflow.available}

    @router.get("/templates")
    @errors
    async def templates(_owner: str = Depends(session_owner)):
        return {"items": await asyncio.to_thread(workflow.store.templates, False)}

    @router.get("/admin/templates")
    @errors
    async def admin_templates(_owner: str = Depends(session_owner)):
        return {"items": await asyncio.to_thread(workflow.store.templates, True)}

    @router.post("/admin/templates", status_code=201)
    @errors
    async def new_template(body: TemplateInput, _owner: str = Depends(session_owner)):
        return await drained(asyncio.to_thread, workflow.store.save_template, body)

    @router.put("/admin/templates/{template_id}")
    @errors
    async def edit_template(template_id: UUID, body: TemplateInput, _owner: str = Depends(session_owner)):
        return await drained(asyncio.to_thread, workflow.store.save_template, body, str(template_id))

    @router.post("/admin/templates/{template_id}/validate")
    @errors
    async def validate_template(template_id: UUID, _owner: str = Depends(session_owner)):
        return await drained(workflow.validate_template, str(template_id))

    @router.get("/projects")
    @errors
    async def projects(owner: str = Depends(session_owner)):
        return {"items": await asyncio.to_thread(workflow.store.projects, owner)}

    @router.post("/projects", status_code=202)
    @errors
    async def new_project(body: ProjectInput, owner: str = Depends(session_owner)):
        return await drained(workflow.create, owner, body)

    @router.get("/projects/{project_id}")
    @errors
    async def project(project_id: UUID, owner: str = Depends(session_owner)):
        return public_project(await asyncio.to_thread(workflow.store.project, str(project_id), owner))

    @router.post("/projects/{project_id}/decisions")
    @errors
    async def decision(project_id: UUID, body: DecisionInput, owner: str = Depends(session_owner)):
        return await drained(workflow.decide, str(project_id), owner, body)

    @router.get("/projects/{project_id}/artifacts/{version}/{name:path}")
    @errors
    async def artifact(project_id: UUID, version: str, name: str, download: bool = False, owner: str = Depends(session_owner)):
        if not ARTIFACT_VERSION.fullmatch(version) or not ARTIFACT_NAME.fullmatch(name):
            raise ThesisError("thesis_artifact_missing", 404)
        body = await asyncio.to_thread(workflow.store.artifact, str(project_id), version, name, owner)
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        if name == "prototype.html":
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'"
            )
            headers["Referrer-Policy"] = "no-referrer"
        return Response(body, media_type="text/html" if name == "prototype.html" and not download else "text/plain", headers=headers)

    return router
