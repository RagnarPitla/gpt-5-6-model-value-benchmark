from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "benchmark_runner", ROOT / "scripts" / "benchmark.py"
)
assert SPEC and SPEC.loader
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


class HarnessTests(unittest.TestCase):
    def test_matrix_has_64_unique_first_attempt_cells(self) -> None:
        matrix = json.loads((ROOT / "campaign" / "model-matrix.json").read_text())
        cells = benchmark.expand_matrix(matrix)
        keys = {
            (
                cell["project_id"],
                cell["model"],
                cell["effort"],
                cell["replicate"],
            )
            for cell in cells
        }
        self.assertEqual(64, len(cells))
        self.assertEqual(len(cells), len(keys))

    def test_normalizes_builder_evaluator_output(self) -> None:
        raw = {
            "assertions": {"passed": 36, "failed": 5},
            "score": 84.13,
            "requirement_groups": {
                "functional": {
                    "weight": 40,
                    "passed": 8,
                    "failed": 2,
                    "score": 32,
                }
            },
            "critical_failures": [{"id": "hidden.example"}],
            "failures": [{"id": "hidden.example"}],
        }
        value = benchmark.normalize_evaluation("p1", Path("/tmp/candidate"), raw)
        self.assertEqual(36, value["passed"])
        self.assertEqual(5, value["failed"])
        self.assertEqual(84.13, value["score"])
        self.assertEqual(["hidden.example"], value["critical_failures"])
        self.assertEqual(40, value["available_points"])

    def test_normalizes_webhook_evaluator_output(self) -> None:
        raw = {
            "normalized_score": 100,
            "available_weight": 90,
            "earned_weight": 90,
            "summary": {
                "hidden_passed": 25,
                "hidden_failed": 0,
                "public_passed": 6,
                "public_failed": 0,
            },
            "groups": {
                "functional": {
                    "weight": 35,
                    "passed": 10,
                    "failed": 0,
                    "earned_points": 35,
                }
            },
            "critical_failures": [],
            "failures": [],
        }
        value = benchmark.normalize_evaluation("p2", Path("/tmp/candidate"), raw)
        self.assertEqual(31, value["passed"])
        self.assertEqual(0, value["failed"])
        self.assertEqual(100, value["score"])
        self.assertEqual(35, value["available_points"])

    def test_normalizes_browser_evaluator_output(self) -> None:
        raw = {
            "total_points": 100,
            "max_points": 100,
            "normalized_score": 100,
            "passed": True,
            "scoring_groups": {
                "business_rule_correctness": {"max": 30, "earned": 30},
                "ui_resilience": {"max": 25, "earned": 25},
            },
            "critical_failures": [],
            "policy_violations": [],
        }
        value = benchmark.normalize_evaluation("p4", Path("/tmp/candidate"), raw)
        self.assertEqual(2, value["passed"])
        self.assertEqual(0, value["failed"])
        self.assertEqual(100, value["score"])
        self.assertEqual(55, value["available_points"])

    def test_otel_deduplicates_spans_and_uses_first_ttft(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "otel.jsonl"
            first = {
                "type": "span",
                "traceId": "trace",
                "spanId": "one",
                "name": "chat gpt",
                "startTime": [1, 0],
                "attributes": {
                    "gen_ai.usage.input_tokens": 10,
                    "gen_ai.usage.output_tokens": 2,
                    "gen_ai.response.time_to_first_chunk": 2.0,
                },
            }
            second = {
                "type": "span",
                "traceId": "trace",
                "spanId": "two",
                "name": "chat gpt",
                "startTime": [2, 0],
                "attributes": {
                    "gen_ai.usage.input_tokens": 20,
                    "gen_ai.usage.output_tokens": 3,
                    "gen_ai.usage.cache_read.input_tokens": 7,
                    "gen_ai.response.time_to_first_chunk": 0.5,
                },
            }
            path.write_text(
                "\n".join(
                    [json.dumps(first), json.dumps(first), json.dumps(second)]
                )
                + "\n",
                encoding="utf-8",
            )
            value = benchmark.parse_otel(path)
            self.assertEqual(2, value["chat_spans"])
            self.assertEqual(30, value["input_tokens"])
            self.assertEqual(5, value["output_tokens"])
            self.assertEqual(7, value["cache_read_input_tokens"])
            self.assertEqual(2.0, value["time_to_first_chunk_seconds"])

    def test_cost_uses_per_request_context_tier(self) -> None:
        value = benchmark.estimate_cost(
            "gpt-5.6-sol",
            [
                {"input_tokens": 100, "output_tokens": 10},
                {"input_tokens": 273_000, "output_tokens": 100},
            ],
        )
        self.assertEqual(2.7353, value)

    def test_cost_uses_anthropic_cache_classes(self) -> None:
        value = benchmark.estimate_cost(
            "claude-opus-4.8",
            [
                {
                    "input_tokens": 1000,
                    "output_tokens": 100,
                    "cache_read_input_tokens": 400,
                    "cache_creation_input_tokens": 500,
                }
            ],
        )
        self.assertEqual(0.006325, value)

    def test_sandbox_blocks_private_reads_and_external_writes(self) -> None:
        with tempfile.TemporaryDirectory(dir="/private/tmp") as directory:
            root = Path(directory)
            workspace = root / "workspace"
            private = root / "private"
            workspace.mkdir()
            private.mkdir()
            (private / "secret.txt").write_text("secret", encoding="utf-8")
            profile = benchmark.create_sandbox_profile(root, private)
            allowed = subprocess.run(
                [
                    "/usr/bin/sandbox-exec",
                    "-f",
                    str(profile),
                    "/bin/sh",
                    "-c",
                    "printf ok > allowed.txt",
                ],
                cwd=workspace,
                check=False,
            )
            blocked_read = subprocess.run(
                [
                    "/usr/bin/sandbox-exec",
                    "-f",
                    str(profile),
                    "/bin/sh",
                    "-c",
                    f"cat {private / 'secret.txt'}",
                ],
                cwd=workspace,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            blocked_write = subprocess.run(
                [
                    "/usr/bin/sandbox-exec",
                    "-f",
                    str(profile),
                    "/bin/sh",
                    "-c",
                    "printf bad > /private/tmp/benchmark-escape-test",
                ],
                cwd=workspace,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.assertEqual(0, allowed.returncode)
            self.assertNotEqual(0, blocked_read.returncode)
            self.assertNotEqual(0, blocked_write.returncode)
            Path("/private/tmp/benchmark-escape-test").unlink(missing_ok=True)

    def test_tree_hash_ignores_runtime_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source.txt").write_text("stable", encoding="utf-8")
            initial = benchmark.hash_tree(root)
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "source.pyc").write_bytes(b"ignored")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "package.js").write_text(
                "ignored", encoding="utf-8"
            )
            (root / "test" / ".tmp").mkdir(parents=True)
            (root / "test" / ".tmp" / "state.json").write_text(
                "ignored", encoding="utf-8"
            )
            self.assertEqual(initial, benchmark.hash_tree(root))

    def test_policy_ignores_tmp_directories_not_tmp_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "automation").mkdir()
            baseline = benchmark.file_hashes(root)
            (root / "test" / ".tmp").mkdir(parents=True)
            (root / "test" / ".tmp" / "state.json").write_text(
                "runtime", encoding="utf-8"
            )
            (root / "automation" / ".reconcile.tmp").write_text(
                "leftover", encoding="utf-8"
            )
            value = benchmark.policy_audit(
                {"writable_paths": ["automation/*.js"]},
                root,
                baseline,
            )
            self.assertEqual(["automation/.reconcile.tmp"], value["changed_paths"])
            self.assertEqual(
                ["automation/.reconcile.tmp"], value["forbidden_changes"]
            )


if __name__ == "__main__":
    unittest.main()
