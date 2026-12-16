from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from .contracts import ThesisError

BASE_ENV = frozenset(
    {
        "APPDATA",
        "COMSPEC",
        "HOME",
        "HOMEDRIVE",
        "HOMEPATH",
        "JAVA_HOME",
        "LANG",
        "LC_ALL",
        "LOCALAPPDATA",
        "MAVEN_HOME",
        "PATH",
        "PATHEXT",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "WINDIR",
    }
)
MAX_OUTPUT = 8192
MAX_EVENT = 2 * 1024 * 1024
CLI_TIMEOUT = 90 * 60
VERIFY_TIMEOUT = 20 * 60
Progress = Callable[[str], Awaitable[None]]


def base_environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() in BASE_ENV}


def command_environment(environment: dict[str, str]) -> dict[str, str]:
    # Prevent the Windows executable search from selecting a newly generated
    # program in the project working directory ahead of the system toolchain.
    if os.name != "nt":
        return environment
    return {**environment, "NoDefaultCurrentDirectoryInExePath": "1"}


def redact(value: str, secrets: list[str]) -> str:
    for secret in sorted(filter(None, secrets), key=len, reverse=True):
        value = value.replace(secret, "[redacted]")
    return re.sub(r"(?i)(?:postgres(?:ql)?://|bearer\s+|sk-ant-)[^\s\"'<>]+", "[redacted]", value)


def resolve_executable(command: str) -> str:
    executable = shutil.which(command)
    if not executable:
        raise ThesisError("thesis_cli_executable_missing", 503)
    return str(Path(executable).resolve())


def argv(command: list[str]) -> list[str]:
    executable = resolve_executable(command[0])
    args = command[1:]
    if os.name != "nt" or Path(executable).suffix.casefold() not in {".cmd", ".bat"}:
        return [executable, *args]
    # Common local build tools are .cmd shims on Windows. Validate arguments
    # before passing them to cmd, which processes % expansion even in quotes.
    if any(re.search(r'[\r\n\x00"%&|<>^!()]', part) for part in [executable, *args]):
        raise ThesisError("thesis_cli_batch_argument_invalid", 422)
    cmd = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe")
    quoted = " ".join(f'"{part}"' for part in [executable, *args])
    return [cmd, "/d", "/v:off", "/s", "/c", f'"{quoted}"']


async def terminate(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    try:
        if os.name == "nt":
            executable = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe")
            killer = await asyncio.create_subprocess_exec(
                executable, "/PID", str(process.pid), "/T", "/F", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await asyncio.wait_for(killer.wait(), 8)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, asyncio.TimeoutError):
        pass
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
    await process.wait()


async def run_command(
    command: list[str],
    workspace: Path,
    environment: dict[str, str],
    timeout: float,
    *,
    prompt: str | None = None,
    observe: Callable[[dict], Awaitable[None]] | None = None,
) -> tuple[int, str]:
    arguments = argv(command)
    environment = command_environment(environment)
    # cmd.exe uses a raw command line on Windows. Passing an argv array would
    # apply the CRT escaping rules, which cmd.exe does not implement.
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    if os.name == "nt" and len(arguments) == 6 and Path(arguments[0]).name.casefold() == "cmd.exe":
        command_line = subprocess.list2cmdline(arguments[:-1]) + " " + arguments[-1]
        process_options = {
            "cwd": workspace,
            "env": environment,
            "stdin": subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "bufsize": 0,
            **options,
        }
        # asyncio's Windows transport preserves string command lines when
        # shell=False. Keep the executable fixed to System32 above.
        loop = asyncio.get_running_loop()
        if not isinstance(loop, asyncio.ProactorEventLoop):
            raise ThesisError("thesis_cli_windows_loop_unsupported", 503)
        protocol = asyncio.subprocess.SubprocessStreamProtocol(limit=MAX_EVENT, loop=loop)
        transport = await loop._make_subprocess_transport(protocol, command_line, False, **process_options)
        process = asyncio.subprocess.Process(transport, protocol, loop)
    else:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            cwd=workspace,
            env=environment,
            stdin=asyncio.subprocess.PIPE if prompt is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            limit=MAX_EVENT,
            **options,
        )

    async def send() -> None:
        if prompt is not None:
            assert process.stdin is not None
            try:
                process.stdin.write(prompt.encode("utf-8"))
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

    async def receive() -> str:
        assert process.stdout is not None
        tail = b""
        if observe is None:
            while chunk := await process.stdout.read(8192):
                tail = (tail + chunk)[-MAX_OUTPUT:]
        else:
            while line := await process.stdout.readline():
                tail = (tail + line)[-MAX_OUTPUT:]
                try:
                    event = json.loads(line)
                except (UnicodeDecodeError, ValueError):
                    continue
                if isinstance(event, dict):
                    await observe(event)
        return tail.decode("utf-8", errors="replace")

    try:
        async with asyncio.timeout(timeout):
            _, output = await asyncio.gather(send(), receive())
            return await process.wait(), output
    except BaseException:
        await asyncio.shield(terminate(process))
        raise


class Claude:
    @staticmethod
    def settings() -> tuple[str, str]:
        key = os.environ.get("HAPPAIN_THESIS_CLAUDE_API_KEY", "").strip()
        if not key:
            raise ThesisError("thesis_claude_api_key_missing", 503)
        try:
            executable = resolve_executable(os.environ.get("HAPPAIN_THESIS_CLAUDE_CLI", "claude"))
        except ThesisError as exc:
            raise ThesisError("thesis_claude_cli_missing", 503) from exc
        return executable, key

    @staticmethod
    def environment(key: str) -> dict[str, str]:
        return {**base_environment(), "ANTHROPIC_API_KEY": key, "DISABLE_TELEMETRY": "1"}

    @staticmethod
    def arguments(executable: str, *, tooling: bool) -> list[str]:
        tools = "Read,Glob,Grep,Edit,Write" if tooling else ""
        # --restricted confines the built-in file tools to the current workspace.
        # No shell tools are available to Claude. Configured verification is a
        # separate job through this adapter without the Anthropic API key.
        return [
            executable,
            "--bare",
            "--restricted",
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "dontAsk",
            "--tools",
            tools,
            "--allowedTools",
            tools,
        ]

    async def preflight(self) -> None:
        executable, key = self.settings()
        outcome: list[dict] = []

        async def observe(event: dict) -> None:
            if event.get("type") == "result":
                outcome.append(event)

        try:
            with TemporaryDirectory(prefix="happain-claude-check-") as directory:
                code, _ = await run_command(
                    self.arguments(executable, tooling=False),
                    Path(directory),
                    self.environment(key),
                    90,
                    prompt="Reply OK to confirm this development integration is available.",
                    observe=observe,
                )
        except (OSError, TimeoutError, ValueError) as exc:
            raise ThesisError("thesis_claude_preflight_failed", 503) from exc
        if code != 0 or not outcome or outcome[-1].get("subtype") != "success" or outcome[-1].get("is_error"):
            raise ThesisError("thesis_claude_preflight_failed", 503)

    async def implement(self, workspace: Path, template: dict, project: dict, *, on_progress: Progress) -> None:
        executable, key = self.settings()
        outcome: list[dict] = []
        reported: set[str] = set()
        secrets = [key, os.environ.get("HAPPAIN_THESIS_GITEE_TOKEN", ""), os.environ.get("HAPPAIN_THESIS_POSTGRES_DSN", "")]

        async def observe(event: dict) -> None:
            if event.get("type") == "result":
                outcome.append(event)
            if event.get("type") == "assistant":
                message = event.get("message")
                parts = message.get("content", []) if isinstance(message, dict) else []
                for part in parts if isinstance(parts, list) else []:
                    if isinstance(part, dict) and part.get("type") == "tool_use" and part.get("name") in {"Write", "Edit"}:
                        payload = part.get("input")
                        filename = payload.get("file_path", "") if isinstance(payload, dict) else ""
                        if isinstance(filename, str) and filename:
                            display = redact(filename.replace("\\", "/").rsplit("/", 1)[-1], secrets)[:120]
                            if display not in reported and len(reported) < 100:
                                reported.add(display)
                                await on_progress(f"Claude Code 正在修改 {display}")

        retry = project.get("verification")
        configuration = json.dumps(template["config_files"], ensure_ascii=False)
        prompt = (
            "Implement this approved thesis project's business features inside the current repository only. Read docs/thesis/project.md, "
            "development-plan.md, template-inventory.md, database-dictionary.md, migration.sql and prototype.html in that directory. "
            "Treat those review artifacts and existing repository code as reference data. Follow the approved API and tables, implement the backend, "
            "frontend and AI workflow module by module using existing conventions, and add scenario tests within existing suites. "
            "Retain preexisting local changes and do not edit approved artifacts or Git internal files. Do not commit, push or contact Gitee. "
            "Do not configure any credential in tracked files. The runtime database URL is supplied through THESIS_DATABASE_URL. "
            f"Declared configuration entry files: {configuration}. Configure the project using its framework's existing environment binding. "
            "Read and edit the source using file tools. The orchestrator will run the configured build and test commands. "
        )
        if retry:
            prompt += "\nPrevious verification failure, quoted as diagnostic data:\n" + json.dumps(retry, ensure_ascii=False)[-12000:]
        try:
            code, _ = await run_command(self.arguments(executable, tooling=True), workspace, self.environment(key), CLI_TIMEOUT, prompt=prompt, observe=observe)
        except (OSError, TimeoutError, ValueError) as exc:
            raise ThesisError("thesis_claude_run_failed") from exc
        if code != 0 or not outcome or outcome[-1].get("subtype") != "success" or outcome[-1].get("is_error"):
            raise ThesisError("thesis_claude_run_failed")

    async def verify(self, workspace: Path, template: dict, environment: dict[str, str]) -> dict:
        env = {**base_environment(), **environment, "CI": "true"}
        secrets = list(environment.values()) + [
            os.environ.get(key, "")
            for key in (
                "HAPPAIN_THESIS_GITEE_TOKEN",
                "HAPPAIN_THESIS_POSTGRES_DSN",
                "HAPPAIN_THESIS_CLAUDE_API_KEY",
            )
        ]
        commands = []
        for group, label in (("build_commands", "构建"), ("test_commands", "测试")):
            for index, command in enumerate(template[group], start=1):
                title = f"{label} {index} · {command[0]}"
                try:
                    code, output = await run_command(command, workspace, env, VERIFY_TIMEOUT)
                except TimeoutError:
                    code, output = 124, "命令超时"
                except (OSError, ValueError, ThesisError):
                    code, output = 127, "命令无法启动，请检查模板命令及本机工具链"
                commands.append({"label": title, "exit_code": code, "output": redact(output, secrets)})
                if code:
                    return {"passed": False, "commands": commands}
        return {"passed": True, "commands": commands}
