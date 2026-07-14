#!/usr/bin/env python3
"""Select a bounded, preregistered replication set from first-attempt results."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from campaign_lineage import effective_campaign_id


ROOT = Path(__file__).resolve().parents[1]
ANALYSIS = ROOT / "results" / "analysis.json"
OUTPUT = ROOT / "campaign" / "replication-plan.json"
SCHEMA_VERSION = "1.0.0"
FRONTIER = {"gpt-5.6-sol", "claude-opus-4.8"}


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def key(cell: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(cell["project_id"]),
        str(cell["model"]),
        str(cell["effort"]),
    )


def select(analysis: dict[str, Any]) -> dict[str, Any]:
    readiness = analysis.get("publication_readiness") or {}
    if readiness.get("first_attempt_ready") is not True:
        raise RuntimeError(
            "The complete frozen first-attempt matrix is required before "
            "replications can be selected."
        )
    cells = [
        cell
        for cell in analysis.get("cells", [])
        if isinstance(cell, dict)
        and isinstance(cell.get("median_quality"), (int, float))
    ]
    by_project: dict[str, list[dict[str, Any]]] = {}
    for cell in cells:
        by_project.setdefault(str(cell["project_id"]), []).append(cell)

    selected: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(cell: dict[str, Any] | None, reason: str) -> None:
        if not cell:
            return
        item = selected.setdefault(
            key(cell),
            {
                "project_id": cell["project_id"],
                "model": cell["model"],
                "effort": cell["effort"],
                "required_replicates": [1, 2, 3],
                "reasons": [],
            },
        )
        if reason not in item["reasons"]:
            item["reasons"].append(reason)

    findings = analysis.get("project_findings") or {}
    for project_id in sorted(by_project):
        project_finding = findings.get(project_id) or {}
        add(project_finding.get("best_quality_cell"), "best qualifying quality")
        add(
            project_finding.get("cheapest_sufficient_cell"),
            "cheapest sufficient result",
        )
        project_cells = by_project[project_id]
        frontier = [
            cell
            for cell in project_cells
            if cell.get("model") in FRONTIER
            and int(cell.get("qualifying_attempts") or 0) > 0
        ]
        baseline = [
            cell
            for cell in project_cells
            if cell.get("model") not in FRONTIER
            and int(cell.get("qualifying_attempts") or 0) > 0
        ]
        add(
            max(frontier, key=lambda item: item["median_quality"], default=None),
            "best frontier comparator",
        )
        add(
            max(baseline, key=lambda item: item["median_quality"], default=None),
            "best non-frontier comparator",
        )

    effort_order = {
        "minimal": 0,
        "low": 1,
        "medium": 2,
        "high": 3,
        "xhigh": 4,
        "max": 5,
    }
    curves = analysis.get("effort_curves") or []
    for curve in curves:
        if not isinstance(curve, dict) or curve.get("model") not in FRONTIER:
            continue
        points = [
            point
            for point in curve.get("points", [])
            if isinstance(point, dict)
            and isinstance(point.get("quality"), (int, float))
        ]
        points.sort(key=lambda point: effort_order.get(str(point["effort"]), 99))
        pairs = [
            (abs(float(right["quality"]) - float(left["quality"])), left, right)
            for left, right in zip(points, points[1:])
        ]
        if not pairs:
            continue
        delta, left, right = min(pairs, key=lambda item: item[0])
        if delta > 5:
            continue
        project_id = str(curve["project_id"])
        model = str(curve["model"])
        lookup = {
            (str(cell["project_id"]), str(cell["model"]), str(cell["effort"])): cell
            for cell in cells
        }
        add(
            lookup.get((project_id, model, str(left["effort"]))),
            "closest adjacent effort pair",
        )
        add(
            lookup.get((project_id, model, str(right["effort"]))),
            "closest adjacent effort pair",
        )

    ordered = sorted(
        selected.values(),
        key=lambda item: (
            item["project_id"],
            item["model"],
            effort_order.get(item["effort"], 99),
        ),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "campaign_id": effective_campaign_id(),
        "selection_policy": (
            "Replicate the best and cheapest sufficient cells, the strongest "
            "frontier and non-frontier comparator per project, and one closest "
            "adjacent-effort pair per focal model/project when the first-attempt "
            "quality gap is at most five points."
        ),
        "required_attempts_per_selected_cell": 3,
        "cells": ordered,
        "selected_cell_count": len(ordered),
        "additional_run_count": len(ordered) * 2,
    }


def main() -> int:
    plan = select(read_json(ANALYSIS))
    if OUTPUT.exists():
        existing = read_json(OUTPUT)
        if existing != plan:
            raise RuntimeError(
                "Replication plan already exists with different selections. "
                "Create a new campaign rather than rewriting the preregistration."
            )
    else:
        write_json(OUTPUT, plan)
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
