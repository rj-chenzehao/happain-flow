"""Bounded WeKnora HTTP operations for administrator settings."""

import asyncio
import json
from typing import Any

import httpx


class UpstreamError(RuntimeError):
    def __init__(self, stage: str, status: int = 502):
        self.stage = stage
        self.status = status
        super().__init__(stage)


class WeKnoraAPI:
    def __init__(self, connection: dict, *, transport: httpx.AsyncBaseTransport | None = None):
        self.connection = connection
        self.transport = transport

    async def request(self, method: str, path: str, *, stage: str, retrieval: bool = False, expected: int | None = None, **kwargs: Any):
        key = self.connection["retrieve_key" if retrieval else "manage_key"]
        try:
            async with (
                asyncio.timeout(20),
                await asyncio.to_thread(
                    httpx.AsyncClient,
                    base_url=self.connection["base_url"],
                    headers={"X-API-Key": key, "X-Tenant-ID": self.connection["tenant_id"]},
                    timeout=15,
                    follow_redirects=False,
                    trust_env=False,
                    transport=self.transport,
                ) as client,
                client.stream(method, f"/api/v1{path}", **kwargs) as response,
            ):
                if expected == response.status_code:
                    return None
                if not response.is_success or expected is not None:
                    status = response.status_code
                    raise UpstreamError(stage, 403 if status == 401 else status if status in {403, 404, 409} else 502)
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > 4 * 1024 * 1024:
                        raise UpstreamError(stage)
                    content.extend(chunk)
                body = json.loads(content)
                if not isinstance(body, dict) or body.get("success") is not True:
                    raise UpstreamError(stage)
                return body.get("data")
        except (TimeoutError, httpx.HTTPError, ValueError):
            raise UpstreamError(stage) from None

    async def test_connection(self):
        await self.request("GET", "/knowledge-bases", stage="retrieval_access", retrieval=True)
        await self.request("GET", "/models", stage="model_access")
        # Auth is checked before body decoding. A JSON array cannot bind to the
        # KB create struct and exercises the write route without creating data.
        await self.request("POST", "/knowledge-bases", stage="create_access", json=[], expected=400)
