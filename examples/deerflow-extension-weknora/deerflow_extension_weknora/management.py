"""Administrator routes for page-managed WeKnora retrieval."""

import asyncio
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

from deerflow.config.extensions_config import extensions_config_file_lock
from deerflow.utils.file_io import await_drained
from deerflow_extension_api.auth import arequire_plugin_management
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from .config import native_id
from .managed import (
    PRESETS,
    BaseBindingInput,
    ConnectionInput,
    CreateBaseInput,
    DefaultsInput,
    DocumentInput,
    ManagedStore,
    ModelInput,
    connection_from,
    load_state,
    model_from,
    model_remote_id,
    public_model,
    public_state,
    selected_model,
    stable_model_id,
    verify_model,
    verify_saved_reranker,
)
from .upstream import UpstreamError, WeKnoraAPI

NAMESPACE = "weknora-settings"
logger = logging.getLogger(__name__)


async def _admin(request: Request):
    try:
        principal = await arequire_plugin_management(request, NAMESPACE, scope="read" if request.method == "GET" else "write")
        if not principal.is_admin or principal.is_internal:
            raise PermissionError
        return principal
    except PermissionError:
        raise HTTPException(403, "admin_required") from None


async def _body(request, schema):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > 2 * 1024 * 1024:
            raise HTTPException(413, "request_too_large")
        content.extend(chunk)
    try:
        return schema.model_validate_json(content)
    except ValidationError:
        raise HTTPException(422, "invalid_configuration") from None


async def _invoke(operation, *, write=False):
    try:
        return await (await_drained(operation) if write else operation)
    except UpstreamError as exc:
        raise HTTPException(exc.status, exc.stage) from None
    except ValueError:
        raise HTTPException(422, "invalid_configuration") from None
    except Exception as exc:
        logger.warning("WeKnora settings failed (%s)", type(exc).__name__)
        raise HTTPException(502, "weknora_unavailable") from None


def build_router(store: ManagedStore):
    router = APIRouter(prefix="/api/extensions/weknora-settings", tags=[NAMESPACE], dependencies=[Depends(_admin)])
    write_lock = asyncio.Lock()

    @asynccontextmanager
    async def serialized():
        async with write_lock:
            lock = extensions_config_file_lock(store.path.with_name("upstream-writes"))
            await asyncio.to_thread(lock.__enter__)
            try:
                yield
            finally:
                await asyncio.to_thread(lock.__exit__, None, None, None)

    async def save(state):
        await asyncio.to_thread(store.commit, state)

    def api_for(state):
        if not state["connection"]:
            raise UpstreamError("connection_required", 409)
        return WeKnoraAPI(state["connection"])

    async def connection(body, *, activate):
        async with serialized():
            state = await load_state(store)
            candidate = connection_from(body, state["connection"])
            await WeKnoraAPI(candidate).test_connection()
            if not activate:
                return {"ok": True}
            old = state["connection"]
            if old and (old["base_url"], old["tenant_id"]) != (candidate["base_url"], candidate["tenant_id"]):
                state.update(models={}, defaults=None, bases={}, pending_bases={})
            state["connection"] = candidate
            state.setdefault("identity_key", uuid4().hex)
            await save(state)
            return public_state(state)

    @router.get("")
    async def settings():
        async def get():
            state = public_state(await load_state(store))
            state["presets"] = {kind: [{"id": ident, "label": preset.label, "base_url": preset.url} for ident, preset in entries.items()] for kind, entries in PRESETS.items()}
            return state

        return await _invoke(get())

    @router.post("/connection/test")
    async def test_connection(request: Request):
        return await _invoke(connection(await _body(request, ConnectionInput), activate=False), write=True)

    @router.put("/connection")
    async def save_connection(request: Request):
        return await _invoke(connection(await _body(request, ConnectionInput), activate=True), write=True)

    async def model(body, *, activate):
        async with serialized():
            state = await load_state(store)
            api = api_for(state)
            row = model_from(body)
            row["dimension"] = await verify_model(api, row)
            if not activate:
                return {"dimension": row["dimension"]}
            ident = stable_model_id(state, row)
            row["remote_id"] = await model_remote_id(api, ident, row)
            if row["kind"] == "rerank":
                await verify_saved_reranker(api, row["remote_id"])
            state["models"][ident] = row
            await save(state)
            return public_model(ident, row)

    @router.post("/models/test")
    async def test_model(request: Request):
        return await _invoke(model(await _body(request, ModelInput), activate=False), write=True)

    @router.post("/models")
    async def add_model(request: Request):
        return await _invoke(model(await _body(request, ModelInput), activate=True), write=True)

    @router.put("/defaults")
    async def defaults(request: Request):
        body = await _body(request, DefaultsInput)

        async def apply():
            async with serialized():
                state = await load_state(store)
                api = api_for(state)
                for kind, ident in body.model_dump().items():
                    row = selected_model(state, ident, kind)
                    await api.request("GET", f"/models/{row['remote_id']}", stage="model_readback")
                state["defaults"] = body.model_dump()
                await save(state)
                return public_state(state)

        return await _invoke(apply(), write=True)

    @router.get("/bases")
    async def bases():
        async def get():
            state = await load_state(store)
            rows = await api_for(state).request("GET", "/knowledge-bases", stage="list_bases", retrieval=True)
            return {
                "bases": [
                    {
                        "id": native_id(row["id"]),
                        "name": str(row["name"])[:256],
                        "type": row.get("type"),
                        "embedding": row.get("embedding_model_id"),
                        "rerank": state["bases"].get(row["id"], {}).get("rerank"),
                        "shared": state["bases"].get(row["id"], {}).get("shared", False),
                    }
                    for row in (rows or [])
                ]
            }

        return await _invoke(get())

    @router.post("/bases")
    async def create_base(request: Request, principal=Depends(_admin)):
        body = await _body(request, CreateBaseInput)

        async def create():
            async with serialized():
                state = await load_state(store)
                api = api_for(state)
                defaults = state["defaults"]
                if not defaults:
                    raise UpstreamError("defaults_required", 409)
                pending = state["pending_bases"].get(body.request_id)
                if pending and (pending["name"], pending["owner"]) != (body.name, principal.user_id):
                    raise UpstreamError("create_conflict", 409)
                if pending is None:
                    embedding = body.embedding or defaults["embedding"]
                    rerank = body.rerank or defaults["rerank"]
                    selected_model(state, embedding, "embedding")
                    selected_model(state, rerank, "rerank")
                    pending = {"name": body.name, "owner": principal.user_id, "embedding": embedding, "rerank": rerank}
                    state["pending_bases"][body.request_id] = pending
                    await save(state)
                if pending.get("completed"):
                    return {"id": body.request_id}
                embedding = selected_model(state, pending["embedding"], "embedding")
                # A client-assigned ID makes the uncertain create recoverable.
                remote = None
                try:
                    remote = await api.request("GET", f"/knowledge-bases/{body.request_id}", stage="base_readback")
                except UpstreamError as exc:
                    if exc.status != 404:
                        raise
                if remote is None:
                    remote = await api.request(
                        "POST",
                        "/knowledge-bases",
                        stage="base_create",
                        json={
                            "id": body.request_id,
                            "name": body.name,
                            "type": "document",
                            "embedding_model_id": embedding["remote_id"],
                        },
                    )
                if (remote.get("id"), remote.get("name"), remote.get("embedding_model_id")) != (body.request_id, body.name, embedding["remote_id"]):
                    raise UpstreamError("create_conflict", 409)
                state["bases"][body.request_id] = {"rerank": pending["rerank"], "owner": principal.user_id}
                pending["completed"] = True
                await save(state)
                return {"id": body.request_id}

        return await _invoke(create(), write=True)

    @router.put("/bases/{base}/models")
    async def bind_models(base: str, request: Request, principal=Depends(_admin)):
        body = await _body(request, BaseBindingInput)

        async def bind():
            base_id = native_id(base)
            async with serialized():
                state = await load_state(store)
                api = api_for(state)
                await api.request("GET", f"/knowledge-bases/{base_id}", stage="base_readback", retrieval=True)
                rerank = selected_model(state, body.rerank, "rerank") if body.rerank else None
                if rerank:
                    await api.request("GET", f"/models/{rerank['remote_id']}", stage="model_readback")
                if body.embedding:
                    if body.model_fields_set != {"embedding"}:
                        raise UpstreamError("invalid_configuration", 422)
                    embedding = selected_model(state, body.embedding, "embedding")
                    await api.request("PATCH", f"/knowledge-bases/{base_id}/embedding-model", stage="embedding_binding", json={"embedding_model_id": embedding["remote_id"]})
                    current = await api.request("GET", f"/knowledge-bases/{base_id}", stage="embedding_binding", retrieval=True)
                    if current.get("embedding_model_id") != embedding["remote_id"]:
                        raise UpstreamError("embedding_binding", 409)
                updates = body.model_dump(exclude_unset=True, exclude={"embedding"})
                if updates:
                    binding = state["bases"].setdefault(base_id, {"owner": principal.user_id})
                    binding.update(updates)
                    await save(state)
                return {"ok": True}

        return await _invoke(bind(), write=True)

    @router.post("/bases/{base}/documents")
    async def add_document(base: str, request: Request):
        body = await _body(request, DocumentInput)

        async def ingest():
            base_id = native_id(base)
            api = api_for(await load_state(store))
            await api.request("GET", f"/knowledge-bases/{base_id}", stage="base_readback", retrieval=True)
            row = await api.request(
                "POST",
                f"/knowledge-bases/{base_id}/knowledge/manual",
                stage="document_ingest",
                json={
                    "title": body.title,
                    "content": body.content,
                    "status": "publish",
                },
            )
            if not isinstance(row, dict):
                raise UpstreamError("document_ingest")
            return {"id": native_id(row["id"]), "parse_status": row.get("parse_status")}

        return await _invoke(ingest(), write=True)

    @router.get("/bases/{base}/documents/{document}")
    async def document_status(base: str, document: str):
        async def status():
            base_id, document_id = native_id(base), native_id(document)
            api = api_for(await load_state(store))
            await api.request("GET", f"/knowledge-bases/{base_id}", stage="base_readback", retrieval=True)
            row = await api.request("GET", f"/knowledge/{document_id}", stage="document_status", retrieval=True)
            if row.get("knowledge_base_id") != base_id:
                raise UpstreamError("document_status", 404)
            return {"id": document_id, "parse_status": row.get("parse_status")}

        return await _invoke(status())

    return router
