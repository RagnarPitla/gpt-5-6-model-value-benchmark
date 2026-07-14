#!/usr/bin/env python3
"""Reproducible GitHub Copilot CLI benchmark runner."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MATRIX = ROOT / "campaign" / "model-matrix.json"
DEFAULT_RUNS = ROOT / "runs"
DEFAULT_RUNTIME_ROOT = Path("/private/tmp/gpt56-benchmark-runtime")
DEFAULT_COPILOT = (
    Path.home()
    / "Library/Application Support/Code - Insiders/User/globalStorage/"
    "github.copilot-chat/copilotCli/copilot"
)
SCHEMA_VERSION = "1.0.0"
CODING_TOOLS = "view,grep,glob,edit,create,benchmark-shell-run"
COMPUTER_USE_TOOLS = (
    "computer-use-list_apps,computer-use-click,computer-use-drag,computer-use-drag_at,"
    "computer-use-get_window_state,"
    "computer-use-patch_text,computer-use-perform_secondary_action,"
    "computer-use-press_key,computer-use-scroll,computer-use-set_value,"
    "computer-use-type_text"
)
COMPUTER_USE_BINARY = (
    Path.home()
    / "Library/Caches/copilot/pkg/darwin-arm64/1.0.71-0/"
    "prebuilds/darwin-arm64/computer-use-mcp"
)
SAFE_SHELL_SOURCE = ROOT / "scripts" / "safe_shell_mcp.py"
IGNORED_TREE_PARTS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".tmp",
    "node_modules",
    ".DS_Store",
}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def configured_private_root() -> Path:
    environment = os.environ.get("BENCHMARK_PRIVATE_ROOT")
    if environment:
        return Path(environment)
    local_config = ROOT / "campaign" / "local-config.json"
    if local_config.exists():
        value = read_json(local_config).get("private_root")
        if isinstance(value, str) and value:
            return Path(value)
    return ROOT / ".private"


def includes_effective_run(run: dict[str, Any]) -> bool:
    lineage_path = ROOT / "campaign" / "effective-campaign.json"
    if not lineage_path.exists():
        return run.get("campaign_id") == read_json(DEFAULT_MATRIX).get("campaign_id")
    lineage = read_json(lineage_path)
    campaign_id = run.get("campaign_id")
    project_id = run.get("project_id")
    replicate = run.get("replicate")
    if not isinstance(campaign_id, str) or not isinstance(project_id, str):
        return False
    if not isinstance(replicate, int):
        return False
    if replicate == 1:
        sources = lineage.get("first_attempt_campaign_by_project")
        return isinstance(sources, dict) and sources.get(project_id) == campaign_id
    return campaign_id == lineage.get("replication_campaign_id")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write("\n")
    temporary.replace(path)


def slug(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-")
    return cleaned or "run"


def command_value(manifest: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = manifest.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
            return " && ".join(value)
        if isinstance(value, dict):
            command = value.get("command")
            if isinstance(command, str) and command.strip():
                return command
    return None


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def harness_hash() -> str:
    digest = hashlib.sha256()
    for path in (Path(__file__).resolve(), SAFE_SHELL_SOURCE.resolve()):
        relative = path.relative_to(ROOT).as_posix().encode()
        digest.update(relative)
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def iter_tree_files(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in IGNORED_TREE_PARTS for part in path.relative_to(root).parts):
            continue
        yield path


def hash_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in iter_tree_files(root):
        relative = path.relative_to(root).as_posix().encode()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(bytes.fromhex(hash_file(path)))
    return digest.hexdigest()


def file_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hash_file(path)
        for path in iter_tree_files(root)
    }


def copy_starter(source: Path, destination: Path) -> None:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in IGNORED_TREE_PARTS}

    shutil.copytree(source, destination, ignore=ignore)


def copy_snapshot(source: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite immutable artifact: {destination}")

    def ignore(_directory: str, names: list[str]) -> set[str]:
        ignored = {name for name in names if name in IGNORED_TREE_PARTS}
        ignored.update({"copilot-home", ".benchmark-home", ".benchmark-tmp", ".benchmark-cache"})
        return ignored

    shutil.copytree(source, destination, ignore=ignore)


def sandbox_literal(value: Path | str) -> str:
    return json.dumps(str(Path(value).resolve()))


def create_sandbox_profile(
    execution_root: Path,
    private_root: Path,
) -> Path:
    execution_root = execution_root.resolve()
    home = Path.home().resolve()
    outer = execution_root / "copilot.sb"
    outer.write_text(
        "\n".join(
            [
                "(version 1)",
                "(allow default)",
                (
                    "(deny file-write* (require-not (require-any "
                    f"(subpath {sandbox_literal(execution_root)}) "
                    '(literal "/dev/null") (literal "/dev/tty") '
                    '(literal "/dev/dtracehelper"))))'
                ),
                (
                    "(deny file-read-data "
                    f"(subpath {sandbox_literal(ROOT.resolve())}))"
                ),
                (
                    "(deny file-read-data "
                    f"(subpath {sandbox_literal(private_root.resolve())}))"
                ),
                (
                    "(deny file-read-data (require-all "
                    f"(subpath {sandbox_literal(execution_root.parent)}) "
                    f"(require-not (subpath {sandbox_literal(execution_root)}))))"
                ),
                (
                    "(deny file-read-data (require-all "
                    f"(subpath {sandbox_literal(home)}) "
                    "(require-not (require-any "
                    f"(subpath {sandbox_literal(execution_root)}) "
                    f"(subpath {sandbox_literal(home / '.config' / 'gh')}) "
                    f"(literal {sandbox_literal(home / '.copilot' / 'config.json')}) "
                    f"(subpath {sandbox_literal(home / 'Library' / 'Keychains')}) "
                    f"(subpath {sandbox_literal(DEFAULT_COPILOT.parent)}) "
                    f"(subpath {sandbox_literal(home / 'Library' / 'Caches' / 'copilot')})"
                    "))))"
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
    return outer


def persist_execution(execution_root: Path, run_dir: Path) -> None:
    workspace = execution_root / "workspace"
    evidence = execution_root / "evidence"
    if workspace.exists():
        copy_snapshot(workspace, run_dir / "workspace")
    if evidence.exists():
        copy_snapshot(evidence, run_dir / "evidence")


def run_shell(
    command: str,
    cwd: Path,
    output_path: Path,
    timeout_seconds: int,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    process_env = os.environ.copy()
    process_env["TZ"] = "UTC"
    if env:
        process_env.update(env)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=process_env,
            shell=True,
            executable="/bin/bash",
            stdout=output,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            text=True,
        )
        timed_out = False
        try:
            exit_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_group(process)
            exit_code = process.returncode if process.returncode is not None else 124
    return {
        "command": command,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": round((time.monotonic() - started) * 1000),
        "output": output_path.name,
    }


def terminate_process_group(process: subprocess.Popen[Any]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    process.wait(timeout=5)


def initialize_baseline(workspace: Path) -> None:
    subprocess.run(
        ["git", "init", "--quiet"],
        cwd=workspace,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(
        ["git", "config", "user.name", "Benchmark Harness"],
        cwd=workspace,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "benchmark@rbuild.ai"],
        cwd=workspace,
        check=True,
    )
    exclude = workspace / ".git" / "info" / "exclude"
    exclude.write_text(
        "__pycache__/\n*.pyc\n.pytest_cache/\n.tmp/\nnode_modules/\n.DS_Store\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(
        ["git", "commit", "--quiet", "-m", "Freeze starter"],
        cwd=workspace,
        check=True,
    )


def git_changed_paths(workspace: Path) -> list[str]:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z"],
        cwd=workspace,
        check=True,
        capture_output=True,
    )
    paths: list[str] = []
    fields = result.stdout.decode("utf-8", errors="replace").split("\0")
    index = 0
    while index < len(fields):
        field = fields[index]
        index += 1
        if not field:
            continue
        status = field[:2]
        path = field[3:]
        if status[0] in {"R", "C"} and index < len(fields):
            path = fields[index]
            index += 1
        paths.append(path)
    return sorted(set(paths))


def save_diff(workspace: Path, output_path: Path) -> None:
    result = subprocess.run(
        ["git", "diff", "--binary", "--no-ext-diff", "HEAD"],
        cwd=workspace,
        check=False,
        capture_output=True,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=workspace,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    with output_path.open("wb") as handle:
        handle.write(result.stdout)
        for relative in untracked:
            if any(part in IGNORED_TREE_PARTS for part in Path(relative).parts):
                continue
            addition = subprocess.run(
                ["git", "diff", "--binary", "--no-index", "/dev/null", relative],
                cwd=workspace,
                check=False,
                capture_output=True,
            )
            handle.write(addition.stdout)


def save_source_archive(workspace: Path, output_path: Path) -> None:
    with tarfile.open(output_path, "w:gz") as archive:
        for path in iter_tree_files(workspace):
            archive.add(path, arcname=path.relative_to(workspace))


def is_writable(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def policy_audit(
    manifest: dict[str, Any],
    workspace: Path,
    baseline_hashes: dict[str, str],
) -> dict[str, Any]:
    current_hashes = file_hashes(workspace)
    changed = sorted(
        path
        for path in set(baseline_hashes) | set(current_hashes)
        if baseline_hashes.get(path) != current_hashes.get(path)
    )
    writable = manifest.get("writable_paths") or manifest.get("writable_files") or []
    if not isinstance(writable, list):
        writable = []
    writable = [str(item) for item in writable]
    forbidden = [path for path in changed if writable and not is_writable(path, writable)]
    return {
        "schema_version": SCHEMA_VERSION,
        "changed_paths": changed,
        "writable_patterns": writable,
        "forbidden_changes": forbidden,
        "passed": not forbidden,
    }


def parse_json_lines(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    if not path.exists():
        return events
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                events.append(
                    {
                        "type": "harness.invalid_jsonl",
                        "line_number": line_number,
                        "raw": line.rstrip("\n"),
                    }
                )
                continue
            if isinstance(value, dict):
                events.append(value)
    return events


def parse_transcript(path: Path) -> dict[str, Any]:
    events = parse_json_lines(path)
    final_response = ""
    result_event: dict[str, Any] | None = None
    tool_starts = 0
    tool_failures = 0
    for event in events:
        event_type = event.get("type")
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if event_type == "assistant.message":
            content = data.get("content")
            if isinstance(content, str) and content.strip():
                final_response = content
        elif event_type == "tool.execution_start":
            tool_starts += 1
        elif event_type == "tool.execution_complete" and data.get("success") is False:
            tool_failures += 1
        elif event_type == "result":
            result_event = event
    return {
        "events": len(events),
        "tool_calls": tool_starts,
        "tool_failures": tool_failures,
        "final_response": final_response,
        "result": result_event,
        "cli_usage": (
            result_event.get("usage")
            if isinstance(result_event, dict)
            and isinstance(result_event.get("usage"), dict)
            else {}
        ),
    }


def parse_otel(path: Path) -> dict[str, Any]:
    spans = []
    seen: set[tuple[Any, Any]] = set()
    for item in parse_json_lines(path):
        if item.get("type") != "span":
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.startswith("chat "):
            continue
        identity = (item.get("traceId"), item.get("spanId"))
        if identity in seen:
            continue
        seen.add(identity)
        spans.append(item)
    spans.sort(key=lambda item: tuple(item.get("startTime") or (0, 0)))
    input_tokens = 0
    output_tokens = 0
    cache_read_input_tokens = 0
    cache_creation_input_tokens = 0
    model_duration = 0.0
    first_chunk_seconds = None
    costs: list[float] = []
    requested_models: list[str] = []
    response_models: list[str] = []
    efforts: list[str] = []
    usage_spans: list[dict[str, int]] = []
    for index, span in enumerate(spans):
        attributes = span.get("attributes")
        if not isinstance(attributes, dict):
            continue
        span_input = int(attributes.get("gen_ai.usage.input_tokens") or 0)
        span_output = int(attributes.get("gen_ai.usage.output_tokens") or 0)
        span_cache_read = int(
            attributes.get("gen_ai.usage.cache_read.input_tokens") or 0
        )
        span_cache_creation = int(
            attributes.get("gen_ai.usage.cache_creation.input_tokens") or 0
        )
        input_tokens += span_input
        output_tokens += span_output
        cache_read_input_tokens += span_cache_read
        cache_creation_input_tokens += span_cache_creation
        usage_spans.append(
            {
                "input_tokens": span_input,
                "output_tokens": span_output,
                "cache_read_input_tokens": span_cache_read,
                "cache_creation_input_tokens": span_cache_creation,
            }
        )
        model_duration += float(attributes.get("github.copilot.server_duration") or 0)
        first_chunk = attributes.get("gen_ai.response.time_to_first_chunk")
        if index == 0 and isinstance(first_chunk, (int, float)):
            first_chunk_seconds = float(first_chunk)
        cost = attributes.get("github.copilot.cost")
        if isinstance(cost, (int, float)):
            costs.append(float(cost))
        for key, destination in (
            ("gen_ai.request.model", requested_models),
            ("gen_ai.response.model", response_models),
            ("gen_ai.request.reasoning.level", efforts),
        ):
            value = attributes.get(key)
            if isinstance(value, str) and value not in destination:
                destination.append(value)
    return {
        "chat_spans": len(spans),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read_input_tokens,
        "cache_creation_input_tokens": cache_creation_input_tokens,
        "model_api_duration_ms": model_duration,
        "time_to_first_chunk_seconds": first_chunk_seconds,
        "copilot_cost_signal": sum(costs) if costs else None,
        "requested_models": requested_models,
        "response_models": response_models,
        "observed_efforts": efforts,
        "usage_spans": usage_spans,
    }


def pricing_for(model: str) -> dict[str, Any] | None:
    research = read_json(ROOT / "research" / "model-research.json")
    data = research.get("models", {}).get(model)
    if not isinstance(data, dict):
        return None
    pricing = data.get("github_copilot_pricing_per_million_tokens")
    if not isinstance(pricing, dict):
        return None
    default_input = pricing.get("default_input_usd", pricing.get("input_usd"))
    default_output = pricing.get("default_output_usd", pricing.get("output_usd"))
    if not isinstance(default_input, (int, float)) or not isinstance(
        default_output, (int, float)
    ):
        return None
    threshold_text = data.get("github_copilot_default_context_threshold")
    threshold = None
    if isinstance(threshold_text, str):
        match = re.search(r"(\d+)K", threshold_text)
        if match:
            threshold = int(match.group(1)) * 1000
    return {
        "default_input": float(default_input),
        "default_output": float(default_output),
        "default_cached_input": (
            float(
                pricing.get(
                    "default_cached_input_usd", pricing.get("cached_input_usd")
                )
            )
            if isinstance(
                pricing.get(
                    "default_cached_input_usd", pricing.get("cached_input_usd")
                ),
                (int, float),
            )
            else None
        ),
        "cache_write": (
            float(pricing["cache_write_usd"])
            if isinstance(pricing.get("cache_write_usd"), (int, float))
            else None
        ),
        "long_input": (
            float(pricing["long_context_input_usd"])
            if isinstance(pricing.get("long_context_input_usd"), (int, float))
            else None
        ),
        "long_output": (
            float(pricing["long_context_output_usd"])
            if isinstance(pricing.get("long_context_output_usd"), (int, float))
            else None
        ),
        "long_cached_input": (
            float(pricing["long_context_cached_input_usd"])
            if isinstance(
                pricing.get("long_context_cached_input_usd"), (int, float)
            )
            else None
        ),
        "threshold": threshold,
    }


def estimate_cost(model: str, usage_spans: list[dict[str, int]]) -> float | None:
    rates = pricing_for(model)
    if rates is None:
        return None
    total = 0.0
    for usage in usage_spans:
        input_tokens = usage["input_tokens"]
        output_tokens = usage["output_tokens"]
        cache_read = usage.get("cache_read_input_tokens", 0)
        cache_creation = usage.get("cache_creation_input_tokens", 0)
        regular_input = max(0, input_tokens - cache_read - cache_creation)
        use_long = bool(
            rates["threshold"]
            and input_tokens > rates["threshold"]
            and rates["long_input"] is not None
            and rates["long_output"] is not None
        )
        input_rate = rates["long_input"] if use_long else rates["default_input"]
        output_rate = rates["long_output"] if use_long else rates["default_output"]
        cached_rate = (
            rates["long_cached_input"]
            if use_long and rates["long_cached_input"] is not None
            else rates["default_cached_input"]
        )
        cache_write_rate = rates["cache_write"] or input_rate
        total += regular_input / 1_000_000 * input_rate
        total += cache_read / 1_000_000 * (cached_rate or input_rate)
        total += cache_creation / 1_000_000 * cache_write_rate
        total += output_tokens / 1_000_000 * output_rate
    return round(total, 8)


def private_evaluator(
    manifest: dict[str, Any],
    private_root: Path,
    project_id: str,
) -> tuple[Path, str] | None:
    private_dir = private_root / project_id
    template = command_value(
        manifest,
        "private_evaluator_command",
        "private_evaluator_command_template",
        "evaluator_command",
        "private_evaluator",
        "evaluator",
    )
    if template:
        return private_dir, template
    for candidate in ("evaluator.py", "evaluate.py", "run_evaluator.py"):
        path = private_dir / candidate
        if path.exists():
            return private_dir, f"python3 {candidate} {{workspace}}"
    return None


def parse_evaluation_output(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    content = path.read_text(encoding="utf-8", errors="replace").strip()
    if not content:
        return None
    try:
        value = json.loads(content)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass
    for line in reversed(content.splitlines()):
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


def normalize_evaluation(
    project_id: str,
    workspace: Path,
    raw: dict[str, Any],
) -> dict[str, Any]:
    assertions = raw.get("assertions")
    if not isinstance(assertions, dict):
        assertions = {}
    failures = raw.get("failures")
    if not isinstance(failures, list):
        tests = raw.get("tests")
        failures = (
            [item for item in tests if isinstance(item, dict) and item.get("status") != "pass"]
            if isinstance(tests, list)
            else []
        )
    critical = raw.get("critical_failures")
    if not isinstance(critical, list):
        critical = []
    summary = raw.get("summary")
    if not isinstance(summary, dict):
        summary = {}

    passed_value = assertions.get(
        "passed",
        raw.get(
            "tests_passed",
            raw.get(
                "passed",
                int(summary.get("hidden_passed") or 0)
                + int(summary.get("public_passed") or 0),
            ),
        ),
    )
    failed_value = assertions.get("failed", raw.get("failed"))
    scoring_groups = raw.get("scoring_groups")
    if not isinstance(scoring_groups, dict):
        scoring_groups = {}
    if isinstance(passed_value, bool) and scoring_groups:
        passed = sum(
            isinstance(value, dict)
            and isinstance(value.get("earned"), (int, float))
            and isinstance(value.get("max"), (int, float))
            and float(value["earned"]) >= float(value["max"])
            for value in scoring_groups.values()
        )
    else:
        passed = (
            int(passed_value)
            if isinstance(passed_value, (int, float))
            and not isinstance(passed_value, bool)
            else 0
        )
    if isinstance(failed_value, (int, float)) and not isinstance(failed_value, bool):
        failed = int(failed_value)
    elif isinstance(raw.get("tests_total"), (int, float)):
        failed = max(0, int(raw["tests_total"]) - passed)
    elif summary:
        failed = int(summary.get("hidden_failed") or 0) + int(
            summary.get("public_failed") or 0
        )
    elif scoring_groups:
        failed = max(0, len(scoring_groups) - passed)
    else:
        failed = len(failures)
    if isinstance(raw.get("total_points"), (int, float)) and isinstance(
        raw.get("max_points"), (int, float)
    ) and float(raw["max_points"]) > 0:
        score = float(raw["total_points"]) / float(raw["max_points"]) * 100
    else:
        score_value = raw.get(
            "score",
            raw.get(
                "normalized_score", raw.get("functional_robustness_score", 0)
            ),
        )
        score = (
            float(score_value)
            if isinstance(score_value, (int, float))
            and not isinstance(score_value, bool)
            else 0.0
        )

    source_groups = raw.get("groups")
    if not isinstance(source_groups, dict):
        source_groups = raw.get("requirement_groups")
    if not isinstance(source_groups, dict):
        source_groups = scoring_groups
    if not isinstance(source_groups, dict):
        source_groups = {}
    groups: dict[str, dict[str, Any]] = {}
    available_points = 0.0
    earned_points = 0.0
    for name, value in source_groups.items():
        if not isinstance(value, dict):
            continue
        weight = value.get(
            "available_points",
            value.get("possible", value.get("weight", value.get("max", 0))),
        )
        earned = value.get(
            "earned_points", value.get("earned", value.get("score", 0))
        )
        if isinstance(value.get("passed"), (int, float)):
            group_passed = int(value.get("passed") or 0)
        elif isinstance(weight, (int, float)) and isinstance(
            earned, (int, float)
        ):
            group_passed = int(float(earned) >= float(weight))
        else:
            group_passed = 0
        group_failed_value = value.get("failed")
        if isinstance(group_failed_value, (int, float)):
            group_failed = int(group_failed_value)
        elif isinstance(value.get("total"), (int, float)):
            group_failed = max(0, int(value["total"]) - group_passed)
        elif "max" in value:
            group_failed = 1 - group_passed
        else:
            group_failed = 0
        available = float(weight) if isinstance(weight, (int, float)) else 0.0
        earned_number = float(earned) if isinstance(earned, (int, float)) else 0.0
        group = {
            "passed": group_passed,
            "failed": group_failed,
            "available_points": available,
            "earned_points": earned_number,
        }
        groups[str(name)] = group
        available_points += available
        earned_points += earned_number
    if available_points <= 0:
        raw_available = raw.get("available_weight", raw.get("available_points"))
        raw_earned = raw.get("earned_weight", raw.get("earned_points"))
        available_points = (
            float(raw_available)
            if isinstance(raw_available, (int, float))
            else 100.0
        )
        earned_points = (
            float(raw_earned)
            if isinstance(raw_earned, (int, float))
            else score / 100 * available_points
        )

    critical_ids: list[str] = []
    for item in critical:
        if isinstance(item, str):
            critical_ids.append(item)
        elif isinstance(item, dict):
            identifier = item.get("id") or item.get("code") or item.get("message")
            critical_ids.append(str(identifier or item))
        else:
            critical_ids.append(str(item))
    return {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "candidate": str(workspace),
        "passed": passed,
        "failed": failed,
        "available_points": round(available_points, 4),
        "earned_points": round(earned_points, 4),
        "score": round(score, 4),
        "critical_failures": critical_ids,
        "groups": groups,
        "failures": failures,
    }


def run_evaluation(
    manifest: dict[str, Any],
    private_root: Path,
    project_id: str,
    workspace: Path,
    evidence: Path,
    timeout_seconds: int,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    evaluator = private_evaluator(manifest, private_root, project_id)
    if evaluator is None:
        return None, {
            "exit_code": None,
            "error": f"No private evaluator found for {project_id}",
        }
    private_dir, template = evaluator
    results_path = evidence / "evaluator-output.json"
    command = template.format(
        workspace=shlex_quote(workspace),
        candidate=shlex_quote(workspace),
        candidate_workspace=shlex_quote(workspace),
        private_dir=shlex_quote(private_dir),
        starter=shlex_quote(ROOT / "benchmarks" / project_id / "starter"),
        results_path=shlex_quote(results_path),
    )
    result = run_shell(
        command,
        cwd=private_dir,
        output_path=evidence / "evaluation.stdout.log",
        timeout_seconds=timeout_seconds,
        env={"BENCHMARK_CANDIDATE": str(workspace)},
    )
    raw = parse_evaluation_output(evidence / "evaluation.stdout.log")
    if raw is None:
        raw = parse_evaluation_output(results_path)
    if raw is None:
        return None, result
    write_json(evidence / "evaluation.raw.json", raw)
    evaluation = normalize_evaluation(project_id, workspace, raw)
    write_json(evidence / "evaluation.json", evaluation)
    return evaluation, result


def shlex_quote(path: Path | str) -> str:
    value = str(path)
    return "'" + value.replace("'", "'\"'\"'") + "'"


def create_mcp_config(
    path: Path,
    workspace: Path,
    execution_root: Path,
    browser_project: bool,
) -> None:
    server_copy = path.parent / "sandbox" / "safe_shell_mcp.py"
    server_copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SAFE_SHELL_SOURCE, server_copy)
    servers: dict[str, Any] = {
        "benchmark-shell": {
            "tools": ["run"],
            "type": "local",
            "command": sys.executable,
            "args": [str(server_copy)],
            "env": {
                "BENCHMARK_WORKSPACE": str(workspace),
                "BENCHMARK_EXECUTION_ROOT": str(execution_root),
            },
        }
    }
    if browser_project:
        if not COMPUTER_USE_BINARY.exists():
            raise FileNotFoundError(
                f"Computer-use MCP not found: {COMPUTER_USE_BINARY}"
            )
        servers["computer-use"] = {
            "tools": [
                "click",
                "drag",
                "drag_at",
                "get_window_state",
                "patch_text",
                "perform_secondary_action",
                "press_key",
                "scroll",
                "set_value",
                "type_text",
            ],
            "type": "local",
            "command": str(COMPUTER_USE_BINARY),
            "args": [],
            "env": {"COMPUTER_USE_DISABLE_ESCAPE_LOCK": "1"},
        }
    write_json(
        path,
        {"mcpServers": servers},
    )


def wait_for_url(url: str, timeout_seconds: int) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if 200 <= response.status < 500:
                    return
        except Exception as error:  # The final exception is surfaced below.
            last_error = error
        time.sleep(0.25)
    raise TimeoutError(f"Service did not become ready at {url}: {last_error}")


def start_service(
    manifest: dict[str, Any],
    workspace: Path,
    evidence: Path,
) -> subprocess.Popen[Any] | None:
    service = manifest.get("service") or manifest.get("browser_service")
    if not isinstance(service, dict):
        return None
    command = service.get("command") or service.get("start_command")
    if not isinstance(command, str) or not command.strip():
        return None
    log = (evidence / "service.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        command,
        cwd=workspace,
        shell=True,
        executable="/bin/bash",
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    )
    setattr(process, "_benchmark_log_handle", log)
    health_url = service.get("health_url")
    if isinstance(health_url, str) and health_url:
        try:
            wait_for_url(health_url, int(service.get("startup_timeout_seconds", 30)))
        except Exception:
            terminate_process_group(process)
            log.close()
            raise
    return process


def stop_service(process: subprocess.Popen[Any] | None) -> None:
    if process is None:
        return
    terminate_process_group(process)
    log = getattr(process, "_benchmark_log_handle", None)
    if log is not None:
        log.close()


def start_browser(
    manifest: dict[str, Any],
    workspace: Path,
    evidence: Path,
) -> subprocess.Popen[Any] | None:
    browser = manifest.get("browser")
    if not isinstance(browser, dict):
        return None
    command = browser.get("open_command")
    if not isinstance(command, str) or not command.strip():
        return None
    profile = evidence.parent / "browser-profile"
    profile.mkdir()
    formatted = command.format(
        workspace=shlex_quote(workspace),
        evidence=shlex_quote(evidence),
        browser_profile=shlex_quote(profile),
    )
    log = (evidence / "browser.log").open("w", encoding="utf-8")
    process = subprocess.Popen(
        formatted,
        cwd=workspace,
        shell=True,
        executable="/bin/bash",
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    )
    setattr(process, "_benchmark_log_handle", log)
    time.sleep(float(browser.get("startup_wait_seconds", 2)))
    if process.poll() is not None:
        log.close()
        raise RuntimeError(
            f"Browser exited during startup with code {process.returncode}"
        )
    return process


def build_copilot_command(
    copilot: Path,
    workspace: Path,
    prompt: str,
    model: str,
    effort: str,
    session_id: str,
    run_id: str,
    evidence: Path,
    execution_root: Path,
    browser_project: bool,
) -> list[str]:
    tools = CODING_TOOLS
    command = [
        str(copilot),
        "-C",
        str(workspace),
        "-p",
        prompt,
        "--model",
        model,
        "--effort",
        effort,
        "--context",
        "default",
        f"--available-tools={tools}",
        "--allow-all-tools",
        "--no-ask-user",
        "--no-custom-instructions",
        "--disable-builtin-mcps",
        "--no-remote-export",
        "--no-auto-update",
        "--output-format",
        "json",
        "--stream",
        "off",
        "--session-id",
        session_id,
        "--name",
        run_id,
        "--log-dir",
        str(evidence / "logs"),
    ]
    if browser_project:
        command[command.index(f"--available-tools={tools}")] = (
            f"--available-tools={tools},{COMPUTER_USE_TOOLS}"
        )
    mcp_config = evidence / "mcp-config.json"
    create_mcp_config(
        mcp_config,
        workspace=workspace,
        execution_root=execution_root,
        browser_project=browser_project,
    )
    command.extend(["--additional-mcp-config", f"@{mcp_config}"])
    return command


def run_copilot(
    command: list[str],
    workspace: Path,
    evidence: Path,
    copilot_home: Path,
    outer_profile: Path,
    timeout_seconds: int,
) -> dict[str, Any]:
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "logs").mkdir(parents=True, exist_ok=True)
    copilot_home.mkdir(parents=True, exist_ok=True)
    stdout_path = evidence / "transcript.jsonl"
    stderr_path = evidence / "stderr.log"
    otel_path = evidence / "otel.jsonl"
    process_env = os.environ.copy()
    process_env.update(
        {
            "COPILOT_HOME": str(copilot_home),
            "COPILOT_OTEL_FILE_EXPORTER_PATH": str(otel_path),
            "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "true",
            "TMPDIR": str(evidence.parent / "tmp"),
            "XDG_CACHE_HOME": str(evidence.parent / "cache"),
            "NPM_CONFIG_CACHE": str(evidence.parent / "cache" / "npm"),
            "PIP_CACHE_DIR": str(evidence.parent / "cache" / "pip"),
            "TZ": "UTC",
        }
    )
    for path in (
        Path(process_env["TMPDIR"]),
        Path(process_env["XDG_CACHE_HOME"]),
    ):
        path.mkdir(parents=True, exist_ok=True)
    sandboxed_command = ["/usr/bin/sandbox-exec", "-f", str(outer_profile), *command]
    started = time.monotonic()
    started_at = utc_now()
    with stdout_path.open("w", encoding="utf-8") as stdout, stderr_path.open(
        "w", encoding="utf-8"
    ) as stderr:
        process = subprocess.Popen(
            sandboxed_command,
            cwd=workspace,
            env=process_env,
            stdout=stdout,
            stderr=stderr,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            text=True,
        )
        timed_out = False
        try:
            exit_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            terminate_process_group(process)
            exit_code = process.returncode if process.returncode is not None else 124
    return {
        "started_at": started_at,
        "ended_at": utc_now(),
        "wall_duration_ms": round((time.monotonic() - started) * 1000),
        "exit_code": exit_code,
        "timed_out": timed_out,
        "argv": sandboxed_command,
    }


def project_paths(project_id: str) -> tuple[Path, Path, Path, dict[str, Any]]:
    project_dir = ROOT / "benchmarks" / project_id
    manifest_path = project_dir / "manifest.json"
    prompt_path = project_dir / "prompt.txt"
    starter = project_dir / "starter"
    for path in (manifest_path, prompt_path, starter):
        if not path.exists():
            raise FileNotFoundError(f"Missing benchmark project artifact: {path}")
    return project_dir, starter, prompt_path, read_json(manifest_path)


def validate_manifest(
    project_id: str,
    starter: Path,
    manifest: dict[str, Any],
    private_root: Path,
) -> list[str]:
    errors: list[str] = []
    required_strings = (
        "schema_version",
        "project_id",
        "title",
        "category",
        "public_test_command",
        "private_evaluator_command",
    )
    for key in required_strings:
        if not isinstance(manifest.get(key), str) or not str(manifest[key]).strip():
            errors.append(f"{project_id}: manifest.{key} must be a non-empty string")
    if manifest.get("project_id") != project_id:
        errors.append(
            f"{project_id}: manifest project_id is {manifest.get('project_id')!r}"
        )
    for key in ("timeout_seconds", "evaluator_timeout_seconds"):
        if not isinstance(manifest.get(key), int) or int(manifest[key]) <= 0:
            errors.append(f"{project_id}: manifest.{key} must be a positive integer")
    writable = manifest.get("writable_paths")
    if not isinstance(writable, list) or not writable or not all(
        isinstance(item, str) and item for item in writable
    ):
        errors.append(f"{project_id}: writable_paths must contain path patterns")
    for key in ("setup_command", "public_test_command"):
        command = manifest.get(key)
        if isinstance(command, str) and "|| true" in command:
            errors.append(f"{project_id}: {key} must not hide failures with '|| true'")
    for path in starter.rglob("*"):
        if any(part in IGNORED_TREE_PARTS for part in path.relative_to(starter).parts):
            continue
        if path.is_symlink():
            errors.append(f"{project_id}: starter contains symlink {path.relative_to(starter)}")
    private_dir = private_root / project_id
    if not private_dir.exists():
        errors.append(f"{project_id}: private evaluator directory missing: {private_dir}")
    return errors


def freeze_errors(
    matrix_path: Path,
    private_root: Path,
) -> list[str]:
    freeze_path = ROOT / "campaign" / "freeze.json"
    if not freeze_path.exists():
        return ["Campaign freeze is missing"]
    freeze = read_json(freeze_path)
    errors: list[str] = []
    if freeze.get("matrix_sha256") != hash_file(matrix_path):
        errors.append("Frozen matrix hash does not match campaign/model-matrix.json")
    if freeze.get("harness_sha256") != harness_hash():
        errors.append("Frozen harness hash does not match the benchmark runner")
    projects = freeze.get("projects")
    if not isinstance(projects, dict):
        return errors + ["Freeze does not contain project hashes"]
    for project_id, expected in projects.items():
        if not isinstance(expected, dict):
            errors.append(f"Freeze entry for {project_id} is invalid")
            continue
        project_dir, starter, prompt, _manifest = project_paths(project_id)
        actual = {
            "starter_sha256": hash_tree(starter),
            "prompt_sha256": hash_file(prompt),
            "manifest_sha256": hash_file(project_dir / "manifest.json"),
            "private_evaluator_sha256": hash_tree(private_root / project_id)
            if (private_root / project_id).exists()
            else None,
        }
        for key, value in actual.items():
            if expected.get(key) != value:
                errors.append(f"{project_id}: frozen {key} does not match")
    return errors


def run_id_for(
    campaign_id: str,
    project_id: str,
    model: str,
    effort: str,
    replicate: int,
) -> str:
    return "__".join(
        [
            slug(campaign_id),
            slug(project_id),
            slug(model),
            slug(effort),
            f"r{replicate}",
        ]
    )


def _run_one_impl(
    project_id: str,
    model: str,
    effort: str,
    replicate: int,
    campaign_id: str,
    runs_root: Path,
    private_root: Path,
    copilot: Path,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    force: bool = False,
) -> dict[str, Any]:
    if campaign_id == "frontier-earned-cost-v1":
        frozen = freeze_errors(DEFAULT_MATRIX, private_root)
        if frozen:
            raise RuntimeError(
                "Campaign freeze validation failed: " + "; ".join(frozen)
            )
    cell_id = run_id_for(campaign_id, project_id, model, effort, replicate)
    run_id = cell_id
    run_dir = runs_root / run_id
    run_json_path = run_dir / "run.json"
    replacement_for_harness = False
    if run_dir.exists():
        if not force:
            if not run_json_path.exists():
                raise FileExistsError(
                    f"Immutable run directory exists without run.json: {run_dir}"
                )
            result = read_json(run_json_path)
            if (
                result.get("status") == "harness_error"
                and result.get("analysis_included") is False
            ):
                replacement_for_harness = True
            else:
                print(f"SKIP {run_id}: {result.get('status')}", flush=True)
                return result
        suffix = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        kind = "replacement" if replacement_for_harness else "retry"
        run_id = f"{cell_id}__{kind}-{suffix}-{uuid.uuid4().hex[:8]}"
        run_dir = runs_root / run_id
        run_json_path = run_dir / "run.json"
    analysis_included = run_id == cell_id or replacement_for_harness
    execution_root = runtime_root.resolve() / f"{run_id}-{uuid.uuid4().hex[:8]}"
    workspace = execution_root / "workspace"
    evidence = execution_root / "evidence"
    run_dir.mkdir(parents=True)
    execution_root.mkdir(parents=True)
    lock_path = run_dir / ".lock"
    lock_path.write_text(str(os.getpid()), encoding="utf-8")

    _project_dir, starter, prompt_path, manifest = project_paths(project_id)
    prompt = prompt_path.read_text(encoding="utf-8")
    copy_starter(starter, workspace)
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "prompt.txt").write_text(prompt, encoding="utf-8")

    hashes = {
        "starter_sha256": hash_tree(starter),
        "prompt_sha256": hash_file(prompt_path),
        "manifest_sha256": hash_file(ROOT / "benchmarks" / project_id / "manifest.json"),
        "harness_sha256": harness_hash(),
    }
    prepared_at = utc_now()
    write_json(
        run_json_path,
        {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "cell_id": cell_id,
            "campaign_id": campaign_id,
            "project_id": project_id,
            "model": model,
            "requested_effort": effort,
            "observed_efforts": [],
            "replicate": replicate,
            "status": "prepared",
            "termination_reason": None,
            "timestamps": {
                "started_at": prepared_at,
                "ended_at": prepared_at,
                "wall_duration_ms": 0,
            },
            "hashes": hashes,
            "telemetry": {
                "input_tokens": 0,
                "output_tokens": 0,
                "model_api_duration_ms": 0,
                "time_to_first_chunk_seconds": None,
                "copilot_cost_signal": None,
                "estimated_token_cost_usd": None,
                "tool_calls": 0,
            },
            "analysis_included": analysis_included,
            "runtime_execution_root": str(execution_root),
        },
    )
    timeout_seconds = int(
        manifest.get("timeout_seconds")
        or manifest.get("wall_timeout_seconds")
        or manifest.get("time_limit_seconds")
        or 2700
    )
    setup_command = command_value(manifest, "setup_command", "setup")
    setup_result = None
    if setup_command:
        setup_result = run_shell(
            setup_command,
            cwd=workspace,
            output_path=evidence / "setup.log",
            timeout_seconds=min(timeout_seconds, 600),
        )
        write_json(evidence / "setup.json", setup_result)
        if setup_result["exit_code"] != 0:
            result = {
                "schema_version": SCHEMA_VERSION,
                "run_id": run_id,
                "cell_id": cell_id,
                "campaign_id": campaign_id,
                "project_id": project_id,
                "model": model,
                "requested_effort": effort,
                "observed_efforts": [],
                "replicate": replicate,
                "status": "setup_error",
                "termination_reason": "setup command failed",
                "timestamps": {
                    "started_at": utc_now(),
                    "ended_at": utc_now(),
                    "wall_duration_ms": setup_result["duration_ms"],
                },
                "hashes": hashes,
                "telemetry": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "model_api_duration_ms": 0,
                    "time_to_first_chunk_seconds": None,
                    "copilot_cost_signal": None,
                    "estimated_token_cost_usd": None,
                    "tool_calls": 0,
                },
                "setup": setup_result,
                "analysis_included": analysis_included,
            }
            persist_execution(execution_root, run_dir)
            write_json(run_json_path, result)
            lock_path.unlink(missing_ok=True)
            shutil.rmtree(execution_root)
            print(f"DONE {run_id}: setup_error", flush=True)
            return result

    initialize_baseline(workspace)
    baseline_hashes = file_hashes(workspace)
    write_json(evidence / "baseline-hashes.json", baseline_hashes)

    browser_project = project_id == "p4-browser-reconciliation" or bool(
        manifest.get("browser")
    )
    service = None
    browser_process = None
    session_id = str(uuid.uuid4())
    outer_profile = create_sandbox_profile(
        execution_root=execution_root,
        private_root=private_root,
    )
    sandbox_evidence = evidence / "sandbox"
    sandbox_evidence.mkdir()
    shutil.copy2(outer_profile, sandbox_evidence / "copilot.sb")
    command = build_copilot_command(
        copilot=copilot,
        workspace=workspace,
        prompt=prompt,
        model=model,
        effort=effort,
        session_id=session_id,
        run_id=run_id,
        evidence=evidence,
        execution_root=execution_root,
        browser_project=browser_project,
    )
    initial = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "cell_id": cell_id,
        "campaign_id": campaign_id,
        "project_id": project_id,
        "model": model,
        "requested_effort": effort,
        "observed_efforts": [],
        "replicate": replicate,
        "status": "running",
        "termination_reason": None,
        "timestamps": {
            "started_at": utc_now(),
            "ended_at": utc_now(),
            "wall_duration_ms": 0,
        },
        "hashes": hashes,
        "telemetry": {
            "input_tokens": 0,
            "output_tokens": 0,
            "model_api_duration_ms": 0,
            "time_to_first_chunk_seconds": None,
            "copilot_cost_signal": None,
            "estimated_token_cost_usd": None,
            "tool_calls": 0,
        },
        "session_id": session_id,
        "setup": setup_result,
        "analysis_included": analysis_included,
        "runtime_execution_root": str(execution_root),
    }
    write_json(run_json_path, initial)
    try:
        service = start_service(manifest, workspace, evidence)
        if browser_project:
            browser_process = start_browser(manifest, workspace, evidence)
        process_result = run_copilot(
            command=command,
            workspace=workspace,
            evidence=evidence,
            copilot_home=evidence / "copilot-home",
            outer_profile=outer_profile,
            timeout_seconds=timeout_seconds,
        )
    except Exception as error:
        process_result = {
            "started_at": initial["timestamps"]["started_at"],
            "ended_at": utc_now(),
            "wall_duration_ms": 0,
            "exit_code": None,
            "timed_out": False,
            "argv": command,
            "harness_error": repr(error),
        }
    finally:
        stop_service(browser_process)
        stop_service(service)

    transcript = parse_transcript(evidence / "transcript.jsonl")
    otel = parse_otel(evidence / "otel.jsonl")
    (evidence / "final-response.txt").write_text(
        transcript["final_response"], encoding="utf-8"
    )
    save_diff(workspace, evidence / "final.diff")
    save_source_archive(workspace, evidence / "source.tar.gz")
    audit = policy_audit(manifest, workspace, baseline_hashes)
    write_json(evidence / "policy-audit.json", audit)

    public_command = command_value(
        manifest,
        "public_test_command",
        "test_command",
        "public_tests",
    )
    public_result = None
    if public_command:
        public_result = run_shell(
            public_command,
            cwd=workspace,
            output_path=evidence / "public-test.log",
            timeout_seconds=min(timeout_seconds, 900),
        )
        write_json(evidence / "public-test.json", public_result)

    evaluation, evaluation_process = run_evaluation(
        manifest=manifest,
        private_root=private_root,
        project_id=project_id,
        workspace=workspace,
        evidence=evidence,
        timeout_seconds=int(
            manifest.get("evaluator_timeout_seconds") or min(timeout_seconds, 1200)
        ),
    )
    if evaluation_process is not None:
        write_json(evidence / "evaluation-process.json", evaluation_process)

    status = "completed"
    termination_reason = "agent completed"
    if process_result.get("harness_error"):
        status = "cli_error"
        termination_reason = str(process_result["harness_error"])
    elif process_result.get("timed_out"):
        status = "timeout"
        termination_reason = "wall-clock limit exceeded"
    elif process_result.get("exit_code") != 0:
        status = "cli_error"
        termination_reason = f"Copilot exited {process_result.get('exit_code')}"
    elif not audit["passed"]:
        status = "policy_violation"
        termination_reason = "files outside writable paths changed"
    elif evaluation is None:
        status = "evaluator_error"
        termination_reason = "private evaluator did not emit valid JSON"

    model_match = bool(otel["response_models"]) and all(
        observed == model for observed in otel["response_models"]
    )
    effort_match = bool(otel["observed_efforts"]) and all(
        observed == effort for observed in otel["observed_efforts"]
    )
    estimated_cost = (
        estimate_cost(model, otel["usage_spans"]) if model_match else None
    )
    cli_usage = transcript["cli_usage"]
    cli_api_duration = cli_usage.get("totalApiDurationMs")
    duration_delta = (
        round(float(otel["model_api_duration_ms"]) - float(cli_api_duration), 4)
        if isinstance(cli_api_duration, (int, float))
        else None
    )
    result = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "cell_id": cell_id,
        "campaign_id": campaign_id,
        "project_id": project_id,
        "model": model,
        "requested_effort": effort,
        "observed_efforts": otel["observed_efforts"],
        "replicate": replicate,
        "status": status,
        "termination_reason": termination_reason,
        "timestamps": {
            "started_at": process_result["started_at"],
            "ended_at": process_result["ended_at"],
            "wall_duration_ms": process_result["wall_duration_ms"],
        },
        "hashes": hashes,
        "telemetry": {
            "input_tokens": otel["input_tokens"],
            "output_tokens": otel["output_tokens"],
            "cache_read_input_tokens": otel["cache_read_input_tokens"],
            "cache_creation_input_tokens": otel[
                "cache_creation_input_tokens"
            ],
            "model_api_duration_ms": otel["model_api_duration_ms"],
            "time_to_first_chunk_seconds": otel["time_to_first_chunk_seconds"],
            "copilot_cost_signal": otel["copilot_cost_signal"],
            "estimated_token_cost_usd": estimated_cost,
            "estimated_cost_assumption": (
                "Each chat span is priced from its observed regular, cache-read, "
                "cache-creation, and output token classes using the frozen GitHub "
                "rates and per-request context tier. Missing cache classes are "
                "treated as regular input. Cost is omitted when the observed "
                "response model differs from the requested model."
            ),
            "tool_calls": transcript["tool_calls"],
            "tool_failures": transcript["tool_failures"],
            "chat_spans": otel["chat_spans"],
            "requested_models": otel["requested_models"],
            "response_models": otel["response_models"],
            "model_match": model_match,
            "effort_match": effort_match,
            "cli_total_api_duration_ms": cli_api_duration,
            "cli_session_duration_ms": cli_usage.get("sessionDurationMs"),
            "otel_cli_duration_delta_ms": duration_delta,
        },
        "session_id": session_id,
        "copilot_exit_code": process_result.get("exit_code"),
        "setup": setup_result,
        "analysis_included": analysis_included,
        "public_test": public_result,
        "evaluation_summary": {
            "score": evaluation.get("score") if evaluation else None,
            "passed": (
                (evaluation.get("assertions") or {}).get("passed")
                if evaluation and isinstance(evaluation.get("assertions"), dict)
                else evaluation.get("passed") if evaluation else None
            ),
            "failed": (
                (evaluation.get("assertions") or {}).get("failed")
                if evaluation and isinstance(evaluation.get("assertions"), dict)
                else evaluation.get("failed") if evaluation else None
            ),
            "critical_failures": evaluation.get("critical_failures", [])
            if evaluation
            else [],
        },
        "policy_audit": {
            "passed": audit["passed"],
            "forbidden_changes": audit["forbidden_changes"],
        },
        "changed_paths": audit["changed_paths"],
        "artifacts": {
            "transcript": "evidence/transcript.jsonl",
            "otel": "evidence/otel.jsonl",
            "final_response": "evidence/final-response.txt",
            "diff": "evidence/final.diff",
            "source_archive": "evidence/source.tar.gz",
            "public_test": "evidence/public-test.json",
            "evaluation": "evidence/evaluation.json",
            "policy_audit": "evidence/policy-audit.json",
        },
    }
    persist_execution(execution_root, run_dir)
    write_json(run_json_path, result)
    lock_path.unlink(missing_ok=True)
    shutil.rmtree(execution_root)
    print(
        f"DONE {run_id}: {status}, score={result['evaluation_summary']['score']}, "
        f"tokens={otel['input_tokens'] + otel['output_tokens']}",
        flush=True,
    )
    return result


def run_one(
    project_id: str,
    model: str,
    effort: str,
    replicate: int,
    campaign_id: str,
    runs_root: Path,
    private_root: Path,
    copilot: Path,
    runtime_root: Path = DEFAULT_RUNTIME_ROOT,
    force: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    try:
        return _run_one_impl(
            project_id=project_id,
            model=model,
            effort=effort,
            replicate=replicate,
            campaign_id=campaign_id,
            runs_root=runs_root,
            private_root=private_root,
            copilot=copilot,
            runtime_root=runtime_root,
            force=force,
        )
    except Exception as error:
        cell_id = run_id_for(
            campaign_id, project_id, model, effort, replicate
        )
        candidates = [
            path
            for path in runs_root.glob(f"{cell_id}*")
            if (path / ".lock").exists() and (path / "run.json").exists()
        ]
        if candidates:
            run_dir = max(candidates, key=lambda path: path.stat().st_mtime_ns)
        else:
            suffix = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            run_dir = runs_root / f"{cell_id}__harness-{suffix}-{uuid.uuid4().hex[:8]}"
            run_dir.mkdir(parents=True, exist_ok=False)
        run_path = run_dir / "run.json"
        result = read_json(run_path) if run_path.exists() else {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_dir.name,
            "cell_id": cell_id,
            "campaign_id": campaign_id,
            "project_id": project_id,
            "model": model,
            "requested_effort": effort,
            "observed_efforts": [],
            "replicate": replicate,
            "hashes": {},
            "telemetry": {
                "input_tokens": 0,
                "output_tokens": 0,
                "model_api_duration_ms": 0,
                "tool_calls": 0,
            },
            "analysis_included": False,
        }
        execution_text = result.get("runtime_execution_root")
        execution_root = (
            Path(execution_text)
            if isinstance(execution_text, str) and execution_text
            else None
        )
        persisted = False
        if execution_root is not None and execution_root.exists():
            for name in ("workspace", "evidence"):
                source = execution_root / name
                destination = run_dir / name
                if source.exists() and not destination.exists():
                    copy_snapshot(source, destination)
            persisted = True
        ended = utc_now()
        timestamps = result.get("timestamps")
        if not isinstance(timestamps, dict):
            timestamps = {}
        timestamps.update(
            {
                "ended_at": ended,
                "wall_duration_ms": round((time.monotonic() - started) * 1000),
            }
        )
        timestamps.setdefault("started_at", ended)
        result.update(
            {
                "status": "harness_error",
                "termination_reason": repr(error),
                "analysis_included": False,
                "timestamps": timestamps,
                "runtime_execution_root": (
                    None if persisted else str(execution_root or "")
                ),
            }
        )
        write_json(run_path, result)
        (run_dir / ".lock").unlink(missing_ok=True)
        if persisted and execution_root is not None:
            shutil.rmtree(execution_root)
        print(f"DONE {run_dir.name}: harness_error", flush=True)
        return result


def expand_matrix(matrix: dict[str, Any]) -> list[dict[str, Any]]:
    campaign_id = str(matrix["campaign_id"])
    replicate = int(matrix.get("replicate", 1))
    cells: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, int]] = set()
    for ladder in matrix.get("ladders", []):
        model = str(ladder["model"])
        for effort in ladder.get("efforts", []):
            for project_id in ladder.get("projects", []):
                key = (str(project_id), model, str(effort), replicate)
                if key in seen:
                    continue
                seen.add(key)
                cells.append(
                    {
                        "campaign_id": campaign_id,
                        "project_id": str(project_id),
                        "model": model,
                        "effort": str(effort),
                        "replicate": replicate,
                    }
                )
    return cells


def filter_cells(
    cells: list[dict[str, Any]],
    projects: list[str] | None,
    models: list[str] | None,
    efforts: list[str] | None,
) -> list[dict[str, Any]]:
    return [
        cell
        for cell in cells
        if (not projects or cell["project_id"] in projects)
        and (not models or cell["model"] in models)
        and (not efforts or cell["effort"] in efforts)
    ]


def command_freeze(args: argparse.Namespace) -> int:
    matrix = read_json(args.matrix)
    private_root = args.private_root
    projects = sorted(
        {
            project
            for ladder in matrix.get("ladders", [])
            for project in ladder.get("projects", [])
        }
    )
    freeze: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "campaign_id": matrix["campaign_id"],
        "created_at": utc_now(),
        "matrix_sha256": hash_file(args.matrix),
        "harness_sha256": harness_hash(),
        "projects": {},
    }
    for project_id in projects:
        project_dir, starter, prompt, manifest = project_paths(project_id)
        manifest_errors = validate_manifest(
            project_id, starter, manifest, private_root
        )
        if manifest_errors:
            raise RuntimeError("; ".join(manifest_errors))
        private_dir = private_root / project_id
        freeze["projects"][project_id] = {
            "starter_sha256": hash_tree(starter),
            "prompt_sha256": hash_file(prompt),
            "manifest_sha256": hash_file(project_dir / "manifest.json"),
            "private_evaluator_sha256": hash_tree(private_dir)
            if private_dir.exists()
            else None,
        }
    freeze_path = ROOT / "campaign" / "freeze.json"
    if freeze_path.exists():
        existing = read_json(freeze_path)
        comparable_existing = dict(existing)
        comparable_new = dict(freeze)
        comparable_existing.pop("created_at", None)
        comparable_new.pop("created_at", None)
        if comparable_existing != comparable_new:
            raise RuntimeError(
                "Campaign is already frozen with different hashes; preserve the "
                "existing freeze and create a new campaign ID for changed artifacts."
            )
        print(json.dumps(existing, indent=2))
        return 0
    write_json(freeze_path, freeze)
    print(json.dumps(freeze, indent=2))
    return 0


def command_doctor(args: argparse.Namespace) -> int:
    matrix = read_json(args.matrix)
    errors: list[str] = []
    if not args.copilot.exists():
        errors.append(f"Copilot binary missing: {args.copilot}")
    if shutil.which("sandbox-exec") is None:
        errors.append("sandbox-exec is required for model workspace isolation")
    if not SAFE_SHELL_SOURCE.exists():
        errors.append(f"Safe shell MCP missing: {SAFE_SHELL_SOURCE}")
    projects = sorted({cell["project_id"] for cell in expand_matrix(matrix)})
    for project_id in projects:
        try:
            _project_dir, starter, _prompt, manifest = project_paths(project_id)
            errors.extend(
                validate_manifest(project_id, starter, manifest, args.private_root)
            )
        except Exception as error:
            errors.append(str(error))
    if not args.private_root.exists():
        errors.append(f"Private evaluator root missing: {args.private_root}")
    status = {
        "ok": not errors,
        "copilot": str(args.copilot),
        "copilot_exists": args.copilot.exists(),
        "private_root": str(args.private_root),
        "matrix_cells": len(expand_matrix(matrix)),
        "projects": projects,
        "sandbox_exec": shutil.which("sandbox-exec"),
        "safe_shell_source": str(SAFE_SHELL_SOURCE),
        "safe_shell_exists": SAFE_SHELL_SOURCE.exists(),
        "freeze": (
            {"present": True, "errors": freeze_errors(args.matrix, args.private_root)}
            if (ROOT / "campaign" / "freeze.json").exists()
            else {"present": False, "errors": []}
        ),
        "errors": sorted(set(errors)),
    }
    print(json.dumps(status, indent=2))
    return 0 if status["ok"] else 1


def command_run(args: argparse.Namespace) -> int:
    result = run_one(
        project_id=args.project,
        model=args.model,
        effort=args.effort,
        replicate=args.replicate,
        campaign_id=args.campaign_id,
        runs_root=args.runs_root,
        private_root=args.private_root,
        copilot=args.copilot,
        runtime_root=args.runtime_root,
        force=args.force,
    )
    return 1 if result.get("status") == "harness_error" else 0


def command_matrix(args: argparse.Namespace) -> int:
    matrix = read_json(args.matrix)
    frozen = freeze_errors(args.matrix, args.private_root)
    if frozen:
        raise RuntimeError("Campaign freeze validation failed: " + "; ".join(frozen))
    cells = filter_cells(
        expand_matrix(matrix),
        projects=args.project,
        models=args.model,
        efforts=args.effort,
    )
    coding = [
        cell for cell in cells if cell["project_id"] != "p4-browser-reconciliation"
    ]
    browser = [
        cell for cell in cells if cell["project_id"] == "p4-browser-reconciliation"
    ]
    print(
        f"Campaign {matrix['campaign_id']}: {len(coding)} coding cells, "
        f"{len(browser)} browser cells",
        flush=True,
    )
    failures: list[str] = []

    def execute(cell: dict[str, Any]) -> None:
        try:
            result = run_one(
                project_id=cell["project_id"],
                model=cell["model"],
                effort=cell["effort"],
                replicate=cell["replicate"],
                campaign_id=cell["campaign_id"],
                runs_root=args.runs_root,
                private_root=args.private_root,
                copilot=args.copilot,
                runtime_root=args.runtime_root,
                force=args.force,
            )
            if result.get("status") == "harness_error":
                failures.append(
                    f"{cell['project_id']} {cell['model']} {cell['effort']}: "
                    f"{result.get('termination_reason')}"
                )
        except Exception as error:
            message = (
                f"{cell['project_id']} {cell['model']} {cell['effort']}: {error!r}"
            )
            failures.append(message)
            print(f"HARNESS ERROR {message}", file=sys.stderr, flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        list(executor.map(execute, coding))
    for cell in browser:
        execute(cell)
    write_json(
        args.runs_root / "campaign-execution.json",
        {
            "schema_version": SCHEMA_VERSION,
            "campaign_id": matrix["campaign_id"],
            "completed_at": utc_now(),
            "cells_requested": len(cells),
            "harness_errors": failures,
        },
    )
    return 1 if failures else 0


def command_replications(args: argparse.Namespace) -> int:
    frozen = freeze_errors(args.matrix, args.private_root)
    if frozen:
        raise RuntimeError("Campaign freeze validation failed: " + "; ".join(frozen))
    plan = read_json(args.plan)
    cells: list[dict[str, Any]] = []
    for selected in plan.get("cells", []):
        if not isinstance(selected, dict):
            continue
        for replicate in selected.get("required_replicates", []):
            if not isinstance(replicate, int) or replicate <= 1:
                continue
            cells.append(
                {
                    "campaign_id": str(plan["campaign_id"]),
                    "project_id": str(selected["project_id"]),
                    "model": str(selected["model"]),
                    "effort": str(selected["effort"]),
                    "replicate": replicate,
                }
            )
    coding = [
        cell for cell in cells if cell["project_id"] != "p4-browser-reconciliation"
    ]
    browser = [
        cell for cell in cells if cell["project_id"] == "p4-browser-reconciliation"
    ]
    failures: list[str] = []

    def execute(cell: dict[str, Any]) -> None:
        result = run_one(
            project_id=cell["project_id"],
            model=cell["model"],
            effort=cell["effort"],
            replicate=cell["replicate"],
            campaign_id=cell["campaign_id"],
            runs_root=args.runs_root,
            private_root=args.private_root,
            copilot=args.copilot,
            runtime_root=args.runtime_root,
            force=False,
        )
        if result.get("status") == "harness_error":
            failures.append(
                f"{cell['project_id']} {cell['model']} {cell['effort']} "
                f"r{cell['replicate']}: {result.get('termination_reason')}"
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        list(executor.map(execute, coding))
    for cell in browser:
        execute(cell)
    write_json(
        args.runs_root / "replication-execution.json",
        {
            "schema_version": SCHEMA_VERSION,
            "campaign_id": plan["campaign_id"],
            "completed_at": utc_now(),
            "cells_requested": len(cells),
            "harness_errors": failures,
        },
    )
    return 1 if failures else 0


def command_aggregate(args: argparse.Namespace) -> int:
    rows: list[dict[str, Any]] = []
    for run_path in sorted(args.runs_root.glob("*/run.json")):
        run = read_json(run_path)
        if run.get("analysis_included") is False or not includes_effective_run(run):
            continue
        telemetry = run.get("telemetry") or {}
        evaluation = run.get("evaluation_summary") or {}
        rows.append(
            {
                "run_id": run.get("run_id"),
                "campaign_id": run.get("campaign_id"),
                "project_id": run.get("project_id"),
                "model": run.get("model"),
                "effort": run.get("requested_effort"),
                "replicate": run.get("replicate"),
                "status": run.get("status"),
                "score": evaluation.get("score"),
                "passed": evaluation.get("passed"),
                "failed": evaluation.get("failed"),
                "critical_failures": len(evaluation.get("critical_failures") or []),
                "wall_duration_ms": (run.get("timestamps") or {}).get(
                    "wall_duration_ms"
                ),
                "input_tokens": telemetry.get("input_tokens"),
                "output_tokens": telemetry.get("output_tokens"),
                "cache_read_input_tokens": telemetry.get(
                    "cache_read_input_tokens"
                ),
                "cache_creation_input_tokens": telemetry.get(
                    "cache_creation_input_tokens"
                ),
                "total_tokens": (telemetry.get("input_tokens") or 0)
                + (telemetry.get("output_tokens") or 0),
                "estimated_token_cost_usd": telemetry.get(
                    "estimated_token_cost_usd"
                ),
                "tool_calls": telemetry.get("tool_calls"),
                "forbidden_changes": len(
                    (run.get("policy_audit") or {}).get("forbidden_changes") or []
                ),
            }
        )
    results_dir = ROOT / "results"
    results_dir.mkdir(exist_ok=True)
    write_json(
        results_dir / "runs.json",
        {
            "schema_version": SCHEMA_VERSION,
            "generated_at": utc_now(),
            "runs": rows,
        },
    )
    fieldnames = list(rows[0]) if rows else []
    with (results_dir / "runs.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fieldnames, lineterminator="\n"
        )
        if fieldnames:
            writer.writeheader()
            writer.writerows(rows)
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = f"{row['model']}|{row['effort']}|{row['project_id']}"
        grouped[key] = row
    write_json(
        results_dir / "summary.json",
        {
            "schema_version": SCHEMA_VERSION,
            "generated_at": utc_now(),
            "run_count": len(rows),
            "completed_count": sum(row["status"] == "completed" for row in rows),
            "cells": grouped,
        },
    )
    print(f"Aggregated {len(rows)} runs into {results_dir}")
    return 0


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX)
    common.add_argument("--runs-root", type=Path, default=DEFAULT_RUNS)
    common.add_argument("--runtime-root", type=Path, default=DEFAULT_RUNTIME_ROOT)
    common.add_argument(
        "--private-root",
        type=Path,
        default=configured_private_root(),
    )
    common.add_argument(
        "--copilot",
        type=Path,
        default=Path(os.environ.get("COPILOT_BIN", str(DEFAULT_COPILOT))),
    )
    top = argparse.ArgumentParser(description=__doc__)
    subparsers = top.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", parents=[common])
    doctor.set_defaults(function=command_doctor)

    freeze = subparsers.add_parser("freeze", parents=[common])
    freeze.set_defaults(function=command_freeze)

    run = subparsers.add_parser("run", parents=[common])
    run.add_argument("--project", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--effort", required=True)
    run.add_argument("--replicate", type=int, default=1)
    run.add_argument("--campaign-id", default="frontier-earned-cost-v1")
    run.add_argument("--force", action="store_true")
    run.set_defaults(function=command_run)

    matrix = subparsers.add_parser("matrix", parents=[common])
    matrix.add_argument("--jobs", type=int, default=4)
    matrix.add_argument("--project", action="append")
    matrix.add_argument("--model", action="append")
    matrix.add_argument("--effort", action="append")
    matrix.add_argument("--force", action="store_true")
    matrix.set_defaults(function=command_matrix)

    replications = subparsers.add_parser("replications", parents=[common])
    replications.add_argument(
        "--plan",
        type=Path,
        default=ROOT / "campaign" / "replication-plan.json",
    )
    replications.add_argument("--jobs", type=int, default=4)
    replications.set_defaults(function=command_replications)

    aggregate = subparsers.add_parser("aggregate", parents=[common])
    aggregate.set_defaults(function=command_aggregate)
    return top


def main() -> int:
    args = parser().parse_args()
    return int(args.function(args))


if __name__ == "__main__":
    raise SystemExit(main())
