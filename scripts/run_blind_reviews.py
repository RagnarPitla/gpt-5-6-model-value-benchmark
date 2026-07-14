#!/usr/bin/env python3
"""Run one consistent model-blind review over every anonymized packet."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PACKETS = ROOT / "reviews" / "packets"
WORKSPACES = ROOT / "reviews" / "workspaces"
RESULTS = ROOT / "reviews" / "results"
EVIDENCE = ROOT / "reviews" / "evidence"
EVIDENCE_ATTEMPTS = ROOT / "reviews" / "evidence-attempts"
DEFAULT_COPILOT = (
    Path.home()
    / "Library/Application Support/Code - Insiders/User/globalStorage/"
    "github.copilot-chat/copilotCli/copilot"
)
CRITERIA = (
    "correctness_by_inspection",
    "clarity",
    "architecture_fit",
    "scope_restraint",
    "robustness_by_design",
    "maintainability",
)
REVIEWER = "claude-sonnet-4.6-high-blind-v1"


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def configured_private_root() -> Path:
    config = ROOT / "campaign" / "local-config.json"
    if config.exists():
        value = read_json(config).get("private_root")
        if isinstance(value, str) and value:
            return Path(value)
    return ROOT / ".private"


def sandbox_literal(value: Path | str) -> str:
    return json.dumps(str(Path(value).resolve()))


def sandbox_profile(runtime: Path, private_root: Path) -> Path:
    profile = runtime / "review.sb"
    home = Path.home().resolve()
    profile.write_text(
        "\n".join(
            [
                "(version 1)",
                "(allow default)",
                (
                    "(deny file-write* (require-not (require-any "
                    f"(subpath {sandbox_literal(runtime)}) "
                    '(literal "/dev/null") (literal "/dev/tty") '
                    '(literal "/dev/dtracehelper"))))'
                ),
                f"(deny file-read-data (subpath {sandbox_literal(ROOT)}))",
                f"(deny file-read-data (subpath {sandbox_literal(private_root)}))",
                f"(allow file-read-data (subpath {sandbox_literal(runtime)}))",
                f"(allow file-read-metadata (subpath {sandbox_literal(runtime)}))",
                f"(allow file-read-data (subpath {sandbox_literal(home / '.config/gh')}))",
                f"(allow file-read-data (subpath {sandbox_literal(home / '.local/share/gh')}))",
                (
                    "(allow file-read-data "
                    f"(subpath {sandbox_literal(home / 'Library/Keychains')}))"
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return profile


def terminate(process: subprocess.Popen[str]) -> None:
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


def final_response(path: Path) -> str:
    result = ""
    if not path.exists():
        return result
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") != "assistant.message":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        content = data.get("content")
        if isinstance(content, str) and content.strip():
            result = content
    return result


def parse_review(content: str, artifact_id: str) -> dict[str, Any]:
    text = content.strip()
    candidates: list[dict[str, Any]] = []
    for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL):
        try:
            value = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "scores" in value:
            candidates.append(value)
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "scores" in value:
            candidates.append(value)
    if not candidates:
        raise ValueError("Reviewer did not return a JSON object")
    value = candidates[-1]
    scores = value.get("scores")
    if not isinstance(scores, dict):
        raise ValueError("Review scores are missing")
    normalized_scores: dict[str, int] = {}
    for criterion in CRITERIA:
        score = scores.get(criterion)
        if not isinstance(score, int) or not 0 <= score <= 4:
            raise ValueError(f"Invalid score for {criterion}")
        normalized_scores[criterion] = score
    would_ship = value.get("would_ship")
    if would_ship not in {"yes", "minor_edits", "major_rework", "no"}:
        raise ValueError("Invalid would_ship value")
    repair_minutes = value.get("repair_minutes")
    if not isinstance(repair_minutes, int) or repair_minutes < 0:
        raise ValueError("Invalid repair_minutes value")
    findings = value.get("findings")
    if not isinstance(findings, list):
        raise ValueError("Review findings must be an array")
    clean_findings = []
    for finding in findings:
        if not isinstance(finding, dict):
            raise ValueError("Each finding must be an object")
        severity = finding.get("severity")
        description = finding.get("description")
        evidence = finding.get("evidence")
        if severity not in {"minor", "major", "critical"}:
            raise ValueError("Invalid finding severity")
        if not isinstance(description, str) or not isinstance(evidence, str):
            raise ValueError("Finding text is invalid")
        clean_findings.append(
            {
                "severity": severity,
                "description": description,
                "evidence": evidence,
            }
        )
    summary = value.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Review summary is missing")
    return {
        "schema_version": "1.0.0",
        "artifact_id": artifact_id,
        "reviewer": REVIEWER,
        "scores": normalized_scores,
        "normalized_score": round(
            sum(normalized_scores.values()) / (len(CRITERIA) * 4) * 100, 2
        ),
        "would_ship": would_ship,
        "repair_minutes": repair_minutes,
        "findings": clean_findings,
        "summary": summary.strip(),
    }


def review_prompt(packet: dict[str, Any]) -> str:
    return f"""You are the sole blind reviewer for a controlled coding benchmark.

The artifact identity is random. You are not told which model or effort produced it,
and you must not try to infer that. Do not search outside this isolated review
workspace, do not run tests, and do not use network access. Review only by inspecting
packet.json, the final source tree, and the supplied patch.

Judge the implementation against the task and use this exact 0-4 scale:
0 = fundamentally broken or hazardous
1 = major defects or severe maintenance burden
2 = serviceable with material debt
3 = good professional work with minor issues
4 = excellent, restrained, and ready for this scope

Score all six criteria independently:
{", ".join(CRITERIA)}

Return exactly one JSON object with this shape and no markdown:
{{
  "artifact_id": "{packet["artifact_id"]}",
  "scores": {{
    "correctness_by_inspection": 0,
    "clarity": 0,
    "architecture_fit": 0,
    "scope_restraint": 0,
    "robustness_by_design": 0,
    "maintainability": 0
  }},
  "would_ship": "yes|minor_edits|major_rework|no",
  "repair_minutes": 0,
  "findings": [
    {{
      "severity": "minor|major|critical",
      "description": "concise defect or risk",
      "evidence": "specific file, symbol, or patch evidence"
    }}
  ],
  "summary": "concise overall assessment"
}}

Use an empty findings array when no actionable issue exists. Estimate repair_minutes
for a competent maintainer to make this artifact shippable.
"""


def run_review(
    packet_path: Path,
    copilot: Path,
    private_root: Path,
    timeout_seconds: int,
    force: bool,
) -> tuple[str, str]:
    packet = read_json(packet_path)
    artifact_id = str(packet["artifact_id"])
    result_path = RESULTS / f"{artifact_id}.json"
    if result_path.exists() and not force:
        return artifact_id, "skipped"
    workspace_source = WORKSPACES / artifact_id
    if not workspace_source.exists():
        raise FileNotFoundError(workspace_source)
    RESULTS.mkdir(parents=True, exist_ok=True)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f"blind-review-{artifact_id}-", dir="/private/tmp"
    ) as directory:
        runtime = Path(directory)
        workspace = runtime / "workspace"
        shutil.copytree(workspace_source, workspace)
        (workspace / "packet.json").write_text(
            json.dumps(packet, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        home = runtime / "copilot-home"
        logs = runtime / "logs"
        home.mkdir()
        logs.mkdir()
        profile = sandbox_profile(runtime, private_root)
        transcript = runtime / "transcript.jsonl"
        stderr = runtime / "stderr.log"
        command = [
            "/usr/bin/sandbox-exec",
            "-f",
            str(profile),
            str(copilot),
            "-C",
            str(workspace),
            "--prompt",
            review_prompt(packet),
            "--model",
            "claude-sonnet-4.6",
            "--effort",
            "high",
            "--context",
            "default",
            "--available-tools",
            "view,grep,glob",
            "--allow-all-tools",
            "--no-ask-user",
            "--no-custom-instructions",
            "--disable-builtin-mcps",
            "--no-remote-export",
            "--output-format",
            "json",
            "--stream",
            "off",
            "--session-id",
            str(uuid.uuid4()),
            "--name",
            f"blind-review-{artifact_id}",
            "--log-dir",
            str(logs),
        ]
        environment = os.environ.copy()
        environment.update(
            {
                "COPILOT_HOME": str(home),
                "TMPDIR": str(runtime / "tmp"),
                "XDG_CACHE_HOME": str(runtime / "cache"),
                "TZ": "UTC",
            }
        )
        Path(environment["TMPDIR"]).mkdir()
        Path(environment["XDG_CACHE_HOME"]).mkdir()
        started = time.monotonic()
        with transcript.open("w", encoding="utf-8") as output, stderr.open(
            "w", encoding="utf-8"
        ) as error_output:
            process = subprocess.Popen(
                command,
                cwd=workspace,
                env=environment,
                stdout=output,
                stderr=error_output,
                text=True,
                start_new_session=True,
            )
            try:
                exit_code = process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                terminate(process)
                exit_code = 124
        evidence_dir = EVIDENCE / artifact_id
        if evidence_dir.exists():
            archive = (
                EVIDENCE_ATTEMPTS
                / artifact_id
                / f"{int(time.time())}-{uuid.uuid4().hex[:8]}"
            )
            archive.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(evidence_dir, archive)
        evidence_dir.mkdir(parents=True)
        shutil.copy2(transcript, evidence_dir / "transcript.jsonl")
        shutil.copy2(stderr, evidence_dir / "stderr.log")
        metadata = {
            "artifact_id": artifact_id,
            "reviewer": REVIEWER,
            "exit_code": exit_code,
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
        write_json(evidence_dir / "run.json", metadata)
        if exit_code != 0:
            return artifact_id, f"failed:{exit_code}"
        try:
            review = parse_review(final_response(transcript), artifact_id)
        except Exception as error:
            (evidence_dir / "parse-error.txt").write_text(
                repr(error), encoding="utf-8"
            )
            return artifact_id, "parse_error"
        write_json(result_path, review)
        return artifact_id, "completed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packets", type=Path, default=PACKETS)
    parser.add_argument("--copilot", type=Path, default=DEFAULT_COPILOT)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--timeout-seconds", type=int, default=900)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    packet_paths = sorted(args.packets.glob("*.json"))
    if args.limit is not None:
        packet_paths = packet_paths[: args.limit]
    private_root = configured_private_root()
    failures: list[str] = []

    def execute(path: Path) -> None:
        try:
            artifact_id, status = run_review(
                path,
                args.copilot,
                private_root,
                args.timeout_seconds,
                args.force,
            )
            print(f"{status.upper()} {artifact_id}", flush=True)
            if status not in {"completed", "skipped"}:
                failures.append(f"{artifact_id}: {status}")
        except Exception as error:
            failures.append(f"{path.name}: {error!r}")
            print(f"FAILED {path.stem}: {error!r}", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
        list(executor.map(execute, packet_paths))
    write_json(
        ROOT / "reviews" / "review-execution.json",
        {
            "schema_version": "1.0.0",
            "reviewer": REVIEWER,
            "packet_count": len(packet_paths),
            "completed_results": len(list(RESULTS.glob("*.json")))
            if RESULTS.exists()
            else 0,
            "failures": failures,
        },
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
