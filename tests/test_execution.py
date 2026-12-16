from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from happain_thesis_creator import claude
from happain_thesis_creator.contracts import ThesisError
from happain_thesis_creator.postgres import Postgres, validate_scripts


def test_migrations_require_unique_transactional_scripts():
    validate_scripts([("init.sql", "CREATE TABLE accounts (id integer PRIMARY KEY)")])
    for scripts in [
        [("init.sql", "COMMIT;"), ("migration.sql", "SELECT 1")],
        [("init.sql", "CREATE DATABASE app")],
        [("init.sql", "SELECT 1"), ("init.sql", "SELECT 2")],
        [("broken.sql", "CREAT TABLE app()")],
    ]:
        with pytest.raises(ThesisError, match="thesis_postgres_migration_invalid"):
            validate_scripts(scripts)


def test_project_environment_uses_own_login_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HAPPAIN_THESIS_POSTGRES_DSN", "postgresql://provisioner:private@127.0.0.1:5432/postgres")
    database = "thesis_" + "a" * 32
    database_provider = Postgres(tmp_path)
    password = database_provider._password(database, create=True)
    assert database_provider._password(database, create=True) == password
    runtime_url = database_provider.project_environment(database)["THESIS_DATABASE_URL"]
    assert runtime_url.startswith(f"postgresql://{database}:{password}@127.0.0.1:5432/{database}")
    assert "provisioner" not in runtime_url and "private" not in runtime_url
    with pytest.raises(ThesisError, match="thesis_postgres_database_invalid"):
        database_provider.project_environment("postgres")
    monkeypatch.setenv("HAPPAIN_THESIS_POSTGRES_DSN", "host=other.example user=provisioner")
    with pytest.raises(ThesisError, match="thesis_postgres_configuration_invalid"):
        database_provider.project_environment(database)


def test_claude_preflight_and_implementation_keep_secrets_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("HAPPAIN_THESIS_CLAUDE_API_KEY", "test-anthropic-secret")
    monkeypatch.setenv("HAPPAIN_THESIS_GITEE_TOKEN", "test-gitee-secret")
    monkeypatch.setenv("HAPPAIN_THESIS_POSTGRES_DSN", "test-postgres-secret")
    monkeypatch.setattr(claude, "resolve_executable", lambda command: command)
    reports = []

    async def run(command, workspace, environment, timeout, *, prompt, observe):
        assert "--bare" in command and "--restricted" in command
        assert "--dangerously-skip-permissions" not in command
        assert environment["ANTHROPIC_API_KEY"] == "test-anthropic-secret"
        assert "HAPPAIN_THESIS_GITEE_TOKEN" not in environment and "HAPPAIN_THESIS_POSTGRES_DSN" not in environment
        if workspace == tmp_path:
            assert "Read,Glob,Grep,Edit,Write" in command
            assert "docs/thesis/project.md" in prompt and "Do not commit, push" in prompt
            await observe(
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {"type": "tool_use", "name": "Write", "input": {"file_path": "src/test-anthropic-secret.py"}},
                        ]
                    },
                }
            )
        await observe({"type": "result", "subtype": "success", "is_error": False})
        return 0, "unused"

    async def report(message):
        reports.append(message)

    async def scenario():
        adapter = claude.Claude()
        await adapter.preflight()
        await adapter.implement(tmp_path, {"config_files": ["config.py"]}, {}, on_progress=report)

    monkeypatch.setattr(claude, "run_command", run)
    asyncio.run(scenario())
    assert reports == ["Claude Code 正在修改 [redacted].py"]


def test_actual_runner_captures_stream_on_windows_and_other_hosts(tmp_path):
    events = []

    async def observe(event):
        events.append(event)

    if os.name == "nt":
        launcher = tmp_path / "mock claude.cmd"
        launcher.write_text(f'@echo off\n"{sys.executable}" "%~dp0simulate.py"\n', encoding="utf-8")
        command = [str(launcher)]
    else:
        command = [sys.executable, str(tmp_path / "simulate.py")]
    (tmp_path / "simulate.py").write_text(
        'import json, sys\nprint(json.dumps({"type": "result", "prompt": sys.stdin.buffer.read().decode("utf-8")}))\n', encoding="utf-8"
    )
    code, output = asyncio.run(claude.run_command(command, Path(tmp_path), claude.base_environment(), 10, prompt="中文", observe=observe))
    assert code == 0 and json.loads(output)["type"] == "result"
    assert events[0]["prompt"] == "中文"


def test_verify_stops_on_failure_and_redacts_runtime_url(tmp_path, monkeypatch):
    calls = []
    runtime_url = "postgresql://project:credential@localhost/db"
    monkeypatch.setenv("HAPPAIN_THESIS_CLAUDE_API_KEY", "claude-secret")

    async def run(command, workspace, environment, timeout):
        calls.append(command[0])
        assert workspace == tmp_path
        assert "ANTHROPIC_API_KEY" not in environment
        assert environment["THESIS_DATABASE_URL"] == runtime_url
        return (1 if command[0] == "test" else 0), f"diagnostics {runtime_url} claude-secret"

    monkeypatch.setattr(claude, "run_command", run)
    result = asyncio.run(
        claude.Claude().verify(tmp_path, {"build_commands": [["build"]], "test_commands": [["test"], ["unreachable"]]}, {"THESIS_DATABASE_URL": runtime_url})
    )
    assert calls == ["build", "test"]
    assert not result["passed"]
    assert [entry["exit_code"] for entry in result["commands"]] == [0, 1]
    assert all(entry["output"] == "diagnostics [redacted] [redacted]" for entry in result["commands"])
