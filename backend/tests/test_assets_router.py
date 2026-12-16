"""Drive the real Gateway asset routes and SQLite catalog with an R2 transport double."""

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import pytest_asyncio
from botocore.awsrequest import AWSResponse
from fastapi import FastAPI, Request
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.asset_library import AssetLibrary
from app.gateway.asset_objects import R2Objects
from app.gateway.creator_access import asset_owner
from app.gateway.routers.assets import router
from deerflow.persistence.models.asset import AssetRow


class _RawResponse(BytesIO):
    def stream(self, amount=2**16, decode_content=False):
        while chunk := self.read(amount):
            yield chunk


class _S3Transport:
    def __init__(self):
        self.files = {}
        self.multipart = {}
        self.requests = []
        self.fail_delete = False

    def send(self, request):
        url = httpx.URL(request.url)
        key = url.path.removeprefix("/bucket/")
        self.requests.append((request.method, key, dict(url.params)))
        assert "Authorization" in request.headers

        def respond(status, data=b"", **headers):
            return AWSResponse(request.url, status, {"Content-Length": str(len(data)), **headers}, _RawResponse(data))

        if "uploads" in url.params:
            if request.method == "GET":
                names = [name for name in self.multipart if name.startswith(url.params["prefix"])]
                records = "".join(f"<Upload><Key>{name}</Key><UploadId>test-upload</UploadId></Upload>" for name in names)
                return respond(200, f"<ListMultipartUploadsResult><IsTruncated>false</IsTruncated>{records}</ListMultipartUploadsResult>".encode())
            self.multipart[key] = {}
            return respond(200, b"<InitiateMultipartUploadResult><UploadId>test-upload</UploadId></InitiateMultipartUploadResult>")
        if "partNumber" in url.params:
            data = request.body.read() if hasattr(request.body, "read") else request.body
            self.multipart[key][int(url.params["partNumber"])] = data
            return respond(200, ETag='"part"')
        if "uploadId" in url.params and request.method == "POST":
            self.files[key] = b"".join(value for _, value in sorted(self.multipart.pop(key).items()))
            return respond(200, b"<CompleteMultipartUploadResult><ETag>complete</ETag></CompleteMultipartUploadResult>")
        if "uploadId" in url.params:
            self.multipart.pop(key, None)
            return respond(204)
        if request.method == "PUT":
            self.files[key] = request.body.read() if hasattr(request.body, "read") else request.body
            return respond(200, ETag='"file"')
        if request.method == "DELETE":
            if self.fail_delete:
                return respond(403, b"<Error><Code>AccessDenied</Code></Error>")
            self.files.pop(key, None)
            return respond(204)
        data = self.files.get(key)
        if data is None:
            return respond(404, b"<Error><Code>NoSuchKey</Code></Error>")
        if byte_range := request.headers.get("Range"):
            start, end = map(int, byte_range.decode().removeprefix("bytes=").split("-"))
            return respond(206, data[start : end + 1], **{"Content-Range": f"bytes {start}-{end}/{len(data)}"})
        return respond(200, data)


@pytest_asyncio.fixture
async def environment(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'assets.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(AssetRow.__table__.create)
    settings = SimpleNamespace(bucket="bucket", prefix="happain-flow/assets/", endpoint="https://fixture.r2.cloudflarestorage.com", region="auto")
    objects = await asyncio.to_thread(R2Objects, settings, "1234", "5678")
    transport = _S3Transport()
    objects.client._endpoint.http_session.send = transport.send
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    library = AssetLibrary(sessions, objects)
    app = FastAPI()
    app.state.asset_library = library
    app.include_router(router)

    async def owner(request: Request):
        return request.headers.get("test-owner", "alice")

    app.dependency_overrides[asset_owner] = owner
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, transport, library
    await objects.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_library_and_creators_use_the_signed_in_admin(environment, monkeypatch):
    from app.gateway.auth import create_access_token
    from app.gateway.auth.config import AuthConfig
    from app.gateway.auth.models import User
    from app.gateway.auth_middleware import AuthMiddleware
    from app.gateway.routers import music_creator, video_creator
    from deerflow.config.authorization_config import AuthorizationConfig

    _, _, library = environment
    admin = User(email="owner@example.com", system_role="admin")
    other = User(email="other@example.com", system_role="admin")
    member = User(email="member@example.com")
    admin_id = str(admin.id)
    users = {str(user.id): user for user in (admin, other, member)}
    monkeypatch.setattr("app.gateway.deps.get_local_provider", lambda: SimpleNamespace(get_user=AsyncMock(side_effect=users.get)))
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="asset-test-secret-only-in-test-0123456789"))
    monkeypatch.setattr("app.gateway.authz._get_route_authorization_config", lambda: AuthorizationConfig())
    monkeypatch.delenv("DEER_FLOW_AUTH_DISABLED", raising=False)

    async def analyze(chunks):
        return {"audio": b"".join([chunk async for chunk in chunks]).decode()}

    async def upload_bgm(owner, name, data, *, publish):
        assert (owner, name, data, publish) == (admin_id, "sample.mp3", b"audio", False)
        return "audio-hash"

    audio = ModuleType("happain_video_creator.audio")
    audio.MAX_BYTES = 1024
    audio.EXTENSIONS = {".mp3"}
    monkeypatch.setitem(sys.modules, audio.__name__, audio)
    monkeypatch.setattr(music_creator, "_analyze", analyze)
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.asset_library = library
    app.state.video_creator = SimpleNamespace(upload=upload_bgm)
    for feature_router in (router, music_creator.router, video_creator.router):
        app.include_router(feature_router)

    paths = ("/api/assets/status", "/api/music-creator/status", "/api/video-creator/status")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
        for path in paths:
            assert (await api.get(path)).status_code == 401
        api.cookies.set("access_token", "invalid")
        for path in paths:
            assert (await api.get(path)).status_code == 401
        api.cookies.set("access_token", create_access_token(str(member.id)))
        for path in paths:
            response = await api.get(path)
            assert response.status_code == 403
            assert response.json()["detail"] == "assets_access_denied"
        api.cookies.set("access_token", create_access_token(admin_id))
        for path in paths:
            assert (await api.get(path)).json() == {"available": True}
        upload = await api.post("/api/assets", params={"name": "sample.mp3"}, content=b"audio")
        assert upload.status_code == 201, upload.text
        asset_id = upload.json()["id"]
        assert (await api.post(f"/api/music-creator/analyze-asset/{asset_id}")).json() == {"audio": "audio"}
        assert (await api.post(f"/api/video-creator/bgm/from-assets/{asset_id}")).json() == {"id": "audio-hash", "name": "sample.mp3"}

        api.cookies.set("access_token", create_access_token(str(other.id)))
        assert (await api.get(f"/api/assets/{asset_id}/content")).status_code == 404
        assert (await api.post(f"/api/music-creator/analyze-asset/{asset_id}")).status_code == 404
        assert (await api.post(f"/api/video-creator/bgm/from-assets/{asset_id}")).status_code == 404


@pytest.mark.asyncio
async def test_private_library_lifecycle_and_ranges(environment):
    api, transport, _ = environment
    folder = (await api.post("/api/assets/folders", json={"name": "场景"})).json()
    upload = await api.post("/api/assets", params={"name": "音乐.mp3", "parent_id": folder["id"]}, content=b"abcdef")
    assert upload.status_code == 201, upload.text
    item = upload.json()
    base = "/api/assets/" + item["id"]
    assert item["category"] == "audio"
    assert (await api.get("/api/assets", params={"q": "音乐"})).json()["items"] == [item]
    listing = (await api.get("/api/assets", params={"parent_id": folder["id"]})).json()
    assert listing["breadcrumbs"] == [{"id": folder["id"], "name": folder["name"]}]
    assert (await api.get("/api/assets", params={"kind": "audio", "include_folders": True})).json()["items"] == [folder]
    assert (await api.get("/api/assets", params={"q": "音乐"}, headers={"test-owner": "other"})).json()["total"] == 0
    assert (await api.get(base + "/content", headers={"test-owner": "other"})).status_code == 404
    assert (await api.patch(base, json={"parent_id": None}, headers={"test-owner": "other"})).status_code == 404

    response = await api.get(base + "/content", headers={"Range": "bytes=-2"})
    assert (response.status_code, response.content, response.headers["content-range"]) == (206, b"ef", "bytes 4-5/6")
    assert response.headers["content-type"] == "audio/mpeg"
    assert (await api.get(base + "/content", headers={"Range": "bytes=6-"})).status_code == 416
    assert (await api.head(base + "/content")).headers["content-length"] == "6"

    duplicate = await api.post("/api/assets", params={"name": "音乐.MP3", "parent_id": folder["id"]}, content=b"x")
    assert duplicate.status_code == 409
    folder_url = "/api/assets/" + folder["id"]
    assert (await api.patch(folder_url, json={"parent_id": folder["id"]})).status_code == 409
    assert (await api.delete(folder_url)).status_code == 204
    assert (await api.get(base + "/content")).status_code == 404
    assert len(transport.files) == 1
    assert (await api.post(folder_url + "/restore")).status_code == 200
    assert (await api.patch(base, json={"name": "新.mp3", "parent_id": None})).json()["name"] == "新.mp3"
    assert (await api.get(base + "/content")).content == b"abcdef"

    assert (await api.delete(base)).status_code == 204
    transport.fail_delete = True
    assert (await api.delete(base, params={"permanent": True})).status_code == 503
    assert (await api.get("/api/assets", params={"trash": True})).json()["items"][0]["state"] == "purging"
    assert (await api.post(base + "/restore")).status_code == 404
    transport.fail_delete = False
    await environment[2].recover()
    assert (await api.get(base)).status_code == 404
    assert not transport.files


@pytest.mark.asyncio
async def test_multipart_and_interrupted_upload(environment, monkeypatch):
    api, transport, library = environment
    monkeypatch.setattr("app.gateway.asset_objects.PART_SIZE", 4)
    uploaded = await api.post("/api/assets", params={"name": "diagram.svg"}, content=b"123456789")
    assert uploaded.status_code == 201, uploaded.text
    content = await api.get("/api/assets/" + uploaded.json()["id"] + "/content")
    assert content.content == b"123456789"
    assert content.headers["content-disposition"].startswith("attachment")
    assert not transport.multipart

    async def interrupted():
        yield b"1234567"
        raise RuntimeError("simulated client disconnect")

    with pytest.raises(RuntimeError, match="simulated client disconnect"):
        await library.import_file("alice", "partial.mp4", interrupted())
    assert not transport.multipart
    assert len(transport.files) == 1
    assert (await api.get("/api/assets")).json()["total"] == 1
    assert any(method == "DELETE" and "uploadId" in params for method, _, params in transport.requests)


@pytest.mark.asyncio
async def test_parallel_name_claim_and_backend_source_deduplication(environment):
    api, transport, library = environment
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_chunks():
        started.set()
        await release.wait()
        yield b"persisted"

    task = asyncio.create_task(library.import_file("alice", "clip.mp4", slow_chunks(), source="video", source_ref="version1"))
    try:
        await started.wait()
        assert (await api.post("/api/assets", params={"name": "clip.mp4"}, content=b"second")).status_code == 409
        assert (await api.get("/api/assets")).json()["total"] == 0
    finally:
        release.set()
        item = await task
    duplicate = await library.import_file("alice", "clip.mp4", slow_chunks(), source="video", source_ref="version1")
    assert duplicate["id"] == item["id"]
    assert len(transport.files) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("upload_id", ["test-upload", ""])
async def test_recovery_cleans_expired_multipart_after_restart(environment, upload_id):
    api, transport, library = environment
    expired = datetime.now(UTC) - timedelta(hours=2)
    object_key = library.objects.key("expired")
    transport.multipart[object_key] = {1: b"unfinished"}
    transport.files[object_key] = b"uncertain completion"
    async with library.sessions.begin() as session:
        session.add(
            AssetRow(
                id="expired",
                owner_id="alice",
                kind="file",
                name="expired",
                name_key="expired",
                source="upload",
                state="uploading",
                hidden=False,
                object_key=object_key,
                object_store=library.objects.identity,
                upload_id=upload_id,
                created_at=expired,
                updated_at=expired,
            )
        )
    await AssetLibrary(library.sessions, library.objects).recover()
    assert not transport.multipart
    assert not transport.files
    assert (await api.post("/api/assets", params={"name": "expired"}, content=b"new")).status_code == 201


@pytest.mark.asyncio
async def test_upload_request_id_retry_after_lost_response(environment):
    api, transport, _ = environment
    params = {"name": "source.png", "request_id": "a86d9710-1166-455a-b9df-514d938703ea"}
    first = await api.post("/api/assets", params=params, content=b"one")
    assert (await api.post("/api/assets", params=params, content=b"one")).json() == first.json()
    assert (await api.post("/api/assets", params=params | {"name": "another.png"}, content=b"two")).status_code == 409
    assert len(transport.files) == 1


@pytest.mark.asyncio
async def test_video_archives_keep_business_audio_after_library_purge(environment, tmp_path):
    from app.gateway.routers.video_creator import _archive, _archive_final, _download

    api, transport, library = environment
    app = SimpleNamespace(state=SimpleNamespace(asset_library=library))
    document = await _archive(app, "alice", "intro.mp3", b"audio", {"asset_kind": "video_bgm"})
    listing = (await api.get("/api/assets", params={"source": "video"})).json()["items"]
    assert len(listing) == 1
    assert (await api.delete(f"/api/assets/{listing[0]['id']}")).status_code == 204
    assert (await api.delete(f"/api/assets/{listing[0]['id']}?permanent=true")).status_code == 204
    assert await _download(app, "alice", document) == b"audio"
    assert (await api.get(f"/api/assets/{document.removeprefix('r2-')}/content")).status_code == 404

    project, version = "video-project", "a" * 32
    output = tmp_path / "projects" / project / version / "final.mp4"
    await asyncio.to_thread(output.parent.mkdir, parents=True)
    await asyncio.to_thread(output.write_bytes, b"final")
    task = {"id": version, "stage": "final", "status": "complete", "output": {"video": output.name}}
    service = SimpleNamespace(root=tmp_path)
    assert await _archive_final(app, service, "alice", project, task) == {"status": "archived"}
    asset = (await api.get("/api/assets", params={"kind": "video"})).json()["items"][0]
    assert (await api.get(f"/api/assets/{asset['id']}/content")).content == b"final"
    assert await _archive_final(app, service, "alice", project, task) == {"status": "archived"}
    assert len(transport.files) == 2


@pytest.mark.asyncio
async def test_video_archive_scan_uses_project_owner_and_rechecks_suspension(environment, monkeypatch, tmp_path):
    from app.gateway.auth.models import User
    from app.gateway.routers import video_creator

    _, _, library = environment
    user = User(email="video@example.com", system_role="admin")
    owner = str(user.id)
    repository = SimpleNamespace(list_users=AsyncMock(return_value=[user]), get_user_by_id=AsyncMock(return_value=user.model_copy(update={"disabled": True})))
    monkeypatch.setattr(video_creator, "get_user_repository", lambda: repository)
    app = SimpleNamespace(state=SimpleNamespace(asset_library=library))
    project, version = "video-project", "b" * 32
    output = tmp_path / "projects" / project / version / "final.mp4"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"final")
    task = {"id": version, "stage": "final", "status": "complete", "output": {"video": output.name}}

    def unarchived_finals(owner_id):
        assert owner_id == owner
        return [task | {"project": project}]

    mark_archived = Mock()
    service = SimpleNamespace(root=tmp_path, store=SimpleNamespace(unarchived_finals=unarchived_finals, mark_archived=mark_archived))
    await video_creator._archive_completed_projects(app, service)
    repository.get_user_by_id.assert_awaited_once_with(owner)
    listing = dict(parent_id=None, q=None, kind="video", source=None, trash=False, offset=0, limit=10)
    assert (await library.list(owner, **listing))["total"] == 0

    repository.get_user_by_id.return_value = user
    await video_creator._archive_completed_projects(app, service)
    assert (await library.list(owner, **listing))["total"] == 1
    mark_archived.assert_called_once_with(version)


@pytest.mark.asyncio
async def test_suno_requires_confirmation_before_fetching_download(environment, monkeypatch):
    from uuid import UUID

    from app.gateway.routers import music_creator

    api, transport, library = environment
    clip_id = UUID("7ab353eb-1fe8-464f-a2d6-ffd8d3671f1e")
    confirmations = []

    async def suno(owner, tool, args):
        assert (owner, tool, args["id"]) == ("alice", "audio-download", str(clip_id))
        confirmations.append(args["confirm"])
        if not args["confirm"]:
            return {"status": "requires_credit"}
        return {"status": "ok", "url": "https://cdn1.suno.ai/signed/track.mp3"}

    async def fetch(req):
        assert req.url.host == "cdn1.suno.ai" and "authorization" not in req.headers
        return httpx.Response(200, content=b"music", headers={"content-type": "audio/mpeg"})

    original_client = httpx.AsyncClient
    monkeypatch.setattr(music_creator, "_suno", suno)
    monkeypatch.setattr(music_creator.httpx, "AsyncClient", lambda **kw: original_client(transport=httpx.MockTransport(fetch), **kw))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(asset_library=library)))
    assert await music_creator.save_clip(clip_id, music_creator.SaveClip(), request, "alice") == {"status": "requires_credit"}
    assert not transport.files
    saved = await music_creator.save_clip(clip_id, music_creator.SaveClip(confirm=True), request, "alice")
    assert (await api.get(f"/api/assets/{saved['asset']['id']}/content")).content == b"music"
    assert confirmations == [False, True]
