"""Owner-scoped asset catalog with durable R2 upload and removal states."""

from __future__ import annotations

import asyncio
import logging
import os
import unicodedata
from collections.abc import AsyncIterable, AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from mimetypes import MimeTypes
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from botocore.exceptions import BotoCoreError
from dotenv import dotenv_values
from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.asset_objects import MULTIPART_STARTING, R2Objects, object_chunks
from deerflow.config.app_config import AppConfig
from deerflow.config.asset_storage_config import AssetStorageConfig
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.models.asset import AssetRow
from deerflow.projects.documents import validate_shelf_filename
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

_IMAGE = {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif", "image/bmp", "image/x-icon", "image/vnd.microsoft.icon"}
_AUDIO = {"audio/mpeg", "audio/wav", "audio/x-wav", "audio/aac", "audio/ogg", "audio/mp4", "audio/flac", "audio/x-flac", "audio/webm"}
_VIDEO = {"video/mp4", "video/webm", "video/ogg", "video/quicktime", "video/x-matroska"}
_OFFICE = {
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
_TEXT = {"text/plain", "text/markdown", "text/csv", "application/json"}
_MIME_EXTENSIONS = {".m4a": "audio/mp4", ".wav": "audio/wav", ".md": "text/markdown", ".flac": "audio/flac", ".svg": "image/svg+xml"}
# An instance uses Python's MIME table without reading the local registry for
# each import. Construction happens during application import.
_MIME_TYPES = MimeTypes()


def _metadata(name: str) -> tuple[str, str]:
    mime = _MIME_EXTENSIONS.get(Path(name).suffix.lower()) or _MIME_TYPES.guess_type(name)[0] or "application/octet-stream"
    if mime in _IMAGE:
        return mime, "image"
    if mime in _AUDIO:
        return mime, "audio"
    if mime in _VIDEO:
        return mime, "video"
    if mime in _TEXT | _OFFICE | {"application/pdf"}:
        return mime, "document"
    return mime, "other"


def _name(value: str) -> tuple[str, str]:
    try:
        name = validate_shelf_filename(unicodedata.normalize("NFC", value))
    except ValueError:
        raise HTTPException(422, "asset_name_invalid") from None
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(422, "asset_name_invalid")
    return name, name.casefold()


def _item(row: AssetRow) -> dict:
    item = {key: getattr(row, key) for key in ("id", "name", "parent_id", "kind", "media_type", "category", "size", "source", "state", "created_at", "updated_at", "deleted_at")}
    for key in ("created_at", "updated_at", "deleted_at"):
        if (value := item[key]) is not None and value.tzinfo is None:
            item[key] = value.replace(tzinfo=UTC)
    return item


class AssetContent:
    def __init__(self, row: AssetRow, response: dict):
        self.item = _item(row)
        self.status = 206 if "ContentRange" in response else 200
        self.headers = {"Content-Length": str(response["ContentLength"]), "Accept-Ranges": "bytes"}
        if self.status == 206:
            self.headers["Content-Range"] = response["ContentRange"]
        self._body = response["Body"]
        self.chunks = self._read()

    async def _read(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in object_chunks(self._body):
                yield chunk
        finally:
            await self.close()

    async def close(self) -> None:
        if self._body is not None:
            body, self._body = self._body, None
            await await_drained(asyncio.to_thread(body.close))


def media_headers(item: dict, *, download: bool) -> dict[str, str]:
    mime = item["media_type"]
    inline = _IMAGE | _AUDIO | _VIDEO | _TEXT | {"application/pdf"}
    attachment = download or mime not in inline
    headers = {
        "Content-Type": "application/octet-stream" if attachment else mime,
        "Content-Disposition": ("attachment" if attachment else "inline") + "; filename*=UTF-8''" + quote(item["name"], safe=""),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    if attachment or mime in _TEXT:
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return headers


class AssetLibrary:
    def __init__(self, sessions, objects: R2Objects):
        self.sessions = sessions
        self.objects = objects

    @asynccontextmanager
    async def _write(self, owner: str):
        async with self.sessions() as session, session.begin():
            dialect = session.get_bind().dialect.name
            if dialect == "sqlite":
                await session.execute(text("BEGIN IMMEDIATE"))
            elif dialect == "postgresql":
                # Catalog trees and sibling names are edited as a unit per owner.
                lock = int.from_bytes(sha256(f"asset-library:{owner}".encode()).digest()[:8], "big", signed=True)
                await session.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})
            yield session

    async def _row(self, session, owner, asset_id, *, states=("ready",), include_hidden=False) -> AssetRow:
        query = select(AssetRow).where(AssetRow.id == asset_id, AssetRow.owner_id == owner, AssetRow.state.in_(states))
        if not include_hidden:
            query = query.where(AssetRow.hidden.is_(False))
        row = await session.scalar(query)
        if row is None:
            raise HTTPException(404, "asset_not_found")
        return row

    async def get(self, owner: str, asset_id: str) -> dict:
        async with self.sessions() as session:
            return _item(await self._row(session, owner, asset_id, states=("ready", "trash", "purging")))

    async def list(self, owner, *, parent_id, q, kind, source, trash, offset, limit, include_folders=False) -> dict:
        async with self.sessions() as session:
            state = AssetRow.state.in_(("trash", "purging")) if trash else AssetRow.state == "ready"
            filters = [AssetRow.owner_id == owner, AssetRow.hidden.is_(False), state]
            breadcrumbs = []
            if trash:
                filters.append(AssetRow.id == AssetRow.deleted_root_id)
            elif parent_id or not q:
                if parent_id:
                    breadcrumbs = await self._breadcrumbs(session, owner, parent_id)
                filters.append(AssetRow.parent_id == parent_id)
            if q:
                filters.append(AssetRow.name_key.contains(unicodedata.normalize("NFC", q).casefold(), autoescape=True))
            if kind:
                match = AssetRow.kind == kind if kind in {"file", "folder"} else AssetRow.category == kind
                filters.append(or_(match, AssetRow.kind == "folder") if include_folders else match)
            if source:
                filters.append(AssetRow.source == source)
            total = await session.scalar(select(func.count()).select_from(AssetRow).where(*filters))
            rows = await session.scalars(select(AssetRow).where(*filters).order_by(AssetRow.kind.desc(), AssetRow.name_key, AssetRow.id).offset(offset).limit(limit))
            return {"items": [_item(row) for row in rows], "total": total, "breadcrumbs": breadcrumbs}

    async def _breadcrumbs(self, session, owner, parent_id) -> list[dict[str, str]]:
        trail = []
        seen = set()
        while parent_id is not None:
            if parent_id in seen or len(seen) >= 128:
                raise HTTPException(409, "asset_folder_depth")
            seen.add(parent_id)
            folder = await self._require_folder(session, owner, parent_id)
            trail.append({"id": folder.id, "name": folder.name})
            parent_id = folder.parent_id
        trail.reverse()
        return trail

    async def _require_folder(self, session, owner, parent_id) -> AssetRow:
        folder = await self._row(session, owner, parent_id)
        if folder.kind != "folder":
            raise HTTPException(404, "asset_folder_not_found")
        return folder

    async def _check_name(self, session, owner, parent_id, name_key, *, exclude=None) -> None:
        existing = await session.scalar(
            select(AssetRow.id)
            .where(
                AssetRow.owner_id == owner,
                AssetRow.parent_id == parent_id,
                AssetRow.name_key == name_key,
                AssetRow.hidden.is_(False),
                AssetRow.state.in_(("ready", "uploading")),
                AssetRow.id != exclude,
            )
            .limit(1)
        )
        if existing is not None:
            raise HTTPException(409, "asset_name_conflict")

    async def _check_move(self, session, owner, target, asset_id=None) -> None:
        seen = {asset_id} if asset_id else set()
        while target is not None:
            if target in seen:
                raise HTTPException(409, "asset_folder_cycle")
            if len(seen) >= 128:
                raise HTTPException(409, "asset_folder_depth")
            seen.add(target)
            target = (await self._require_folder(session, owner, target)).parent_id

    async def create_folder(self, owner: str, name: str, parent_id: str | None) -> dict:
        name, key = _name(name)
        async with self._write(owner) as session:
            await self._check_move(session, owner, parent_id)
            await self._check_name(session, owner, parent_id, key)
            now = datetime.now(UTC)
            row = AssetRow(id=str(uuid4()), owner_id=owner, parent_id=parent_id, kind="folder", name=name, name_key=key, source="upload", hidden=False, state="ready", created_at=now, updated_at=now)
            session.add(row)
            return _item(row)

    async def update(self, owner: str, asset_id: str, changes: dict) -> dict:
        async with self._write(owner) as session:
            row = await self._row(session, owner, asset_id)
            name, key = _name(changes["name"]) if "name" in changes else (row.name, row.name_key)
            target = changes.get("parent_id", row.parent_id)
            if target != row.parent_id:
                await self._check_move(session, owner, target, asset_id)
            await self._check_name(session, owner, target, key, exclude=asset_id)
            row.name, row.name_key, row.parent_id = name, key, target
            row.updated_at = datetime.now(UTC)
            return _item(row)

    async def import_file(
        self,
        owner: str,
        name: str,
        chunks: AsyncIterable[bytes],
        *,
        parent_id: str | None = None,
        source: str = "upload",
        source_ref: str | None = None,
        hidden: bool = False,
    ) -> dict:
        name, key = _name(name)
        mime, category = _metadata(name)
        asset_id = str(uuid4())
        object_key = self.objects.key(asset_id)
        async with self._write(owner) as session:
            if source_ref:
                previous = await session.scalar(select(AssetRow).where(AssetRow.owner_id == owner, AssetRow.source == source, AssetRow.source_ref == source_ref, AssetRow.hidden.is_(hidden), AssetRow.state != "abandoned"))
                if previous is not None:
                    if previous.state in {"ready", "trash", "purging"}:
                        if source == "upload" and (previous.name != name or previous.parent_id != parent_id):
                            raise HTTPException(409, "asset_upload_request_conflict")
                        return _item(previous)
                    raise HTTPException(409, "asset_upload_in_progress")
            await self._check_move(session, owner, parent_id)
            if not hidden:
                await self._check_name(session, owner, parent_id, key)
            now = datetime.now(UTC)
            session.add(
                AssetRow(
                    id=asset_id,
                    owner_id=owner,
                    parent_id=parent_id,
                    kind="file",
                    name=name,
                    name_key=key,
                    media_type=mime,
                    category=category,
                    source=source,
                    source_ref=source_ref,
                    hidden=hidden,
                    state="uploading",
                    object_key=object_key,
                    object_store=self.objects.identity,
                    created_at=now,
                    updated_at=now,
                )
            )

        async def checkpoint(upload_id: str | None) -> None:
            async with self._write(owner) as session:
                row = await self._row(session, owner, asset_id, states=("uploading",), include_hidden=True)
                row.updated_at = datetime.now(UTC)
                row.upload_id = upload_id

        async def publish(size: int) -> dict:
            async with self._write(owner) as session:
                row = await self._row(session, owner, asset_id, states=("uploading",), include_hidden=True)
                if row.parent_id:
                    await self._require_folder(session, owner, row.parent_id)
                row.size, row.state, row.upload_id = size, "ready", None
                row.updated_at = datetime.now(UTC)
                return _item(row)

        try:
            size = await self.objects.put(object_key, mime, chunks, checkpoint)
            return await await_drained(publish(size))
        except BaseException:
            await await_drained(self._abandon(owner, asset_id))
            raise

    async def _abandon(self, owner: str, asset_id: str) -> None:
        try:
            async with self._write(owner) as session:
                row = await session.get(AssetRow, asset_id)
                if row is None or row.state not in {"uploading", "abandoned"} or row.owner_id != owner:
                    return
                row.state = "abandoned"
            await self._clean(owner, asset_id, "abandoned")
        except (SQLAlchemyError, HTTPException) as exc:
            logger.warning("Asset upload cleanup deferred (%s)", type(exc).__name__)

    async def open_file(self, owner: str, asset_id: str, *, include_hidden: bool = False, byte_range: str | None = None) -> AssetContent:
        async with self.sessions() as session:
            row = await self._row(session, owner, asset_id, include_hidden=include_hidden)
            if row.kind != "file":
                raise HTTPException(404, "asset_content_missing")
            if row.object_store != self.objects.identity:
                raise HTTPException(503, "asset_storage_mismatch")
        return AssetContent(row, await self.objects.open(row.object_key, row.size, byte_range))

    async def _subtree(self, session, row: AssetRow) -> list[AssetRow]:
        if row.kind == "file":
            return [row]
        subtree = select(AssetRow.id).where(AssetRow.id == row.id).cte(recursive=True)
        subtree = subtree.union_all(select(AssetRow.id).join(subtree, AssetRow.parent_id == subtree.c.id).where(AssetRow.owner_id == row.owner_id, AssetRow.state.in_(("ready", "uploading"))))
        return list(await session.scalars(select(AssetRow).join(subtree, AssetRow.id == subtree.c.id)))

    async def trash(self, owner: str, asset_id: str) -> None:
        async with self._write(owner) as session:
            root = await self._row(session, owner, asset_id)
            now = datetime.now(UTC)
            subtree = await self._subtree(session, root)
            if any(row.state == "uploading" for row in subtree):
                raise HTTPException(409, "asset_upload_in_progress")
            for row in subtree:
                row.state, row.deleted_root_id, row.deleted_at, row.updated_at = "trash", root.id, now, now

    async def restore(self, owner: str, asset_id: str) -> dict:
        async with self._write(owner) as session:
            root = await self._row(session, owner, asset_id, states=("trash",))
            if root.deleted_root_id != root.id:
                raise HTTPException(409, "asset_restore_folder_first")
            if root.parent_id:
                parent = await session.get(AssetRow, root.parent_id)
                if parent is None:
                    root.parent_id = None
                elif parent.state != "ready":
                    raise HTTPException(409, "asset_restore_folder_first")
            await self._check_name(session, owner, root.parent_id, root.name_key, exclude=root.id)
            rows = await session.scalars(select(AssetRow).where(AssetRow.owner_id == owner, AssetRow.deleted_root_id == root.id, AssetRow.state == "trash"))
            now = datetime.now(UTC)
            for row in rows:
                row.state, row.deleted_root_id, row.deleted_at, row.updated_at = "ready", None, None, now
            return _item(root)

    async def purge(self, owner: str, asset_id: str) -> None:
        async with self._write(owner) as session:
            root = await self._row(session, owner, asset_id, states=("trash", "purging"))
            if root.deleted_root_id != root.id:
                raise HTTPException(409, "asset_purge_folder_first")
            rows = list(await session.scalars(select(AssetRow).where(AssetRow.owner_id == owner, AssetRow.deleted_root_id == root.id, AssetRow.state.in_(("trash", "purging")))))
            now = datetime.now(UTC)
            for row in rows:
                row.state, row.updated_at = "purging", now
            ids = [row.id for row in rows if row.id != root.id] + [root.id]
        for row_id in ids:
            await self._clean(owner, row_id, "purging")

    async def _clean(self, owner: str, asset_id: str, state: str) -> None:
        async with self.sessions() as session:
            row = await session.get(AssetRow, asset_id)
            if row is None or row.owner_id != owner or row.state != state:
                return
            if state == "purging" and row.id == row.deleted_root_id:
                child = await session.scalar(select(AssetRow.id).where(AssetRow.owner_id == owner, AssetRow.deleted_root_id == row.id, AssetRow.id != row.id).limit(1))
                if child is not None:
                    return
        if row.object_key:
            if row.object_store != self.objects.identity:
                raise HTTPException(503, "asset_storage_mismatch")
            if row.upload_id == MULTIPART_STARTING:
                await self.objects.abort_unrecorded(row.object_key)
            elif row.upload_id:
                await self.objects.abort(row.object_key, row.upload_id)
            await self.objects.delete(row.object_key)
        async with self._write(owner) as session:
            current = await session.get(AssetRow, asset_id)
            if current is not None and current.owner_id == owner and current.state == state:
                await session.delete(current)

    async def recover(self) -> None:
        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=1)
        async with self.sessions() as session:
            rows = list(
                await session.scalars(
                    select(AssetRow)
                    .where(
                        or_(AssetRow.object_store == self.objects.identity, AssetRow.object_store.is_(None)),
                        (AssetRow.state.in_(("purging", "abandoned"))) | ((AssetRow.state == "uploading") & (AssetRow.updated_at < cutoff)),
                    )
                    .order_by(AssetRow.updated_at)
                    .limit(128)
                )
            )
        for candidate in rows:
            try:
                if candidate.state == "uploading":
                    async with self._write(candidate.owner_id) as session:
                        current = await session.get(AssetRow, candidate.id)
                        if current is None or current.state != "uploading" or current.updated_at.replace(tzinfo=UTC) >= cutoff:
                            continue
                        current.state = "abandoned"
                    candidate.state = "abandoned"
                await self._clean(candidate.owner_id, candidate.id, candidate.state)
            except (SQLAlchemyError, HTTPException) as exc:
                logger.warning("Asset recovery deferred (%s)", type(exc).__name__)


async def require_asset_library(request_or_app) -> AssetLibrary:
    app = getattr(request_or_app, "app", request_or_app)
    library = getattr(app.state, "asset_library", None)
    if library is None:
        raise HTTPException(503, "asset_storage_unavailable", headers={"Retry-After": "5"})
    return library


def _objects_from_config(settings: AssetStorageConfig | None) -> R2Objects | None:
    if settings is None or not settings.enabled:
        return None
    # Native launches can read the operator file without exporting credentials
    # to subprocesses. Compose injects the same names into the Gateway only.
    key = os.getenv("HAPPAIN_R2_ACCESS_KEY_ID")
    secret = os.getenv("HAPPAIN_R2_SECRET_ACCESS_KEY")
    if key is None or secret is None:
        dotenv_path = AppConfig.resolve_config_path().resolve().with_name(".env.r2")
        values = dotenv_values(dotenv_path, interpolate=False)
        key = values.get("HAPPAIN_R2_ACCESS_KEY_ID") if key is None else key
        secret = values.get("HAPPAIN_R2_SECRET_ACCESS_KEY") if secret is None else secret
    key, secret = (key or "").strip(), (secret or "").strip()
    if len(key) != 32 or len(secret) != 64 or any(char not in "0123456789abcdefABCDEF" for char in key + secret):
        logger.warning("R2 asset credentials are missing or incomplete")
        return None
    return R2Objects(settings, key, secret)


async def _recover_forever(library: AssetLibrary) -> None:
    while True:
        try:
            # Remote operations drain individually. Stopping between rows is
            # safe because their durable state remains eligible for recovery.
            await library.recover()
        except SQLAlchemyError as exc:
            logger.warning("Asset recovery unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifecycle(app, settings: AssetStorageConfig | None):
    sessions = get_session_factory()
    try:
        objects = await asyncio.to_thread(_objects_from_config, settings) if sessions else None
    except (BotoCoreError, OSError, UnicodeError, ValueError) as exc:
        logger.warning("R2 asset client could not initialize (%s)", type(exc).__name__)
        objects = None
    if objects is None:
        yield
        return
    library = AssetLibrary(sessions, objects)
    app.state.asset_library = library
    recovery = asyncio.create_task(_recover_forever(library))
    try:
        yield
    finally:
        app.state.asset_library = None
        recovery.cancel()
        with suppress(asyncio.CancelledError):
            await recovery
        await objects.close()
