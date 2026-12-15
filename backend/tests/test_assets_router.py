"""Asset shelf HTTP workflows and local WeKnora password login."""

import hashlib
import io
import json
import os
import zipfile
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException

from app.gateway import weknora_bridge
from app.gateway.asset_library import CHUNK_SIZE, MAX_ASSET_SIZE
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.csrf_middleware import CSRFMiddleware
from app.gateway.routers import assets
from deerflow.config.credentials_key import CredentialsCipher

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HAPPAIN_ASSETS_OWNER_ID", "sole-admin")
    monkeypatch.setattr(weknora_bridge, "CONFIG_FILE", tmp_path / "weknora.json")
    monkeypatch.setattr(weknora_bridge, "LOGIN_ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(assets, "get_paths", lambda: SimpleNamespace(user_dir=lambda user: tmp_path / user))
    monkeypatch.setattr(assets, "bridge", weknora_bridge.WeKnoraBridge())

    async def principal(request):
        identity = request.cookies.get("fixture_identity")
        if identity is None:
            raise HTTPException(401)
        request.state.auth_source = "pat" if request.headers.get("authorization") else AUTH_SOURCE_SESSION
        return SimpleNamespace(id=identity, system_role="member" if identity == "member" else "admin")

    monkeypatch.setattr(assets, "get_current_user_from_request", principal)
    app = FastAPI()
    app.add_middleware(CSRFMiddleware)
    app.include_router(assets.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:2026") as session:
        yield session, tmp_path / "sole-admin" / "assets"


def authenticate(client):
    client.cookies.set("fixture_identity", "sole-admin")
    client.cookies.set("csrf_token", "test-csrf")
    client.headers["X-CSRF-Token"] = "test-csrf"


async def start(session, name, size, parent=""):
    reply = await session.post("/api/assets/uploads", json={"name": name, "size": size, "parent": parent})
    assert reply.status_code == 201, reply.text
    return "/api/assets/uploads/" + reply.json()["id"]


async def chunk(session, path, offset, content, digest=None):
    return await session.patch(
        path,
        content=content,
        headers={
            "Content-Type": "application/octet-stream",
            "Upload-Offset": str(offset),
            "X-Chunk-SHA256": digest or hashlib.sha256(content).hexdigest(),
        },
    )


async def test_owner_csrf_and_untrusted_admission(client):
    session, _root = client
    assert (await session.get("/api/assets/status")).status_code == 401
    for identity in ("member", "other-admin"):
        session.cookies.set("fixture_identity", identity)
        assert (await session.get("/api/assets/status")).status_code == 403
    authenticate(session)
    assert (await session.get("/api/assets/status", headers={"Authorization": "Bearer pat"})).status_code == 403
    assert (await session.get("/api/assets/status")).json()["max_size"] == MAX_ASSET_SIZE
    assert (await session.post("/api/assets/folders", json={"name": "no csrf"}, headers={"X-CSRF-Token": "wrong"})).status_code == 403
    reply = await session.get("/api/assets/weknora/frame-admission", headers={"Host": "localhost:2027", "X-Happain-Frame": "local-nginx"})
    assert reply.status_code == 403
    assert "x-weknora-upstream" not in reply.headers


async def test_resume_replay_crash_publication_and_download(client):
    session, root = client
    authenticate(session)
    data = b"A" * CHUNK_SIZE
    path = await start(session, "中文.csv", len(data) + 2)
    first = await chunk(session, path, 0, data)
    assert first.json()["offset"] == CHUNK_SIZE
    assert (await chunk(session, path, 0, data)).json() == first.json()
    assert (await chunk(session, path, 0, b"wrong")).status_code == 409
    assert (await chunk(session, path, CHUNK_SIZE, b"OK", "0" * 64)).status_code == 422
    assert (await session.post(path + "/complete", json={})).status_code == 409
    assert (await chunk(session, path, CHUNK_SIZE, b"OK")).json()["offset"] == CHUNK_SIZE + 2
    entry_id = path.rsplit("/", 1)[1]
    (root / "files").mkdir()
    os.replace(root / "staging" / entry_id, root / "files" / entry_id)
    assert (await session.get("/api/assets/entries")).json()["items"] == []
    published = await session.post(path + "/complete", json={})
    assert published.json()["id"] == entry_id
    assert (await session.post(path + "/complete", json={})).json() == published.json()
    ranged = await session.get(f"/api/assets/entries/{entry_id}/content", headers={"Range": f"bytes={CHUNK_SIZE}-"})
    assert (ranged.status_code, ranged.content) == (206, b"OK")
    assert ranged.headers["x-content-type-options"] == "nosniff"
    archive = await session.get("/api/assets/download", params={"ids": entry_id})
    with zipfile.ZipFile(io.BytesIO(archive.content)) as files:
        assert files.read("中文.csv") == data + b"OK"


async def test_nested_trash_restore_and_active_content_download(client):
    session, _root = client
    authenticate(session)
    folder = (await session.post("/api/assets/folders", json={"name": "Docs"})).json()
    path = await start(session, "unsafe.svg", 0, folder["id"])
    child = (await session.post(path + "/complete", json={})).json()
    content = f"/api/assets/entries/{child['id']}/content"
    reply = await session.get(content)
    assert reply.headers["content-type"] == "application/octet-stream"
    assert reply.headers["content-disposition"].startswith("attachment")
    operations = "/api/assets/entries/operations"
    ids = [folder["id"], child["id"]]
    assert (await session.post(operations, json={"ids": ids, "operation": "trash"})).status_code == 204
    assert (await session.get(content)).status_code == 404
    assert (await session.get("/api/assets/entries", params={"q": "unsafe"})).json()["items"] == []
    assert (await session.post(operations, json={"ids": list(reversed(ids)), "operation": "restore"})).status_code == 204
    assert (await session.get(content)).status_code == 200
    assert (await session.get("/api/assets/entries", params={"parent": folder["id"]})).json()["items"][0]["id"] == child["id"]


@pytest.mark.parametrize("refresh_rejected", [False, True])
@pytest.mark.parametrize("use_dotenv", [False, True])
async def test_weknora_password_login_proxy_and_document_status(client, tmp_path, monkeypatch, refresh_rejected, use_dotenv):
    session, root = client
    authenticate(session)
    key = "a" * 64
    admission = tmp_path / "nginx.conf"
    admission.write_text(f'default "{key}";\n', encoding="ascii")
    monkeypatch.setattr(weknora_bridge, "ADMISSION_FILE", admission)
    requests = []
    rejected_once = False
    exchanges = 0
    password = "tést #$'pass=word" if use_dotenv else "test-password"
    cipher = CredentialsCipher.from_keys([Fernet.generate_key()])
    monkeypatch.setattr(weknora_bridge, "get_credentials_cipher", lambda: cipher)

    def upstream(request):
        nonlocal rejected_once, exchanges
        requests.append(request.url.path)
        if request.url.path.endswith("/auth/login"):
            assert "cookie" not in request.headers
            assert json.loads(request.content) == {"email": "owner@example.com", "password": password}
            exchanges += 1
            token = "upstream.secret" if exchanges == 1 else "upstream.renewed"
            return httpx.Response(200, json={"success": True, "token": token, "refresh_token": "upstream.refresh", "user": {"email": "owner@example.com", "username": "owner"}})
        if request.url.path.endswith("/refresh"):
            assert b"upstream.refresh" in request.content
            if refresh_rejected:
                return httpx.Response(401)
            return httpx.Response(200, json={"success": True, "access_token": "upstream.renewed", "refresh_token": "upstream.refresh2"})
        if request.url.path.endswith("/knowledge-bases") and not rejected_once:
            assert request.headers["authorization"] == "Bearer upstream.secret"
            rejected_once = True
            return httpx.Response(401)
        assert request.headers["authorization"] == "Bearer upstream.renewed"
        if request.url.path.endswith("/knowledge-bases"):
            return httpx.Response(200, json={"data": [{"id": "base-1", "name": "Documents"}]})
        if request.url.path.endswith("/knowledge/file"):
            assert b'filename="notes.txt"' in request.content and b"Notes" in request.content
            return httpx.Response(201, json={"data": {"id": "doc-1", "parse_status": "pending"}})
        assert request.url.path == "/api/v1/knowledge/doc-1"
        return httpx.Response(200, json={"data": {"id": "doc-1", "parse_status": "completed"}})

    transport = httpx.MockTransport(upstream)
    monkeypatch.setattr(weknora_bridge, "client", lambda base_url=weknora_bridge.UPSTREAM, **kw: httpx.AsyncClient(base_url=base_url, transport=transport, **kw))
    bases = "/api/assets/weknora/bases"
    assert (await session.get(bases)).json() == {"detail": "weknora_login_not_configured"}
    if use_dotenv:
        weknora_bridge.CONFIG_FILE.write_text(json.dumps({"username": "old", "email": "old@example.com", "password": "old-password"}))
        dotenv = "# WeKnora 登录\nHAPPAIN_WEKNORA_USERNAME=owner\nHAPPAIN_WEKNORA_EMAIL=owner@example.com\nHAPPAIN_WEKNORA_PASSWORD=\n"
        weknora_bridge.LOGIN_ENV_FILE.write_text(dotenv, encoding="utf-8-sig")
        assert (await session.get(bases)).json() == {"detail": "weknora_login_not_configured"}
        dotenv = dotenv.rstrip() + "'" + password.replace("'", "\\'") + "'\n"
        weknora_bridge.LOGIN_ENV_FILE.write_text(dotenv, encoding="utf-8-sig")
    else:
        weknora_bridge.CONFIG_FILE.write_text(json.dumps({"username": "owner", "email": "owner@example.com", "password": password}))
    assert (await session.get("/api/assets/status")).json()["weknora_configured"] is True
    assert (await session.get("/api/assets/weknora/bases")).json()[0]["id"] == "base-1"
    raw = weknora_bridge.CONFIG_FILE.read_text()
    assert "upstream." not in raw
    if use_dotenv:
        assert password not in raw
        assert weknora_bridge.LOGIN_ENV_FILE.read_text(encoding="utf-8-sig") == dotenv
    assert json.loads(cipher.decrypt_text(json.loads(raw)["session"]))["access_token"] == "upstream.renewed"
    headers = {"Host": "localhost:2027", "X-Happain-Frame": key}
    admitted = await session.get("/api/assets/weknora/frame-admission", headers=headers)
    assert admitted.headers["x-weknora-upstream"] == "upstream.renewed"
    for suffix in ("frame-bootstrap", "frame-refresh"):
        reply = await session.get("/api/assets/weknora/" + suffix, headers=headers)
        assert reply.status_code == 200 and "upstream.renewed" not in reply.text
        assert weknora_bridge.BROWSER_MARKER in reply.text
    path = await start(session, "notes.txt", 5)
    assert (await chunk(session, path, 0, b"Notes")).status_code == 200
    item = (await session.post(path + "/complete", json={})).json()
    result = await session.post(f"/api/assets/entries/{item['id']}/weknora/base-1")
    assert result.json() == {"document_id": "doc-1", "state": "pending"}
    assert (await session.get("/api/assets/weknora/documents/doc-1")).json()["state"] == "completed"
    session.cookies.delete("fixture_identity")
    assert (await session.get(bases)).status_code == 401
    assert (await session.get("/api/assets/weknora/frame-admission", headers=headers)).status_code == 401
    assert (await session.post(f"/api/assets/entries/{item['id']}/weknora/base-1")).status_code == 401
    assert exchanges == (2 if refresh_rejected else 1)
    assert len(requests) == (7 if refresh_rejected else 6)
