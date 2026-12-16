from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .contracts import REPOSITORY, SLUG, ThesisError

GITEE_API = "https://gitee.com/api/v5"
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_/.-]{0,119}\Z")
MAX_GIT_OUTPUT = 2 * 1024 * 1024
MAX_ARTIFACT = 1024 * 1024
PROCESS_ENV = frozenset({"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "TMPDIR", "PATHEXT", "LANG", "LC_ALL"})
MCP_ENV = PROCESS_ENV | {"USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "OD_DATA_DIR"}


def _repo_parts(url: str) -> tuple[str, str]:
    match = REPOSITORY.fullmatch(url)
    if not match or match["name"].startswith("."):
        raise ThesisError("thesis_gitee_repository_invalid", 422)
    return match["owner"], match["name"]


def _branch(name: str) -> str:
    if not BRANCH.fullmatch(name) or ".." in name or any(not part or part.startswith(".") or part.endswith((".", ".lock")) for part in name.split("/")):
        raise ThesisError("thesis_git_branch_invalid", 422)
    return name


def _validated_sha(value: str) -> str:
    if not COMMIT.fullmatch(value):
        raise ThesisError("thesis_git_commit_invalid", 422)
    return value


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> bytes:
    data = bytearray()
    while chunk := await stream.read(65536):
        data.extend(chunk)
        if len(data) > limit:
            raise ThesisError("thesis_git_output_limit", 502)
    return bytes(data)


async def _process_tree_stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        if os.name == "nt":
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
            cleanup = await asyncio.create_subprocess_exec(
                str(taskkill),
                "/F",
                "/T",
                "/PID",
                str(process.pid),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            async with asyncio.timeout(10):
                if await cleanup.wait():
                    process.kill()
        else:
            process.kill()
    except (OSError, TimeoutError):
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
    # Drain the pipe after killing the process so paused subprocess transports can close.
    async with asyncio.timeout(10):
        await process.communicate()


class Gitee:
    def __init__(self, token: str | None = None, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._token = token
        self._transport = transport

    @property
    def token(self) -> str:
        return (self._token if self._token is not None else os.environ.get("HAPPAIN_THESIS_GITEE_TOKEN", "")).strip()

    @property
    def configured(self) -> bool:
        return bool(self.token)

    async def _request(self, path: str, *, form: dict | None = None, allow_missing: bool = False) -> dict | None:
        token = self.token
        if not token:
            raise ThesisError("thesis_gitee_not_configured", 503)
        try:
            async with httpx.AsyncClient(transport=self._transport, trust_env=False, timeout=20, follow_redirects=False) as client:
                kwargs = {"headers": {"Accept": "application/json"}}
                if form is not None:
                    kwargs["data"] = {**form, "access_token": token}
                else:
                    kwargs["headers"]["Authorization"] = f"Bearer {token}"
                async with client.stream("POST" if form is not None else "GET", f"{GITEE_API}{path}", **kwargs) as response:
                    if response.status_code == 404 and allow_missing:
                        return None
                    if response.status_code in (401, 403):
                        raise ThesisError("thesis_gitee_access_denied", 502)
                    if response.status_code == 429:
                        raise ThesisError("thesis_gitee_rate_limited", 502)
                    if response.status_code == 409:
                        raise ThesisError("thesis_gitee_repository_conflict")
                    if response.status_code not in (200, 201):
                        raise ThesisError("thesis_gitee_request_failed", 502)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_GIT_OUTPUT:
                            raise ThesisError("thesis_gitee_response_limit", 502)
                    data = json.loads(body)
        except (httpx.HTTPError, ValueError) as exc:
            raise ThesisError("thesis_gitee_request_failed", 502) from exc
        if not isinstance(data, dict):
            raise ThesisError("thesis_gitee_response_invalid", 502)
        return data

    async def account(self) -> str:
        data = await self._request("/user")
        login = (data or {}).get("login")
        if not isinstance(login, str) or not IDENTIFIER.fullmatch(login):
            raise ThesisError("thesis_gitee_account_invalid", 502)
        return login

    @staticmethod
    def _target(account: str, path: str) -> str:
        if not IDENTIFIER.fullmatch(account) or not SLUG.fullmatch(path):
            raise ThesisError("thesis_gitee_repository_invalid", 422)
        return f"/repos/{account}/{path}"

    async def ensure_target_available(self, account: str, path: str) -> None:
        if await self._request(self._target(account, path), allow_missing=True) is not None:
            raise ThesisError("thesis_gitee_repository_conflict")

    async def fork(self, source: str, account: str, path: str) -> dict:
        owner, repo = _repo_parts(source)
        origin = await self._request(f"/repos/{owner}/{repo}")
        source_id = (origin or {}).get("id")
        if type(source_id) is not int:
            raise ThesisError("thesis_gitee_response_invalid", 502)
        target = self._target(account, path)
        existing = await self._request(target, allow_missing=True)
        if existing is None:
            try:
                existing = await self._request(f"/repos/{owner}/{repo}/forks", form={"name": path, "path": path})
                parent = (existing or {}).get("parent")
                if not isinstance(parent, dict):
                    existing = await self._request(target, allow_missing=True)
            except ThesisError as exc:
                # Reconcile a possibly accepted write before reporting uncertainty. A new POST is never made in this call.
                if exc.code not in {"thesis_gitee_request_failed", "thesis_gitee_repository_conflict", "thesis_gitee_response_invalid"}:
                    raise
                existing = await self._request(target, allow_missing=True)
                if existing is None:
                    raise ThesisError("thesis_gitee_fork_unconfirmed", 502) from exc
        if existing is None:
            raise ThesisError("thesis_gitee_fork_unconfirmed", 502)
        parent = existing.get("parent")
        namespace = existing.get("namespace")
        full_name = existing.get("full_name")
        if not isinstance(full_name, str) and isinstance(namespace, dict) and isinstance(namespace.get("path"), str):
            full_name = f"{namespace['path']}/{existing.get('path', '')}"
        if (
            existing.get("fork") is not True
            or not isinstance(parent, dict)
            or parent.get("id") != source_id
            or not isinstance(full_name, str)
            or full_name.casefold() != f"{account}/{path}".casefold()
        ):
            raise ThesisError("thesis_gitee_repository_conflict")
        visibility = (
            "private"
            if existing.get("private") is True
            else "public"
            if existing.get("public") is True
            else "internal"
            if existing.get("private") is False and existing.get("public") is False
            else "unknown"
        )
        return {"url": f"https://gitee.com/{account}/{path}", "visibility": visibility}

    async def _git(self, arguments: list[str], *, cwd: Path, account: str | None = None, timeout: int = 120) -> bytes:
        executable = shutil.which("git")
        if not executable:
            raise ThesisError("thesis_git_unavailable", 503)
        env = {key: value for key, value in os.environ.items() if key.upper() in PROCESS_ENV}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0", GIT_LFS_SKIP_SMUDGE="1")
        config = {
            "core.hooksPath": ".git/happain-disabled-hooks",
            "core.autocrlf": "false",
            "credential.helper": "",
            "http.followRedirects": "false",
            "protocol.allow": "never",
            "protocol.https.allow": "always",
            "submodule.recurse": "false",
        }
        if account is not None:
            basic = base64.b64encode(f"{account}:{self.token}".encode()).decode("ascii")
            config["http.https://gitee.com/.extraHeader"] = f"Authorization: Basic {basic}"
        env["GIT_CONFIG_COUNT"] = str(len(config))
        for index, (name, value) in enumerate(config.items()):
            env[f"GIT_CONFIG_KEY_{index}"] = name
            env[f"GIT_CONFIG_VALUE_{index}"] = value

        try:
            process = await asyncio.create_subprocess_exec(
                executable,
                *arguments,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            raise ThesisError("thesis_git_unavailable", 503) from exc
        try:
            async with asyncio.timeout(timeout):
                output = await _read_bounded(process.stdout, MAX_GIT_OUTPUT)
                returncode = await process.wait()
        except TimeoutError as exc:
            raise ThesisError("thesis_git_timeout", 502) from exc
        finally:
            await _process_tree_stop(process)
        if returncode:
            raise ThesisError("thesis_git_command_failed", 502)
        return output

    async def _fetch(self, workspace: Path, url: str, account: str, ref: str) -> str:
        owner, repo = _repo_parts(url)
        await self._git(["fetch", "--no-tags", "--no-recurse-submodules", f"https://gitee.com/{owner}/{repo}.git", ref], cwd=workspace, account=account)
        fetched = await self._git(["rev-parse", "--verify", "FETCH_HEAD^{commit}"], cwd=workspace)
        return _validated_sha(fetched.decode("ascii").strip())

    async def checkout_snapshot(self, url: str, branch: str, path: Path, commit: str | None = None) -> str:
        return await self._checkout(url, commit or f"refs/heads/{_branch(branch)}", path, expected=_validated_sha(commit) if commit is not None else None)

    async def checkout_fork(self, fork_url: str, source: str, sha: str, branch: str, workspace: Path) -> None:
        await self._checkout(source, _validated_sha(sha), workspace, expected=sha, branch=_branch(branch), origin=fork_url)

    async def _checkout(self, source: str, ref: str, workspace: Path, *, expected: str | None, branch: str | None = None, origin: str | None = None) -> str:
        _repo_parts(source)
        if origin:
            _repo_parts(origin)
        if workspace.is_symlink() or workspace.is_junction():
            raise ThesisError("thesis_git_workspace_conflict")
        if workspace.exists():
            if not branch or not origin or not expected:
                raise ThesisError("thesis_git_workspace_conflict")
            await self._assert_checkout(workspace, branch, expected=expected, origin=origin)
            return expected
        account = await self.account()
        workspace.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="git-stage-", dir=workspace.parent) as directory:
            stage = Path(directory) / "repository"
            stage.mkdir()
            await self._git(["init", "--template="], cwd=stage)
            if origin:
                await self._git(["remote", "add", "origin", origin + ".git"], cwd=stage)
            actual = await self._fetch(stage, source, account, ref)
            if expected and actual != expected:
                raise ThesisError("thesis_template_commit_changed")
            flags = ["-b", branch] if branch else ["--detach"]
            await self._git(["checkout", "--no-recurse-submodules", *flags, actual], cwd=stage)
            stage.rename(workspace)
        return actual

    async def _assert_checkout(self, workspace: Path, branch: str, *, expected: str | None = None, origin: str | None = None) -> None:
        git_dir = workspace / ".git"
        if not git_dir.is_dir() or git_dir.is_symlink() or git_dir.is_junction():
            raise ThesisError("thesis_git_workspace_conflict")
        current = await self._git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd=workspace)
        if current.decode("utf-8").strip() != branch:
            raise ThesisError("thesis_git_workspace_conflict")
        if expected:
            head = await self._git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=workspace)
            if head.decode("ascii").strip() != expected:
                raise ThesisError("thesis_git_workspace_conflict")
        if origin:
            remote = await self._git(["config", "--local", "--get", "remote.origin.url"], cwd=workspace)
            if remote.decode("utf-8").strip() != origin + ".git":
                raise ThesisError("thesis_git_workspace_conflict")

    async def local_changes(self, workspace: Path, branch: str) -> list[str]:
        await self._assert_checkout(workspace, branch)
        status = await self._git(["status", "--short", "-z", "--no-renames", "--untracked-files=all"], cwd=workspace)
        return [path[3:] for path in status.decode("utf-8", errors="replace").split("\0") if path][:500]


class _MCPToolError(ThesisError):
    def __init__(self, tool: str, *, missing: bool = False) -> None:
        super().__init__("thesis_design_run_failed" if tool in {"get_artifact", "get_run"} and missing else "thesis_design_mcp_failed", 502)
        self.missing = missing


class _PrototypeParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.document = False
        self.is_embedded_css = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.document |= tag == "html"
        self.is_embedded_css |= tag == "style"
        if tag in {"base", "iframe", "object", "embed", "link"}:
            raise ThesisError("thesis_design_artifact_not_self_contained", 422)
        for name, value in attrs:
            value = (value or "").strip()
            if (name in {"src", "href", "poster", "xlink:href"} and value and not value.startswith(("#", "data:"))) or (name == "srcset" and value):
                raise ThesisError("thesis_design_artifact_not_self_contained", 422)
            if (name in {"action", "formaction"} and value) or (tag == "meta" and name == "http-equiv" and value.lower() == "refresh"):
                raise ThesisError("thesis_design_artifact_not_self_contained", 422)
            if name == "style":
                self._css(value)

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self.is_embedded_css = False

    def handle_data(self, data: str) -> None:
        if self.is_embedded_css:
            self._css(data)

    @staticmethod
    def _css(data: str) -> None:
        urls = re.findall(r"\burl\(([^)]*)\)", data, flags=re.I)
        if re.search(r"@import\b", data, flags=re.I) or any(not url.strip().strip("\"'").startswith(("#", "data:")) for url in urls):
            raise ThesisError("thesis_design_artifact_not_self_contained", 422)


def _prototype(bundle: dict, project: str) -> str:
    files = bundle.get("files")
    if (
        bundle.get("projectId") != project
        or bundle.get("entryFile") != "prototype.html"
        or bundle.get("truncated")
        or bundle.get("skippedFileCount") != 0
        or not isinstance(files, list)
        or len(files) != 1
        or not isinstance(files[0], dict)
    ):
        raise ThesisError("thesis_design_artifact_invalid", 422)
    file = files[0]
    html = file.get("content")
    if file.get("name") != "prototype.html" or file.get("binary") or not isinstance(html, str) or not html.strip() or len(html.encode()) > MAX_ARTIFACT:
        raise ThesisError("thesis_design_artifact_invalid", 422)
    parser = _PrototypeParser()
    parser.feed(html)
    parser.close()
    if not parser.document:
        raise ThesisError("thesis_design_artifact_invalid", 422)
    return html


class Design:
    def __init__(self, *, poll_interval: float = 30) -> None:
        self.poll_interval = poll_interval

    @staticmethod
    def _parameters() -> StdioServerParameters:
        node = os.environ.get("HAPPAIN_THESIS_DESIGN_NODE") or shutil.which("node")
        launcher = os.environ.get("HAPPAIN_THESIS_DESIGN_LAUNCHER", "")
        daemon_url = os.environ.get("HAPPAIN_THESIS_DESIGN_DAEMON_URL", "http://127.0.0.1:7456")
        try:
            parsed = urlsplit(daemon_url)
            if (
                parsed.scheme != "http"
                or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username
                or parsed.password
                or parsed.path not in {"", "/"}
                or parsed.query
                or parsed.fragment
                or not parsed.port
                or parsed.port > 65535
            ):
                raise ValueError("Expected a local daemon URL")
        except ValueError as exc:
            raise ThesisError("thesis_design_daemon_url_invalid", 503) from exc
        if (
            not node
            or not launcher
            or not Path(node).is_absolute()
            or not Path(node).is_file()
            or not Path(launcher).is_absolute()
            or not Path(launcher).is_file()
        ):
            raise ThesisError("thesis_design_not_configured", 503)
        env = {key: value for key, value in os.environ.items() if key.upper() in MCP_ENV}
        return StdioServerParameters(command=node, args=[launcher, "mcp", "--daemon-url", daemon_url.rstrip("/")], env=env)

    @asynccontextmanager
    async def _session(self):
        try:
            async with stdio_client(self._parameters()) as streams:
                async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=60)) as session:
                    await session.initialize()
                    yield session
        except ThesisError:
            raise
        except BaseExceptionGroup as group:
            expected, unexpected = group.split(ThesisError)
            if expected and not unexpected:
                error = expected
                while isinstance(error, BaseExceptionGroup):
                    error = error.exceptions[0]
                raise error from None
            raise ThesisError("thesis_design_mcp_unavailable", 503) from group
        except Exception as exc:
            raise ThesisError("thesis_design_mcp_unavailable", 503) from exc

    @staticmethod
    async def _call(session, name: str, arguments: dict) -> dict:
        result = await session.call_tool(name, arguments)
        messages = [block.text for block in result.content if block.type == "text"]
        if result.isError:
            missing = any(re.search(r"^daemon 404 on https?://", message) for message in messages)
            raise _MCPToolError(name, missing=missing)
        try:
            if result.structuredContent is not None:
                data = result.structuredContent
            elif len(messages) == 1 and len(messages[0].encode()) <= 4 * MAX_ARTIFACT:
                data = json.loads(messages[0])
            else:
                raise ValueError
        except ValueError as exc:
            raise ThesisError("thesis_design_mcp_response_invalid", 502) from exc
        if not isinstance(data, dict):
            raise ThesisError("thesis_design_mcp_response_invalid", 502)
        return data

    async def generate(self, *, project: str, request_id: str, run_id: str | None, prompt: str, on_run: Callable[[str], Awaitable[None]]) -> str:
        project_id = str(uuid5(NAMESPACE_URL, f"happain:local-design:{project}"))
        request_id = str(UUID(request_id))
        if not prompt or len(prompt.encode()) > 512000:
            raise ThesisError("thesis_design_prompt_invalid", 422)
        async with self._session() as session:
            if not run_id:
                await self._ensure_project(session, project, project_id)
                agents = await self._call(session, "list_agents", {})
                if not any(isinstance(agent, dict) and agent.get("id") == "codex" for agent in agents.get("agents", [])):
                    raise ThesisError("thesis_design_local_codex_unavailable", 503)
                data = await self._call(session, "start_run", {"project": project_id, "requestId": request_id, "agent": "codex", "prompt": prompt})
                run_id = data.get("runId")
                if not isinstance(run_id, str) or not re.fullmatch(r"[\w.-]{1,128}", run_id) or data.get("projectId") != project_id:
                    raise ThesisError("thesis_design_mcp_response_invalid", 502)
                await on_run(run_id)

            deadline = asyncio.get_running_loop().time() + 3600
            while asyncio.get_running_loop().time() < deadline:
                data = await self._call(session, "get_run", {"runId": run_id})
                if data.get("projectId") != project_id:
                    raise ThesisError("thesis_design_mcp_response_invalid", 502)
                status = data.get("status")
                if status == "succeeded":
                    if data.get("deliverableValid") is False or data.get("entryFile", "prototype.html") != "prototype.html":
                        raise ThesisError("thesis_design_run_failed", 502)
                    bundle = await self._call(
                        session, "get_artifact", {"project": project_id, "entry": "prototype.html", "include": "auto", "maxBytes": MAX_ARTIFACT}
                    )
                    try:
                        return _prototype(bundle, project_id)
                    except ThesisError as exc:
                        raise ThesisError("thesis_design_run_failed", 502) from exc
                if status in {"failed", "canceled"}:
                    raise ThesisError("thesis_design_run_failed", 502)
                if status not in {"queued", "running"}:
                    raise ThesisError("thesis_design_mcp_response_invalid", 502)
                await asyncio.sleep(self.poll_interval)
            raise ThesisError("thesis_design_poll_timeout", 504)

    async def _ensure_project(self, session, project: str, project_id: str) -> None:
        args = {"project": project_id}
        try:
            current = await self._call(session, "get_project", args)
        except _MCPToolError as exc:
            if not exc.missing:
                raise
            try:
                created = await self._call(session, "create_project", {"id": project_id, "name": project})
                current = created.get("project", created)
            except _MCPToolError:
                current = await self._call(session, "get_project", args)
        if not isinstance(current, dict) or current.get("id") != project_id or current.get("name") != project:
            raise ThesisError("thesis_design_project_conflict")
