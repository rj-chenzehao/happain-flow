from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv

from .claude import argv, command_environment
from .contracts import ThesisError
from .postgres import Postgres
from .store import Store


async def launch(root: Path, project: str, command: list[str]) -> int:
    store = Store(root / "state.sqlite3")
    record = await asyncio.to_thread(store.project, project)
    repository = root / "projects" / project / "repository"
    if record["stage"] != "completed" or repository.is_junction() or repository.is_symlink() or not repository.is_dir():
        raise ThesisError("thesis_project_not_ready")
    env = await asyncio.to_thread(Postgres(root / "credentials").project_environment, record["database_name"])
    # Interactive launches are local operator actions. Use the configured command
    # environment scrubber and inject only this project's database connection.
    command_args = argv(command)
    if os.name == "nt" and len(command_args) == 6 and Path(command_args[0]).name.casefold() == "cmd.exe":
        command_args = subprocess.list2cmdline(command_args[:-1]) + " " + command_args[-1]
        return await asyncio.to_thread(subprocess.call, command_args, cwd=repository, env=command_environment(env))
    process = await asyncio.create_subprocess_exec(*command_args, cwd=repository, env=command_environment(env))
    return await process.wait()


def main():
    parser = argparse.ArgumentParser(description="Run a command in a delivered thesis project with its PostgreSQL connection.")
    parser.add_argument("--env-file", type=Path, help="Path to the Flow deployment's dotenv file.")
    parser.add_argument("project", type=UUID)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.env_file:
        if not args.env_file.is_file():
            parser.error("The dotenv file does not exist.")
        load_dotenv(args.env_file)
    directory = os.environ.get("HAPPAIN_THESIS_DATA_DIR", "")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not Path(directory).is_absolute() or not command:
        parser.error("Set HAPPAIN_THESIS_DATA_DIR and provide a command after the project ID.")
    try:
        return asyncio.run(launch(Path(directory).resolve(), str(args.project), command))
    except (OSError, ThesisError) as exc:
        parser.exit(1, f"Unable to start project ({getattr(exc, 'code', 'thesis_launch_failed')}).\n")


if __name__ == "__main__":
    raise SystemExit(main())
