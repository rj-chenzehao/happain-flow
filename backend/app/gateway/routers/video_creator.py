"""Gateway adapter for the independently installed video production package."""

import asyncio
import base64
import importlib.util
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from app.gateway import openmotion, weknora_bridge
from app.gateway.authz import authorize_model_use
from app.gateway.deps import get_current_user_from_request
from app.gateway.persistent_writes import run_drained_write
from app.gateway.routers.assets import AssetOwner
from deerflow.config.app_config import get_app_config
from deerflow.config.paths import get_paths
from deerflow.utils.assembly_io import run_assembly
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/video-creator", tags=["video-creator"])
FRAME_POLICY = "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
MAX_BGM_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_BYTES = 4 * ((MAX_BGM_BYTES + 2) // 3) + 4096


async def _weknora(owner, method, path, **kwargs):
    try:
        async with weknora_bridge.client(timeout=75) as client:
            for refresh in (False, True):
                token = await weknora_bridge.bridge.token(owner, force_refresh=refresh)
                response = await client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
                if response.status_code != 401:
                    return response
    except httpx.HTTPError as exc:
        raise HTTPException(502, "weknora_video_asset_unavailable") from exc
    raise HTTPException(502, "weknora_video_asset_unavailable")


async def _archive(owner, filename, data, metadata):
    kb = os.getenv("HAPPAIN_VIDEO_WEKNORA_KB", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", kb):
        raise HTTPException(503, "weknora_video_kb_not_configured")
    if metadata["asset_kind"] == "video_bgm":
        # WeKnora treats native audio documents as speech transcription jobs.
        # Store the original bytes losslessly in a regular archive document.
        def encode():
            return json.dumps({"format": "happain-video-bgm/v1", "filename": filename, "sha256": metadata["sha256"], "audio": base64.b64encode(data).decode("ascii")}, ensure_ascii=False).encode("utf-8")

        archive = await asyncio.to_thread(encode)
        archive_name = f"audio-{metadata['sha256']}.json"
    else:
        archive, archive_name = data, filename
    response = await _weknora(owner, "POST", f"/api/v1/knowledge-bases/{kb}/knowledge/file", files={"file": (archive_name, archive, "application/json")}, data={"metadata": json.dumps(metadata)})
    if response.is_success or response.status_code == 409:
        result = response.json().get("data") or {}
        if isinstance(result, dict) and isinstance(result.get("id"), str):
            return result["id"]
    logger.warning("WeKnora rejected %s archive with status %s", metadata["asset_kind"], response.status_code)
    raise HTTPException(502, "weknora_video_archive_failed")


async def _download(owner, document, *, raw=False):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", document):
        raise HTTPException(502, "weknora_video_asset_unavailable")
    try:
        async with weknora_bridge.client(timeout=75) as client:
            for refresh in (False, True):
                token = await weknora_bridge.bridge.token(owner, force_refresh=refresh)
                async with client.stream("GET", f"/api/v1/knowledge/{document}/download", headers={"Authorization": f"Bearer {token}"}) as response:
                    if response.status_code == 401 and not refresh:
                        continue
                    if not response.is_success:
                        break
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_ARCHIVE_BYTES:
                            raise HTTPException(502, "weknora_video_asset_unavailable")
                    if raw:
                        return bytes(data)

                    def decode():
                        from hashlib import sha256

                        if data[:1] != b"{":
                            return bytes(data)
                        record = json.loads(data)
                        if record.get("format") != "happain-video-bgm/v1":
                            raise ValueError("Unknown video archive format")
                        audio = base64.b64decode(record["audio"], validate=True)
                        if len(audio) > MAX_BGM_BYTES or sha256(audio).hexdigest() != record["sha256"]:
                            raise ValueError("Audio archive failed integrity validation")
                        return audio

                    try:
                        return await asyncio.to_thread(decode)
                    except (ValueError, KeyError, TypeError) as exc:
                        raise HTTPException(502, "weknora_video_asset_unavailable") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "weknora_video_asset_unavailable") from exc
    raise HTTPException(502, "weknora_video_asset_unavailable")


async def _motion(task, tool, args):
    if task["owner"] != os.getenv("HAPPAIN_ASSETS_OWNER_ID", "").strip():
        raise HTTPException(403, "video_access_denied")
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

    if task["owner"] != os.getenv("HAPPAIN_ASSETS_OWNER_ID", "").strip():
        raise HTTPException(403, "video_access_denied")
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
    if importlib.util.find_spec("happain_video_creator") is None or not os.getenv("HAPPAIN_VIDEO_WEKNORA_KB"):
        yield
        return
    from happain_video_creator.service import Service

    async def authorize(owner):
        host = getattr(app.state, "agent_runs_host", None)
        load_user = getattr(host, "load_user", None)
        if owner != os.getenv("HAPPAIN_ASSETS_OWNER_ID", "").strip() or load_user is None:
            raise HTTPException(403, "video_access_denied")
        user = await load_user(owner)
        if user is None or user.system_role != "admin" or user.disabled or user.needs_setup:
            raise HTTPException(403, "video_access_denied")
        config = await asyncio.to_thread(get_app_config)
        await asyncio.to_thread(authorize_model_use, user, os.getenv("HAPPAIN_VIDEO_MODEL") or None, is_internal=False, app_config=config)

    service = Service(get_paths().base_dir / "video_creator", model=_model, motion=_motion, workspace=_workspace, archive=_archive, download=_download, authorize=authorize)
    try:
        await service.start()
        app.state.video_creator = service
        yield
    finally:
        app.state.video_creator = None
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
    from happain_video_creator.audio import EXTENSIONS, MAX_BYTES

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
    try:
        key = await await_drained(service.upload(owner, name, data))
        return {"id": key, "name": name}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Video BGM analysis failed", exc_info=True)
        raise HTTPException(422, "video_audio_analysis_failed") from exc


@router.get("/bgm/{key}")
async def listen(key: str, request: Request, owner: AssetOwner):
    service = _service(request)
    row = await asyncio.to_thread(service.store.audio, owner, key)
    if not row or not row["analysis_document"]:
        raise HTTPException(404, "video_audio_not_found")
    from mimetypes import guess_type

    content = await _download(owner, row["audio_document"])
    return Response(content, media_type=guess_type(row["name"])[0] or "application/octet-stream", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/projects")
async def projects(request: Request, owner: AssetOwner):
    return await asyncio.to_thread(_service(request).store.list_projects, owner)


@router.post("/projects")
async def create(body: CreateProject, request: Request, owner: AssetOwner):
    service = _service(request)
    from happain_video_creator.store import Conflict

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
    from happain_video_creator.store import STAGES

    state = await _view(request, owner, project)
    return {key: state[key] for key in ("id", "theme", "ratio", "seconds", "created", "current")} | {
        "tasks": [
            {key: task[key] for key in ("id", "stage", "status", "feedback", "error")}
            | {"output": {key: value for key, value in (task["output"] or {}).items() if key not in {"files", "components", "dependencies", "renderer"}}, "source_files": list((task["output"] or {}).get("files", {}))}
            for task in state["tasks"]
        ],
        "stages": STAGES,
    }


@router.post("/projects/{project}/decisions")
async def decision(project: str, body: Decision, request: Request, owner: AssetOwner):
    service = _service(request)
    from happain_video_creator.store import Conflict

    try:
        task = await run_drained_write("Decide video stage", service.store.decide, (Conflict, KeyError), owner, project, body.request, body.version, body.action, body.target, body.feedback)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "video_project_not_found") from exc
    finally:
        service.notify()
    return {"task": task}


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
    service = _service(request)

    def resolve():
        root = service.root / "projects" / project / version
        path = (root / name).resolve()
        return path if path.is_relative_to(root.resolve()) and path.is_file() else None

    path = await asyncio.to_thread(resolve)
    if path is None:
        raise HTTPException(404, "video_artifact_not_found")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    if player_asset:
        headers.update({"Content-Security-Policy": FRAME_POLICY, "Access-Control-Allow-Origin": "null", "Cross-Origin-Resource-Policy": "cross-origin"})
    return FileResponse(path, headers=headers, filename=path.name if download or source else None, media_type="application/octet-stream" if source else None)
