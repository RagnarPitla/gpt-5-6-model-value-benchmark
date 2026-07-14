#!/usr/bin/env python3
"""Resolve the effective benchmark campaign across corrected run lineages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
LINEAGE_PATH = ROOT / "campaign" / "effective-campaign.json"


def read_lineage(path: Path = LINEAGE_PATH) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def effective_campaign_id(lineage: dict[str, Any] | None = None) -> str:
    value = (lineage or read_lineage()).get("effective_campaign_id")
    if not isinstance(value, str) or not value:
        raise ValueError("effective_campaign_id is missing from campaign lineage")
    return value


def includes_run(
    run: dict[str, Any], lineage: dict[str, Any] | None = None
) -> bool:
    lineage = lineage or read_lineage()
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
