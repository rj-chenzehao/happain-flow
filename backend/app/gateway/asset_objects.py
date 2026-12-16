"""Bounded asynchronous reads and immutable multipart writes to private R2."""

import asyncio
import logging
import re
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import suppress
from hashlib import sha256

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException

from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
MAX_ASSET_BYTES = 1024**3
PART_SIZE = 8 * 1024**2
READ_SIZE = 256 * 1024
# Stored before the create call. A crash before the real ID is persisted
# leaves enough information to find and abort the exact upload on restart.
MULTIPART_STARTING = ""


class R2Objects:
    def __init__(self, settings, access_key: str, secret_key: str):
        self.bucket = settings.bucket
        self.prefix = settings.prefix.rstrip("/") + "/"
        endpoint = settings.endpoint.rstrip("/")
        self.identity = sha256(f"{endpoint}/{self.bucket}/{self.prefix}".encode()).hexdigest()
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=settings.region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"mode": "standard", "total_max_attempts": 3},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    def key(self, asset_id: str) -> str:
        return self.prefix + asset_id

    async def _call(self, method: str, **params):
        try:
            return await await_drained(asyncio.to_thread(getattr(self.client, method), Bucket=self.bucket, **params))
        except (BotoCoreError, ClientError) as exc:
            code = exc.response.get("Error", {}).get("Code") if isinstance(exc, ClientError) else None
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(exc, ClientError) else None
            if method == "abort_multipart_upload" and code == "NoSuchUpload":
                return None
            if method == "get_object" and code in {"NoSuchKey", "NotFound", "404"}:
                raise HTTPException(404, "asset_content_missing") from None
            logger.warning("R2 asset operation failed (%s, %s)", method, status or type(exc).__name__)
            raise HTTPException(503, "asset_storage_unavailable", headers={"Retry-After": "5"}) from None

    async def put(
        self,
        key: str,
        media_type: str,
        chunks: AsyncIterable[bytes],
        checkpoint: Callable[[str | None], Awaitable[None]],
    ) -> int:
        """Upload bounded parts, recording the multipart handle for crash recovery."""
        upload_id = None
        parts = []
        buffer = bytearray()
        total = 0

        async def send_part(data: bytes) -> None:
            number = len(parts) + 1
            await checkpoint(upload_id)
            uploaded = await self._call("upload_part", Key=key, UploadId=upload_id, PartNumber=number, Body=data)
            parts.append({"PartNumber": number, "ETag": uploaded["ETag"]})

        async def begin() -> None:
            nonlocal upload_id
            await checkpoint(MULTIPART_STARTING)
            result = await self._call("create_multipart_upload", Key=key, ContentType=media_type)
            upload_id = result["UploadId"]
            await checkpoint(upload_id)

        try:
            async for chunk in chunks:
                total += len(chunk)
                if total > MAX_ASSET_BYTES:
                    raise HTTPException(413, "asset_file_too_large")
                view = memoryview(chunk)
                while view:
                    count = min(PART_SIZE - len(buffer), len(view))
                    buffer.extend(view[:count])
                    view = view[count:]
                    if len(buffer) == PART_SIZE:
                        if upload_id is None:
                            await await_drained(begin())
                        await send_part(bytes(buffer))
                        buffer.clear()
            if upload_id is None:
                await checkpoint(None)
                await self._call("put_object", Key=key, Body=bytes(buffer), ContentType=media_type)
            else:
                if buffer:
                    await send_part(bytes(buffer))
                await checkpoint(upload_id)
                await self._call("complete_multipart_upload", Key=key, UploadId=upload_id, MultipartUpload={"Parts": parts})
            return total
        except BaseException:
            if upload_id is not None:
                with suppress(HTTPException):
                    await self.abort(key, upload_id)
            raise

    async def abort(self, key: str, upload_id: str) -> None:
        await self._call("abort_multipart_upload", Key=key, UploadId=upload_id)

    async def abort_unrecorded(self, key: str) -> None:
        # The object key is immutable and belongs to one index row. Prefix
        # filtering is followed by exact equality before deleting anything.
        query = {"Prefix": key}
        while True:
            result = await self._call("list_multipart_uploads", **query)
            for upload in result.get("Uploads", []):
                if upload["Key"] == key:
                    await self.abort(key, upload["UploadId"])
            if not result.get("IsTruncated"):
                return
            query |= {"KeyMarker": result["NextKeyMarker"], "UploadIdMarker": result["NextUploadIdMarker"]}

    async def delete(self, key: str) -> None:
        await self._call("delete_object", Key=key)

    async def open(self, key: str, size: int, byte_range: str | None):
        params = {"Key": key}
        if byte_range is not None:
            params["Range"] = _normalize_range(byte_range, size)
        # Unlike a write, an interrupted read returns a live body that needs
        # closing even when the caller never sees the response.
        response = None

        async def request() -> None:
            nonlocal response
            response = await self._call("get_object", **params)

        try:
            await await_drained(request())
        except asyncio.CancelledError:
            if response is not None:
                await await_drained(asyncio.to_thread(response["Body"].close))
            raise
        return response

    async def close(self) -> None:
        await asyncio.to_thread(self.client.close)


def _normalize_range(value: str, size: int) -> str:
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", value)
    if match and size:
        left, right = match.groups()
        if left:
            start = int(left)
            end = min(int(right), size - 1) if right else size - 1
            if start <= end:
                return f"bytes={start}-{end}"
        elif right and int(right) > 0:
            return f"bytes={max(0, size - int(right))}-{size - 1}"
    raise HTTPException(416, "asset_range_invalid", headers={"Content-Range": f"bytes */{size}"})


async def object_chunks(body) -> AsyncIterator[bytes]:
    while chunk := await await_drained(asyncio.to_thread(body.read, READ_SIZE)):
        yield chunk
