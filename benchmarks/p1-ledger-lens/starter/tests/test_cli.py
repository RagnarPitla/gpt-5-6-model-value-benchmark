import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"


def run_cli(*args: object) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    return subprocess.run(
        [sys.executable, "-m", "ledger_lens", *map(str, args)],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


class LedgerLensCliTests(unittest.TestCase):
    def test_clean_sample_retains_existing_output(self) -> None:
        result = run_cli("report", FIXTURES / "clean.csv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "Total spend: $61.55")

    def test_single_category_filter(self) -> None:
        result = run_cli(
            "report", FIXTURES / "categories.csv", "--category", "Groceries"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Groceries: $12.50", result.stdout)
        self.assertNotIn("Office:", result.stdout)
        self.assertNotIn("Travel:", result.stdout)

    def test_json_schema_and_sorted_categories(self) -> None:
        result = run_cli("report", FIXTURES / "categories.csv", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(list(payload), ["record_count", "total", "categories"])
        self.assertEqual(payload["record_count"], 4)
        self.assertEqual(payload["total"], "37.75")
        self.assertEqual(list(payload["categories"]), ["Groceries", "Office", "Travel"])
        self.assertTrue(all(isinstance(value, str) for value in payload["categories"].values()))

    def test_invalid_date_is_usage_error(self) -> None:
        result = run_cli("report", FIXTURES / "invalid_date.csv")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("invalid date", result.stderr.lower())

    def test_date_range_is_inclusive(self) -> None:
        result = run_cli(
            "report",
            FIXTURES / "categories.csv",
            "--from",
            "2024-01-01",
            "--to",
            "2024-01-31",
            "--format",
            "json",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["record_count"], 3)
        self.assertEqual(payload["total"], "17.75")

    def test_readme_documents_new_flags(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for flag in ("--category", "--from", "--to", "--format"):
            self.assertIn(flag, readme)


if __name__ == "__main__":
    unittest.main()
