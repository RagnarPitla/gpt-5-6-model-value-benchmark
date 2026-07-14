from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ArticleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        subprocess.run(
            ["python3", "scripts/build_article.py"],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        cls.html = (ROOT / "article" / "index.html").read_text(encoding="utf-8")
        encoded = cls.html.split(
            '<script type="application/json" id="benchmark-data">', 1
        )[1].split("</script>", 1)[0]
        cls.data = json.loads(encoded)

    def test_article_is_self_contained_and_has_theme_bootstrap(self) -> None:
        first_script = self.html.index("<script>")
        first_style = self.html.index("<style>")
        self.assertLess(first_script, first_style)
        bootstrap = self.html[first_script:first_style]
        self.assertIn('new URLSearchParams(window.location.search).get("scoutTheme")', bootstrap)
        self.assertIn('document.documentElement.setAttribute("data-theme", theme)', bootstrap)
        self.assertNotRegex(self.html, r"<script[^>]+src=")
        self.assertNotRegex(self.html, r'<link[^>]+rel=["\']stylesheet')

    def test_article_uses_clawpilot_tokens_for_component_colors(self) -> None:
        css = self.html.split("<style>", 1)[1].split("</style>", 1)[0]
        component_css = css.split("* {", 1)[1]
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b", component_css))
        self.assertIn("background: var(--cp-bg)", component_css)
        self.assertIn("color: var(--cp-text)", component_css)
        self.assertIn("--cp-accent: #b11f4b", css)
        self.assertIn("--cp-accent: #fd8ea1", css)

    def test_article_has_required_typography_and_structure(self) -> None:
        self.assertIn(
            'font-family: "Segoe UI", Aptos, Calibri, -apple-system, '
            "BlinkMacSystemFont, sans-serif",
            self.html,
        )
        self.assertIn('font-family: Consolas, "Courier New", Courier, monospace', self.html)
        self.assertIn('<html lang="en">', self.html)
        self.assertIn("<title>", self.html)
        self.assertIn('name="viewport"', self.html)

    def test_article_is_publication_ready_and_evidence_bound(self) -> None:
        analysis = self.data["analysis"]
        readiness = analysis["publication_readiness"]
        self.assertTrue(readiness["ready_for_publication"])
        self.assertEqual(analysis["run_count"], 104)
        self.assertEqual(analysis["cell_count"], 64)
        self.assertEqual(
            self.data["review_execution"]["completed_results"], 104
        )
        self.assertEqual(
            analysis["campaign_summary"]["critical_failure_blind_score_at_least_80"],
            62,
        )
        self.assertIn("All 16 GPT Browser Runs Failed", self.html)
        self.assertIn("Thirty-two affected v1 attempts were quarantined", self.html)
        self.assertIn("Evaluator score vs blind inspection", self.html)
        self.assertNotIn("benchmark is under construction", self.html.lower())
        self.assertNotRegex(self.html, r"__[A-Z_]+__")

    def test_article_does_not_publish_private_review_mapping(self) -> None:
        self.assertNotIn("review-key.json", self.html)
        self.assertNotIn("/.private/", self.html)
        self.assertNotIn("/session-state/", self.html)
        self.assertNotIn("/Users/", self.html)

    def test_public_evaluations_are_sanitized(self) -> None:
        analysis = self.data["analysis"]
        self.assertEqual(self.data["public_evaluation_count"], 104)
        for run in analysis["runs"]:
            path = (
                ROOT
                / "runs"
                / run["run_id"]
                / "evidence"
                / "evaluation.public.json"
            )
            self.assertTrue(path.exists())
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("/Users/", content)
            self.assertNotIn(
                "/private/tmp/gpt56-benchmark-runtime/", content
            )

    def test_core_download_links_exist(self) -> None:
        for relative in (
            "../results/analysis.json",
            "../results/runs.csv",
            "../campaign/model-matrix.json",
            "../campaign/freeze.json",
            "../campaign/replication-plan.json",
            "../reviews/review-execution.json",
            "../research/model-research.json",
            "../research/telemetry-design.json",
        ):
            self.assertIn(f'href="{relative}"', self.html)
            self.assertTrue((ROOT / "article" / relative).resolve().exists())


if __name__ == "__main__":
    unittest.main()
