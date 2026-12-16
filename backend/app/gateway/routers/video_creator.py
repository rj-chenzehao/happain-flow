"""Gateway API for video production and private R2 archives."""

import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager, suppress
from functools import partial
from hashlib import sha256
from mimetypes import guess_type
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from app.gateway import openmotion
from app.gateway.asset_library import require_asset_library
from app.gateway.authz import authorize_model_use
from app.gateway.creator_access import AssetOwner, is_active_admin
from app.gateway.deps import get_current_user_from_request, get_user_repository
from app.gateway.persistent_writes import run_drained_write
from app.gateway.video.audio import EXTENSIONS, MAX_BYTES
from app.gateway.video.service import Service
from app.gateway.video.store import STAGES, Conflict
from deerflow.config.app_config import get_app_config
from deerflow.config.paths import get_paths
from deerflow.projects.documents import read_file_chunks
from deerflow.utils.assembly_io import run_assembly
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/video-creator", tags=["video-creator"])
FRAME_POLICY = "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
R2_ARCHIVE_PREFIX = "r2-"


def _is_r2_archive(document):
    return bool(document and document.startswith(R2_ARCHIVE_PREFIX))


async def _archive(app, owner, filename, data, metadata):
    library = await require_asset_library(app)
    kind = metadata["asset_kind"]
    digest = metadata.get("sha256") or await asyncio.to_thread(lambda: sha256(data).hexdigest())
    source_ref = f"{kind}:{digest}"

    async def chunks():
        yield data

    archived = await library.import_file(owner, f"{digest}{Path(filename).suffix.lower()}", chunks(), source="video", source_ref=source_ref, hidden=True)
    if kind == "video_bgm" and metadata.get("publish", True):
        try:
            await library.import_file(owner, filename, chunks(), source="video", source_ref=source_ref)
        except HTTPException as exc:
            if exc.detail not in {"asset_name_conflict", "asset_name_invalid"}:
                raise
            name = f"BGM-{digest}{Path(filename).suffix.lower()}"
            await library.import_file(owner, name, chunks(), source="video", source_ref=source_ref)
    return R2_ARCHIVE_PREFIX + archived["id"]


async def _read_audio(library, owner, asset_id, *, include_hidden=False):
    content = await library.open_file(owner, asset_id, include_hidden=include_hidden)
    try:
        if content.item["category"] != "audio" or Path(content.item["name"]).suffix.lower() not in EXTENSIONS:
            raise HTTPException(422, "video_audio_format_invalid")
        if not 0 < content.item["size"] <= MAX_BYTES:
            raise HTTPException(413, "video_audio_too_large")
        data = bytearray()
        async for chunk in content.chunks:
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise HTTPException(413, "video_audio_too_large")
        return content.item["name"], bytes(data)
    finally:
        await content.close()


async def _download(app, owner, document):
    if not _is_r2_archive(document):
        raise HTTPException(409, "video_archive_unavailable")
    library = await require_asset_library(app)
    try:
        _, data = await _read_audio(library, owner, document.removeprefix(R2_ARCHIVE_PREFIX), include_hidden=True)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(409, "video_archive_unavailable") from None
        raise
    return data


async def _artifact_path(service, project, version, name):
    def resolve():
        root = service.root / "projects" / project / version
        path = (root / name).resolve()
        return path if path.is_relative_to(root.resolve()) and path.is_file() else None

    path = await asyncio.to_thread(resolve)
    if path is None:
        raise HTTPException(404, "video_artifact_not_found")
    return path


async def _archive_final(app, service, owner, project, task):
    name = (task["output"] or {}).get("video")
    if task["stage"] != "final" or task["status"] != "complete" or not name:
        raise HTTPException(404, "video_artifact_not_found")
    path = await _artifact_path(service, project, task["id"], name)
    library = await require_asset_library(app)
    await library.import_file(owner, f"{project}-{task['id']}.mp4", read_file_chunks(path), source="video", source_ref=f"final:{project}:{task['id']}")
    return {"status": "archived"}


async def _save_final(app, service, owner, project, task):
    result = await _archive_final(app, service, owner, project, task)
    await asyncio.to_thread(service.store.mark_archived, task["id"])
    return result


async def _archive_completed_projects(app, service):
    repository = get_user_repository()
    for user in await repository.list_users():
        if not is_active_admin(user):
            continue
        owner = str(user.id)
        for task in await asyncio.to_thread(service.store.unarchived_finals, owner):
            if not is_active_admin(await repository.get_user_by_id(owner)):
                break
            try:
                await await_drained(_save_final(app, service, owner, task["project"], task))
            except Exception as exc:
                logger.warning("Video final archive deferred (%s, %s)", task["id"], type(exc).__name__)


async def _archive_finals_forever(app, service):
    while True:
        try:
            await _archive_completed_projects(app, service)
        except Exception as exc:
            logger.warning("Video archive scan deferred (%s)", type(exc).__name__)
        await asyncio.sleep(30)


async def _motion(task, tool, args):
    integration = task.get("integration") or {}
    return await openmotion.invoke(task["installation"], task["owner"], task["project"], tool, args, verify=tool == "openmotion_get_project" and not args, expected_workspace=integration.get("workspace") if args else None)


async def _workspace(task):
    return openmotion.workspace_id(await _motion(task, "openmotion_get_project", {}))


def _create_video_model(model_name, config):
    from deerflow.models.factory import create_chat_model

    return create_chat_model(model_name, app_config=config)


async def _model(task, schema, prompt, payload):
    from langchain_core.exceptions import OutputParserException
    from langchain_core.messages import HumanMessage, SystemMessage
    from openai import BadRequestError, LengthFinishReasonError

    config = await asyncio.to_thread(get_app_config)
    model_name = os.getenv("HAPPAIN_VIDEO_MODEL") or None
    model = await run_assembly(_create_video_model, model_name, config)
    messages = [SystemMessage(content=prompt), HumanMessage(content=json.dumps(payload, ensure_ascii=False))]
    async with asyncio.timeout(600):
        if schema.__name__ != "Remotion":
            try:
                async with asyncio.timeout(100):
                    structured = await model.with_structured_output(schema, include_raw=True).ainvoke(messages)
                if structured["parsed"] is not None:
                    return structured["parsed"]
            except (BadRequestError, LengthFinishReasonError, NotImplementedError, OutputParserException, TimeoutError, ValueError):
                logger.info("Using JSON output for video stage %s", task.get("stage", schema.__name__))

        instruction = "\nReturn a single JSON object that matches this schema. " + json.dumps(schema.model_json_schema(), ensure_ascii=False)
        options = {}
        model_id = getattr(model, "model_name", "")
        if schema.__name__ == "Remotion" and isinstance(model_id, str) and "deepseek" in model_id.lower():
            # DeepSeek-compatible endpoints can spend the entire completion budget
            # on reasoning when asked for a large source file in structured output.
            options = {"extra_body": {"thinking": {"type": "disabled"}}, "response_format": {"type": "json_object"}, "max_completion_tokens": 8192}
        try:
            response = await model.ainvoke([SystemMessage(content=prompt + instruction), messages[1]], **options)
        except BadRequestError:
            if not options:
                raise
            response = await model.ainvoke([SystemMessage(content=prompt + instruction), messages[1]])
        except LengthFinishReasonError as exc:
            raise HTTPException(502, "video_remotion_output_too_long") from exc
        if not response.text.strip():
            raise ValueError("The video model returned no JSON content")
        if response.response_metadata.get("finish_reason") == "length":
            raise HTTPException(502, "video_remotion_output_too_long")
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", response.text.strip(), re.DOTALL | re.IGNORECASE)
        return schema.model_validate_json(fenced.group(1) if fenced else response.text.strip())


@asynccontextmanager
async def lifecycle(app):
    if getattr(app.state, "asset_library", None) is None:
        yield
        return

    async def authorize(owner):
        host = getattr(app.state, "agent_runs_host", None)
        load_user = getattr(host, "load_user", None)
        if load_user is None:
            raise HTTPException(403, "video_access_denied")
        user = await load_user(owner)
        if not is_active_admin(user):
            raise HTTPException(403, "video_access_denied")
        config = await asyncio.to_thread(get_app_config)
        await asyncio.to_thread(authorize_model_use, user, os.getenv("HAPPAIN_VIDEO_MODEL") or None, is_internal=False, app_config=config)

    service = Service(
        get_paths().base_dir / "video_creator",
        model=_model,
        motion=_motion,
        workspace=_workspace,
        archive=partial(_archive, app),
        download=partial(_download, app),
        authorize=authorize,
        archive_is_current=_is_r2_archive,
    )
    recovery = None
    try:
        await service.start()
        app.state.video_creator = service
        recovery = asyncio.create_task(_archive_finals_forever(app, service), name="video-final-archive")
        yield
    finally:
        app.state.video_creator = None
        if recovery is not None:
            recovery.cancel()
            with suppress(asyncio.CancelledError):
                await recovery
        await service.stop()


def _service(request):
    service = getattr(request.app.state, "video_creator", None)
    if service is None:
        raise HTTPException(503, "video_service_unavailable")
    return service


class CreateProject(BaseModel):
    request: str = Field(pattern=r"^[A-Za-z0-9_-]{16,80}$")
    theme: str = Field(min_length=1, max_length=3000)
    ratio: Literal["9:16", "16:9"]
    seconds: int = Field(strict=True, ge=75, le=180)
    bgm: str = Field(pattern=r"^[a-f0-9]{64}$")


class Decision(BaseModel):
    request: str = Field(pattern=r"^[A-Za-z0-9_-]{16,80}$")
    version: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["approve", "revise", "retry"]
    target: Literal["script", "storyboard", "remotion", "preview"] | None = None
    feedback: str | None = Field(default=None, max_length=4000)


@router.get("/status")
async def status(request: Request, owner: AssetOwner):
    _service(request)
    return {"available": True}


@router.get("/bgm")
async def list_bgm(request: Request, owner: AssetOwner):
    service = _service(request)
    rows = await asyncio.to_thread(service.store.audio, owner)
    return [{"id": row["hash"], "name": row["name"]} for row in rows]


@router.post("/bgm")
async def upload_bgm(request: Request, owner: AssetOwner):
    service = _service(request)

    if (size := request.headers.get("content-length", "")).isdigit() and int(size) > MAX_BYTES + 65536:
        raise HTTPException(413, "video_audio_too_large")
    async with request.form(max_files=1, max_fields=0) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            raise HTTPException(422, "video_audio_required")
        name = Path(file.filename.replace(chr(92), "/")).name[:180]
        data = await file.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "video_audio_too_large")
    if Path(name).suffix.lower() not in EXTENSIONS:
        raise HTTPException(422, "video_audio_format_invalid")
    return await _import_bgm(service, owner, name, data)


async def _import_bgm(service, owner, name, data, *, publish=True):
    try:
        key = await await_drained(service.upload(owner, name, data, publish=publish))
        return {"id": key, "name": name}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Video BGM analysis failed", exc_info=True)
        raise HTTPException(422, "video_audio_analysis_failed") from exc


@router.post("/bgm/from-assets/{asset_id}")
async def import_bgm(asset_id: str, request: Request, owner: AssetOwner):
    service = _service(request)
    library = await require_asset_library(request)
    name, data = await _read_audio(library, owner, asset_id)
    return await _import_bgm(service, owner, name, data, publish=False)


@router.get("/bgm/{key}")
async def listen(key: str, request: Request, owner: AssetOwner):
    service = _service(request)
    row = await asyncio.to_thread(service.store.audio, owner, key)
    if not row or not row["analysis_document"]:
        raise HTTPException(404, "video_audio_not_found")
    content = await service.download(owner, row["audio_document"])
    return Response(content, media_type=guess_type(row["name"])[0] or "application/octet-stream", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/projects")
async def projects(request: Request, owner: AssetOwner):
    return await asyncio.to_thread(_service(request).store.list_projects, owner)


@router.post("/projects")
async def create(body: CreateProject, request: Request, owner: AssetOwner):
    service = _service(request)

    if not body.theme.strip():
        raise HTTPException(422, "video_theme_required")
    user = await get_current_user_from_request(request)
    config = await asyncio.to_thread(get_app_config)
    await asyncio.to_thread(authorize_model_use, user, os.getenv("HAPPAIN_VIDEO_MODEL") or None, is_internal=False, app_config=config)
    prior = await asyncio.to_thread(service.store.find_request, owner, body.request)
    installation = prior if prior is not None else await openmotion.available_installation()
    try:
        project = await run_drained_write("Create video project", service.store.create, (Conflict,), owner, body.request, body.theme.strip(), body.ratio, body.seconds, body.bgm, installation)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        service.notify()
    return {"id": project}


async def _view(request, owner, project):
    try:
        return await asyncio.to_thread(_service(request).store.view, owner, project)
    except KeyError as exc:
        raise HTTPException(404, "video_project_not_found") from exc


@router.get("/projects/{project}")
async def project_detail(project: str, request: Request, owner: AssetOwner):
    state = await _view(request, owner, project)
    return {key: state[key] for key in ("id", "theme", "ratio", "seconds", "created", "current")} | {
        "tasks": [
            {key: task[key] for key in ("id", "stage", "status", "feedback", "error")}
            | {"output": {key: value for key, value in (task["output"] or {}).items() if key not in {"files", "components", "dependencies", "renderer", "asset_archived"}}, "source_files": list((task["output"] or {}).get("files", {}))}
            for task in state["tasks"]
        ],
        "stages": STAGES,
    }


@router.post("/projects/{project}/decisions")
async def decision(project: str, body: Decision, request: Request, owner: AssetOwner):
    service = _service(request)

    try:
        task = await run_drained_write("Decide video stage", service.store.decide, (Conflict, KeyError), owner, project, body.request, body.version, body.action, body.target, body.feedback)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "video_project_not_found") from exc
    finally:
        service.notify()
    return {"task": task}


@router.post("/projects/{project}/versions/{version}/archive")
async def archive_final(project: str, version: str, request: Request, owner: AssetOwner):
    state = await _view(request, owner, project)
    task = next((task for task in state["tasks"] if task["id"] == version), None)
    if task is None:
        raise HTTPException(404, "video_artifact_not_found")
    return await await_drained(_save_final(request.app, _service(request), owner, project, task))


@router.get("/projects/{project}/versions/{version}/{name:path}")
async def artifact(project: str, version: str, name: str, request: Request, owner: AssetOwner, download: bool = False):
    state = await _view(request, owner, project)
    task = next((task for task in state["tasks"] if task["id"] == version and task["output"]), None)
    if not task:
        raise HTTPException(404, "video_artifact_not_found")
    output = task["output"]
    available = {output.get(key) for key in ("video", "poster", "player")} | set(output.get("frames", []))
    player_asset = output.get("player") == name
    source = name.startswith("input/") and name.removeprefix("input/") in output.get("files", {})
    if name not in available and not player_asset and not source:
        raise HTTPException(404, "video_artifact_not_found")
    path = await _artifact_path(_service(request), project, version, name)
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    if player_asset:
        headers.update({"Content-Security-Policy": FRAME_POLICY, "Access-Control-Allow-Origin": "null", "Cross-Origin-Resource-Policy": "cross-origin"})
    return FileResponse(path, headers=headers, filename=path.name if download or source else None, media_type="application/octet-stream" if source else None)
