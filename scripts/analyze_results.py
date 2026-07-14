#!/usr/bin/env python3
"""Aggregate benchmark runs and derive evidence-bound routing findings."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from campaign_lineage import includes_run, read_lineage


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
RESULTS = ROOT / "results"
SCHEMA_VERSION = "1.0.0"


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
    environment = os.environ.get("BENCHMARK_PRIVATE_ROOT")
    if environment:
        return Path(environment)
    config = ROOT / "campaign" / "local-config.json"
    if config.exists():
        value = read_json(config).get("private_root")
        if isinstance(value, str) and value:
            return Path(value)
    return ROOT / ".private"


def mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def median(values: list[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def correlation(left: list[float], right: list[float]) -> float | None:
    if len(left) != len(right) or len(left) < 2:
        return None
    left_mean = statistics.fmean(left)
    right_mean = statistics.fmean(right)
    numerator = sum(
        (left_value - left_mean) * (right_value - right_mean)
        for left_value, right_value in zip(left, right)
    )
    denominator = math.sqrt(
        sum((value - left_mean) ** 2 for value in left)
        * sum((value - right_mean) ** 2 for value in right)
    )
    return round(numerator / denominator, 4) if denominator else None


def review_scores(private_root: Path) -> dict[str, list[dict[str, Any]]]:
    key_path = private_root / "review-key.json"
    results_dir = ROOT / "reviews" / "results"
    if not key_path.exists() or not results_dir.exists():
        return {}
    key = read_json(key_path).get("artifacts")
    if not isinstance(key, dict):
        return {}
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path in sorted(results_dir.glob("*.json")):
        review = read_json(path)
        artifact = review.get("artifact_id")
        mapping = key.get(artifact) if isinstance(artifact, str) else None
        if not isinstance(mapping, dict):
            continue
        run_id = mapping.get("run_id")
        if not isinstance(run_id, str):
            continue
        scores = review.get("scores")
        if isinstance(scores, dict):
            numeric = [
                float(value)
                for value in scores.values()
                if isinstance(value, (int, float))
            ]
            if numeric and not isinstance(review.get("normalized_score"), (int, float)):
                review["normalized_score"] = round(statistics.fmean(numeric) / 4 * 100, 2)
        by_run[run_id].append(review)
    return by_run


def load_runs(runs_root: Path, private_root: Path) -> list[dict[str, Any]]:
    reviews = review_scores(private_root)
    lineage = read_lineage()
    rows: list[dict[str, Any]] = []
    for path in sorted(runs_root.glob("*/run.json")):
        run = read_json(path)
        if not includes_run(run, lineage):
            continue
        if run.get("analysis_included") is False:
            continue
        telemetry = run.get("telemetry") if isinstance(run.get("telemetry"), dict) else {}
        evaluation = (
            run.get("evaluation_summary")
            if isinstance(run.get("evaluation_summary"), dict)
            else {}
        )
        critical = evaluation.get("critical_failures")
        critical_count = len(critical) if isinstance(critical, list) else 0
        run_reviews = reviews.get(str(run.get("run_id")), [])
        blind_values = [
            float(review["normalized_score"])
            for review in run_reviews
            if isinstance(review.get("normalized_score"), (int, float))
        ]
        repair_values = [
            float(review["repair_minutes"])
            for review in run_reviews
            if isinstance(review.get("repair_minutes"), (int, float))
        ]
        ship_verdicts = [
            str(review["would_ship"])
            for review in run_reviews
            if isinstance(review.get("would_ship"), str)
        ]
        reviewers = sorted(
            {
                str(review["reviewer"])
                for review in run_reviews
                if isinstance(review.get("reviewer"), str)
            }
        )
        review_findings = sum(
            len(review["findings"])
            for review in run_reviews
            if isinstance(review.get("findings"), list)
        )
        evaluator_score = evaluation.get("score")
        evaluator_score = (
            float(evaluator_score) if isinstance(evaluator_score, (int, float)) else None
        )
        blind_score = mean(blind_values)
        review_adjusted_score = (
            round(0.8 * evaluator_score + 0.2 * blind_score, 4)
            if evaluator_score is not None and blind_score is not None
            else None
        )
        production_score = evaluator_score
        token_cost = telemetry.get("estimated_token_cost_usd")
        token_cost = float(token_cost) if isinstance(token_cost, (int, float)) else None
        repair_minutes = mean(repair_values)
        production_cost_100 = (
            round(token_cost + repair_minutes / 60 * 100, 6)
            if token_cost is not None and repair_minutes is not None
            else None
        )
        input_tokens = int(telemetry.get("input_tokens") or 0)
        output_tokens = int(telemetry.get("output_tokens") or 0)
        cache_read_input_tokens = int(
            telemetry.get("cache_read_input_tokens") or 0
        )
        cache_creation_input_tokens = int(
            telemetry.get("cache_creation_input_tokens") or 0
        )
        total_tokens = input_tokens + output_tokens
        wall_ms = int((run.get("timestamps") or {}).get("wall_duration_ms") or 0)
        qualifying = bool(
            run.get("status") == "completed"
            and evaluator_score is not None
            and evaluator_score >= 80
            and critical_count == 0
            and telemetry.get("model_match") is True
            and telemetry.get("effort_match") is True
            and (run.get("policy_audit") or {}).get("passed") is True
        )
        rows.append(
            {
                "run_id": run.get("run_id"),
                "campaign_id": run.get("campaign_id"),
                "cell_id": run.get("cell_id", run.get("run_id")),
                "project_id": run.get("project_id"),
                "model": run.get("model"),
                "effort": run.get("requested_effort"),
                "observed_efforts": run.get("observed_efforts") or [],
                "replicate": run.get("replicate"),
                "status": run.get("status"),
                "hashes": run.get("hashes") or {},
                "policy_passed": (run.get("policy_audit") or {}).get("passed"),
                "evaluator_score": evaluator_score,
                "blind_score": blind_score,
                "review_adjusted_score": review_adjusted_score,
                "review_count": len(run_reviews),
                "reviewer": reviewers[0] if len(reviewers) == 1 else reviewers,
                "would_ship": ship_verdicts[0] if len(ship_verdicts) == 1 else ship_verdicts,
                "review_findings": review_findings,
                "production_score": production_score,
                "critical_failures": critical_count,
                "passed_assertions": evaluation.get("passed"),
                "failed_assertions": evaluation.get("failed"),
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": cache_read_input_tokens,
                "cache_creation_input_tokens": cache_creation_input_tokens,
                "total_tokens": total_tokens,
                "wall_duration_seconds": round(wall_ms / 1000, 3),
                "token_cost_usd": token_cost,
                "repair_minutes": repair_minutes,
                "production_cost_at_100_usd_per_hour": production_cost_100,
                "tool_calls": telemetry.get("tool_calls"),
                "model_match": telemetry.get("model_match"),
                "effort_match": telemetry.get("effort_match"),
                "qualifying": qualifying,
                "quality_per_100k_tokens": (
                    round(production_score / total_tokens * 100000, 4)
                    if production_score is not None and total_tokens
                    else None
                ),
                "quality_per_dollar": (
                    round(production_score / token_cost, 4)
                    if production_score is not None and token_cost and token_cost > 0
                    else None
                ),
            }
        )
    return rows


def aggregate_cells(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(row["project_id"], row["model"], row["effort"])].append(row)
    cells: list[dict[str, Any]] = []
    for (project_id, model, effort), attempts in sorted(grouped.items()):
        scores = [
            float(row["production_score"])
            for row in attempts
            if isinstance(row.get("production_score"), (int, float))
        ]
        evaluator_scores = [
            float(row["evaluator_score"])
            for row in attempts
            if isinstance(row.get("evaluator_score"), (int, float))
        ]
        tokens = [float(row["total_tokens"]) for row in attempts]
        times = [float(row["wall_duration_seconds"]) for row in attempts]
        costs = [
            float(row["token_cost_usd"])
            for row in attempts
            if isinstance(row.get("token_cost_usd"), (int, float))
        ]
        blind_scores = [
            float(row["blind_score"])
            for row in attempts
            if isinstance(row.get("blind_score"), (int, float))
        ]
        adjusted_scores = [
            float(row["review_adjusted_score"])
            for row in attempts
            if isinstance(row.get("review_adjusted_score"), (int, float))
        ]
        repair_minutes = [
            float(row["repair_minutes"])
            for row in attempts
            if isinstance(row.get("repair_minutes"), (int, float))
        ]
        production_costs = [
            float(row["production_cost_at_100_usd_per_hour"])
            for row in attempts
            if isinstance(
                row.get("production_cost_at_100_usd_per_hour"), (int, float)
            )
        ]
        cells.append(
            {
                "project_id": project_id,
                "model": model,
                "effort": effort,
                "attempts": len(attempts),
                "replicates": sorted(
                    {
                        int(row["replicate"])
                        for row in attempts
                        if isinstance(row.get("replicate"), int)
                    }
                ),
                "completed": sum(row["status"] == "completed" for row in attempts),
                "qualifying_attempts": sum(bool(row["qualifying"]) for row in attempts),
                "model_match_rate": round(
                    sum(row.get("model_match") is True for row in attempts)
                    / len(attempts),
                    4,
                ),
                "effort_match_rate": round(
                    sum(row.get("effort_match") is True for row in attempts)
                    / len(attempts),
                    4,
                ),
                "review_coverage_rate": round(
                    sum(int(row.get("review_count") or 0) > 0 for row in attempts)
                    / len(attempts),
                    4,
                ),
                "pass_rate": round(
                    sum(bool(row["qualifying"]) for row in attempts) / len(attempts), 4
                ),
                "critical_failure_rate": round(
                    sum(int(row["critical_failures"] > 0) for row in attempts)
                    / len(attempts),
                    4,
                ),
                "median_quality": median(scores),
                "mean_quality": mean(scores),
                "median_evaluator_score": median(evaluator_scores),
                "median_blind_score": median(blind_scores),
                "median_review_adjusted_score": median(adjusted_scores),
                "median_tokens": median(tokens),
                "median_wall_seconds": median(times),
                "median_token_cost_usd": median(costs),
                "median_repair_minutes": median(repair_minutes),
                "median_production_cost_at_100_usd_per_hour": median(
                    production_costs
                ),
            }
        )
    return cells


def campaign_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    evaluator_scores = [
        float(row["evaluator_score"])
        for row in rows
        if isinstance(row.get("evaluator_score"), (int, float))
    ]
    blind_scores = [
        float(row["blind_score"])
        for row in rows
        if isinstance(row.get("blind_score"), (int, float))
    ]
    paired_scores = [
        (float(row["evaluator_score"]), float(row["blind_score"]))
        for row in rows
        if isinstance(row.get("evaluator_score"), (int, float))
        and isinstance(row.get("blind_score"), (int, float))
    ]
    repair_minutes = [
        float(row["repair_minutes"])
        for row in rows
        if isinstance(row.get("repair_minutes"), (int, float))
    ]
    critical_rows = [row for row in rows if int(row.get("critical_failures") or 0)]
    critical_blind_scores = [
        float(row["blind_score"])
        for row in critical_rows
        if isinstance(row.get("blind_score"), (int, float))
    ]
    statuses = Counter(str(row.get("status")) for row in rows)
    ship_verdicts = Counter(
        str(row["would_ship"])
        for row in rows
        if isinstance(row.get("would_ship"), str)
    )
    return {
        "attempts": len(rows),
        "completed_attempts": statuses.get("completed", 0),
        "timeout_attempts": statuses.get("timeout", 0),
        "policy_violation_attempts": statuses.get("policy_violation", 0),
        "qualifying_attempts": sum(bool(row.get("qualifying")) for row in rows),
        "critical_failure_attempts": len(critical_rows),
        "total_tokens": sum(int(row.get("total_tokens") or 0) for row in rows),
        "input_tokens": sum(int(row.get("input_tokens") or 0) for row in rows),
        "output_tokens": sum(int(row.get("output_tokens") or 0) for row in rows),
        "cache_read_input_tokens": sum(
            int(row.get("cache_read_input_tokens") or 0) for row in rows
        ),
        "cache_creation_input_tokens": sum(
            int(row.get("cache_creation_input_tokens") or 0) for row in rows
        ),
        "estimated_token_cost_usd": round(
            sum(float(row.get("token_cost_usd") or 0) for row in rows), 6
        ),
        "wall_duration_hours": round(
            sum(float(row.get("wall_duration_seconds") or 0) for row in rows)
            / 3600,
            4,
        ),
        "review_estimated_repair_hours": round(sum(repair_minutes) / 60, 4),
        "median_repair_minutes": median(repair_minutes),
        "median_evaluator_score": median(evaluator_scores),
        "median_blind_score": median(blind_scores),
        "evaluator_blind_correlation": correlation(
            [pair[0] for pair in paired_scores],
            [pair[1] for pair in paired_scores],
        ),
        "reviewer_ids": sorted(
            {
                str(row["reviewer"])
                for row in rows
                if isinstance(row.get("reviewer"), str)
            }
        ),
        "would_ship_counts": dict(sorted(ship_verdicts.items())),
        "critical_failure_blind_median": median(critical_blind_scores),
        "critical_failure_blind_score_at_least_80": sum(
            score >= 80 for score in critical_blind_scores
        ),
    }


def model_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("model"))].append(row)
    summaries: list[dict[str, Any]] = []
    for model, attempts in sorted(grouped.items()):
        evaluator_scores = [
            float(row["evaluator_score"])
            for row in attempts
            if isinstance(row.get("evaluator_score"), (int, float))
        ]
        blind_scores = [
            float(row["blind_score"])
            for row in attempts
            if isinstance(row.get("blind_score"), (int, float))
        ]
        summaries.append(
            {
                "model": model,
                "attempts": len(attempts),
                "projects": len(
                    {str(row.get("project_id")) for row in attempts}
                ),
                "qualifying_attempts": sum(
                    bool(row.get("qualifying")) for row in attempts
                ),
                "median_evaluator_score": median(evaluator_scores),
                "median_blind_score": median(blind_scores),
                "total_tokens": sum(
                    int(row.get("total_tokens") or 0) for row in attempts
                ),
                "estimated_token_cost_usd": round(
                    sum(
                        float(row.get("token_cost_usd") or 0)
                        for row in attempts
                    ),
                    6,
                ),
                "wall_duration_hours": round(
                    sum(
                        float(row.get("wall_duration_seconds") or 0)
                        for row in attempts
                    )
                    / 3600,
                    4,
                ),
            }
        )
    return summaries


def project_findings(cells: list[dict[str, Any]]) -> dict[str, Any]:
    frontier_models = {"gpt-5.6-sol", "claude-opus-4.8"}
    by_project: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cell in cells:
        by_project[cell["project_id"]].append(cell)
    findings: dict[str, Any] = {}
    for project_id, project_cells in sorted(by_project.items()):
        measured = [
            cell
            for cell in project_cells
            if isinstance(cell.get("median_quality"), (int, float))
        ]
        qualifying = [
            cell
            for cell in measured
            if cell["qualifying_attempts"] > 0
            and cell["critical_failure_rate"] == 0
            and cell["pass_rate"] >= 0.5
        ]
        best = (
            max(qualifying, key=lambda item: item["median_quality"])
            if qualifying
            else None
        )
        sufficient = [
            cell
            for cell in qualifying
            if cell["median_quality"] >= 80
        ]
        cheapest = (
            min(
                sufficient,
                key=lambda item: (
                    float("inf")
                    if item["median_token_cost_usd"] is None
                    else item["median_token_cost_usd"]
                ),
            )
            if sufficient
            else None
        )
        findings[project_id] = {
            "best_quality_cell": best,
            "best_measured_cell": (
                max(measured, key=lambda item: item["median_quality"])
                if measured
                else None
            ),
            "cheapest_sufficient_cell": cheapest,
            "sufficient_cell_count": len(sufficient),
            "best_frontier_cell": (
                max(
                    (
                        cell
                        for cell in sufficient
                        if cell["model"] in frontier_models
                    ),
                    key=lambda item: item["median_quality"],
                    default=None,
                )
            ),
            "best_non_frontier_cell": (
                max(
                    (
                        cell
                        for cell in sufficient
                        if cell["model"] not in frontier_models
                    ),
                    key=lambda item: item["median_quality"],
                    default=None,
                )
            ),
        }
    return findings


def effort_curves(cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {"minimal": 0, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for cell in cells:
        grouped[(cell["project_id"], cell["model"])].append(cell)
    curves: list[dict[str, Any]] = []
    for (project_id, model), values in sorted(grouped.items()):
        ordered = sorted(values, key=lambda item: order.get(item["effort"], 99))
        points = []
        previous = None
        for item in ordered:
            quality = item.get("median_quality")
            delta = (
                round(float(quality) - float(previous), 4)
                if isinstance(quality, (int, float))
                and isinstance(previous, (int, float))
                else None
            )
            points.append(
                {
                    "effort": item["effort"],
                    "quality": quality,
                    "delta_from_previous": delta,
                    "tokens": item.get("median_tokens"),
                    "wall_seconds": item.get("median_wall_seconds"),
                    "cost_usd": item.get("median_token_cost_usd"),
                }
            )
            previous = quality
        curves.append({"project_id": project_id, "model": model, "points": points})
    return curves


def expected_first_attempts() -> set[tuple[str, str, str, int]]:
    matrix = read_json(ROOT / "campaign" / "model-matrix.json")
    expected: set[tuple[str, str, str, int]] = set()
    replicate = int(matrix.get("replicate", 1))
    for ladder in matrix.get("ladders", []):
        if not isinstance(ladder, dict):
            continue
        for project_id in ladder.get("projects", []):
            for effort in ladder.get("efforts", []):
                expected.add(
                    (
                        str(project_id),
                        str(ladder.get("model")),
                        str(effort),
                        replicate,
                    )
                )
    return expected


def publication_readiness(rows: list[dict[str, Any]]) -> dict[str, Any]:
    expected = expected_first_attempts()
    observed: dict[tuple[str, str, str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row.get("replicate"), int):
            continue
        key = (
            str(row.get("project_id")),
            str(row.get("model")),
            str(row.get("effort")),
            int(row["replicate"]),
        )
        observed[key].append(row)
    missing = sorted(expected - set(observed))
    duplicates = sorted(key for key in expected if len(observed.get(key, [])) > 1)

    freeze_path = ROOT / "campaign" / "freeze.json"
    freeze = read_json(freeze_path) if freeze_path.exists() else {}
    frozen_projects = freeze.get("projects")
    if not isinstance(frozen_projects, dict):
        frozen_projects = {}
    hash_mismatches: list[str] = []
    for row in rows:
        expected_hashes = frozen_projects.get(str(row.get("project_id")))
        if not isinstance(expected_hashes, dict):
            hash_mismatches.append(str(row.get("run_id")))
            continue
        hashes = row.get("hashes")
        if not isinstance(hashes, dict) or any(
            hashes.get(key) != expected_hashes.get(key)
            for key in ("starter_sha256", "prompt_sha256", "manifest_sha256")
        ):
            hash_mismatches.append(str(row.get("run_id")))

    first_rows = [values[0] for key, values in observed.items() if key in expected]
    unevaluated = [
        str(row.get("run_id"))
        for row in first_rows
        if not isinstance(row.get("evaluator_score"), (int, float))
    ]
    routing_mismatches = [
        str(row.get("run_id"))
        for row in first_rows
        if row.get("model_match") is not True or row.get("effort_match") is not True
    ]
    nonterminal = [
        str(row.get("run_id"))
        for row in first_rows
        if row.get("status") in {"prepared", "running"}
    ]
    first_attempt_ready = not (
        missing
        or duplicates
        or hash_mismatches
        or unevaluated
        or routing_mismatches
        or nonterminal
    )

    replication_path = ROOT / "campaign" / "replication-plan.json"
    replication_plan = read_json(replication_path) if replication_path.exists() else {}
    required_replications: set[tuple[str, str, str, int]] = set()
    for cell in replication_plan.get("cells", []):
        if not isinstance(cell, dict):
            continue
        for replicate in cell.get("required_replicates", []):
            if isinstance(replicate, int):
                required_replications.add(
                    (
                        str(cell.get("project_id")),
                        str(cell.get("model")),
                        str(cell.get("effort")),
                        replicate,
                    )
                )
    missing_replications = sorted(required_replications - set(observed))
    replication_ready = replication_path.exists() and not missing_replications
    missing_reviews = [
        str(row.get("run_id"))
        for row in rows
        if int(row.get("review_count") or 0) < 1
    ]
    review_ready = bool(rows) and not missing_reviews
    return {
        "expected_first_attempts": len(expected),
        "observed_first_attempts": len(expected & set(observed)),
        "missing_first_attempts": [list(key) for key in missing],
        "duplicate_first_attempts": [list(key) for key in duplicates],
        "hash_mismatch_runs": hash_mismatches,
        "unevaluated_runs": unevaluated,
        "routing_mismatch_runs": routing_mismatches,
        "nonterminal_runs": nonterminal,
        "first_attempt_ready": first_attempt_ready,
        "replication_plan_present": replication_path.exists(),
        "required_replications": len(required_replications),
        "missing_replications": [list(key) for key in missing_replications],
        "replication_ready": replication_ready,
        "missing_reviews": missing_reviews,
        "review_ready": review_ready,
        "ready_for_publication": (
            first_attempt_ready and replication_ready and review_ready
        ),
    }


def thesis_status(
    findings: dict[str, Any],
    readiness: dict[str, Any],
) -> dict[str, Any]:
    routine = findings.get("p1-ledger-lens") or {}
    hard = [
        findings.get("p3-incremental-graph-debug") or {},
        findings.get("p4-browser-reconciliation") or {},
    ]
    routine_frontier = routine.get("best_frontier_cell")
    routine_baseline = routine.get("best_non_frontier_cell")
    routine_quality_close = bool(
        routine_baseline
        and (
            not routine_frontier
            or routine_baseline["median_quality"]
            >= routine_frontier["median_quality"] - 5
        )
    )
    routine_cost_lower = None
    if routine_baseline and routine_frontier:
        baseline_cost = routine_baseline.get("median_token_cost_usd")
        frontier_cost = routine_frontier.get("median_token_cost_usd")
        if isinstance(baseline_cost, (int, float)) and isinstance(
            frontier_cost, (int, float)
        ):
            routine_cost_lower = baseline_cost < frontier_cost
    routine_supported = bool(
        routine_baseline
        and (
            routine_frontier is None
            or (routine_quality_close and routine_cost_lower is not False)
        )
    )

    hard_comparisons = []
    for value in hard:
        frontier = value.get("best_frontier_cell")
        baseline = value.get("best_non_frontier_cell")
        margin = (
            round(frontier["median_quality"] - baseline["median_quality"], 4)
            if frontier and baseline
            else None
        )
        frontier_leads = bool(frontier and (baseline is None or margin >= 5))
        hard_comparisons.append(
            {
                "frontier": frontier,
                "non_frontier": baseline,
                "quality_margin": margin,
                "frontier_leads_by_five_points": frontier_leads,
            }
        )
    hard_supported = any(
        comparison["frontier_leads_by_five_points"]
        for comparison in hard_comparisons
    )
    if not readiness.get("first_attempt_ready"):
        verdict = "pending"
    elif routine_supported and hard_supported:
        verdict = "provisionally_supported"
    elif routine_supported or hard_supported:
        verdict = "partially_supported"
    else:
        verdict = "not_supported_or_inconclusive"
    return {
        "verdict": verdict,
        "routine_non_frontier_sufficient": routine_baseline is not None,
        "routine_has_cheaper_sufficient_option": routine_cost_lower is True,
        "routine_quality_within_five_points": routine_quality_close,
        "routine_cost_lower": routine_cost_lower,
        "frontier_leads_at_least_one_hard_project": hard_supported,
        "hard_project_comparisons": hard_comparisons,
        "evidence_status": (
            "publication_ready"
            if readiness.get("ready_for_publication")
            else "replication_or_review_pending"
            if readiness.get("first_attempt_ready")
            else "first_attempt_matrix_incomplete"
        ),
        "warning": (
            "This rule is descriptive for this task suite. A five-point margin is "
            "used for directional claims, and publication remains gated on the "
            "registered replications and model-blind review coverage."
        ),
    }


def main() -> int:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--runs-root", type=Path, default=RUNS)
    arguments.add_argument("--private-root", type=Path, default=configured_private_root())
    args = arguments.parse_args()

    runs = load_runs(args.runs_root, args.private_root)
    cells = aggregate_cells(runs)
    findings = project_findings(cells)
    readiness = publication_readiness(runs)
    analysis = {
        "schema_version": SCHEMA_VERSION,
        "run_count": len(runs),
        "cell_count": len(cells),
        "runs": runs,
        "cells": cells,
        "campaign_summary": campaign_summary(runs),
        "model_summary": model_summary(runs),
        "project_findings": findings,
        "effort_curves": effort_curves(cells),
        "publication_readiness": readiness,
        "thesis": thesis_status(findings, readiness),
    }
    write_json(RESULTS / "analysis.json", analysis)
    print(f"Analyzed {len(runs)} runs across {len(cells)} cells")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
