import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

STAGES = ("script", "storyboard", "remotion", "preview", "final")


class Conflict(Exception):
    pass


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.path = root / "video_creator.sqlite3"

    @contextmanager
    def connect(self, *, write=False):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def setup(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise RuntimeError("Unsupported video database version")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS bgm (
                    owner TEXT NOT NULL, hash TEXT NOT NULL, name TEXT NOT NULL,
                    analysis TEXT, audio_document TEXT, analysis_document TEXT,
                    PRIMARY KEY(owner, hash)
                );
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, theme TEXT NOT NULL,
                    ratio TEXT NOT NULL, seconds INTEGER NOT NULL, bgm TEXT NOT NULL,
                    installation TEXT NOT NULL, request TEXT NOT NULL, current TEXT NOT NULL,
                    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(owner, request),
                    FOREIGN KEY(owner, bgm) REFERENCES bgm(owner, hash)
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
                    stage TEXT NOT NULL, status TEXT NOT NULL, inputs TEXT NOT NULL,
                    feedback TEXT, output TEXT, integration TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS decisions (
                    project TEXT NOT NULL REFERENCES projects(id), request TEXT NOT NULL,
                    task TEXT NOT NULL REFERENCES tasks(id), action TEXT NOT NULL,
                    target TEXT, feedback TEXT, next_task TEXT NOT NULL REFERENCES tasks(id),
                    PRIMARY KEY(project, request)
                );
                CREATE TABLE IF NOT EXISTS components (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, ratio TEXT NOT NULL,
                    task TEXT NOT NULL REFERENCES tasks(id), source TEXT NOT NULL,
                    name TEXT NOT NULL, props TEXT NOT NULL, tags TEXT NOT NULL,
                    dependencies TEXT NOT NULL, preview TEXT NOT NULL
                );
                PRAGMA user_version=1;
            """)

    def list_projects(self, owner):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,theme,ratio,seconds,created FROM projects WHERE owner=? ORDER BY rowid DESC LIMIT 100",
                    (owner,),
                )
            ]

    def create(self, owner, request, theme, ratio, seconds, bgm, installation):
        with self.connect(write=True) as db:
            prior = db.execute("SELECT * FROM projects WHERE owner=? AND request=?", (owner, request)).fetchone()
            if prior:
                if (theme, ratio, seconds, bgm) != tuple(prior[key] for key in ("theme", "ratio", "seconds", "bgm")):
                    raise Conflict("video_request_reused")
                return prior["id"]
            audio = db.execute(
                "SELECT analysis_document FROM bgm WHERE owner=? AND hash=?",
                (owner, bgm),
            ).fetchone()
            if not audio or not audio[0]:
                raise Conflict("video_bgm_required")
            project, task = uuid4().hex, uuid4().hex
            db.execute(
                "INSERT INTO projects(id,owner,theme,ratio,seconds,bgm,installation,request,current) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    project,
                    owner,
                    theme,
                    ratio,
                    seconds,
                    bgm,
                    installation,
                    request,
                    task,
                ),
            )
            db.execute(
                "INSERT INTO tasks(id,project,stage,status,inputs) VALUES(?,?,?,'queued','{}')",
                (task, project, STAGES[0]),
            )
            return project

    def find_request(self, owner, request):
        with self.connect() as db:
            record = db.execute(
                "SELECT installation FROM projects WHERE owner=? AND request=?",
                (owner, request),
            ).fetchone()
            return record["installation"] if record else None

    def view(self, owner, project):
        with self.connect() as db:
            row = db.execute("SELECT * FROM projects WHERE owner=? AND id=?", (owner, project)).fetchone()
            if not row:
                raise KeyError(project)
            return {
                **dict(row),
                "tasks": [self._task(item) for item in db.execute("SELECT * FROM tasks WHERE project=? ORDER BY rowid", (project,))],
            }

    @staticmethod
    def _task(row):
        task = dict(row)
        for key in ("inputs", "output", "integration"):
            task[key] = json.loads(task[key]) if task[key] else None
        return task

    def decide(self, owner, project, request, version, action, target=None, feedback=None):
        with self.connect(write=True) as db:
            current = db.execute(
                "SELECT p.current,p.owner,p.ratio,t.* FROM projects p JOIN tasks t ON t.id=p.current WHERE p.id=? AND p.owner=?",
                (project, owner),
            ).fetchone()
            if not current:
                raise KeyError(project)
            prior = db.execute(
                "SELECT task,action,target,feedback,next_task FROM decisions WHERE project=? AND request=?",
                (project, request),
            ).fetchone()
            if prior:
                if tuple(prior)[:4] != (version, action, target, feedback):
                    raise Conflict("video_request_reused")
                return prior["next_task"]
            if current["current"] != version:
                raise Conflict("video_outdated_version")
            stage = current["stage"]
            index = STAGES.index(stage)
            inputs = json.loads(current["inputs"])
            integration = None
            if action == "approve" and current["status"] == "review" and index < len(STAGES) - 1:
                if stage == "remotion":
                    output = json.loads(current["output"])
                    for item in output["components"]:
                        db.execute(
                            "INSERT INTO components VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (
                                uuid4().hex,
                                owner,
                                current["ratio"],
                                version,
                                item["source"],
                                item["name"],
                                json.dumps(item["props"], ensure_ascii=False),
                                json.dumps(item["tags"], ensure_ascii=False),
                                json.dumps(output["dependencies"]),
                                output["poster"],
                            ),
                        )
                inputs[stage] = version
                next_stage = STAGES[index + 1]
            elif action == "revise" and current["status"] in ("review", "complete") and feedback and feedback.strip():
                next_stage = target or ("remotion" if stage in {"preview", "final"} else stage)
                if next_stage == "preview":
                    next_stage = "remotion"
                if next_stage not in STAGES[: index + 1] or next_stage == "final":
                    raise Conflict("video_invalid_revision_stage")
                inputs = {key: value for key, value in inputs.items() if STAGES.index(key) < STAGES.index(next_stage)}
            elif action == "retry" and current["status"] == "failed":
                next_stage = stage
                feedback = current["feedback"]
                integration = current["integration"]
                if stage == "remotion":
                    integration = json.dumps({"retry_source": version})
            else:
                raise Conflict("video_invalid_decision")
            task = uuid4().hex
            db.execute(
                "INSERT INTO tasks(id,project,stage,status,inputs,feedback,integration) VALUES(?,?,?,'queued',?,?,?)",
                (task, project, next_stage, json.dumps(inputs), feedback, integration),
            )
            db.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?,?,?)",
                (
                    project,
                    request,
                    version,
                    action,
                    target,
                    None if action == "retry" else feedback,
                    task,
                ),
            )
            db.execute("UPDATE projects SET current=? WHERE id=?", (task, project))
            return task

    def recover(self):
        with self.connect(write=True) as db:
            db.execute("UPDATE tasks SET status='queued' WHERE status='running'")

    def claim(self, stages=STAGES):
        filters = ",".join("?" for _ in stages)
        with self.connect(write=True) as db:
            row = db.execute(
                f"SELECT t.*,p.owner,p.theme,p.ratio,p.seconds,p.bgm,p.installation FROM tasks t JOIN projects p ON p.current=t.id WHERE t.status='queued' AND t.stage IN ({filters}) ORDER BY t.rowid LIMIT 1",
                stages,
            ).fetchone()
            if row:
                db.execute("UPDATE tasks SET status='running' WHERE id=?", (row["id"],))
                return self._task(row)

    def get_task(self, task):
        with self.connect() as db:
            return self._task(db.execute("SELECT * FROM tasks WHERE id=?", (task,)).fetchone())

    def unarchived_finals(self, owner):
        with self.connect() as db:
            return [
                self._task(row)
                for row in db.execute(
                    """SELECT t.* FROM tasks t JOIN projects p ON t.project=p.id
                    WHERE p.owner=? AND t.stage='final' AND t.status='complete'
                    AND json_extract(t.output, '$.asset_archived') IS NULL ORDER BY t.rowid""",
                    (owner,),
                )
            ]

    def mark_archived(self, task):
        with self.connect(write=True) as db:
            db.execute(
                """UPDATE tasks SET output=json_set(output, '$.asset_archived', 1)
                WHERE id=? AND stage='final' AND status='complete'""",
                (task,),
            )

    def finish(self, task, output=None, error=None):
        with self.connect(write=True) as db:
            status = "failed" if error else "complete" if task["stage"] == "final" else "review"
            db.execute(
                "UPDATE tasks SET status=?,output=?,error=? WHERE id=? AND status='running'",
                (
                    status,
                    json.dumps(output, ensure_ascii=False) if output else None,
                    error,
                    task["id"],
                ),
            )

    def save_integration(self, task, value):
        with self.connect(write=True) as db:
            db.execute("UPDATE tasks SET integration=? WHERE id=?", (json.dumps(value), task))

    def motion_project(self, project):
        with self.connect() as db:
            rows = db.execute(
                "SELECT integration FROM tasks WHERE project=? AND stage='storyboard' AND integration IS NOT NULL ORDER BY rowid DESC",
                (project,),
            )
            for row in rows:
                integration = json.loads(row["integration"])
                if integration.get("projectId") and integration.get("workspace"):
                    return {
                        "projectId": integration["projectId"],
                        "workspace": integration["workspace"],
                    }
        return {}

    def components(self, owner, ratio):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM components WHERE owner=? AND ratio=? ORDER BY rowid DESC LIMIT 12",
                    (owner, ratio),
                )
            ]

    def audio(self, owner, key=None):
        with self.connect() as db:
            if key:
                row = db.execute("SELECT * FROM bgm WHERE owner=? AND hash=?", (owner, key)).fetchone()
                return dict(row) if row else None
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM bgm WHERE owner=? AND analysis_document IS NOT NULL ORDER BY rowid DESC",
                    (owner,),
                )
            ]

    def save_audio(self, owner, key, name, **fields):
        audio, analysis = fields.get("audio_document"), fields.get("analysis_document")
        data = json.dumps(fields["analysis"]) if fields.get("analysis") is not None else None
        with self.connect(write=True) as db:
            db.execute(
                """INSERT INTO bgm VALUES(?,?,?,?,?,?) ON CONFLICT(owner,hash) DO UPDATE SET
                analysis=coalesce(excluded.analysis,bgm.analysis),
                audio_document=coalesce(excluded.audio_document,bgm.audio_document),
                analysis_document=CASE
                    WHEN excluded.analysis_document IS NOT NULL THEN excluded.analysis_document
                    WHEN excluded.audio_document IS NOT NULL AND excluded.audio_document IS NOT bgm.audio_document THEN NULL
                    ELSE bgm.analysis_document END""",
                (owner, key, name, data, audio, analysis),
            )
