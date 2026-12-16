from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .contracts import BUSY, DecisionInput, ProjectInput, TemplateInput, ThesisError


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def encode(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def public_project(record: dict) -> dict:
    private = {"owner", "template", "notes", "approved_plan", "approved_prototype", "design", "execution", "prototype_feedback"}
    return {key: value for key, value in record.items() if key not in private}


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def transaction(self, write: bool = False):
        connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def open(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS templates (id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL UNIQUE, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS thesis_projects_by_owner ON projects(owner);
                CREATE TABLE IF NOT EXISTS artifacts (
                    project TEXT NOT NULL REFERENCES projects(id), version TEXT NOT NULL,
                    name TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY(project, version, name)
                );
                CREATE TABLE IF NOT EXISTS requests (
                    scope TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL, project TEXT NOT NULL,
                    PRIMARY KEY(scope, id)
                );
            """)

    @staticmethod
    def template_from(db, template_id: str) -> dict:
        row = db.execute("SELECT data FROM templates WHERE id = ?", (template_id,)).fetchone()
        if not row:
            raise ThesisError("thesis_template_not_found", 404)
        return json.loads(row[0])

    def template(self, template_id: str) -> dict:
        with self.transaction() as db:
            return self.template_from(db, template_id)

    def templates(self, admin: bool) -> list[dict]:
        with self.transaction() as db:
            items = [json.loads(row[0]) for row in db.execute("SELECT data FROM templates ORDER BY rowid DESC")]
        if admin:
            return items
        return [{"id": row["id"], "name": row["name"]} for row in items if row["enabled"] and row["validation"]]

    def save_template(self, payload: TemplateInput, template_id: str | None = None) -> dict:
        values = payload.model_dump()
        with self.transaction(write=True) as db:
            previous = self.template_from(db, template_id) if template_id else None
            validation = None
            if previous and all(previous[key] == value for key, value in values.items() if key not in {"enabled", "name"}):
                validation = previous["validation"]
            if values["enabled"] and not validation:
                values["enabled"] = False
            record = {**values, "id": template_id or str(uuid4()), "validation": validation, "updated_at": now()}
            db.execute(
                "INSERT INTO templates VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                (record["id"], encode(record)),
            )
            return record

    def validate_template(self, previous: dict, commit: str) -> dict:
        with self.transaction(write=True) as db:
            record = self.template_from(db, previous["id"])
            if record != previous:
                raise ThesisError("thesis_template_changed")
            record["validation"] = {"commit": commit, "checked_at": now()}
            db.execute("UPDATE templates SET data=? WHERE id=?", (encode(record), record["id"]))
            return record

    @staticmethod
    def project_from(db, project_id: str, owner: str | None = None) -> dict:
        row = db.execute("SELECT owner, data FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row or owner is not None and owner != row[0]:
            raise ThesisError("thesis_project_not_found", 404)
        return json.loads(row[1])

    def project(self, project_id: str, owner: str | None = None) -> dict:
        with self.transaction() as db:
            return self.project_from(db, project_id, owner)

    def projects(self, owner: str) -> list[dict]:
        with self.transaction() as db:
            return [public_project(json.loads(row[0])) for row in db.execute("SELECT data FROM projects WHERE owner=? ORDER BY rowid DESC", (owner,))]

    @staticmethod
    def existing_request(db, scope: str, key: str, fingerprint: str) -> str | None:
        row = db.execute("SELECT fingerprint, project FROM requests WHERE scope=? AND id=?", (scope, key)).fetchone()
        if row and row[0] != fingerprint:
            raise ThesisError("thesis_idempotency_conflict")
        return row[1] if row else None

    def created_request(self, owner: str, payload: ProjectInput) -> dict | None:
        with self.transaction() as db:
            project_id = self.existing_request(db, f"create/{owner}", str(payload.request_id), digest(payload.model_dump_json()))
            return self.project_from(db, project_id, owner) if project_id else None

    def create(self, owner: str, payload: ProjectInput, target: str) -> dict:
        scope = f"create/{owner}"
        request_id = str(payload.request_id)
        fingerprint = digest(payload.model_dump_json())
        with self.transaction(write=True) as db:
            existing = self.existing_request(db, scope, request_id, fingerprint)
            if existing:
                return self.project_from(db, existing, owner)
            template = self.template_from(db, str(payload.template_id))
            if not template["enabled"] or not template["validation"]:
                raise ThesisError("thesis_template_unavailable")
            if db.execute("SELECT 1 FROM projects WHERE target=?", (target.casefold(),)).fetchone():
                raise ThesisError("thesis_repository_path_reserved")
            project_id = str(uuid4())
            record = dict(
                id=project_id,
                owner=owner,
                template=template,
                template_name=template["name"],
                title=payload.title,
                description=payload.description,
                repository_path=payload.repository_path,
                stage="queued",
                version=None,
                prototype_version=None,
                revision=0,
                commit=template["validation"]["commit"],
                fork_target=f"https://gitee.com/{target}",
                fork_url=None,
                visibility=None,
                database_name=f"thesis_{project_id.replace('-', '')}",
                branch=f"thesis/{project_id[:12]}",
                workspace=None,
                error=None,
                failed_step=None,
                progress=[],
                verification=None,
                artifacts=[],
                clarification=None,
                notes=[],
                approved_plan=None,
                approved_prototype=None,
                prototype_feedback="",
                design={},
                execution={},
                created_at=now(),
                updated_at=now(),
            )
            db.execute("INSERT INTO projects VALUES (?, ?, ?, ?)", (project_id, owner, target.casefold(), encode(record)))
            db.execute("INSERT INTO requests VALUES (?, ?, ?, ?)", (scope, request_id, fingerprint, project_id))
            return record

    def pending(self) -> list[str]:
        with self.transaction() as db:
            return [row[0] for row in db.execute("SELECT id, data FROM projects ORDER BY rowid") if json.loads(row[1])["stage"] in BUSY]

    @staticmethod
    def save(db, record: dict, *, revision: bool):
        if revision:
            record["revision"] += 1
        record["updated_at"] = now()
        db.execute("UPDATE projects SET data=? WHERE id=?", (encode(record), record["id"]))

    def update(self, project_id: str, *, revision: bool = False, message: str | None = None, artifacts: dict | None = None, **changes) -> dict:
        with self.transaction(write=True) as db:
            record = self.project_from(db, project_id)
            record.update(changes)
            if message and (not record["progress"] or record["progress"][-1] != message):
                record["progress"] = [*record["progress"], message][-70:]
            for (version, name), body in (artifacts or {}).items():
                db.execute("INSERT INTO artifacts VALUES (?, ?, ?, ?, ?)", (project_id, version, name, body, digest(body)))
                record["artifacts"].append({"version": version, "name": name})
            self.save(db, record, revision=revision)
            return record

    @staticmethod
    def artifact_signature(db, record: dict, version: str) -> str:
        rows = db.execute("SELECT name, body, digest FROM artifacts WHERE project=? AND version=? ORDER BY name", (record["id"], version))
        checksums = []
        for name, body, stored in rows:
            if digest(body) != stored:
                raise ThesisError("thesis_artifact_integrity_failed")
            checksums.append((name, stored))
        if not checksums:
            raise ThesisError("thesis_artifact_missing", 404)
        return digest(encode(checksums))

    def assert_approved(self, project_id: str) -> dict:
        with self.transaction() as db:
            record = self.project_from(db, project_id)
            for field, version in (("approved_plan", record["version"]), ("approved_prototype", record["prototype_version"])):
                approval = record[field]
                if not approval or approval["version"] != version or approval["digest"] != self.artifact_signature(db, record, version):
                    raise ThesisError("thesis_approval_required")
            return record

    def assert_plan_approved(self, project_id: str) -> None:
        with self.transaction() as db:
            record = self.project_from(db, project_id)
            approval = record["approved_plan"]
            if not approval or approval["version"] != record["version"] or approval["digest"] != self.artifact_signature(db, record, record["version"]):
                raise ThesisError("thesis_approval_required")

    def artifact(self, project_id: str, version: str, name: str, owner: str | None = None) -> str:
        with self.transaction() as db:
            self.project_from(db, project_id, owner)
            row = db.execute("SELECT body FROM artifacts WHERE project=? AND version=? AND name=?", (project_id, version, name)).fetchone()
            if not row:
                raise ThesisError("thesis_artifact_missing", 404)
            return row[0]

    def decide(self, project_id: str, owner: str, payload: DecisionInput) -> dict:
        scope = f"decide/{owner}/{project_id}"
        key = str(payload.request_id)
        fingerprint = digest(payload.model_dump_json())
        with self.transaction(write=True) as db:
            record = self.project_from(db, project_id, owner)
            if self.existing_request(db, scope, key, fingerprint):
                return record
            if payload.revision != record["revision"]:
                raise ThesisError("thesis_stale_revision")
            action, stage, feedback = payload.action, record["stage"], payload.feedback
            if action == "retry" and stage == "failed":
                record.update(stage=record["failed_step"], error=None, failed_step=None)
            elif action == "approve_plan" and stage == "plan_review":
                version = record["version"]
                record.update(
                    stage="designing", approved_plan={"version": version, "digest": self.artifact_signature(db, record, version), "by": owner, "at": now()}
                )
            elif (action == "revise_plan" and stage in {"plan_review", "prototype_review"}) or (action == "clarify" and stage == "needs_input"):
                if not feedback:
                    raise ThesisError("thesis_feedback_required", 422)
                record["notes"].append(feedback)
                record.update(
                    stage="queued", approved_plan=None, approved_prototype=None, prototype_version=None, clarification=None, design={}, prototype_feedback=""
                )
            elif action == "revise_prototype" and stage == "prototype_review":
                if not feedback:
                    raise ThesisError("thesis_feedback_required", 422)
                record.update(stage="designing", approved_prototype=None, prototype_feedback=feedback, design={})
            elif action == "approve_prototype" and stage == "prototype_review":
                version = record["prototype_version"]
                record.update(
                    stage="developing",
                    approved_prototype={"version": version, "digest": self.artifact_signature(db, record, version), "by": owner, "at": now()},
                )
            else:
                raise ThesisError("thesis_invalid_decision")
            self.save(db, record, revision=True)
            db.execute("INSERT INTO requests VALUES (?, ?, ?, ?)", (scope, key, fingerprint, project_id))
            return record
