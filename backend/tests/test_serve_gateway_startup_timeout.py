"""Exercise launcher startup and the Gateway HTTP readiness probe."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread

import pytest
from support.shell import require_script_bash

REPO_ROOT = Path(__file__).resolve().parents[2]

# Stub process launches and the HTTP probe to exercise the launcher's timeout
# forwarding, failure diagnostics and cleanup without starting the stack.
_PRELUDE = r"""
git() { return 1; }
pgrep() { return 1; }
nginx() { return 0; }
ss() { return 1; }
netstat() { return 1; }
powershell.exe() {
    if [[ "$*" == *stop-windows-services.ps1* ]]; then
        if [ "$TEST_RECLAIM" = 1 ] && [[ "$*" == *-ForcePorts* ]]; then touch "$TEST_RECLAIMED"; fi
        return 0
    fi
    [ ! -f "$TEST_RECLAIMED" ] || return 1
    if [ "$WAIT_FOR_PORT_PORT" = "$TEST_CONFLICT_PORT" ]; then echo 12345; else return 1; fi
}
lsof() { return 1; }
sleep() { :; }
python3() {
    if [ "$1" = ./scripts/wait-for-gateway.py ]; then
        for attempt in {1..50}; do
            [ ! -f "$TEST_STARTED" ] || break
            command sleep 0.02
        done
        [ -f "$TEST_STARTED" ] || return 1
        if [ "$TEST_READY_AT" -le "$3" ]; then return 0; fi
        echo "Gateway did not return HTTP 200 after ${3}s."
        return 1
    fi
    "$TEST_PYTHON" "$@"
}
env() {
    if [ "$1" = python3 ]; then shift; python3 "$@"; else command env "$@"; fi
}
sh() {
    case "$*" in
        *uvicorn*)
            printf 'Gateway is still initializing\n' > logs/gateway.log
            touch "$TEST_STARTED"
            ;;
    esac
}
nohup() { sh "$@"; }
bash() {
    if [ "$1" = ./scripts/wait-for-port.sh ] && [ "$2" != 8001 ]; then return 0; fi
    command "$TEST_BASH" "$@"
}
export -f lsof sleep ss netstat powershell.exe
source "$@"
"""


def _run_launcher(tmp_path: Path, *, timeout: str | None, ready_at: int = 145, args: tuple[str, ...] = ("--dev",), dotenv: bool = False, conflict_port: str = "", reclaim: bool = False) -> subprocess.CompletedProcess[str]:
    checkout = tmp_path / "checkout"
    scripts = checkout / "scripts"
    scripts.mkdir(parents=True)
    (checkout / "backend").mkdir()
    for name in ("serve.sh", "dotenv_exports.py", "wait-for-port.sh", "detect_uv_extras.py"):
        shutil.copy2(REPO_ROOT / "scripts" / name, scripts / name)
    (scripts / "nginx-local-conf.sh").write_text("printf 'test-nginx.conf\\n'\n", encoding="utf-8", newline="\n")
    (scripts / "config-upgrade.sh").write_text("exit 0\n", encoding="utf-8", newline="\n")
    (scripts / "cleanup-containers.sh").write_text('printf "cleanup\\n" >> "$TEST_CLEANUP"\n', encoding="utf-8", newline="\n")
    (checkout / "config.yaml").write_text("models: []\n", encoding="utf-8", newline="\n")
    bash = require_script_bash()
    env = {key: value for key, value in os.environ.items() if key not in {"BASH_ENV", "ENV", "DEER_FLOW_GATEWAY_STARTUP_TIMEOUT", "DEER_FLOW_ENV_FILE"}}
    env.update(
        TEST_BASH=bash,
        TEST_PYTHON=Path(sys.executable).as_posix(),
        TEST_STARTED=(tmp_path / "started").as_posix(),
        TEST_CLEANUP=(tmp_path / "cleanup").as_posix(),
        TEST_READY_AT=str(ready_at),
        TEST_CONFLICT_PORT=conflict_port,
        TEST_RECLAIM=str(int(reclaim)),
        TEST_RECLAIMED=(tmp_path / "reclaimed").as_posix(),
        DEER_FLOW_HOME=(tmp_path / "runtime").as_posix(),
        DEER_FLOW_PROJECT_ROOT=checkout.as_posix(),
        DEER_FLOW_CONFIG_PATH=(checkout / "config.yaml").as_posix(),
    )
    if timeout is not None:
        if dotenv:
            (checkout / ".env").write_text(f"DEER_FLOW_GATEWAY_STARTUP_TIMEOUT={timeout}\n", encoding="utf-8", newline="\n")
        else:
            env["DEER_FLOW_GATEWAY_STARTUP_TIMEOUT"] = timeout
    return subprocess.run(
        [bash, "-c", _PRELUDE, "startup-timeout-test", (scripts / "serve.sh").as_posix(), "--skip-install", *args],
        cwd=checkout,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )


@pytest.mark.parametrize("args", [("--dev",), ("--prod",), ("--dev", "--daemon")])
def test_configured_gateway_timeout_allows_slow_startup(tmp_path: Path, args: tuple[str, ...]) -> None:
    result = _run_launcher(tmp_path, timeout="240", args=args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Gateway started on localhost:8001" in result.stdout


def test_gateway_timeout_can_be_loaded_from_dotenv(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout="240", dotenv=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_default_gateway_timeout_accepts_a_fast_startup(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout=None, ready_at=5)
    assert result.returncode == 0, result.stdout + result.stderr


def test_windows_frontend_listener_is_reported_before_gateway_launch(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout=None, conflict_port="3000")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Frontend cannot start because port 3000 is already in use" in result.stdout
    assert "12345" in result.stdout
    assert not (tmp_path / "started").exists()


def test_windows_cleanup_reclaims_gateway_port_before_launch(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout=None, ready_at=5, conflict_port="8001", reclaim=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "reclaimed").exists()
    assert "Gateway started on localhost:8001" in result.stdout


def test_http_probe_waits_for_healthy_response() -> None:
    requested = Event()
    healthy = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if healthy.is_set() and self.path == "/health" else 503)
            self.end_headers()
            requested.set()

    with HTTPServer(("127.0.0.1", 0), Handler) as server, ThreadPoolExecutor() as executor:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            probe = executor.submit(subprocess.run, [sys.executable, str(REPO_ROOT / "scripts/wait-for-gateway.py"), str(server.server_port), "5"], capture_output=True, timeout=10)
            assert requested.wait(timeout=5)
            assert not probe.done()
            healthy.set()
            assert probe.result().returncode == 0
        finally:
            server.shutdown()
            thread.join()


def test_default_gateway_timeout_remains_bounded(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout=None)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "after 30s" in result.stdout
    assert "Gateway is still initializing" in result.stdout
    assert "DEER_FLOW_GATEWAY_STARTUP_TIMEOUT" in result.stdout
    assert (tmp_path / "cleanup").read_text(encoding="utf-8").splitlines() == ["cleanup", "cleanup"]


def test_configured_gateway_timeout_still_times_out_and_cleans_up(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout="40")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "after 40s" in result.stdout
    assert (tmp_path / "cleanup").read_text(encoding="utf-8").splitlines() == ["cleanup", "cleanup"]


@pytest.mark.parametrize("value", ["", "0", "-1", "1.5", "abc", "9999999999999999999999999999999"])
@pytest.mark.parametrize("action", ["--dev", "--restart"])
def test_invalid_gateway_timeout_does_not_stop_services(tmp_path: Path, value: str, action: str) -> None:
    result = _run_launcher(tmp_path, timeout=value, args=(action,))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "DEER_FLOW_GATEWAY_STARTUP_TIMEOUT must be a positive integer" in result.stdout + result.stderr
    assert not (tmp_path / "cleanup").exists()
    assert not (tmp_path / "started").exists()


def test_invalid_gateway_timeout_does_not_block_stop(tmp_path: Path) -> None:
    result = _run_launcher(tmp_path, timeout="invalid", args=("--stop",))
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "cleanup").exists()
    assert not (tmp_path / "started").exists()
