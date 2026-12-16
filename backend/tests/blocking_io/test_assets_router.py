"""R2 calls and response stream reads leave the Gateway event loop free."""

import asyncio
from threading import get_ident
from types import SimpleNamespace

import pytest
from botocore.awsrequest import AWSResponse

from app.gateway.asset_objects import R2Objects, object_chunks


@pytest.mark.asyncio
async def test_r2_transport_and_body_stay_off_loop(monkeypatch, tmp_path):
    settings = SimpleNamespace(bucket="bucket", prefix="assets/", endpoint="https://fixture.r2.cloudflarestorage.com", region="auto")
    objects = await asyncio.to_thread(R2Objects, settings, "testing", "testing")
    loop_thread = get_ident()
    path = tmp_path / "object"

    class Body:
        def __init__(self):
            self.consumed = False

        def read(self, _amount=None):
            assert get_ident() != loop_thread
            if self.consumed:
                return b""
            self.consumed = True
            return path.read_bytes()

        def stream(self):
            return iter(())

        def close(self):
            assert get_ident() != loop_thread

    def send(request):
        assert get_ident() != loop_thread
        if request.method == "PUT":
            path.write_bytes(request.body.read())
            return AWSResponse(request.url, 200, {"Content-Length": "0"}, Body())
        return AWSResponse(request.url, 200, {"Content-Length": "4"}, Body())

    monkeypatch.setattr(objects.client._endpoint.http_session, "send", send)

    async def chunks():
        yield b"data"

    async def checkpoint(_upload_id):
        return None

    key = objects.key("sample")
    try:
        assert await objects.put(key, "text/plain", chunks(), checkpoint) == 4
        result = await objects.open(key, 4, None)
        assert [chunk async for chunk in object_chunks(result["Body"])] == [b"data"]
        await asyncio.to_thread(result["Body"].close)
    finally:
        await objects.close()
