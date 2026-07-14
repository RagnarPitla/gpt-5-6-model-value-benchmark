#!/usr/bin/env python3
"""Minimal MCP server for running benchmark commands in a restricted workspace."""

from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import sys
import time
import re
from pathlib import Path
from typing import Any


MAX_OUTPUT_BYTES = 100_000
MAX_TIMEOUT_SECONDS = 600
BLOCKED_PATTERNS = (
    re.compile(r"\$\{[^}]*@P\}"),
    re.compile(r"\$\{!"),
    re.compile(r"(^|[;&|\s])eval([\s;|&]|$)"),
    re.compile(r"(^|[;&|\s/])(?:gh|security|printenv|launchctl|osascript)([\s;|&]|$)"),
    re.compile(r"(^|[;&|\s/])(?:curl|wget|scp|ssh|nc|ncat)([\s;|&]|$)"),
    re.compile(r"(?:COPILOT|GITHUB|GH)_?(?:TOKEN|HOME)"),
)


def send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def response(request_id: Any, result: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def error(request_id: Any, code: int, message: str) -> None:
    send(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        }
    )


def terminate(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    process.wait(timeout=3)


def safe_environment(workspace: Path) -> dict[str, str]:
    execution_text = os.environ.get("BENCHMARK_EXECUTION_ROOT")
    execution_root = (
        Path(execution_text).resolve()
        if execution_text
        else workspace / ".benchmark-runtime"
    )
    home = execution_root / "shell" / "home"
    temporary = execution_root / "shell" / "tmp"
    cache = execution_root / "shell" / "cache"
    for path in (home, temporary, cache):
        path.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.environ.get(
            "PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        ),
        "HOME": str(home),
        "TMPDIR": str(temporary),
        "XDG_CACHE_HOME": str(cache),
        "NPM_CONFIG_CACHE": str(cache / "npm"),
        "PIP_CACHE_DIR": str(cache / "pip"),
        "PYTHONPYCACHEPREFIX": str(cache / "pycache"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "CI": "1",
        "NO_COLOR": "1",
        "TZ": "UTC",
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
    }


def run_command(command: str, timeout_seconds: int) -> tuple[str, bool]:
    workspace_text = os.environ.get("BENCHMARK_WORKSPACE")
    if not workspace_text:
        return "Benchmark shell is missing its workspace configuration.", True
    workspace = Path(workspace_text).resolve()
    if any(pattern.search(command) for pattern in BLOCKED_PATTERNS):
        return "Command rejected by the benchmark shell safety policy.", True
    timeout_seconds = max(1, min(timeout_seconds, MAX_TIMEOUT_SECONDS))
    argv = ["/bin/bash", "-c", command]
    process = subprocess.Popen(
        argv,
        cwd=workspace,
        env=safe_environment(workspace),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
    )
    started = time.monotonic()
    output = bytearray()
    selector = selectors.DefaultSelector()
    assert process.stdout is not None
    selector.register(process.stdout, selectors.EVENT_READ)
    timed_out = False
    while True:
        if time.monotonic() - started > timeout_seconds:
            timed_out = True
            terminate(process)
        events = selector.select(timeout=0.1)
        for key, _mask in events:
            chunk = key.fileobj.read1(8192)
            if chunk:
                if len(output) < MAX_OUTPUT_BYTES:
                    output.extend(chunk[: MAX_OUTPUT_BYTES - len(output)])
            else:
                selector.unregister(key.fileobj)
        if process.poll() is not None and not selector.get_map():
            break
    exit_code = process.returncode if process.returncode is not None else 124
    text = output.decode("utf-8", errors="replace")
    if len(output) >= MAX_OUTPUT_BYTES:
        text += "\n[output truncated by benchmark shell]"
    text += (
        f"\n[command {'timed out' if timed_out else 'completed'} "
        f"with exit code {exit_code}]"
    )
    return text, timed_out


def tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "run",
            "description": (
                "Run a Bash command inside the benchmark workspace. Commands cannot access "
                "the user's home directory, private evaluator, credentials, or external "
                "network. Use this for tests, builds, local inspection, and workspace-only "
                "file changes when the dedicated edit/create tools are not suitable."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The Bash command to run from the workspace root.",
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_TIMEOUT_SECONDS,
                        "default": 120,
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        }
    ]


def handle(message: dict[str, Any]) -> None:
    method = message.get("method")
    request_id = message.get("id")
    if method == "initialize":
        requested = (message.get("params") or {}).get("protocolVersion")
        response(
            request_id,
            {
                "protocolVersion": requested or "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "rbuild-benchmark-shell",
                    "version": "1.0.0",
                },
            },
        )
    elif method == "tools/list":
        response(request_id, {"tools": tools()})
    elif method == "tools/call":
        params = message.get("params") or {}
        if params.get("name") != "run":
            error(request_id, -32602, "Unknown tool")
            return
        arguments = params.get("arguments") or {}
        command = arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            error(request_id, -32602, "command must be a non-empty string")
            return
        timeout = arguments.get("timeout_seconds", 120)
        if not isinstance(timeout, int):
            error(request_id, -32602, "timeout_seconds must be an integer")
            return
        text, failed = run_command(command, timeout)
        response(
            request_id,
            {
                "content": [{"type": "text", "text": text}],
                "isError": failed,
            },
        )
    elif request_id is not None:
        error(request_id, -32601, f"Method not found: {method}")


def main() -> int:
    for name in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        os.environ.pop(name, None)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict):
            handle(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
