from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from deerflow_extension_api import ExtensionRuntimeDeps
from filelock import FileLock, Timeout

from .analysis import inventory, make_plan, read_source, repository_file
from .contracts import BUSY, ProjectInput, ThesisError
from .store import Store, public_project

logger = logging.getLogger(__name__)
PLAN_FILES = ("template-inventory.md", "development-plan.md", "database-dictionary.md", "migration.sql", "design-prompt.md")


def following_version(record: dict, kind: str) -> str:
    count = len({entry["version"] for entry in record["artifacts"] if entry["version"].startswith(f"{kind}-")})
    return f"{kind}-{count + 1}"


class ThesisWorkflow:
    def __init__(self, root: Path, git, design, postgres, claude) -> None:
        self.root = root.resolve()
        self.store = Store(self.root / "state.sqlite3")
        self.git = git
        self.design = design
        self.postgres = postgres
        self.claude = claude
        self.model = None
        self.tasks: dict[str, asyncio.Task] = {}
        self.recheck: set[str] = set()
        self.lease = FileLock(self.root / "worker.lock", thread_local=False)
        self.acquired = False
        self.active = False
        self.slots = asyncio.Semaphore(2)

    async def start(self, deps: ExtensionRuntimeDeps) -> None:
        self.model = deps.model_invoker
        await asyncio.to_thread(self.store.open)
        try:
            await asyncio.to_thread(self.lease.acquire, timeout=0)
        except Timeout as exc:
            raise RuntimeError("The thesis creator requires a single Gateway process per data directory.") from exc
        self.acquired = True
        self.active = True
        for project_id in await asyncio.to_thread(self.store.pending):
            self.enqueue(project_id)

    async def stop(self) -> None:
        self.active = False
        pending = tuple(self.tasks.values())
        for task in pending:
            task.cancel()
        try:
            await asyncio.gather(*pending, return_exceptions=True)
        finally:
            if self.acquired:
                await asyncio.to_thread(self.lease.release)
                self.acquired = False
            self.model = None

    @property
    def available(self) -> bool:
        return self.active and self.model is not None and self.git.configured

    async def validate_template(self, template_id: str) -> dict:
        previous = await asyncio.to_thread(self.store.template, template_id)
        with TemporaryDirectory(prefix="template-", dir=self.root) as stage:
            path = Path(stage) / "snapshot"
            commit = await self.git.checkout_snapshot(previous["repository"], previous["branch"], path)
            await asyncio.to_thread(inventory, path, previous, commit)
        return await asyncio.to_thread(self.store.validate_template, previous, commit)

    async def create(self, owner: str, payload: ProjectInput) -> dict:
        existing = await asyncio.to_thread(self.store.created_request, owner, payload)
        if existing:
            return public_project(existing)
        if not self.available:
            raise ThesisError("thesis_analysis_unavailable", 503)
        account = await self.git.account()
        target = f"{account}/{payload.repository_path}"
        await self.git.ensure_target_available(account, payload.repository_path)
        record = await asyncio.to_thread(self.store.create, owner, payload, target)
        self.enqueue(record["id"])
        return public_project(record)

    def enqueue(self, project_id: str) -> None:
        if not self.active:
            return
        if project_id in self.tasks:
            self.recheck.add(project_id)
            return
        task = asyncio.create_task(self.run(project_id), name=f"thesis:{project_id}")
        self.tasks[project_id] = task
        task.add_done_callback(lambda finished: self.finished(project_id, finished))

    def finished(self, project_id: str, task: asyncio.Task) -> None:
        self.tasks.pop(project_id, None)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Unable to persist thesis workflow state for %s (%s)", project_id, type(task.exception()).__name__)
        if project_id in self.recheck:
            self.recheck.remove(project_id)
            self.enqueue(project_id)

    async def decide(self, project_id: str, owner: str, payload) -> dict:
        record = await asyncio.to_thread(self.store.decide, project_id, owner, payload)
        if record["stage"] in BUSY:
            self.enqueue(project_id)
        return public_project(record)

    async def update(self, project_id: str, **values) -> dict:
        return await blocking(self.store.update, project_id, **values)

    async def run(self, project_id: str) -> None:
        async with self.slots:
            record = await asyncio.to_thread(self.store.project, project_id)
            stage = record["stage"]
            if stage not in BUSY:
                return
            try:
                if stage in {"queued", "analyzing"}:
                    await self.analyze(record)
                elif stage == "designing":
                    await self.generate_design(record)
                elif stage == "developing":
                    await self.develop(project_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Provider exceptions can include private paths or request URLs.
                logger.warning("Thesis project %s failed in %s (%s)", project_id, stage, type(exc).__name__)
                code = getattr(exc, "code", None)
                if not isinstance(code, str) or not code.startswith("thesis_"):
                    code = {
                        "queued": "thesis_analysis_failed",
                        "analyzing": "thesis_analysis_failed",
                        "designing": "thesis_design_failed",
                        "developing": "thesis_development_failed",
                    }[stage]
                await self.update(project_id, revision=True, stage="failed", failed_step=stage, error=code)

    async def analyze(self, record: dict) -> None:
        if not self.model:
            raise ThesisError("thesis_model_unavailable", 503)
        project_id = record["id"]
        await self.update(project_id, stage="analyzing", message="正在盘点模板版本、代码和数据库结构")
        template = record["template"]
        with TemporaryDirectory(prefix="analysis-", dir=self.root) as stage:
            path = Path(stage) / "snapshot"
            actual = await self.git.checkout_snapshot(template["repository"], template["branch"], path, commit=record["commit"])
            if actual != record["commit"]:
                raise ThesisError("thesis_template_commit_changed")
            evidence = await asyncio.to_thread(inventory, path, template, actual)
        await self.update(project_id, message="正在生成开发清单、数据字典、SQL 和原型提示词")
        question, artifacts = await make_plan(self.model, record, evidence)
        if question:
            await self.update(project_id, revision=True, stage="needs_input", clarification=question)
            return
        version = following_version(record, "plan")
        await self.update(
            project_id,
            revision=True,
            stage="plan_review",
            version=version,
            clarification=None,
            artifacts={(version, name): body for name, body in artifacts.items()},
            message="开发清单和 SQL 已生成，等待确认",
        )

    async def generate_design(self, record: dict) -> None:
        project_id = record["id"]
        await asyncio.to_thread(self.store.assert_plan_approved, project_id)
        prompt = await asyncio.to_thread(self.store.artifact, project_id, record["version"], "design-prompt.md")
        if note := record["prototype_feedback"]:
            prompt += "\n\n## 本次视觉修改\n\n" + note + "\n在本设计项目现有的 prototype.html 上继续修改，只修改视觉。业务流程或接口的变动需重新评审清单。"
        version = following_version(record, "prototype")
        state = record["design"] or {"project": f"thesis-{project_id}-{record['version']}", "request": str(uuid4()), "run": None}
        await self.update(project_id, design=state, message="正在用 Local Codex 生成交互原型")

        async def remember_run(run_id: str) -> None:
            state["run"] = run_id
            await self.update(project_id, design=state)

        try:
            html = await self.design.generate(project=state["project"], request_id=state["request"], run_id=state["run"], prompt=prompt, on_run=remember_run)
        except Exception as exc:
            if getattr(exc, "code", None) == "thesis_design_run_failed":
                await self.update(project_id, design={})
            raise
        await self.update(
            project_id,
            revision=True,
            stage="prototype_review",
            prototype_version=version,
            artifacts={(version, "prototype.html"): html},
            message="交互原型已生成，等待确认",
        )

    async def develop(self, project_id: str) -> None:
        record = await asyncio.to_thread(self.store.assert_approved, project_id)
        template = record["template"]
        state = record["execution"]
        account = record["fork_target"].split("/")[3]
        repo = record["repository_path"]
        workspace = self.root / "projects" / project_id / "repository"

        async def checkpoint(message: str, **changes) -> None:
            await self.update(project_id, message=message, execution=state, **changes)

        if not state.get("prepared"):
            await self.claude.preflight()
            await asyncio.to_thread(self.postgres.preflight, template["postgres_version"])
            if await self.git.account() != account:
                raise ThesisError("thesis_gitee_account_changed")
            if not state.get("fork_intent"):
                await self.git.ensure_target_available(account, repo)
                state["fork_intent"] = True
                await checkpoint("已确认目标仓库，正在 Fork 或核对 Gitee 上已有的操作结果")
            fork = await self.git.fork(template["repository"], account, repo)
            state["fork"] = fork
            await checkpoint("已确认正式 Fork，正在检出审批版本", fork_url=fork["url"], visibility=fork["visibility"])
            await self.git.checkout_fork(fork["url"], template["repository"], record["commit"], record["branch"], workspace)
            state["prepared"] = True
            await checkpoint("已检出正式仓库的本地开发分支", workspace=str(workspace))

        if not state.get("database"):
            migration = await asyncio.to_thread(self.store.artifact, project_id, record["version"], "migration.sql")
            scripts = [(name, await asyncio.to_thread(read_source, workspace, name)) for name in template["baseline_scripts"]]
            scripts.append(("@thesis/migration.sql", migration))
            await self.update(project_id, message="正在初始化独立的 PostgreSQL 项目库")
            await blocking(self.postgres.initialize, record["database_name"], template["postgres_version"], scripts)
            state["database"] = True
            await checkpoint("项目数据库已初始化")

        if not state.get("scaffold"):
            artifacts = {name: await asyncio.to_thread(self.store.artifact, project_id, record["version"], name) for name in PLAN_FILES}
            artifacts["prototype.html"] = await asyncio.to_thread(self.store.artifact, project_id, record["prototype_version"], "prototype.html")
            await blocking(prepare_scaffold, workspace, record, artifacts)
            state["scaffold"] = True
            await checkpoint("脚手架已写入项目标识和已确认的实施资料")

        async def progress(message: str) -> None:
            await self.update(project_id, message=message)

        if not state.get("implemented"):
            await checkpoint("Claude Code 正在正式仓库的本地分支实现业务功能")
            await self.claude.implement(workspace, template, record, on_progress=progress)
            changed = await self.git.local_changes(workspace, record["branch"])
            configuration = set(template["config_files"])
            if not any(not path.startswith("docs/thesis/") and path not in configuration for path in changed):
                raise ThesisError("thesis_development_no_business_changes")
            await self.verify_scaffold(workspace, record)
            state["implemented"] = True
            await checkpoint("Claude Code 已完成本轮开发，正在执行模板的构建和测试")

        environment = await asyncio.to_thread(self.postgres.project_environment, record["database_name"])
        verification = await self.claude.verify(workspace, template, environment)
        if not verification["passed"]:
            state["implemented"] = False
            await checkpoint("构建或测试失败，重试时 Claude Code 将使用现有修改和失败摘要", verification=verification)
            raise ThesisError("thesis_verification_failed")

        changed = await self.git.local_changes(workspace, record["branch"])
        await self.verify_scaffold(workspace, record)
        report = render_delivery(record, workspace, verification, changed)
        await self.update(
            project_id,
            revision=True,
            stage="completed",
            verification={**verification, "changes": changed},
            artifacts={("delivery-1", "delivery.md"): report},
            message="构建和测试已通过，本地工作目录可交付",
        )

    async def verify_scaffold(self, workspace: Path, record: dict) -> None:
        versions = {name: record["version"] for name in PLAN_FILES}
        versions["prototype.html"] = record["prototype_version"]
        for name, version in versions.items():
            approved = await asyncio.to_thread(self.store.artifact, record["id"], version, name)
            current = await asyncio.to_thread(read_source, workspace, f"docs/thesis/{name}")
            if current != approved:
                raise ThesisError("thesis_scaffold_artifact_changed")


async def blocking(function, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


def write_atomic(path: Path, content: str, *, preserve_on_conflict: bool = False) -> None:
    if path.is_symlink() or path.is_junction():
        raise ThesisError("thesis_scaffold_path_unsafe")
    if preserve_on_conflict and path.exists():
        if path.is_file() and path.read_text(encoding="utf-8") == content:
            return
        raise ThesisError("thesis_scaffold_artifact_conflict")
    temporary = path.with_name(f".thesis-{uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_scaffold(workspace: Path, record: dict, artifacts: dict[str, str]) -> None:
    for relative in record["template"]["config_files"]:
        path = repository_file(workspace, relative)
        original = read_source(workspace, relative)
        updated = (
            original.replace("__THESIS_PROJECT_NAME__", record["repository_path"])
            .replace("__THESIS_PROJECT_SLUG__", record["repository_path"])
            .replace("__THESIS_DATABASE_NAME__", record["database_name"])
        )
        if updated != original:
            write_atomic(path, updated)
    target = workspace / "docs" / "thesis"
    for directory in (target.parent, target):
        if directory.is_symlink() or directory.is_junction():
            raise ThesisError("thesis_scaffold_path_unsafe")
        directory.mkdir(exist_ok=True)
    for name, content in artifacts.items():
        write_atomic(target / name, content, preserve_on_conflict=True)
    write_atomic(
        target / "project.md",
        f"# {record['title']}\n\n- 项目标识 {record['repository_path']}\n- PostgreSQL 项目库 {record['database_name']}\n"
        "- 运行时数据库连接通过环境变量 THESIS_DATABASE_URL 传入。\n",
        preserve_on_conflict=True,
    )


def render_delivery(record: dict, workspace: Path, verification: dict, changes: list[str]) -> str:
    checks = "\n".join(f"- {row['label']} · 退出码 {row['exit_code']}" for row in verification["commands"])
    files = "\n".join(f"- {path}" for path in changes)
    return f"# {record['title']} · 开发交付\n\n- 正式仓库 {record['fork_target']}\n- 本地分支 {record['branch']}\n- 工作目录 {workspace}\n\n## 构建和测试\n\n{checks}\n\n## 本地变更\n\n{files}\n"
