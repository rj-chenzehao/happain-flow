"""Embedded WeKnora authorization and password login."""

import json
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException

from app.gateway import weknora_bridge
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.routers import assets
from deerflow.config.credentials_key import CredentialsCipher

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HAPPAIN_ASSETS_OWNER_ID", "sole-admin")
    monkeypatch.setattr(weknora_bridge, "CONFIG_FILE", tmp_path / "weknora.json")
    monkeypatch.setattr(weknora_bridge, "LOGIN_ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(assets, "bridge", weknora_bridge.WeKnoraBridge())

    async def principal(request):
        identity = request.cookies.get("fixture_identity")
        if identity is None:
            raise HTTPException(401)
        request.state.auth_source = "pat" if request.headers.get("authorization") else AUTH_SOURCE_SESSION
        return SimpleNamespace(id=identity, system_role="member" if identity == "member" else "admin")

    monkeypatch.setattr(assets, "get_current_user_from_request", principal)
    app = FastAPI()
    app.include_router(assets.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:2026") as session:
        yield session


def authenticate(client):
    client.cookies.set("fixture_identity", "sole-admin")


async def test_owner_and_untrusted_admission(client):
    session = client
    assert (await session.get("/api/assets/status")).status_code == 401
    for identity in ("member", "other-admin"):
        session.cookies.set("fixture_identity", identity)
        assert (await session.get("/api/assets/status")).status_code == 403
    authenticate(session)
    assert (await session.get("/api/assets/status", headers={"Authorization": "Bearer pat"})).status_code == 403
    assert (await session.get("/api/assets/status")).json() == {"frame_origin": "http://localhost:2027"}
    assert (await session.get("/api/assets/entries")).status_code == 404
    assert (await session.post("/api/assets/uploads", json={})).status_code == 404
    assert (await session.get("/api/assets/weknora/bases")).status_code == 404
    assert (await session.get("/api/assets/weknora/documents/doc-1")).status_code == 404
    reply = await session.get("/api/assets/weknora/frame-admission", headers={"Host": "localhost:2027", "X-Happain-Frame": "local-nginx"})
    assert reply.status_code == 403
    assert "x-weknora-upstream" not in reply.headers


@pytest.mark.parametrize("refresh_rejected", [False, True])
@pytest.mark.parametrize("use_dotenv", [False, True])
async def test_weknora_password_login_and_refresh(client, tmp_path, monkeypatch, refresh_rejected, use_dotenv):
    session = client
    authenticate(session)
    key = "a" * 64
    admission = tmp_path / "nginx.conf"
    admission.write_text(f'default "{key}";\n', encoding="ascii")
    monkeypatch.setattr(weknora_bridge, "ADMISSION_FILE", admission)
    requests = []
    exchanges = 0
    password = "tést #$'pass=word" if use_dotenv else "test-password"
    cipher = CredentialsCipher.from_keys([Fernet.generate_key()])
    monkeypatch.setattr(weknora_bridge, "get_credentials_cipher", lambda: cipher)

    def upstream(request):
        nonlocal exchanges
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
        pytest.fail(f"Unexpected upstream request: {request.url.path}")

    transport = httpx.MockTransport(upstream)
    monkeypatch.setattr(weknora_bridge, "client", lambda base_url=weknora_bridge.UPSTREAM, **kw: httpx.AsyncClient(base_url=base_url, transport=transport, **kw))
    readiness = "/api/assets/weknora/session"
    assert (await session.get(readiness)).json() == {"detail": "weknora_login_not_configured"}
    if use_dotenv:
        weknora_bridge.CONFIG_FILE.write_text(json.dumps({"username": "old", "email": "old@example.com", "password": "old-password"}))
        dotenv = "# WeKnora 登录\nHAPPAIN_WEKNORA_USERNAME=owner\nHAPPAIN_WEKNORA_EMAIL=owner@example.com\nHAPPAIN_WEKNORA_PASSWORD=\n"
        weknora_bridge.LOGIN_ENV_FILE.write_text(dotenv, encoding="utf-8-sig")
        assert (await session.get(readiness)).json() == {"detail": "weknora_login_not_configured"}
        dotenv = dotenv.rstrip() + "'" + password.replace("'", "\\'") + "'\n"
        weknora_bridge.LOGIN_ENV_FILE.write_text(dotenv, encoding="utf-8-sig")
    else:
        weknora_bridge.CONFIG_FILE.write_text(json.dumps({"username": "owner", "email": "owner@example.com", "password": password}))
    ready = await session.get(readiness)
    assert ready.status_code == 204 and not ready.content
    assert "x-weknora-upstream" not in ready.headers
    raw = weknora_bridge.CONFIG_FILE.read_text()
    assert "upstream." not in raw
    if use_dotenv:
        assert password not in raw
        assert weknora_bridge.LOGIN_ENV_FILE.read_text(encoding="utf-8-sig") == dotenv
    assert json.loads(cipher.decrypt_text(json.loads(raw)["session"]))["access_token"] == "upstream.secret"
    headers = {"Host": "localhost:2027", "X-Happain-Frame": key}
    admitted = await session.get("/api/assets/weknora/frame-admission", headers=headers)
    assert admitted.headers["x-weknora-upstream"] == "upstream.secret"
    assets.bridge._last_issued -= 4
    for suffix in ("frame-bootstrap", "frame-refresh"):
        reply = await session.get("/api/assets/weknora/" + suffix, headers=headers)
        assert reply.status_code == 200 and "upstream.renewed" not in reply.text
        assert weknora_bridge.BROWSER_MARKER in reply.text
    renewed = await session.get("/api/assets/weknora/frame-admission", headers=headers)
    assert renewed.headers["x-weknora-upstream"] == "upstream.renewed"
    session.cookies.delete("fixture_identity")
    assert (await session.get(readiness)).status_code == 401
    assert (await session.get("/api/assets/weknora/frame-admission", headers=headers)).status_code == 401
    assert exchanges == (2 if refresh_rejected else 1)
    assert len(requests) == (3 if refresh_rejected else 2)
