from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
import pytest

from happain_thesis_creator.contracts import ThesisError
from happain_thesis_creator.providers import Design, Gitee, _MCPToolError, _prototype

ORIGIN = "https://gitee.com/templates/spring-vue"
TARGET = "https://gitee.com/student/graduation-project"
SHA = "a" * 40
HTML = '<!doctype html><html><head><style>body { background: #fff; }</style></head><body><button onclick="this.textContent=1">Test</button></body></html>'


def fork_record(parent: int = 21) -> dict:
    return {"id": 34, "fork": True, "parent": {"id": parent}, "full_name": "student/graduation-project", "private": True, "public": False}


def test_gitee_credentials_use_auth_header_and_form_and_fork_reconciles_lost_response():
    calls = []
    accepted = False

    def transport(request: httpx.Request) -> httpx.Response:
        nonlocal accepted
        calls.append((request.method, request.url.path))
        assert request.url.host == "gitee.com"
        assert "sample_token" not in str(request.url)
        if request.method == "GET":
            assert request.headers["authorization"] == "Bearer sample_token"
        if request.url.path == "/api/v5/user":
            return httpx.Response(200, json={"login": "student"})
        if request.url.path == "/api/v5/repos/templates/spring-vue":
            return httpx.Response(200, json={"id": 21})
        if request.url.path == "/api/v5/repos/student/graduation-project":
            return httpx.Response(200, json=fork_record()) if accepted else httpx.Response(404)
        if request.url.path == "/api/v5/repos/templates/spring-vue/forks":
            assert parse_qs(request.content.decode()) == {"name": ["graduation-project"], "path": ["graduation-project"], "access_token": ["sample_token"]}
            accepted = True
            raise httpx.ReadTimeout("write response lost", request=request)
        raise AssertionError(request.url)

    async def scenario():
        provider = Gitee("sample_token", transport=httpx.MockTransport(transport))
        assert await provider.account() == "student"
        await provider.ensure_target_available("student", "graduation-project")
        assert await provider.fork(ORIGIN, "student", "graduation-project") == {"url": TARGET, "visibility": "private"}
        assert await provider.fork(ORIGIN, "student", "graduation-project") == {"url": TARGET, "visibility": "private"}
        assert len([call for call in calls if call[0] == "POST"]) == 1

    asyncio.run(scenario())


def test_gitee_rejects_existing_fork_from_different_parent_without_posting():
    def transport(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json={"id": 21} if "templates" in request.url.path else fork_record(parent=20))

    async def scenario():
        provider = Gitee("sample_token", transport=httpx.MockTransport(transport))
        with pytest.raises(ThesisError, match="thesis_gitee_repository_conflict"):
            await provider.fork(ORIGIN, "student", "graduation-project")

    asyncio.run(scenario())


def test_checkout_rejects_unapproved_commit_and_keeps_existing_checkout_on_retry(tmp_path):
    class LocalGit(Gitee):
        async def account(self):
            return "student"

        async def _fetch(self, workspace: Path, url: str, account: str, ref: str) -> str:
            assert url == ORIGIN
            assert account == "student"
            assert ref == SHA
            (workspace / "README.md").write_text("approved template", encoding="utf-8")
            await self._git(["add", "README.md"], cwd=workspace)
            await self._git(["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "set up test repository"], cwd=workspace)
            return (await self._git(["rev-parse", "HEAD"], cwd=workspace)).decode().strip()

    async def scenario():
        provider = LocalGit("sample_token")
        workspace = tmp_path / "formal"
        with pytest.raises(ThesisError, match="thesis_template_commit_changed"):
            await provider.checkout_fork(TARGET, ORIGIN, SHA, "thesis/test", workspace)
        assert not workspace.exists()

        workspace.mkdir()
        await provider._git(["init", "--template="], cwd=workspace)
        actual = await provider._fetch(workspace, ORIGIN, "student", SHA)
        await provider._git(["checkout", "-b", "thesis/test", actual], cwd=workspace)
        await provider._git(["remote", "add", "origin", TARGET + ".git"], cwd=workspace)
        (workspace / "README.md").write_text("local feature development", encoding="utf-8")
        await provider.checkout_fork(TARGET, ORIGIN, actual, "thesis/test", workspace)
        assert await provider.local_changes(workspace, "thesis/test") == ["README.md"]
        assert (workspace / "README.md").read_text(encoding="utf-8") == "local feature development"

    asyncio.run(scenario())


def bundle(project: str, html: str = HTML) -> dict:
    return {
        "projectId": project,
        "entryFile": "prototype.html",
        "truncated": False,
        "skippedFileCount": 0,
        "files": [{"name": "prototype.html", "mime": "text/html", "binary": False, "content": html}],
    }


def test_design_uses_stable_project_and_run_on_retry():
    state = {"project_created": False, "started": False, "persisted": None, "polls": 0}
    project = "thesis-demo-prototype-1"
    project_id = str(uuid5(NAMESPACE_URL, f"happain:local-design:{project}"))
    request = str(uuid4())

    class FakeDesign(Design):
        @asynccontextmanager
        async def _session(self):
            yield object()

        async def _call(self, session, name, arguments):
            if name == "get_project":
                assert arguments == {"project": project_id}
                if not state["project_created"]:
                    raise _MCPToolError(name, missing=True)
            if name == "create_project":
                assert arguments == {"id": project_id, "name": project}
                state["project_created"] = True
                return {"project": {"id": project_id, "name": project}}
            if name == "list_agents":
                return {"agents": [{"id": "codex"}]}
            if name == "start_run":
                assert arguments == {"project": project_id, "requestId": request, "agent": "codex", "prompt": "prototype instructions"}
                assert not state["started"]
                state["started"] = True
                return {"projectId": project_id, "runId": "run-1"}
            if name == "get_run":
                assert arguments == {"runId": "run-1"}
                assert state["persisted"] == "run-1"
                state["polls"] += 1
                if state["polls"] == 1:
                    raise ThesisError("thesis_design_mcp_unavailable")
                return {"status": "running" if state["polls"] == 2 else "succeeded", "projectId": project_id}
            if name == "get_artifact":
                assert arguments["project"] == project_id
                assert arguments["entry"] == "prototype.html"
                return bundle(project_id)
            raise AssertionError(name)

    async def scenario():
        async def persist(run_id: str):
            state["persisted"] = run_id

        provider = FakeDesign(poll_interval=0)
        params = dict(project=project, request_id=request, prompt="prototype instructions", on_run=persist)
        with pytest.raises(ThesisError, match="thesis_design_mcp_unavailable"):
            await provider.generate(run_id=None, **params)
        assert await provider.generate(run_id=state["persisted"], **params) == HTML

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "markup",
    [
        '<script src="https://cdn.example.org/runtime.js"></script>',
        '<img src="assets/logo.png">',
        '<iframe srcdoc="markup"></iframe>',
        '<style>@import url("https://example.org/unsafe.css");</style>',
        '<style>body { background: url( "asset.png" ); }</style>',
        '<form action="//example.org/">oops</form>',
        '<meta http-equiv="refresh" content="1;URL=https://example.org/">',
    ],
)
def test_design_rejects_non_self_contained_markup(markup):
    with pytest.raises(ThesisError, match="thesis_design_artifact_not_self_contained"):
        _prototype(bundle("expected", f"<html><body>{markup}</body></html>"), "expected")
