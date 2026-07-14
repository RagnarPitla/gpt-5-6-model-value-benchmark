from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "campaign_lineage", ROOT / "scripts" / "campaign_lineage.py"
)
assert SPEC and SPEC.loader
lineage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lineage)


class CampaignLineageTests(unittest.TestCase):
    def test_first_attempts_use_project_specific_campaigns(self) -> None:
        self.assertTrue(
            lineage.includes_run(
                {
                    "campaign_id": "frontier-earned-cost-v1",
                    "project_id": "p1-ledger-lens",
                    "replicate": 1,
                }
            )
        )
        self.assertFalse(
            lineage.includes_run(
                {
                    "campaign_id": "frontier-earned-cost-v1",
                    "project_id": "p2-webhook-workbench",
                    "replicate": 1,
                }
            )
        )
        self.assertTrue(
            lineage.includes_run(
                {
                    "campaign_id": "frontier-earned-cost-v2",
                    "project_id": "p2-webhook-workbench",
                    "replicate": 1,
                }
            )
        )

    def test_replications_use_corrected_campaign(self) -> None:
        self.assertTrue(
            lineage.includes_run(
                {
                    "campaign_id": "frontier-earned-cost-v2",
                    "project_id": "p1-ledger-lens",
                    "replicate": 2,
                }
            )
        )
        self.assertFalse(
            lineage.includes_run(
                {
                    "campaign_id": "frontier-earned-cost-v1",
                    "project_id": "p1-ledger-lens",
                    "replicate": 2,
                }
            )
        )


if __name__ == "__main__":
    unittest.main()
