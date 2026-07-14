#!/usr/bin/env python3
"""Build the publication-ready, self-contained benchmark article."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
ARTICLE = ROOT / "article"
PROJECT_ORDER = [
    "p1-ledger-lens",
    "p2-webhook-workbench",
    "p3-incremental-graph-debug",
    "p4-browser-reconciliation",
]
MODEL_LABELS = {
    "gpt-5.6-sol": "GPT-5.6 Sol",
    "gpt-5.6-terra": "GPT-5.6 Terra",
    "gpt-5.6-luna": "GPT-5.6 Luna",
    "gpt-5.5": "GPT-5.5",
    "claude-opus-4.8": "Claude Opus 4.8",
}


def load(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def model_label(model: str | None) -> str:
    return MODEL_LABELS.get(str(model), str(model or "Unknown model"))


def runtime_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        language = value.get("language")
        version = value.get("minimum_version") or value.get("node_version")
        dependencies = value.get("dependencies")
        return " | ".join(
            str(item) for item in (language, version, dependencies) if item
        )
    return ""


def project_source_files(project_dir: Path) -> list[dict[str, str]]:
    starter = project_dir / "starter"
    if not starter.exists():
        return []
    files: list[Path] = []
    for path in starter.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(starter)
        if any(
            part in {"node_modules", "__pycache__", ".git", "artifacts"}
            for part in relative.parts
        ):
            continue
        if (
            relative.parts[0] in {"src", "automation"}
            or relative.as_posix() == "README.md"
        ):
            files.append(path)
    return [
        {
            "name": path.relative_to(starter).as_posix(),
            "url": "../" + path.relative_to(ROOT).as_posix(),
        }
        for path in sorted(files)[:12]
    ]


def project_data() -> list[dict[str, Any]]:
    projects = []
    for manifest_path in sorted(
        (ROOT / "benchmarks").glob("*/manifest.json"),
        key=lambda path: PROJECT_ORDER.index(path.parent.name)
        if path.parent.name in PROJECT_ORDER
        else 99,
    ):
        manifest = load(manifest_path, {})
        project_id = str(
            manifest.get(
                "project_id", manifest.get("id", manifest_path.parent.name)
            )
        )
        prompt_path = manifest_path.parent / "prompt.txt"
        scoring = (
            manifest.get("scoring_weights")
            or manifest.get("scoring_groups")
            or manifest.get("scoring")
            or {}
        )
        projects.append(
            {
                "id": project_id,
                "title": manifest.get("title", manifest_path.parent.name),
                "category": manifest.get("category", ""),
                "runtime": runtime_text(
                    manifest.get("runtime", manifest.get("language", ""))
                ),
                "timeout_seconds": manifest.get("timeout_seconds"),
                "scoring": scoring,
                "prompt": (
                    prompt_path.read_text(encoding="utf-8")
                    if prompt_path.exists()
                    else ""
                ),
                "prompt_url": "../" + prompt_path.relative_to(ROOT).as_posix(),
                "manifest_url": "../"
                + manifest_path.relative_to(ROOT).as_posix(),
                "source_files": project_source_files(manifest_path.parent),
            }
        )
    return projects


def find_cell(
    analysis: dict[str, Any],
    project_id: str,
    model: str,
    effort: str,
) -> dict[str, Any] | None:
    for cell in analysis.get("cells", []):
        if (
            cell.get("project_id") == project_id
            and cell.get("model") == model
            and cell.get("effort") == effort
        ):
            return cell
    return None


def sanitize_public_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: sanitize_public_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize_public_value(item) for item in value]
    if not isinstance(value, str):
        return value
    sanitized = value.replace(str(ROOT), "<benchmark-root>")
    sanitized = re.sub(
        r"/Users/[^\s'\":]+",
        "<local-path>",
        sanitized,
    )
    sanitized = re.sub(
        r"/private/tmp/gpt56-benchmark-runtime/[^\s'\":]+",
        "<runtime-path>",
        sanitized,
    )
    return sanitized


def export_public_evaluations(analysis: dict[str, Any]) -> int:
    exported = 0
    for run in analysis.get("runs", []):
        run_id = run.get("run_id")
        if not isinstance(run_id, str):
            continue
        evidence = ROOT / "runs" / run_id / "evidence"
        source = evidence / "evaluation.json"
        if not source.exists():
            continue
        output = evidence / "evaluation.public.json"
        output.write_text(
            json.dumps(
                sanitize_public_value(load(source, {})),
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        exported += 1
    return exported


def title_candidates(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    summary = analysis.get("campaign_summary") or {}
    p3_luna = find_cell(
        analysis,
        "p3-incremental-graph-debug",
        "gpt-5.6-luna",
        "medium",
    ) or {}
    p3_opus = find_cell(
        analysis,
        "p3-incremental-graph-debug",
        "claude-opus-4.8",
        "high",
    ) or {}
    browser_gpt_runs = [
        run
        for run in analysis.get("runs", [])
        if run.get("project_id") == "p4-browser-reconciliation"
        and run.get("model") != "claude-opus-4.8"
    ]
    browser_opus_runs = [
        run
        for run in analysis.get("runs", [])
        if run.get("project_id") == "p4-browser-reconciliation"
        and run.get("model") == "claude-opus-4.8"
    ]
    luna_cost = float(p3_luna.get("median_token_cost_usd") or 0)
    opus_cost = float(p3_opus.get("median_token_cost_usd") or 0)
    saving = round((1 - luna_cost / opus_cost) * 100) if opus_cost else 0
    tokens_millions = float(summary.get("total_tokens") or 0) / 1_000_000
    run_count = int(summary.get("attempts") or analysis.get("run_count") or 0)
    browser_gpt_failures = sum(not run.get("qualifying") for run in browser_gpt_runs)
    browser_opus_passes = sum(bool(run.get("qualifying")) for run in browser_opus_runs)
    critical_high_blind = int(
        summary.get("critical_failure_blind_score_at_least_80") or 0
    )
    titles = [
        (
            f"A ${luna_cost:.2f} GPT-5.6 Run Scored 100/100. "
            f"Then All {browser_gpt_failures} GPT Browser Runs Failed.",
            "recommended",
            "A concrete $0.15 run and a browser full of failed attempts.",
            "The score, cost, and failure count are all in the evidence.",
            "Only this 104-run campaign can make this exact contrast.",
        ),
        (
            "GPT-5.6 vs Claude Opus 4.8: "
            f"{run_count} Runs, {tokens_millions:.1f} Million Tokens, "
            "One Browser Winner",
            "alternate",
            "You can picture the run counter, token meter, and browser.",
            "Every number and the browser winner can be checked.",
            "The exact matrix and token total belong to this benchmark.",
        ),
        (
            f"GPT-5.6 Luna Matched Opus at 100/100 for {saving}% Less",
            "alternate",
            "Two patches reach the same score with different price tags.",
            "The median scores and token costs are published.",
            "The named models, task, and measured saving are campaign-specific.",
        ),
        (
            f"All {browser_gpt_failures} GPT Browser Runs Failed. "
            f"Claude Opus Passed {browser_opus_passes} of {len(browser_opus_runs)}.",
            "alternate",
            "The viewer sees repeated browser attempts ending in failure or pass.",
            "The attempt counts and qualification rule are auditable.",
            "No generic model comparison can claim these exact outcomes.",
        ),
        (
            f"Blind Code Review Scored {critical_high_blind} Critical Failures "
            "Above 80/100",
            "alternate",
            "A polished patch receives a high score while hidden tests fail.",
            "The blind scores and critical-failure flags are both preserved.",
            "This disagreement was produced by this benchmark design.",
        ),
        (
            f"Four Repositories, {run_count} Runs, "
            f"${float(summary.get('estimated_token_cost_usd') or 0):.2f} "
            "in Model Tokens",
            "alternate",
            "Four codebases and a running cost meter are visible.",
            "The repository, run, and cost totals are downloadable.",
            "The combined campaign footprint is unique to this study.",
        ),
    ]
    return [
        {
            "title": title,
            "status": status,
            "checks": {
                "visualizable": visualizable,
                "falsifiable": falsifiable,
                "ownable": ownable,
            },
        }
        for title, status, visualizable, falsifiable, ownable in titles
    ]


def key_findings(analysis: dict[str, Any]) -> list[dict[str, str]]:
    findings = analysis.get("project_findings") or {}
    p1 = (findings.get("p1-ledger-lens") or {}).get("best_measured_cell") or {}
    p2 = (findings.get("p2-webhook-workbench") or {}).get(
        "cheapest_sufficient_cell"
    ) or {}
    p2_frontier = (findings.get("p2-webhook-workbench") or {}).get(
        "best_frontier_cell"
    ) or {}
    p3 = (findings.get("p3-incremental-graph-debug") or {}).get(
        "cheapest_sufficient_cell"
    ) or {}
    p3_frontier = (findings.get("p3-incremental-graph-debug") or {}).get(
        "best_frontier_cell"
    ) or {}
    p4 = (findings.get("p4-browser-reconciliation") or {}).get(
        "cheapest_sufficient_cell"
    ) or {}
    p4_non_opus = [
        run
        for run in analysis.get("runs", [])
        if run.get("project_id") == "p4-browser-reconciliation"
        and run.get("model") != "claude-opus-4.8"
    ]
    cost_ratio = (
        float(p3_frontier.get("median_token_cost_usd"))
        / float(p3.get("median_token_cost_usd"))
        if p3.get("median_token_cost_usd")
        and p3_frontier.get("median_token_cost_usd")
        else 0
    )
    time_ratio = (
        float(p3_frontier.get("median_wall_seconds"))
        / float(p3.get("median_wall_seconds"))
        if p3.get("median_wall_seconds")
        and p3_frontier.get("median_wall_seconds")
        else 0
    )
    return [
        {
            "tag": "Frontier earned",
            "title": "Computer use separated the families.",
            "body": (
                f"{model_label(str(p4.get('model')))} {p4.get('effort')} scored "
                f"{float(p4.get('median_quality') or 0):.0f}/100 in all "
                f"{int(p4.get('attempts') or 0)} attempts. All "
                f"{len(p4_non_opus)} tested GPT browser attempts failed the "
                "qualification gate."
            ),
            "tone": "frontier",
        },
        {
            "tag": "Frontier not needed",
            "title": "The concurrency repair was a Luna win on value.",
            "body": (
                f"{model_label(str(p3.get('model')))} {p3.get('effort')} and "
                f"{model_label(str(p3_frontier.get('model')))} "
                f"{p3_frontier.get('effort')} both scored 100/100 across three "
                f"attempts. Luna was {cost_ratio:.1f}x cheaper and "
                f"{time_ratio:.1f}x faster by the median."
            ),
            "tone": "value",
        },
        {
            "tag": "Cost-efficient default",
            "title": "Durable backend work did not need the flagship.",
            "body": (
                f"{model_label(str(p2.get('model')))} {p2.get('effort')} scored "
                f"{float(p2.get('median_quality') or 0):.2f}/100 in all "
                f"{int(p2.get('attempts') or 0)} attempts at "
                f"${float(p2.get('median_token_cost_usd') or 0):.4f} median. "
                f"{model_label(str(p2_frontier.get('model')))} "
                f"{p2_frontier.get('effort')} tied the score at "
                f"${float(p2_frontier.get('median_token_cost_usd') or 0):.4f}."
            ),
            "tone": "value",
        },
        {
            "tag": "Hypothesis failed here",
            "title": "The task labelled routine fooled every route.",
            "body": (
                "No Ledger Lens cell qualified. "
                f"{model_label(str(p1.get('model')))} {p1.get('effort')} led at "
                f"{float(p1.get('median_quality') or 0):.2f}/100, but all "
                f"{int(p1.get('attempts') or 0)} attempts retained critical "
                "hidden parser failures."
            ),
            "tone": "warning",
        },
    ]


def routing_recommendations(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    findings = analysis.get("project_findings") or {}
    routes = []
    for project_id in PROJECT_ORDER:
        project = findings.get(project_id) or {}
        selected = project.get("cheapest_sufficient_cell")
        if selected:
            route = f"{model_label(str(selected.get('model')))} | {selected.get('effort')}"
            outcome = (
                f"{float(selected.get('median_quality') or 0):.2f}/100 | "
                f"{int(selected.get('qualifying_attempts') or 0)}/"
                f"{int(selected.get('attempts') or 0)} qualified"
            )
            cost = f"${float(selected.get('median_token_cost_usd') or 0):.4f}"
            time = f"{float(selected.get('median_wall_seconds') or 0) / 60:.1f} min"
            frontier = (
                "Yes"
                if selected.get("model")
                in {"gpt-5.6-sol", "claude-opus-4.8"}
                else "No"
            )
            note = (
                "Use the cheapest replicated route that cleared hidden tests, "
                "policy checks, and the 80-point threshold."
            )
        else:
            best = project.get("best_measured_cell") or {}
            route = "No automatic route"
            outcome = (
                f"Best measured: {model_label(str(best.get('model')))} "
                f"{best.get('effort')} at "
                f"{float(best.get('median_quality') or 0):.2f}/100"
            )
            cost = "n/a"
            time = "n/a"
            frontier = "Unresolved"
            note = (
                "Escalate the verification design. More model spend did not "
                "remove the critical hidden failures."
            )
        routes.append(
            {
                "project_id": project_id,
                "route": route,
                "outcome": outcome,
                "cost": cost,
                "time": time,
                "frontier_earned": frontier,
                "note": note,
            }
        )
    return routes


def representative_patches(analysis: dict[str, Any]) -> list[dict[str, Any]]:
    findings = analysis.get("project_findings") or {}
    patches = []
    for project_id in PROJECT_ORDER:
        project = findings.get(project_id) or {}
        cell = (
            project.get("cheapest_sufficient_cell")
            or project.get("best_measured_cell")
            or {}
        )
        candidates = [
            run
            for run in analysis.get("runs", [])
            if run.get("project_id") == project_id
            and run.get("model") == cell.get("model")
            and run.get("effort") == cell.get("effort")
        ]
        target = float(cell.get("median_quality") or 0)
        candidates.sort(
            key=lambda run: (
                not bool(run.get("qualifying")),
                abs(float(run.get("evaluator_score") or 0) - target),
                int(run.get("replicate") or 99),
            )
        )
        if not candidates:
            continue
        run = candidates[0]
        run_id = str(run.get("run_id"))
        diff_path = ROOT / "runs" / run_id / "evidence" / "final.diff"
        excerpt = (
            diff_path.read_text(encoding="utf-8", errors="replace")
            if diff_path.exists()
            else "Patch evidence unavailable."
        )
        if len(excerpt) > 7000:
            excerpt = (
                excerpt[:7000].rsplit("\n", 1)[0]
                + "\n... excerpt truncated ..."
            )
        patches.append(
            {
                "project_id": project_id,
                "model": run.get("model"),
                "effort": run.get("effort"),
                "score": run.get("evaluator_score"),
                "blind_score": run.get("blind_score"),
                "cost": run.get("token_cost_usd"),
                "qualifying": run.get("qualifying"),
                "excerpt": excerpt,
                "diff_url": f"../runs/{run_id}/evidence/final.diff",
                "source_url": f"../runs/{run_id}/evidence/source.tar.gz",
                "final_response_url": (
                    f"../runs/{run_id}/evidence/final-response.txt"
                ),
                "evaluation_url": (
                    f"../runs/{run_id}/evidence/evaluation.public.json"
                ),
            }
        )
    return patches


def build_data() -> dict[str, Any]:
    analysis = load(ROOT / "results" / "analysis.json", {})
    readiness = analysis.get("publication_readiness") or {}
    if not readiness.get("ready_for_publication"):
        raise RuntimeError(
            "Article publication is blocked until the matrix, replications, "
            "hashes, routing checks, evaluations, and blind reviews are complete."
        )
    public_evaluation_count = export_public_evaluations(analysis)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_from": "Frontier Models Must Earn Their Cost benchmark",
        "research": load(ROOT / "research" / "model-research.json", {}),
        "public_evaluation_count": public_evaluation_count,
        "matrix": load(ROOT / "campaign" / "model-matrix.json", {}),
        "freeze": load(ROOT / "campaign" / "freeze.json", {}),
        "lineage": load(ROOT / "campaign" / "effective-campaign.json", {}),
        "contamination": load(
            ROOT / "campaign" / "contamination-report.json", {}
        ),
        "replication_plan": load(
            ROOT / "campaign" / "replication-plan.json", {}
        ),
        "review_execution": load(
            ROOT / "reviews" / "review-execution.json", {}
        ),
        "analysis": analysis,
        "projects": project_data(),
        "findings": key_findings(analysis),
        "routes": routing_recommendations(analysis),
        "patches": representative_patches(analysis),
        "titles": title_candidates(analysis),
    }


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="A reproducible 104-run benchmark of GPT-5.6 Sol, Terra, Luna, GPT-5.5, and Claude Opus 4.8 across coding and browser automation.">
<script>
  (() => {
    const param = new URLSearchParams(window.location.search).get("scoutTheme");
    const theme =
      param || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", theme);
  })();
</script>
<title>__PAGE_TITLE__ | Rbuild.ai</title>
<style>
:root {
  color-scheme: light;
  --cp-bg: #f7f4ef;
  --cp-bg-elevated: #fcfbf8;
  --cp-surface: #ffffff;
  --cp-surface-soft: #f5f5f5;
  --cp-border: #dedede;
  --cp-border-strong: #919191;
  --cp-text: #242424;
  --cp-text-muted: #5c5c5c;
  --cp-text-soft: #6f6f6f;
  --cp-accent: #b11f4b;
  --cp-accent-hover: #9a1a41;
  --cp-accent-soft: rgba(177, 31, 75, 0.08);
  --cp-accent-fg: #ffffff;
  --cp-success: #16a34a;
  --cp-danger: #dc2626;
  --cp-warning: #f59e0b;
  --cp-link: #0078d4;
  --cp-shadow: 0 18px 48px rgba(0, 0, 0, 0.12);
  --cp-overlay: rgba(255, 255, 255, 0.8);
  --cp-panel: rgba(255, 255, 255, 0.86);
  --cp-panel-strong: rgba(255, 255, 255, 0.96);
  --cp-sheen: rgba(255, 255, 255, 0.55);
  --cp-highlight: rgba(177, 31, 75, 0.12);
}
html[data-theme="dark"] {
  color-scheme: dark;
  --cp-bg: #3d3b3a;
  --cp-bg-elevated: #343231;
  --cp-surface: #292929;
  --cp-surface-soft: #2e2e2e;
  --cp-border: #474747;
  --cp-border-strong: #5f5f5f;
  --cp-text: #dedede;
  --cp-text-muted: #919191;
  --cp-text-soft: #b0b0b0;
  --cp-accent: #fd8ea1;
  --cp-accent-hover: #fb7b91;
  --cp-accent-soft: rgba(253, 142, 161, 0.14);
  --cp-accent-fg: #1a1a1a;
  --cp-success: #4ade80;
  --cp-danger: #f87171;
  --cp-warning: #fbbf24;
  --cp-link: #4da6ff;
  --cp-shadow: 0 18px 48px rgba(0, 0, 0, 0.32);
  --cp-overlay: rgba(41, 41, 41, 0.88);
  --cp-panel: rgba(41, 41, 41, 0.72);
  --cp-panel-strong: rgba(41, 41, 41, 0.96);
  --cp-sheen: rgba(255, 255, 255, 0.04);
  --cp-highlight: rgba(253, 142, 161, 0.12);
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--cp-bg);
  color: var(--cp-text);
  font-family: "Segoe UI", Aptos, Calibri, -apple-system, BlinkMacSystemFont, sans-serif;
  line-height: 1.55;
}
button, select, input { font: inherit; }
a { color: var(--cp-link); }
a:hover { color: var(--cp-accent); }
code, pre { font-family: Consolas, "Courier New", Courier, monospace; }
:focus-visible { outline: 3px solid var(--cp-accent); outline-offset: 3px; }
.skip-link {
  position: fixed;
  left: 12px;
  top: -80px;
  z-index: 100;
  padding: 10px 14px;
  border-radius: 0.625rem;
  background: var(--cp-accent);
  color: var(--cp-accent-fg);
}
.skip-link:focus { top: 12px; }
.shell { width: min(1220px, calc(100% - 32px)); margin: 0 auto; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  border-bottom: 1px solid var(--cp-border);
  background: var(--cp-panel-strong);
}
.topbar-inner {
  min-height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
}
.brand { color: var(--cp-text); font-weight: 800; text-decoration: none; }
.brand span { color: var(--cp-accent); }
.nav { display: flex; flex-wrap: wrap; gap: 14px; font-size: 0.88rem; }
.nav a { color: var(--cp-text-muted); text-decoration: none; }
.nav a:hover { color: var(--cp-accent); }
.button, .control {
  min-height: 40px;
  border: 1px solid var(--cp-border-strong);
  border-radius: 0.625rem;
  background: var(--cp-surface);
  color: var(--cp-text);
}
.button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 9px 13px;
  text-decoration: none;
  cursor: pointer;
}
.button.primary {
  border-color: var(--cp-accent);
  background: var(--cp-accent);
  color: var(--cp-accent-fg);
  font-weight: 700;
}
.control { padding: 8px 10px; }
.hero { padding: 76px 0 44px; }
.hero-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(280px, 0.75fr);
  gap: 40px;
  align-items: end;
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--cp-accent);
  border-radius: 999px;
  padding: 5px 10px;
  color: var(--cp-accent);
  font-size: 0.78rem;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1 {
  max-width: 970px;
  margin: 22px 0;
  font-size: clamp(2.65rem, 6.5vw, 5.7rem);
  line-height: 0.98;
  letter-spacing: -0.045em;
}
.lede { max-width: 850px; margin: 0; color: var(--cp-text-muted); font-size: 1.22rem; }
.hero-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 28px; }
.publication-card {
  border: 1px solid var(--cp-border-strong);
  border-radius: 16px;
  padding: 22px;
  background: var(--cp-bg-elevated);
}
.publication-card strong { display: block; margin: 8px 0; font-size: 1.35rem; }
.publication-card p { margin: 0; color: var(--cp-text-muted); }
.metrics {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 12px;
  margin-top: 36px;
}
.metric, .card, .finding, .route-card {
  border: 1px solid var(--cp-border);
  border-radius: 16px;
  background: var(--cp-surface);
}
.metric { padding: 17px; }
.metric strong { display: block; font-size: 1.75rem; line-height: 1.1; }
.metric span { color: var(--cp-text-muted); font-size: 0.88rem; }
section { padding: 54px 0; }
.section-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(280px, 0.65fr);
  gap: 32px;
  align-items: end;
  margin-bottom: 24px;
}
h2 { margin: 10px 0 0; font-size: clamp(2rem, 4vw, 3.35rem); line-height: 1.08; }
.section-head p { margin: 0; color: var(--cp-text-muted); }
.finding-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.finding { padding: 22px; border-top: 4px solid var(--cp-accent); }
.finding.value { border-top-color: var(--cp-success); }
.finding.warning { border-top-color: var(--cp-warning); }
.finding h3 { margin: 10px 0 8px; font-size: 1.25rem; }
.finding p { margin: 0; color: var(--cp-text-muted); }
.tag, .badge {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--cp-border);
  border-radius: 999px;
  padding: 3px 8px;
  font-size: 0.78rem;
}
.tag { color: var(--cp-accent); border-color: var(--cp-accent); font-weight: 700; }
.badge.ok { color: var(--cp-success); border-color: var(--cp-success); }
.badge.bad { color: var(--cp-danger); border-color: var(--cp-danger); }
.badge.warn { color: var(--cp-warning); border-color: var(--cp-warning); }
.badge.neutral { color: var(--cp-text-muted); }
.thesis {
  margin-top: 16px;
  border-left: 4px solid var(--cp-accent);
  border-radius: 0.625rem;
  padding: 20px 22px;
  background: var(--cp-accent-soft);
}
.thesis strong { font-size: 1.15rem; }
.thesis p { margin: 7px 0 0; }
.route-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.route-card { display: flex; flex-direction: column; padding: 18px; }
.route-card h3 { margin: 12px 0 6px; font-size: 1.05rem; }
.route-name { font-size: 1.16rem; font-weight: 800; color: var(--cp-accent); }
.route-card p { color: var(--cp-text-muted); }
.route-metrics { margin-top: auto; display: grid; gap: 7px; }
.route-metrics div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  border-top: 1px solid var(--cp-border);
  padding-top: 7px;
  font-size: 0.86rem;
}
.card-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.card { padding: 20px; }
.card h3 { margin: 10px 0 8px; }
.card p { color: var(--cp-text-muted); }
.link-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.file-link {
  border: 1px solid var(--cp-border);
  border-radius: 0.625rem;
  padding: 5px 8px;
  background: var(--cp-surface-soft);
  font-size: 0.8rem;
  text-decoration: none;
}
details { border-top: 1px solid var(--cp-border); margin-top: 14px; padding-top: 12px; }
summary { cursor: pointer; font-weight: 700; }
pre {
  max-height: 430px;
  overflow: auto;
  white-space: pre;
  border: 1px solid var(--cp-border);
  border-radius: 0.625rem;
  padding: 13px;
  background: var(--cp-surface-soft);
  color: var(--cp-text);
  font-size: 0.78rem;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 10px;
  margin-bottom: 14px;
}
.control-group { display: grid; gap: 4px; }
.control-group label { color: var(--cp-text-muted); font-size: 0.78rem; font-weight: 700; }
.result-count { margin-left: auto; color: var(--cp-text-muted); font-size: 0.88rem; }
.table-wrap { overflow-x: auto; border: 1px solid var(--cp-border); border-radius: 16px; }
table { width: 100%; min-width: 900px; border-collapse: collapse; background: var(--cp-surface); }
caption { padding: 12px; text-align: left; color: var(--cp-text-muted); }
th, td {
  border-bottom: 1px solid var(--cp-border);
  padding: 11px;
  text-align: left;
  vertical-align: top;
}
th {
  position: sticky;
  top: 60px;
  z-index: 3;
  background: var(--cp-bg-elevated);
  color: var(--cp-text-muted);
  font-size: 0.78rem;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
tbody tr:hover { background: var(--cp-surface-soft); }
.score { min-width: 92px; }
.score-track {
  height: 7px;
  margin-top: 5px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--cp-surface-soft);
}
.score-fill { height: 100%; width: var(--score); background: var(--cp-accent); }
.note { color: var(--cp-text-muted); font-size: 0.82rem; }
.model-footprint { margin-top: 24px; }
.chart-card {
  min-height: 360px;
  border: 1px solid var(--cp-border);
  border-radius: 16px;
  padding: 18px;
  background: var(--cp-surface);
}
.chart-card svg { display: block; width: 100%; height: auto; }
.legend { display: flex; flex-wrap: wrap; gap: 14px; color: var(--cp-text-muted); font-size: 0.82rem; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; }
.legend-dot { width: 10px; height: 10px; border-radius: 999px; background: var(--cp-accent); }
.legend-dot.critical { background: var(--cp-danger); }
.review-grid { display: grid; grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.35fr); gap: 16px; }
.review-stats { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.review-stat {
  border: 1px solid var(--cp-border);
  border-radius: 16px;
  padding: 16px;
  background: var(--cp-surface);
}
.review-stat strong { display: block; font-size: 1.5rem; }
.review-stat span { color: var(--cp-text-muted); font-size: 0.83rem; }
.warning-box, .disclosure {
  border: 1px solid var(--cp-warning);
  border-radius: 16px;
  padding: 18px;
  background: var(--cp-bg-elevated);
}
.warning-box { margin-top: 12px; }
.warning-box p, .disclosure p { margin-bottom: 0; color: var(--cp-text-muted); }
.pipeline { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; }
.pipeline-step {
  position: relative;
  border: 1px solid var(--cp-border);
  border-radius: 16px;
  padding: 16px;
  background: var(--cp-surface);
}
.pipeline-step strong { display: block; margin-bottom: 5px; }
.pipeline-step span { color: var(--cp-text-muted); font-size: 0.86rem; }
.quote-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
blockquote {
  margin: 0;
  border-left: 4px solid var(--cp-accent);
  border-radius: 0.625rem;
  padding: 18px;
  background: var(--cp-surface);
}
blockquote p { margin: 0 0 10px; font-size: 1.05rem; }
blockquote cite { color: var(--cp-text-muted); font-style: normal; font-size: 0.84rem; }
.title-feature {
  border: 2px solid var(--cp-accent);
  border-radius: 16px;
  padding: 24px;
  background: var(--cp-accent-soft);
}
.title-feature h3 { margin: 10px 0; font-size: clamp(1.4rem, 3vw, 2.2rem); }
.rule-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 12px; }
.rule {
  border: 1px solid var(--cp-success);
  border-radius: 0.625rem;
  padding: 10px;
  color: var(--cp-success);
  font-size: 0.82rem;
}
.title-list { display: grid; gap: 10px; margin-top: 14px; }
.title-row {
  border: 1px solid var(--cp-border);
  border-radius: 16px;
  padding: 16px;
  background: var(--cp-surface);
}
.title-row h3 { margin: 0 0 8px; font-size: 1rem; }
.download-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.download {
  border: 1px solid var(--cp-border);
  border-radius: 0.625rem;
  padding: 12px;
  background: var(--cp-surface);
  text-decoration: none;
}
.download strong { display: block; color: var(--cp-text); }
.download span { color: var(--cp-text-muted); font-size: 0.8rem; }
.muted { color: var(--cp-text-muted); }
.empty { padding: 28px; text-align: center; color: var(--cp-text-muted); }
.footer { border-top: 1px solid var(--cp-border); padding: 44px 0; color: var(--cp-text-muted); }
.footer-grid { display: flex; justify-content: space-between; gap: 24px; }
.footer p { margin: 7px 0 0; }
@media (max-width: 980px) {
  .hero-grid, .section-head, .review-grid { grid-template-columns: 1fr; }
  .metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .route-grid, .download-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .pipeline { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 720px) {
  .nav { display: none; }
  .topbar-inner { min-height: 54px; }
  .metrics, .finding-grid, .route-grid, .card-grid, .quote-grid,
  .download-grid, .review-stats, .rule-grid, .pipeline { grid-template-columns: 1fr; }
  .hero { padding-top: 54px; }
  h1 { font-size: clamp(2.35rem, 13vw, 4rem); }
  .result-count { width: 100%; margin-left: 0; }
  .footer-grid { display: block; }
}
@media print {
  .topbar, .hero-actions, .controls { display: none; }
  body { background: var(--cp-surface); }
  section { break-inside: avoid; }
}
</style>
</head>
<body>
<a class="skip-link" href="#main">Skip to article</a>
<script type="application/json" id="benchmark-data">__BENCHMARK_DATA__</script>
<header class="topbar">
  <div class="shell topbar-inner">
    <a class="brand" href="#top">Rbuild.ai <span>Field Benchmark</span></a>
    <nav class="nav" aria-label="Article sections">
      <a href="#verdict">Verdict</a>
      <a href="#routing">Routing</a>
      <a href="#projects">Projects</a>
      <a href="#scoreboard">Results</a>
      <a href="#review">Blind review</a>
      <a href="#method">Method</a>
      <a href="#titles">YouTube title</a>
    </nav>
    <button class="button" id="theme-toggle" type="button" aria-label="Toggle light and dark theme">Theme</button>
  </div>
</header>
<main id="main">
  <section class="hero" id="top">
    <div class="shell">
      <div class="hero-grid">
        <div>
          <span class="eyebrow">104 attempts &middot; 68.4M tokens &middot; source included</span>
          <h1>__HERO_TITLE__</h1>
          <p class="lede">__HERO_LEDE__</p>
          <div class="hero-actions">
            <a class="button primary" href="#verdict">Read the verdict</a>
            <a class="button" href="../results/analysis.json">Download analysis JSON</a>
            <a class="button" href="../results/runs.csv">Download all runs</a>
          </div>
        </div>
        <aside class="publication-card" aria-label="Publication status">
          <span class="badge ok">Evidence gate passed</span>
          <strong>64/64 cells. 40 added attempts. 104/104 blind reviews.</strong>
          <p>Every included run has a frozen input hash, model and effort match, evaluator outcome, token trace, final source archive, and blind review.</p>
        </aside>
      </div>
      <div class="metrics" id="hero-metrics"></div>
    </div>
  </section>

  <section id="verdict">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Measured verdict</span><h2>Task type beat model prestige.</h2></div>
        <p>The original rule was only partially supported. Claude Opus earned the frontier premium on browser automation. GPT-5.6 Luna matched or beat the value of frontier routes on durable backend and concurrency work. The supposedly routine parser task defeated every cell.</p>
      </div>
      <div class="finding-grid" id="finding-grid"></div>
      <div class="thesis">
        <strong>My updated rule:</strong>
        <p>Route by the shape and verification cost of the work, not by a permanent model hierarchy. Start with the cheapest route that has proven it can clear the relevant hidden risks. Escalate when the task combines visual state, long-horizon tool use, ambiguous recovery, or expensive-to-detect failure.</p>
      </div>
    </div>
  </section>

  <section id="routing">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Routing guide</span><h2>What I would route after this benchmark.</h2></div>
        <p>These are local decisions for these four repository shapes, not universal rankings. A route only qualifies when at least half its attempts score 80+, avoid critical failures, pass policy, and match the requested model and effort.</p>
      </div>
      <div class="route-grid" id="route-grid"></div>
    </div>
  </section>

  <section id="projects">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Four frozen projects</span><h2>Real code paths, not trivia questions.</h2></div>
        <p>Each model received the same prompt and deliberately incomplete starter. Public tests supported development. Private evaluators probed boundaries, persistence, concurrency, recovery, policy, and browser variants.</p>
      </div>
      <div class="card-grid" id="project-grid"></div>
    </div>
  </section>

  <section id="scoreboard">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">64-cell scoreboard</span><h2>Accuracy, reliability, time, tokens, and cost stay separate.</h2></div>
        <p>The evaluator score is behavioral correctness. Blind review is surface-level code inspection. Pass rate exposes repeatability. Token cost uses per-request Copilot telemetry and published model pricing.</p>
      </div>
      <div class="controls">
        <div class="control-group"><label for="cell-project">Project</label><select class="control" id="cell-project"><option value="">All projects</option></select></div>
        <div class="control-group"><label for="cell-model">Model</label><select class="control" id="cell-model"><option value="">All models</option></select></div>
        <div class="control-group"><label for="cell-status">Qualification</label><select class="control" id="cell-status"><option value="">All cells</option><option value="qualified">Qualified</option><option value="failed">Did not qualify</option></select></div>
        <span class="result-count" id="cell-count"></span>
      </div>
      <div class="table-wrap" id="cell-table"></div>
      <div class="model-footprint">
        <h3>Campaign footprint by model</h3>
        <p class="note">The matrix is intentionally unequal, so these totals describe campaign coverage and spend. They are not a model leaderboard.</p>
        <div class="table-wrap" id="model-table"></div>
      </div>
    </div>
  </section>

  <section id="effort">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Effort curves</span><h2>More reasoning did not mean monotonic quality.</h2></div>
        <p>Select a project and model to compare median evaluator score, cost, tokens, and wall time across the available effort ladder.</p>
      </div>
      <div class="controls">
        <div class="control-group"><label for="curve-project">Project</label><select class="control" id="curve-project"></select></div>
        <div class="control-group"><label for="curve-model">Model</label><select class="control" id="curve-model"></select></div>
      </div>
      <div class="chart-card" id="effort-chart"></div>
    </div>
  </section>

  <section id="attempts">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Every included attempt</span><h2>Failures and timeouts were not rerun away.</h2></div>
        <p>Open any patch, source archive, final response, evaluation, or policy audit. The table contains all 104 effective attempts across the corrected campaign lineage.</p>
      </div>
      <div class="controls">
        <div class="control-group"><label for="run-project">Project</label><select class="control" id="run-project"><option value="">All projects</option></select></div>
        <div class="control-group"><label for="run-model">Model</label><select class="control" id="run-model"><option value="">All models</option></select></div>
        <div class="control-group"><label for="run-status">Outcome</label><select class="control" id="run-status"><option value="">All attempts</option><option value="qualified">Qualified</option><option value="failed">Did not qualify</option></select></div>
        <div class="control-group"><label for="run-limit">Rows</label><select class="control" id="run-limit"><option value="25">25</option><option value="50">50</option><option value="all">All</option></select></div>
        <span class="result-count" id="run-count"></span>
      </div>
      <div class="table-wrap" id="run-table"></div>
    </div>
  </section>

  <section id="code">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Code examples</span><h2>Representative patches from each project.</h2></div>
        <p>P2 through P4 use the cheapest sufficient cell. P1 shows the highest-scoring near miss because no route qualified. Full source archives and final responses remain linked.</p>
      </div>
      <div class="card-grid" id="patch-grid"></div>
    </div>
  </section>

  <section id="review">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Model-blind review</span><h2>Polished code was not the same as correct code.</h2></div>
        <p>Claude Sonnet 4.6 high reviewed 104 randomized packets without model, effort, evaluator score, private tests, or test execution. It scored correctness by inspection, clarity, architecture fit, scope restraint, robustness, and maintainability.</p>
      </div>
      <div class="review-grid">
        <div>
          <div class="review-stats" id="review-stats"></div>
          <div class="warning-box">
            <strong>The surprising review result</strong>
            <p id="review-warning"></p>
          </div>
        </div>
        <div class="chart-card">
          <div id="review-scatter"></div>
          <div class="legend">
            <span class="legend-item"><span class="legend-dot"></span>No critical evaluator failure</span>
            <span class="legend-item"><span class="legend-dot critical"></span>Critical evaluator failure</span>
          </div>
        </div>
      </div>
    </div>
  </section>

  <section id="method">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Method</span><h2>Frozen prompts, isolated workspaces, hidden evaluators.</h2></div>
        <p>The harness records what the model built, what it cost, and what failed. Provider claims remain separate from measured results.</p>
      </div>
      <div class="pipeline">
        <div class="pipeline-step"><strong>1. Freeze</strong><span>Prompt, starter, manifest, evaluator, matrix, and harness hashes.</span></div>
        <div class="pipeline-step"><strong>2. Isolate</strong><span>Fresh workspace, clean Copilot home, restricted shell, no private evaluator access.</span></div>
        <div class="pipeline-step"><strong>3. Execute</strong><span>Requested model and effort, complete transcript, bounded timeout, failures retained.</span></div>
        <div class="pipeline-step"><strong>4. Evaluate</strong><span>Public tests, private behavioral evaluator, policy audit, source archive, OTel tokens.</span></div>
        <div class="pipeline-step"><strong>5. Review</strong><span>Random packet ID, model hidden, one consistent reviewer, repair estimate.</span></div>
      </div>
      <div class="disclosure">
        <strong>Integrity correction and campaign lineage</strong>
        <p>The first audit found baseline-generated artifacts in the P2 and P4 starters. Thirty-two affected v1 attempts were quarantined, the starters were cleaned, a v2 campaign identity was created, and every affected cell was rerun. P1 and P3 retained their v1 first attempts because their frozen starter hashes were byte-identical. The article uses only the effective v1/v2 lineage.</p>
        <div class="link-list">
          <a class="file-link" href="../campaign/contamination-report.json">Contamination report</a>
          <a class="file-link" href="../campaign/effective-campaign.json">Effective lineage</a>
          <a class="file-link" href="../campaign/freeze.json">Corrected freeze</a>
          <a class="file-link" href="../campaign/replication-plan.json">Replication plan</a>
        </div>
      </div>
      <div class="card-grid">
        <article class="card"><h3>Qualification rule</h3><p>Completed, evaluator score at least 80, no critical failure, policy passed, and observed model and effort matched the request.</p></article>
        <article class="card"><h3>Replication rule</h3><p>After the full first matrix, 20 article-critical or unstable cells were preregistered for two more attempts each. Forty additional attempts were retained, including the P4 timeout.</p></article>
        <article class="card"><h3>Cost rule</h3><p>Input, output, cache-read, and cache-creation tokens are priced per chat request using the recorded context tier. Values are API-equivalent estimates, not a Copilot invoice.</p></article>
        <article class="card"><h3>Known limitation</h3><p>macOS process sandboxing restricted file and shell access, but GUI isolation is not equivalent to a dedicated virtual machine. Computer-use actions remain transcript-audited.</p></article>
      </div>
    </div>
  </section>

  <section id="provider">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Provider claims and pricing</span><h2>What the vendors said before the runs.</h2></div>
        <p>These short quotes explain model positioning and effort guidance. They are source material, not benchmark conclusions.</p>
      </div>
      <div class="quote-grid" id="quote-grid"></div>
      <div class="model-footprint">
        <h3>Published token rates used for estimates</h3>
        <div class="table-wrap" id="pricing-table"></div>
      </div>
      <div class="card-grid">
        <div class="card"><h3>Source ledger</h3><div id="source-list"></div></div>
        <div class="card"><h3>Research limitations</h3><ul id="limitation-list"></ul></div>
      </div>
    </div>
  </section>

  <section id="titles">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">YouTube framing</span><h2>The title must be concrete, checkable, and ours.</h2></div>
        <p>Each candidate passes the Three-Rules test: viewers can visualize it, the claim can be falsified from the evidence, and no generic benchmark can make the same statement.</p>
      </div>
      <div id="title-candidates"></div>
    </div>
  </section>

  <section id="downloads">
    <div class="shell">
      <div class="section-head">
        <div><span class="eyebrow">Evidence downloads</span><h2>Recalculate the article from the raw artifacts.</h2></div>
        <p>The private evaluators and review key remain private to preserve benchmark integrity. Raw OTel and CLI transcripts are also omitted from the public release because they can contain system and tool context. Prompts, derived telemetry, run metadata, patches, source archives, review coverage, and methodology records are available here.</p>
      </div>
      <div class="download-grid">
        <a class="download" href="../results/analysis.json"><strong>Final analysis</strong><span>104 runs, 64 cells, routes, readiness</span></a>
        <a class="download" href="../results/runs.csv"><strong>Run CSV</strong><span>One row per included attempt</span></a>
        <a class="download" href="../campaign/model-matrix.json"><strong>Frozen matrix</strong><span>Models, efforts, projects, exclusions</span></a>
        <a class="download" href="../campaign/freeze.json"><strong>Freeze record</strong><span>Prompt, starter, evaluator, harness hashes</span></a>
        <a class="download" href="../campaign/replication-plan.json"><strong>Replication plan</strong><span>20 cells, 40 additional attempts</span></a>
        <a class="download" href="../reviews/review-execution.json"><strong>Review completion</strong><span>104 packets, 104 valid results</span></a>
        <a class="download" href="../research/model-research.json"><strong>Model research</strong><span>Claims, quotes, prices, sources</span></a>
        <a class="download" href="../research/telemetry-design.json"><strong>Telemetry design</strong><span>Isolation, OTel, accounting policy</span></a>
      </div>
    </div>
  </section>
</main>
<footer class="footer">
  <div class="shell footer-grid">
    <div>
      <strong>Rbuild.ai &middot; Ragnar Pitla</strong>
      <p><a href="mailto:ragnar@rbuild.ai">ragnar@rbuild.ai</a> &middot; <a href="https://www.linkedin.com/in/ragnarpitla/">LinkedIn</a> &middot; <a href="https://github.com/RagnarPitla">GitHub</a></p>
      <p>Views expressed are my own and do not represent Microsoft's official position.</p>
    </div>
    <div><span class="badge ok">Publication-ready</span><p id="generated-at"></p></div>
  </div>
</footer>
<script>
const data = JSON.parse(document.getElementById("benchmark-data").textContent);
const analysis = data.analysis || {};
const summary = analysis.campaign_summary || {};
const runs = analysis.runs || [];
const cells = analysis.cells || [];
const projectNames = Object.fromEntries((data.projects || []).map(project => [project.id, project.title]));
const modelNames = {
  "gpt-5.6-sol": "GPT-5.6 Sol",
  "gpt-5.6-terra": "GPT-5.6 Terra",
  "gpt-5.6-luna": "GPT-5.6 Luna",
  "gpt-5.5": "GPT-5.5",
  "claude-opus-4.8": "Claude Opus 4.8"
};
const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[character]);
const fmt = (value, digits = 1) => Number.isFinite(Number(value)) ? Number(value).toFixed(digits) : "n/a";
const integer = value => Number(value || 0).toLocaleString();
const compact = value => new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(Number(value || 0));
const money = (value, digits = 4) => Number.isFinite(Number(value)) ? "$" + Number(value).toFixed(digits) : "n/a";
const duration = seconds => {
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "n/a";
  return value >= 3600 ? (value / 3600).toFixed(1) + " h" : value >= 60 ? (value / 60).toFixed(1) + " min" : value.toFixed(0) + " s";
};
const modelName = value => modelNames[value] || value;
const projectName = value => projectNames[value] || value;
const statusBadge = run => {
  if (run.qualifying) return '<span class="badge ok">qualified</span>';
  if (run.status === "timeout") return '<span class="badge warn">timeout</span>';
  if (run.status === "policy_violation") return '<span class="badge bad">policy violation</span>';
  return '<span class="badge bad">did not qualify</span>';
};
const scoreCell = value => {
  const score = Math.max(0, Math.min(100, Number(value) || 0));
  return `<div class="score"><strong>${fmt(value, 2)}</strong><div class="score-track"><div class="score-fill" style="--score:${score}%"></div></div></div>`;
};

document.getElementById("theme-toggle").addEventListener("click", () => {
  const current = document.documentElement.getAttribute("data-theme");
  document.documentElement.setAttribute("data-theme", current === "dark" ? "light" : "dark");
});
document.getElementById("generated-at").textContent = "Generated " + new Date(data.generated_at).toLocaleString();

const heroMetrics = [
  [integer(summary.attempts), "included attempts"],
  [integer(analysis.cell_count), "model-effort cells"],
  [compact(summary.total_tokens), "recorded tokens"],
  [money(summary.estimated_token_cost_usd, 2), "estimated token cost"],
  [fmt(summary.wall_duration_hours, 1) + " h", "summed model wall time"]
];
document.getElementById("hero-metrics").innerHTML = heroMetrics.map(([value, label]) =>
  `<div class="metric"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>`
).join("");

document.getElementById("finding-grid").innerHTML = data.findings.map(finding => `
  <article class="finding ${escapeHtml(finding.tone)}">
    <span class="tag">${escapeHtml(finding.tag)}</span>
    <h3>${escapeHtml(finding.title)}</h3>
    <p>${escapeHtml(finding.body)}</p>
  </article>
`).join("");

document.getElementById("route-grid").innerHTML = data.routes.map(route => `
  <article class="route-card">
    <span class="badge neutral">${escapeHtml(route.project_id)}</span>
    <h3>${escapeHtml(projectName(route.project_id))}</h3>
    <div class="route-name">${escapeHtml(route.route)}</div>
    <p>${escapeHtml(route.note)}</p>
    <div class="route-metrics">
      <div><span>Outcome</span><strong>${escapeHtml(route.outcome)}</strong></div>
      <div><span>Median token cost</span><strong>${escapeHtml(route.cost)}</strong></div>
      <div><span>Median time</span><strong>${escapeHtml(route.time)}</strong></div>
      <div><span>Frontier earned</span><strong>${escapeHtml(route.frontier_earned)}</strong></div>
    </div>
  </article>
`).join("");

document.getElementById("project-grid").innerHTML = data.projects.map(project => `
  <article class="card">
    <span class="badge neutral">${escapeHtml(project.id)}</span>
    <h3>${escapeHtml(project.title)}</h3>
    <p><strong>${escapeHtml(project.category)}</strong><br>${escapeHtml(project.runtime)}</p>
    <div class="link-list">
      <a class="file-link" href="${escapeHtml(project.prompt_url)}">Frozen prompt</a>
      <a class="file-link" href="${escapeHtml(project.manifest_url)}">Manifest</a>
      ${project.source_files.map(file => `<a class="file-link" href="${escapeHtml(file.url)}">${escapeHtml(file.name)}</a>`).join("")}
    </div>
    <details><summary>Read the exact prompt</summary><pre>${escapeHtml(project.prompt)}</pre></details>
  </article>
`).join("");

function fillSelect(id, values, formatter = value => value) {
  const select = document.getElementById(id);
  for (const value of [...new Set(values.filter(Boolean))].sort()) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = formatter(value);
    select.appendChild(option);
  }
}
fillSelect("cell-project", cells.map(cell => cell.project_id), projectName);
fillSelect("cell-model", cells.map(cell => cell.model), modelName);
fillSelect("run-project", runs.map(run => run.project_id), projectName);
fillSelect("run-model", runs.map(run => run.model), modelName);

function renderCells() {
  const project = document.getElementById("cell-project").value;
  const model = document.getElementById("cell-model").value;
  const status = document.getElementById("cell-status").value;
  const filtered = cells.filter(cell =>
    (!project || cell.project_id === project) &&
    (!model || cell.model === model) &&
    (!status || (status === "qualified" ? cell.pass_rate >= 0.5 && cell.critical_failure_rate === 0 && cell.median_quality >= 80 : !(cell.pass_rate >= 0.5 && cell.critical_failure_rate === 0 && cell.median_quality >= 80)))
  ).sort((left, right) =>
    projectName(left.project_id).localeCompare(projectName(right.project_id)) ||
    (Number(right.median_quality) || 0) - (Number(left.median_quality) || 0) ||
    (Number(left.median_token_cost_usd) || 0) - (Number(right.median_token_cost_usd) || 0)
  );
  document.getElementById("cell-count").textContent = `${filtered.length} of ${cells.length} cells`;
  document.getElementById("cell-table").innerHTML = filtered.length ? `
    <table>
      <caption>Median values are used for replicated cells.</caption>
      <thead><tr><th>Project</th><th>Model</th><th>Effort</th><th>Attempts</th><th>Evaluator</th><th>Blind review</th><th>Pass rate</th><th>Time</th><th>Tokens</th><th>Token cost</th><th>Repair</th></tr></thead>
      <tbody>${filtered.map(cell => `
        <tr>
          <td>${escapeHtml(projectName(cell.project_id))}</td>
          <td><strong>${escapeHtml(modelName(cell.model))}</strong></td>
          <td>${escapeHtml(cell.effort)}</td>
          <td>${integer(cell.attempts)}</td>
          <td>${scoreCell(cell.median_evaluator_score)}</td>
          <td>${scoreCell(cell.median_blind_score)}</td>
          <td>${fmt(Number(cell.pass_rate) * 100, 0)}%<div class="note">${integer(cell.qualifying_attempts)}/${integer(cell.attempts)}</div></td>
          <td>${duration(cell.median_wall_seconds)}</td>
          <td>${compact(cell.median_tokens)}</td>
          <td>${money(cell.median_token_cost_usd)}</td>
          <td>${fmt(cell.median_repair_minutes, 0)} min</td>
        </tr>`).join("")}</tbody>
    </table>` : '<div class="empty">No cells match these filters.</div>';
}
for (const id of ["cell-project", "cell-model", "cell-status"]) document.getElementById(id).addEventListener("change", renderCells);
renderCells();

document.getElementById("model-table").innerHTML = `
  <table>
    <thead><tr><th>Model</th><th>Attempts</th><th>Qualified</th><th>Median evaluator</th><th>Median blind</th><th>Total tokens</th><th>Token cost</th><th>Wall time</th></tr></thead>
    <tbody>${(analysis.model_summary || []).map(model => `
      <tr>
        <td><strong>${escapeHtml(modelName(model.model))}</strong></td>
        <td>${integer(model.attempts)}</td>
        <td>${integer(model.qualifying_attempts)}</td>
        <td>${fmt(model.median_evaluator_score, 2)}</td>
        <td>${fmt(model.median_blind_score, 2)}</td>
        <td>${integer(model.total_tokens)}</td>
        <td>${money(model.estimated_token_cost_usd, 2)}</td>
        <td>${fmt(model.wall_duration_hours, 1)} h</td>
      </tr>`).join("")}</tbody>
  </table>`;

function renderRuns() {
  const project = document.getElementById("run-project").value;
  const model = document.getElementById("run-model").value;
  const status = document.getElementById("run-status").value;
  const filtered = runs.filter(run =>
    (!project || run.project_id === project) &&
    (!model || run.model === model) &&
    (!status || (status === "qualified" ? run.qualifying : !run.qualifying))
  ).sort((left, right) =>
    projectName(left.project_id).localeCompare(projectName(right.project_id)) ||
    modelName(left.model).localeCompare(modelName(right.model)) ||
    String(left.effort).localeCompare(String(right.effort)) ||
    Number(left.replicate) - Number(right.replicate)
  );
  const limitValue = document.getElementById("run-limit").value;
  const displayed = limitValue === "all" ? filtered : filtered.slice(0, Number(limitValue));
  document.getElementById("run-count").textContent = `Showing ${displayed.length} of ${filtered.length} matching attempts (${runs.length} total)`;
  document.getElementById("run-table").innerHTML = displayed.length ? `
    <table>
      <caption>Evaluator score remains primary; blind review is reported separately.</caption>
      <thead><tr><th>Project</th><th>Model</th><th>Effort</th><th>Rep</th><th>Outcome</th><th>Evaluator</th><th>Blind</th><th>Time</th><th>Tokens</th><th>Cost</th><th>Evidence</th></tr></thead>
      <tbody>${displayed.map(run => {
        const base = "../runs/" + encodeURIComponent(run.run_id) + "/evidence/";
        return `<tr>
          <td>${escapeHtml(projectName(run.project_id))}</td>
          <td><strong>${escapeHtml(modelName(run.model))}</strong></td>
          <td>${escapeHtml(run.effort)}</td>
          <td>${integer(run.replicate)}</td>
          <td>${statusBadge(run)}</td>
          <td>${fmt(run.evaluator_score, 2)}</td>
          <td>${fmt(run.blind_score, 2)}</td>
          <td>${duration(run.wall_duration_seconds)}</td>
          <td>${integer(run.total_tokens)}</td>
          <td>${money(run.token_cost_usd)}</td>
          <td><a href="${base}final.diff">patch</a> | <a href="${base}source.tar.gz">source</a> | <a href="${base}final-response.txt">response</a> | <a href="${base}evaluation.public.json">eval</a> | <a href="${base}policy-audit.json">policy</a></td>
        </tr>`;
      }).join("")}</tbody>
    </table>` : '<div class="empty">No attempts match these filters.</div>';
}
for (const id of ["run-project", "run-model", "run-status", "run-limit"]) document.getElementById(id).addEventListener("change", renderRuns);
renderRuns();

const curveProject = document.getElementById("curve-project");
const curveModel = document.getElementById("curve-model");
for (const project of data.projects) {
  const option = document.createElement("option");
  option.value = project.id;
  option.textContent = project.title;
  curveProject.appendChild(option);
}
function updateCurveModels() {
  const available = [...new Set((analysis.effort_curves || []).filter(curve => curve.project_id === curveProject.value).map(curve => curve.model))].sort();
  curveModel.innerHTML = available.map(model => `<option value="${escapeHtml(model)}">${escapeHtml(modelName(model))}</option>`).join("");
  if (curveProject.value === "p4-browser-reconciliation" && available.includes("claude-opus-4.8")) curveModel.value = "claude-opus-4.8";
  renderCurve();
}
function renderCurve() {
  const curve = (analysis.effort_curves || []).find(item => item.project_id === curveProject.value && item.model === curveModel.value);
  if (!curve) {
    document.getElementById("effort-chart").innerHTML = '<div class="empty">No effort curve for this selection.</div>';
    return;
  }
  document.getElementById("effort-chart").innerHTML = `
    <h3>${escapeHtml(projectName(curve.project_id))} | ${escapeHtml(modelName(curve.model))}</h3>
    <div class="table-wrap"><table>
      <thead><tr><th>Effort</th><th>Median quality</th><th>Change</th><th>Median time</th><th>Median tokens</th><th>Median cost</th></tr></thead>
      <tbody>${curve.points.map(point => `
        <tr>
          <td><strong>${escapeHtml(point.effort)}</strong></td>
          <td>${scoreCell(point.quality)}</td>
          <td>${point.delta_from_previous === null ? "baseline" : (Number(point.delta_from_previous) > 0 ? "+" : "") + fmt(point.delta_from_previous, 2)}</td>
          <td>${duration(point.wall_seconds)}</td>
          <td>${integer(point.tokens)}</td>
          <td>${money(point.cost_usd)}</td>
        </tr>`).join("")}</tbody>
    </table></div>`;
}
curveProject.value = "p4-browser-reconciliation";
curveProject.addEventListener("change", updateCurveModels);
curveModel.addEventListener("change", renderCurve);
updateCurveModels();

document.getElementById("patch-grid").innerHTML = data.patches.map(patch => `
  <article class="card">
    ${patch.qualifying ? '<span class="badge ok">representative qualifying patch</span>' : '<span class="badge warn">highest-scoring near miss</span>'}
    <h3>${escapeHtml(projectName(patch.project_id))}</h3>
    <p><strong>${escapeHtml(modelName(patch.model))} | ${escapeHtml(patch.effort)}</strong><br>Evaluator ${fmt(patch.score, 2)} | blind ${fmt(patch.blind_score, 2)} | ${money(patch.cost)}</p>
    <div class="link-list">
      <a class="file-link" href="${escapeHtml(patch.diff_url)}">Full patch</a>
      <a class="file-link" href="${escapeHtml(patch.source_url)}">Final source</a>
      <a class="file-link" href="${escapeHtml(patch.final_response_url)}">Final response</a>
      <a class="file-link" href="${escapeHtml(patch.evaluation_url)}">Evaluation</a>
    </div>
    <details><summary>Open patch excerpt</summary><pre>${escapeHtml(patch.excerpt)}</pre></details>
  </article>
`).join("");

const shipCounts = summary.would_ship_counts || {};
const reviewStats = [
  [integer(data.review_execution.completed_results), "validated blind reviews"],
  [fmt(summary.median_blind_score, 2), "median blind score"],
  [fmt(summary.median_repair_minutes, 0) + " min", "median estimated repair"],
  [fmt(summary.evaluator_blind_correlation, 2), "evaluator/review correlation"],
  [integer(shipCounts.yes || 0), "reviewed as ship yes"],
  [integer(shipCounts.minor_edits || 0), "reviewed as minor edits"]
];
document.getElementById("review-stats").innerHTML = reviewStats.map(([value, label]) =>
  `<div class="review-stat"><strong>${escapeHtml(value)}</strong><span>${escapeHtml(label)}</span></div>`
).join("");
document.getElementById("review-warning").textContent =
  `${summary.critical_failure_blind_score_at_least_80} of ${summary.critical_failure_attempts} attempts with critical evaluator failures still received blind scores of 80 or higher. The correlation was ${fmt(summary.evaluator_blind_correlation, 2)}. Inspection rewarded plausible structure, but hidden execution exposed missing rows, malformed-state handling, thread isolation, and browser decisions.`;

function scatterSvg() {
  const width = 640, height = 360, left = 58, top = 20, plotWidth = 555, plotHeight = 285;
  const x = score => left + Math.max(0, Math.min(100, Number(score) || 0)) / 100 * plotWidth;
  const y = score => top + (100 - Math.max(0, Math.min(100, Number(score) || 0))) / 100 * plotHeight;
  const ticks = [0, 25, 50, 75, 100];
  const grid = ticks.map(tick => `
    <line x1="${x(tick)}" y1="${top}" x2="${x(tick)}" y2="${top + plotHeight}" stroke="var(--cp-border)" />
    <line x1="${left}" y1="${y(tick)}" x2="${left + plotWidth}" y2="${y(tick)}" stroke="var(--cp-border)" />
    <text x="${x(tick)}" y="${top + plotHeight + 22}" text-anchor="middle" fill="var(--cp-text-muted)" font-size="11">${tick}</text>
    <text x="${left - 10}" y="${y(tick) + 4}" text-anchor="end" fill="var(--cp-text-muted)" font-size="11">${tick}</text>
  `).join("");
  const points = runs.map(run => `
    <circle cx="${x(run.evaluator_score)}" cy="${y(run.blind_score)}" r="4.5" fill="${run.critical_failures ? "var(--cp-danger)" : "var(--cp-accent)"}" opacity="0.68">
      <title>${escapeHtml(modelName(run.model))} ${escapeHtml(run.effort)} | evaluator ${fmt(run.evaluator_score, 2)} | blind ${fmt(run.blind_score, 2)}</title>
    </circle>
  `).join("");
  return `<h3>Evaluator score vs blind inspection</h3>
    <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Scatter plot comparing evaluator and blind review scores">
      ${grid}
      <line x1="${left}" y1="${top + plotHeight}" x2="${left + plotWidth}" y2="${top + plotHeight}" stroke="var(--cp-border-strong)" />
      <line x1="${left}" y1="${top}" x2="${left}" y2="${top + plotHeight}" stroke="var(--cp-border-strong)" />
      ${points}
      <text x="${left + plotWidth / 2}" y="${height - 8}" text-anchor="middle" fill="var(--cp-text-muted)" font-size="12">Private evaluator score</text>
      <text x="14" y="${top + plotHeight / 2}" text-anchor="middle" fill="var(--cp-text-muted)" font-size="12" transform="rotate(-90 14 ${top + plotHeight / 2})">Blind review score</text>
    </svg>`;
}
document.getElementById("review-scatter").innerHTML = scatterSvg();

const sourceById = Object.fromEntries((data.research.sources || []).map(source => [source.id, source]));
document.getElementById("quote-grid").innerHTML = (data.research.short_quote_ledger || []).map(item => {
  const source = sourceById[item.source_id] || {};
  return `<blockquote><p>&ldquo;${escapeHtml(item.quote)}&rdquo;</p><cite>${escapeHtml(source.publisher || item.source_id)} | <a href="${escapeHtml(source.url || "#")}">${escapeHtml(item.claim)}</a></cite></blockquote>`;
}).join("");

const priceRows = Object.entries(data.research.models || {}).map(([id, model]) => {
  const price = model.github_copilot_pricing_per_million_tokens || {};
  return {
    id,
    input: price.default_input_usd ?? price.input_usd,
    cached: price.default_cached_input_usd ?? price.cached_input_usd,
    cacheWrite: price.cache_write_usd,
    output: price.default_output_usd ?? price.output_usd,
    threshold: model.github_copilot_default_context_threshold || "provider default"
  };
});
document.getElementById("pricing-table").innerHTML = `
  <table>
    <thead><tr><th>Model</th><th>Input / 1M</th><th>Cached input / 1M</th><th>Cache write / 1M</th><th>Output / 1M</th><th>Context tier note</th></tr></thead>
    <tbody>${priceRows.map(row => `<tr>
      <td><strong>${escapeHtml(modelName(row.id))}</strong></td>
      <td>${money(row.input, 2)}</td><td>${money(row.cached, 2)}</td><td>${row.cacheWrite === undefined ? "n/a" : money(row.cacheWrite, 2)}</td><td>${money(row.output, 2)}</td><td>${escapeHtml(row.threshold)}</td>
    </tr>`).join("")}</tbody>
  </table>`;
document.getElementById("source-list").innerHTML = (data.research.sources || []).map(source =>
  `<p><a href="${escapeHtml(source.url)}">${escapeHtml(source.publisher)} | ${escapeHtml(source.id)}</a></p>`
).join("");
document.getElementById("limitation-list").innerHTML = (data.research.limitations || []).map(item => `<li>${escapeHtml(item)}</li>`).join("");

const [recommended, ...alternates] = data.titles;
const ruleMarkup = title => Object.entries(title.checks).map(([name, explanation]) =>
  `<div class="rule"><strong>${escapeHtml(name.replaceAll("_", " "))}: yes</strong><br>${escapeHtml(explanation)}</div>`
).join("");
document.getElementById("title-candidates").innerHTML = `
  <div class="title-feature">
    <span class="tag">Recommended title</span>
    <h3>${escapeHtml(recommended.title)}</h3>
    <div class="rule-grid">${ruleMarkup(recommended)}</div>
  </div>
  <div class="title-list">${alternates.map(title => `
    <article class="title-row">
      <h3>${escapeHtml(title.title)}</h3>
      <details><summary>Three-Rules score: 3 yeses</summary><div class="rule-grid">${ruleMarkup(title)}</div></details>
    </article>`).join("")}</div>`;
</script>
</body>
</html>
"""


def build_html(data: dict[str, Any]) -> str:
    summary = data["analysis"]["campaign_summary"]
    p3_luna = find_cell(
        data["analysis"],
        "p3-incremental-graph-debug",
        "gpt-5.6-luna",
        "medium",
    ) or {}
    browser_gpt_failures = sum(
        not run.get("qualifying")
        for run in data["analysis"]["runs"]
        if run.get("project_id") == "p4-browser-reconciliation"
        and run.get("model") != "claude-opus-4.8"
    )
    hero_title = data["titles"][0]["title"]
    hero_lede = (
        f"Across {int(summary['attempts'])} attempts and "
        f"{float(summary['total_tokens']) / 1_000_000:.1f} million recorded "
        f"tokens, GPT-5.6 Luna matched Opus at "
        f"{float(p3_luna.get('median_quality') or 0):.0f}/100 on concurrency "
        f"repair. Then all {browser_gpt_failures} tested GPT browser attempts "
        "failed while Claude Opus 4.8 produced the only qualifying routes."
    )
    encoded = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    return (
        HTML_TEMPLATE.replace("__PAGE_TITLE__", html.escape(hero_title))
        .replace("__HERO_TITLE__", html.escape(hero_title))
        .replace("__HERO_LEDE__", html.escape(hero_lede))
        .replace("__BENCHMARK_DATA__", encoded)
    )


def main() -> int:
    ARTICLE.mkdir(parents=True, exist_ok=True)
    output = ARTICLE / "index.html"
    output.write_text(build_html(build_data()), encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
