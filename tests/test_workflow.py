from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from deerflow_extension_api import ExtensionPrincipal, ExtensionRuntimeDeps
from deerflow_extension_api.auth import EXTENSION_PRINCIPAL_RESOLVER_KEY
from fastapi import FastAPI
from fastapi.testclient import TestClient

from happain_thesis_creator.analysis import approved_sql
from happain_thesis_creator.contracts import DecisionInput, ProjectInput, TemplateInput, ThesisError
from happain_thesis_creator.http import build_router
from happain_thesis_creator.workflow import ThesisWorkflow

SHA = "a" * 40


def decision(project, action, request_id=None, feedback=""):
    return DecisionInput(action=action, revision=project["revision"], request_id=request_id or uuid4(), feedback=feedback)


class FakeGitee:
    configured = True

    def __init__(self):
        self.forks = 0

    async def account(self):
        return "owner"

    async def ensure_target_available(self, account, repo):
        assert account == "owner" and repo == "test-project"

    async def checkout_snapshot(self, repository, branch, path, commit=None):
        assert repository == "https://gitee.com/demo/template" and branch == "main"
        assert commit in (None, SHA)
        path.mkdir(parents=True)
        (path / "schema.sql").write_text("CREATE TABLE existing_account(id bigint primary key);", encoding="utf-8")
        (path / "app.ts").write_text("export const name = '__THESIS_PROJECT_SLUG__';", encoding="utf-8")
        return SHA

    async def fork(self, repository, account, repo):
        self.forks += 1
        return {"url": f"https://gitee.com/{account}/{repo}", "visibility": "public"}

    async def checkout_fork(self, _destination, source, commit, branch, path):
        assert branch.startswith("thesis/")
        await self.checkout_snapshot(source, "main", path, commit=commit)

    async def local_changes(self, path, _branch):
        assert (path / "app.ts").read_text(encoding="utf-8").endswith("'test-project';")
        return ["app.ts", "new-feature.ts"]


class FakeDesign:
    def __init__(self):
        self.calls = []

    async def generate(self, *, project, request_id, run_id, prompt, on_run):
        self.calls.append((project, request_id, run_id))
        assert "虚构示例数据" in prompt
        await on_run("run-1")
        return "<!doctype html><title>prototype</title><button>Test</button>"


class FakeDatabase:
    def __init__(self):
        self.init = []

    def preflight(self, version):
        assert version == "16"

    def initialize(self, name, version, scripts):
        assert name.startswith("thesis_") and version == "16"
        assert [key for key, _ in scripts] == ["schema.sql", "@thesis/migration.sql"]
        self.init.append(name)

    def project_environment(self, name):
        return {"THESIS_DATABASE_URL": name}


class FakeClaude:
    def __init__(self):
        self.attempts = 0

    async def preflight(self):
        pass

    async def implement(self, workspace, _template, _record, *, on_progress):
        assert (workspace / "docs/thesis/development-plan.md").is_file()
        assert (workspace / "docs/thesis/prototype.html").is_file()
        self.attempts += 1
        await on_progress("编写项目代码")

    async def verify(self, _workspace, _template, environment):
        assert environment["THESIS_DATABASE_URL"].startswith("thesis_")
        return {"passed": self.attempts > 1, "commands": [{"label": "test", "exit_code": int(self.attempts == 1)}]}


class FakeModel:
    async def invoke(self, request):
        assert "existing_account" in request.messages[1].content
        tables = [
            {
                "name": f"public.business_{index}",
                "requirement": "R1",
                "purpose": "用途",
                "columns": "id bigint",
                "constraints": "主键",
                "indexes": "主键索引",
                "relations": "无",
            }
            for index in range(6)
        ]
        return SimpleNamespace(
            structured_output={
                "clarification": "",
                "reused": [{"capability": "登录", "reference": "schema.sql", "integration": "复用权限"}],
                "requirements": [{"id": "R1", "name": "管理", "logic": "查询", "acceptance": "读取结果"}],
                "backend": [
                    {
                        "requirement": "R1",
                        "path": "app.ts",
                        "responsibility": "list",
                        "logic": "查询",
                        "permission": "管理员",
                        "transactions_and_errors": "错误返回",
                    }
                ],
                "endpoints": [
                    {
                        "id": "API1",
                        "requirement": "R1",
                        "method": "GET",
                        "path": "/items",
                        "permission": "管理员",
                        "request": "无",
                        "response": "items[]",
                        "errors": "403",
                        "example": "[]",
                    }
                ],
                "pages": [
                    {
                        "requirement": "R1",
                        "name": "管理页",
                        "route": "/admin",
                        "role": "管理员",
                        "navigation": "菜单",
                        "data": "列表",
                        "actions": [
                            {"action": "查看", "endpoint": "API1", "request": "无", "response_fields": "items", "result": "列表", "states": "加载和失败"}
                        ],
                    }
                ],
                "tables": tables,
                "table_count_reason": "",
                "migration": "\n".join(f"CREATE TABLE {table['name']}(id bigint primary key);" for table in tables),
            }
        )


def test_double_approval_and_retry(tmp_path):
    async def exercise():
        git, design, database, claude = FakeGitee(), FakeDesign(), FakeDatabase(), FakeClaude()
        workflow = ThesisWorkflow(tmp_path, git, design, database, claude)
        await workflow.start(ExtensionRuntimeDeps(model_invoker=FakeModel()))
        try:
            payload = TemplateInput(
                name="Demo",
                repository="https://gitee.com/demo/template.git",
                postgres_version="16",
                baseline_scripts=["schema.sql"],
                config_files=["app.ts"],
                build_commands=[["node", "--version"]],
                test_commands=[["node", "--version"]],
            )
            template = workflow.store.save_template(payload)
            await workflow.validate_template(template["id"])
            workflow.store.save_template(payload.model_copy(update={"enabled": True}), template["id"])
            creation = ProjectInput(template_id=template["id"], title="Demo", description="管理系统", repository_path="test-project", request_id=uuid4())
            project = await workflow.create("operator", creation)
            identifier = project["id"]
            assert (await workflow.create("operator", creation))["id"] == identifier

            async def stage(expected):
                for _ in range(300):
                    current = workflow.store.project(identifier)
                    if current["stage"] == expected:
                        return current
                    await asyncio.sleep(0.01)
                pytest.fail(f"Expected {expected}, got {current['stage']} {current['error']}")

            project = await stage("plan_review")
            assert git.forks == 0 and not design.calls
            with pytest.raises(ThesisError, match="invalid_decision"):
                await workflow.decide(identifier, "operator", decision(project, "approve_prototype"))
            with pytest.raises(ThesisError, match="not_found"):
                workflow.store.artifact(identifier, "plan-1", "migration.sql", "other")
            old = project
            await workflow.decide(identifier, "operator", decision(project, "revise_plan", feedback="补充验收"))
            project = await stage("plan_review")
            assert project["version"] == "plan-2"
            with pytest.raises(ThesisError, match="stale_revision"):
                await workflow.decide(identifier, "operator", decision(old, "approve_plan"))
            approve = decision(project, "approve_plan")
            await workflow.decide(identifier, "operator", approve)
            await workflow.decide(identifier, "operator", approve)
            prototype = await stage("prototype_review")
            assert len(design.calls) == 1 and git.forks == 0
            await workflow.decide(identifier, "operator", decision(prototype, "revise_prototype", feedback="修订配色"))
            prototype = await stage("prototype_review")
            assert prototype["prototype_version"] == "prototype-2" and len(design.calls) == 2
            await workflow.decide(identifier, "operator", decision(prototype, "approve_prototype"))
            failed = await stage("failed")
            assert failed["error"] == "thesis_verification_failed"
            await workflow.decide(identifier, "operator", decision(failed, "retry"))
            done = await stage("completed")
            assert git.forks == len(database.init) == 1 and claude.attempts == 2
            assert done["verification"]["changes"] == ["app.ts", "new-feature.ts"]
            assert "开发交付" in workflow.store.artifact(identifier, "delivery-1", "delivery.md")
        finally:
            await workflow.stop()

    asyncio.run(exercise())


def test_sql_rejects_existing_mutation_and_dependencies():
    baseline = {"public.accounts"}
    accepted = "CREATE TABLE records (id integer PRIMARY KEY, account integer REFERENCES accounts(id)); COMMENT ON COLUMN records.account IS 'Owner';"
    assert approved_sql(accepted, baseline, {"public.records"}).startswith("CREATE")
    with pytest.raises(ThesisError, match="dependency"):
        approved_sql("CREATE TABLE child (id integer REFERENCES absent(id));", baseline, {"public.child"})
    with pytest.raises(ThesisError, match="not_allowed"):
        approved_sql(accepted + " INSERT INTO accounts VALUES (1);", baseline, {"public.records"})
    with pytest.raises(ThesisError, match="mismatch"):
        approved_sql("CREATE TABLE accounts (id integer);", baseline, baseline)


def test_routes_require_designated_browser_session(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HAPPAIN_THESIS_OWNER_ID", "operator")
    workflow = ThesisWorkflow(tmp_path, FakeGitee(), FakeDesign(), FakeDatabase(), FakeClaude())
    workflow.store.open()
    app = FastAPI()
    app.include_router(build_router(workflow))
    setattr(app.state, EXTENSION_PRINCIPAL_RESOLVER_KEY, lambda request: ExtensionPrincipal(request.headers.get("x-user", "other"), is_admin=True))

    @app.middleware("http")
    async def auth(request, call_next):
        request.state.auth_source = request.headers.get("x-auth")
        return await call_next(request)

    with TestClient(app) as client:
        route = "/api/extensions/happain.thesis/status"
        assert client.get(route, headers={"x-user": "operator", "x-auth": "pat"}).status_code == 403
        assert client.get(route, headers={"x-auth": "session"}).status_code == 403
        assert client.get(route, headers={"x-user": "operator", "x-auth": "session"}).json() == {"available": False}
