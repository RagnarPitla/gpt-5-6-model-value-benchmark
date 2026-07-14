#!/usr/bin/env python3
"""Create model-blind code review packets from completed benchmark runs."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
from pathlib import Path
from typing import Any

from campaign_lineage import includes_run, read_lineage


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
REVIEWS = ROOT / "reviews"
SCHEMA_VERSION = "1.0.0"
IGNORED = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".tmp",
    "artifacts",
    "node_modules",
    ".DS_Store",
}


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected object: {path}")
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


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def copy_workspace(source: Path, destination: Path) -> None:
    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {name for name in names if name in IGNORED}

    shutil.copytree(source, destination, ignore=ignore)


def make_packets(runs_root: Path, private_root: Path, force: bool) -> int:
    lineage = read_lineage()
    packets_dir = REVIEWS / "packets"
    workspaces_dir = REVIEWS / "workspaces"
    packets_dir.mkdir(parents=True, exist_ok=True)
    workspaces_dir.mkdir(parents=True, exist_ok=True)
    key_path = private_root / "review-key.json"
    key = read_json(key_path) if key_path.exists() else {}
    artifacts = key.get("artifacts")
    if not isinstance(artifacts, dict):
        artifacts = {}
    key = {"schema_version": SCHEMA_VERSION, "artifacts": artifacts}
    identifiers_by_run = {
        str(value.get("run_id")): identifier
        for identifier, value in artifacts.items()
        if isinstance(value, dict) and isinstance(value.get("run_id"), str)
    }
    count = 0
    for run_path in sorted(runs_root.glob("*/run.json")):
        run = read_json(run_path)
        if not includes_run(run, lineage):
            continue
        if run.get("analysis_included") is False:
            continue
        run_id = str(run["run_id"])
        identifier = identifiers_by_run.get(run_id)
        if identifier is None:
            identifier = f"patch-{secrets.token_hex(8)}"
            while identifier in artifacts:
                identifier = f"patch-{secrets.token_hex(8)}"
        packet_path = packets_dir / f"{identifier}.json"
        workspace_destination = workspaces_dir / identifier
        if force:
            packet_path.unlink(missing_ok=True)
            if workspace_destination.exists():
                shutil.rmtree(workspace_destination)
        if not workspace_destination.exists():
            copy_workspace(run_path.parent / "workspace", workspace_destination)
        prompt_path = run_path.parent / "evidence" / "prompt.txt"
        diff_path = run_path.parent / "evidence" / "final.diff"
        packet = {
            "schema_version": SCHEMA_VERSION,
            "artifact_id": identifier,
            "project_id": run.get("project_id"),
            "task_prompt": prompt_path.read_text(encoding="utf-8"),
            "workspace": f"../workspaces/{identifier}",
            "diff": diff_path.read_text(encoding="utf-8", errors="replace"),
            "rubric": {
                "criteria": [
                    "correctness_by_inspection",
                    "clarity",
                    "architecture_fit",
                    "scope_restraint",
                    "robustness_by_design",
                    "maintainability",
                ],
                "scale": {
                    "0": "fundamentally broken or hazardous",
                    "1": "major defects or severe maintenance burden",
                    "2": "serviceable with material debt",
                    "3": "good professional work with minor issues",
                    "4": "excellent, restrained, and ready for this scope",
                },
            },
        }
        write_json(packet_path, packet)
        artifacts[identifier] = {
            "run_id": run_id,
            "project_id": run.get("project_id"),
            "model": run.get("model"),
            "effort": run.get("requested_effort"),
            "replicate": run.get("replicate"),
        }
        count += 1
    write_json(key_path, key)
    write_json(
        REVIEWS / "packet-index.json",
        {
            "schema_version": SCHEMA_VERSION,
            "packet_count": count,
            "artifacts": sorted(key["artifacts"]),
        },
    )
    print(f"Created {count} blind review packets")
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--runs-root", type=Path, default=RUNS)
    result.add_argument(
        "--private-root",
        type=Path,
        default=configured_private_root(),
    )
    result.add_argument("--force", action="store_true")
    return result


if __name__ == "__main__":
    raise SystemExit(make_packets(**vars(parser().parse_args())))
