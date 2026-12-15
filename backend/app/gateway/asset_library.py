"""Private local asset catalog. File names are metadata; bytes use generated IDs."""

from __future__ import annotations

import hashlib
import io
import os
import sqlite3
import time
import unicodedata
import zipfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from deerflow.uploads.manager import claim_unique_filename, normalize_filename

MAX_ASSET_SIZE = 2 * 1024**3
CHUNK_SIZE = 4 * 1024**2


class LibraryError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code
        super().__init__(code)


def checked_name(name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    try:
        if name != name.strip() or normalize_filename(name) != name or any(ord(c) < 32 for c in name):
            raise ValueError
    except ValueError:
        raise LibraryError(422, "invalid_name") from None
    return name


class AssetLibrary:
    def __init__(self, root: Path):
        self.root = root
        self.bytes = root / "files"
        self.staging = root / "staging"

    @contextmanager
    def transaction(self, *, write=False):
        self.root.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.root / "catalog.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS entries (
                    id TEXT PRIMARY KEY, parent TEXT NOT NULL, name TEXT NOT NULL,
                    name_key TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER NOT NULL,
                    updated INTEGER NOT NULL, trashed INTEGER
                );
                CREATE UNIQUE INDEX IF NOT EXISTS live_entry_name
                    ON entries(parent, name_key) WHERE trashed IS NULL;
                CREATE TABLE IF NOT EXISTS uploads (
                    id TEXT PRIMARY KEY, parent TEXT NOT NULL, name TEXT NOT NULL,
                    size INTEGER NOT NULL, offset INTEGER NOT NULL DEFAULT 0,
                    complete INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS upload_parts (
                    upload TEXT NOT NULL, position INTEGER NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY(upload, position)
                );
            """)
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except sqlite3.IntegrityError as exc:
            if "entries.parent, entries.name_key" in str(exc):
                raise LibraryError(409, "name_conflict") from None
            raise
        finally:
            db.close()

    def _entry(self, db, entry_id):
        row = db.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise LibraryError(404, "missing_entry")
        return row

    def _ancestors(self, db, parent):
        rows = []
        while parent:
            item = self._entry(db, parent)
            if item["kind"] != "folder" or item["trashed"] is not None:
                raise LibraryError(404, "missing_folder")
            rows.append(item)
            parent = item["parent"]
        return rows

    def _parent_ids(self, db, parent):
        while parent:
            yield parent
            parent = self._entry(db, parent)["parent"]

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ("id", "parent", "name", "kind", "size", "updated", "trashed")}

    def list(self, parent: str, query: str, trash: bool, offset: int):
        with self.transaction() as db:
            ancestors = [] if trash else self._ancestors(db, parent)
            if query and not trash:
                rows = db.execute(
                    """WITH RECURSIVE visible(id) AS (
                        SELECT id FROM entries WHERE parent='' AND trashed IS NULL
                        UNION ALL
                        SELECT child.id FROM entries child JOIN visible ON child.parent=visible.id WHERE child.trashed IS NULL
                    ) SELECT entries.* FROM visible JOIN entries USING (id)
                        WHERE instr(name_key, ?) > 0 ORDER BY kind DESC, name_key, id LIMIT 129 OFFSET ?""",
                    (unicodedata.normalize("NFC", query).casefold(), offset),
                ).fetchall()
            else:
                where, args = ("trashed IS NOT NULL", ()) if trash else ("trashed IS NULL AND parent = ?", (parent,))
                rows = db.execute(
                    f"SELECT * FROM entries WHERE {where} ORDER BY kind DESC, name_key, id LIMIT 129 OFFSET ?",
                    (*args, offset),
                ).fetchall()
            return {"items": [self._public(row) for row in rows[:128]], "breadcrumbs": [self._public(row) for row in reversed(ancestors)], "next": offset + 128 if len(rows) > 128 else None}

    def _insert(self, db, entry_id, parent, name, kind, size):
        db.execute(
            "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (entry_id, parent, name, name.casefold(), kind, size, int(time.time())),
        )
        return self._public(self._entry(db, entry_id))

    def folder(self, parent: str, name: str):
        name = checked_name(name)
        with self.transaction(write=True) as db:
            self._ancestors(db, parent)
            return self._insert(db, uuid4().hex, parent, name, "folder", 0)

    def mutate(self, ids: list[str], operation: str, parent: str | None, name: str | None):
        with self.transaction(write=True) as db:
            destination = self._ancestors(db, parent or "") if operation == "move" else []
            rows = [self._entry(db, entry_id) for entry_id in ids]
            if operation in {"trash", "move", "rename"}:
                for row in rows:
                    if row["trashed"] is not None:
                        raise LibraryError(404, "missing_entry")
                    self._ancestors(db, row["parent"])
            if operation == "restore":
                rows.sort(key=lambda row: sum(1 for _ in self._parent_ids(db, row["parent"])))
            for row in rows:
                entry_id = row["id"]
                if operation == "restore":
                    if row["trashed"] is None:
                        continue
                    try:
                        self._ancestors(db, row["parent"])
                        target = row["parent"]
                    except LibraryError:
                        target = ""
                    db.execute("UPDATE entries SET parent=?, trashed=NULL, updated=? WHERE id=?", (target, int(time.time()), entry_id))
                    continue
                if operation == "trash":
                    db.execute("UPDATE entries SET trashed=? WHERE id=?", (int(time.time()), entry_id))
                elif operation == "rename":
                    label = checked_name(name or "")
                    db.execute("UPDATE entries SET name=?, name_key=?, updated=? WHERE id=?", (label, label.casefold(), int(time.time()), entry_id))
                elif operation == "move":
                    if any(ancestor["id"] == entry_id for ancestor in destination):
                        raise LibraryError(409, "folder_cycle")
                    db.execute("UPDATE entries SET parent=?, updated=? WHERE id=?", (parent or "", int(time.time()), entry_id))

    def _upload(self, db, upload_id):
        row = db.execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()
        if row is None:
            raise LibraryError(404, "missing_upload")
        return row

    def _upload_status(self, db, row):
        return {
            "id": row["id"],
            "name": row["name"],
            "parent": row["parent"],
            "size": row["size"],
            "offset": row["offset"],
            "complete": bool(row["complete"]),
            "digests": [r[0] for r in db.execute("SELECT digest FROM upload_parts WHERE upload=? ORDER BY position", (row["id"],))],
        }

    def create_upload(self, parent, name, size):
        name = checked_name(name)
        with self.transaction(write=True) as db:
            self._ancestors(db, parent)
            if db.execute("SELECT 1 FROM entries WHERE parent=? AND name_key=? AND trashed IS NULL", (parent, name.casefold())).fetchone():
                raise LibraryError(409, "name_conflict")
            upload_id = uuid4().hex
            db.execute("INSERT INTO uploads(id,parent,name,size,updated) VALUES(?,?,?,?,?)", (upload_id, parent, name, size, int(time.time())))
            return self._upload_status(db, self._upload(db, upload_id))

    def uploads(self, upload_id=None):
        with self.transaction() as db:
            if upload_id:
                return self._upload_status(db, self._upload(db, upload_id))
            return [self._upload_status(db, row) for row in db.execute("SELECT * FROM uploads WHERE complete=0 ORDER BY updated DESC")]

    def append(self, upload_id, offset, digest, data):
        if hashlib.sha256(data).hexdigest() != digest:
            raise LibraryError(422, "chunk_mismatch")
        with self.transaction(write=True) as db:
            row = self._upload(db, upload_id)
            if offset < row["offset"]:
                part = db.execute("SELECT digest FROM upload_parts WHERE upload=? AND position=?", (upload_id, offset)).fetchone()
                if part and part[0] == digest:
                    return {"offset": row["offset"]}
            if row["complete"] or offset != row["offset"]:
                raise LibraryError(409, "upload_offset")
            if len(data) != min(CHUNK_SIZE, row["size"] - offset) or not data:
                raise LibraryError(422, "chunk_size")
            self.staging.mkdir(exist_ok=True)
            part_path = self.staging / upload_id
            with part_path.open("r+b" if part_path.exists() else "w+b") as file:
                if file.seek(0, os.SEEK_END) < offset:
                    raise LibraryError(409, "content_missing")
                file.seek(offset)
                file.write(data)
                file.truncate()
                file.flush()
                os.fsync(file.fileno())
            db.execute("INSERT INTO upload_parts VALUES (?,?,?)", (upload_id, offset, digest))
            db.execute("UPDATE uploads SET offset=?, updated=? WHERE id=?", (offset + len(data), int(time.time()), upload_id))
            return {"offset": offset + len(data)}

    def finish(self, upload_id, name=None, parent=None):
        with self.transaction(write=True) as db:
            row = self._upload(db, upload_id)
            if row["complete"]:
                return self._public(self._entry(db, upload_id))
            if row["size"] != row["offset"]:
                raise LibraryError(409, "upload_incomplete")
            target = row["parent"] if parent is None else parent
            self._ancestors(db, target)
            display_name = checked_name(name) if name is not None else row["name"]
            result = self._insert(db, upload_id, target, display_name, "file", row["size"])
            self.bytes.mkdir(exist_ok=True)
            self.staging.mkdir(exist_ok=True)
            staged, final = self.staging / upload_id, self.bytes / upload_id
            if row["size"] == 0 and not final.exists():
                staged.touch()
            # A crash after rename leaves an invisible file. The same upload ID
            # verifies and publishes it on retry, without creating a duplicate row.
            candidate = staged if staged.exists() else final
            if not candidate.is_file() or candidate.stat().st_size != row["size"]:
                raise LibraryError(409, "content_missing")
            if candidate == staged:
                os.replace(staged, final)
            db.execute("UPDATE uploads SET complete=1,updated=? WHERE id=?", (int(time.time()), upload_id))
            return result

    def cancel(self, upload_id):
        with self.transaction(write=True) as db:
            row = self._upload(db, upload_id)
            if row["complete"]:
                raise LibraryError(409, "upload_complete")
            (self.staging / upload_id).unlink(missing_ok=True)
            (self.bytes / upload_id).unlink(missing_ok=True)
            db.execute("DELETE FROM upload_parts WHERE upload=?", (upload_id,))
            db.execute("DELETE FROM uploads WHERE id=?", (upload_id,))

    def _content(self, db, entry_id):
        row = self._entry(db, entry_id)
        if row["kind"] != "file" or row["trashed"] is not None:
            raise LibraryError(404, "missing_entry")
        self._ancestors(db, row["parent"])
        path = self.bytes / row["id"]
        if path.is_symlink() or not path.is_file() or path.stat().st_size != row["size"]:
            raise LibraryError(409, "content_missing")
        return self._public(row), path

    def content(self, entry_id):
        with self.transaction() as db:
            return self._content(db, entry_id)

    def bundle(self, ids: list[str]):
        with self.transaction() as db:
            return [self._content(db, entry_id) for entry_id in ids]


class _ZipSink(io.BytesIO):
    def seek(self, *_args):
        raise io.UnsupportedOperation("streamed archive")

    def drain(self):
        data = self.getvalue()
        super().seek(0)
        self.truncate()
        return data

    def tell(self):
        raise io.UnsupportedOperation("streamed archive")


def stream_bundle(files):
    names: set[str] = set()
    sink = _ZipSink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED) as archive:
        for row, path in files:
            name = claim_unique_filename(row["name"], names)
            with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as member:
                while chunk := source.read(1024**2):
                    member.write(chunk)
                    yield sink.drain()
            yield sink.drain()
    yield sink.drain()
