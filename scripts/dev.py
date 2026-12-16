#!/usr/bin/env python3
"""Run the local development services in the current console."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TextIO
from urllib.request import ProxyHandler, build_opener

from dotenv_exports import parse_dotenv
from pnpm import run_pnpm

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
HOST = "127.0.0.1"


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a port number") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("expected a port between 1 and 65535")
    return port


def gateway_environment(frontend_url: str) -> dict[str, str]:
    environment = dict(os.environ)
    # Match the Gateway's explicit dotenv selection, which is relative to backend/.
    selected_env = environment.get("DEER_FLOW_ENV_FILE")
    dotenv_path = BACKEND / selected_env if selected_env else ROOT / ".env"
    dotenv_disabled = environment.get("PYTHON_DOTENV_DISABLED", "").casefold() in {
        "1",
        "true",
        "t",
        "yes",
        "y",
    }
    if dotenv_path.is_file() and not dotenv_disabled:
        scope = {**environment, "PWD": str(ROOT)}
        assignments = dict(
            parse_dotenv(dotenv_path.read_text(encoding="utf-8-sig"), scope)
        )
        environment = {**assignments, **environment}

    project_root = environment.get("DEER_FLOW_PROJECT_ROOT") or str(ROOT)
    runtime_home = environment.get("DEER_FLOW_HOME") or str(BACKEND / ".deer-flow")
    environment["DEER_FLOW_PROJECT_ROOT"] = str((ROOT / project_root).resolve())
    environment["DEER_FLOW_HOME"] = str((ROOT / runtime_home).resolve())

    configured_origins = environment.get("GATEWAY_CORS_ORIGINS", "").split(",")
    origins = [origin.strip() for origin in configured_origins if origin.strip()]
    if frontend_url not in origins:
        origins.append(frontend_url)
    environment["GATEWAY_CORS_ORIGINS"] = ",".join(origins)
    return environment


def run_gateway(port: int, frontend_url: str) -> int:
    environment = gateway_environment(frontend_url)
    runtime_dirs = {
        BACKEND / "sandbox",
        BACKEND / ".deer-flow",
        Path(environment["DEER_FLOW_HOME"]),
    }
    for directory in runtime_dirs:
        directory.mkdir(parents=True, exist_ok=True)

    # Watch backend code, excluding runtime files written by agent sessions.
    environment["WEB_CONCURRENCY"] = "1"
    command = [
        "uv",
        "run",
        "--no-sync",
        "uvicorn",
        "app.gateway.app:app",
        "--host",
        HOST,
        "--port",
        str(port),
        "--reload",
        "--reload-include",
        "*.yaml",
        "--reload-include",
        ".env",
        "--reload-exclude",
        ".venv",
    ]
    for directory in sorted(runtime_dirs):
        command.extend(("--reload-exclude", str(directory)))
    print(f"Gateway health  http://{HOST}:{port}/health/ready", flush=True)
    return subprocess.run(command, cwd=BACKEND, env=environment, check=False).returncode


def forward_logs(service: str, output: TextIO) -> None:
    with output:
        for line in output:
            print(f"[{service}] {line.rstrip()}", flush=True)


def run_all(backend_port: int, frontend_port: int, timeout: int) -> int:
    if sys.platform != "win32":
        print(
            "Run the backend and frontend commands separately on this platform.",
            file=sys.stderr,
        )
        return 1

    ports = ["--backend-port", str(backend_port), "--frontend-port", str(frontend_port)]
    prepare = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-File",
            str(ROOT / "scripts/start-all.ps1"),
            "-Prepare",
            "-BackendPort",
            str(backend_port),
            "-FrontendPort",
            str(frontend_port),
        ],
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    if prepare.returncode:
        return prepare.returncode

    urls = {
        "backend": f"http://{HOST}:{backend_port}/health/ready",
        "frontend": f"http://{HOST}:{frontend_port}/workspace",
    }
    opener = build_opener(ProxyHandler({}))
    processes = {}
    log_threads = []
    try:
        for service in urls:
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), service, *ports],
                cwd=ROOT,
                env={
                    **os.environ,
                    "PYTHONUNBUFFERED": "1",
                    "PYTHONIOENCODING": "utf-8",
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            processes[service] = process
            assert process.stdout is not None
            thread = threading.Thread(
                target=forward_logs, args=(service, process.stdout), daemon=True
            )
            log_threads.append(thread)
            thread.start()

        pending = set(urls)
        deadline = time.monotonic() + timeout
        while True:
            for service, process in processes.items():
                if (status := process.poll()) is not None:
                    print(
                        f"[{service}] Exited with status {status}.",
                        file=sys.stderr,
                        flush=True,
                    )
                    return status or 1

            for service in sorted(pending):
                try:
                    with opener.open(urls[service], timeout=2) as response:
                        if response.status == 200:
                            pending.remove(service)
                            print(f"[{service}] Ready {urls[service]}", flush=True)
                except OSError:
                    pass

            if pending and time.monotonic() >= deadline:
                print(
                    f"Timed out waiting for {', '.join(sorted(pending))}.",
                    file=sys.stderr,
                    flush=True,
                )
                return 1
            time.sleep(0.5)
    finally:
        for process in processes.values():
            if process.poll() is None:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        for thread in log_threads:
            thread.join(timeout=1)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=("all", "backend", "frontend"))
    parser.add_argument("--backend-port", type=port_number, default=8001)
    parser.add_argument("--frontend-port", type=port_number, default=3001)
    parser.add_argument("--startup-timeout", type=int, default=120, metavar="SECONDS")
    args = parser.parse_args()
    if args.backend_port == args.frontend_port:
        parser.error("the backend and frontend must use different ports")
    if args.startup_timeout < 1:
        parser.error("the startup timeout must be at least one second")

    frontend_url = f"http://{HOST}:{args.frontend_port}"
    gateway_url = f"http://{HOST}:{args.backend_port}"
    try:
        if args.service == "all":
            return run_all(args.backend_port, args.frontend_port, args.startup_timeout)
        if args.service == "backend":
            return run_gateway(args.backend_port, frontend_url)

        os.environ.update(
            NEXT_PUBLIC_BACKEND_BASE_URL=gateway_url,
            NEXT_PUBLIC_LANGGRAPH_BASE_URL=f"{gateway_url}/api",
            DEER_FLOW_INTERNAL_GATEWAY_BASE_URL=gateway_url,
        )
        print(f"Workspace       {frontend_url}/workspace", flush=True)
        print(f"Gateway         {gateway_url}", flush=True)
        return run_pnpm(
            ["run", "dev", "--hostname", HOST, "--port", str(args.frontend_port)]
        )
    except KeyboardInterrupt:
        return 130
    except (OSError, UnicodeError) as exc:
        print(f"Could not start {args.service}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
