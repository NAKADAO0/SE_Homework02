"""Data-only acceptance through the CLI, web service and verified history."""

from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from se02.acceptance import Suite
from se02.cli import main
from se02.config import Settings
from se02.providers.mock import GOOD_CODE
from se02.web.manager import ApiError, JobManager

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "acceptance"
SUM = (EXAMPLES / "sum.json").read_text("utf-8")
IMPOSSIBLE = '{"function":"total","cases":[{"id":"private_case","args":[[]],"expected":390004}]}'


class EntryPointTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def cli(self, *args):
        buf = StringIO()
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(buf), redirect_stderr(StringIO()):
            status = main(list(map(str, args)))
        return status, json.loads(buf.getvalue())

    def test_check_locates_sequence_repetition_without_copying_expressions(self):
        path = self.root / "sample.py"
        args = ["check", "--source", path, "--acceptance", EXAMPLES / "sum.json"]
        for expr in ("['private_value'] * len(values)", "3 * [0]", "'abc' * 3", "2 * (1, 2)"):
            with self.subTest(expr=expr):
                path.write_bytes(f"\ufeffdef total(values):\r\n    return {expr}\r\n".encode())
                status, result = self.cli(*args, "--json")
                self.assertEqual(status, 3)
                self.assertEqual(result["guidance"][0]["line"], 2)
                self.assertIn("append", result["guidance"][0]["message"])
                self.assertNotIn(expr, json.dumps(result, ensure_ascii=False))
                self.assertTrue(all(case["reason"] == "unsupported" for case in result["results"]))
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(list(map(str, args))), 3)
        self.assertIn("第 2 行", output.getvalue())

    def test_check_guidance_is_bounded_and_only_for_unsupported_operations(self):
        path = self.root / "sample.py"
        args = ["check", "--source", path, "--acceptance", EXAMPLES / "sum.json", "--json"]
        for expr in ("2 * len(values)", "sum(values)", "sum(x * 2 for x in values)",
                     "len([0] * 2) if False else 1", "sum(", "2 ** 12"):
            path.write_text(f"def total(values): return {expr}", encoding="utf-8")
            _, result = self.cli(*args)
            self.assertNotIn("guidance", result, expr)
        path.write_text("def total(values):\n" + "    tmp = [0] * 2\n" * 10, encoding="utf-8")
        _, result = self.cli(*args)
        self.assertEqual([x["line"] for x in result["guidance"]], [2, 3, 4])

    def test_static_hints_mark_imports_and_division_without_running_the_file(self):
        path = self.root / "sample.py"
        path.write_text("import a_hidden_package\ndef total(values):\n    return sum(values) / 2\n",
                        encoding="utf-8")
        status, result = self.cli("check", "--source", path, "--acceptance", EXAMPLES / "sum.json", "--json")
        self.assertEqual(status, 3)
        self.assertEqual([x["line"] for x in result["guidance"]], [1, 3])
        self.assertNotIn("a_hidden_package", json.dumps(result))
        self.assertIn("整除", result["guidance"][-1]["message"])

    def test_web_still_blocks_download_and_restores_hints_without_editing_records(self):
        from se02.providers import MockProvider

        manager = JobManager(root=self.root, provider_factory=lambda: MockProvider("direct_pass"))
        source = "def total(values):\n    slots = [0] * len(values)\n    return sum(values)\n"
        job = manager.submit({"source": source, "filename": "draft.py", "max_repairs": 0, "acceptance": SUM})
        manager.close()
        artifacts = self.root / "artifacts"
        before = {p: p.read_bytes() for p in artifacts.rglob("*") if p.is_file()}
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        snapshot = restored.snapshot(job["id"])
        self.assertEqual(snapshot["status"], "needs_attention")
        self.assertEqual(snapshot["behavior"][0]["status"], "blocked")
        guidance = snapshot["behavior"][0]["guidance"]
        self.assertEqual(guidance[0]["line"], 2)
        self.assertIn("append", guidance[0]["message"])
        self.assertNotIn("guidance", snapshot["inspection"]["versions"][0]["behavior"])
        with self.assertRaises(ApiError):
            restored.download(job["id"])
        self.assertEqual(before, {p: p.read_bytes() for p in artifacts.rglob("*") if p.is_file()})

    def test_acceptance_object_error_explains_required_json_text(self):
        with self.assertRaisesRegex(ValueError, "JSON 文本"):
            Suite.parse({"function": "total"})

    def test_examples_are_well_formed_and_included(self):
        for name in ("sum", "distinct", "unique", "brackets", "peak_first", "peak_last"):
            suite = Suite.parse((EXAMPLES / f"{name}.json").read_text("utf-8"))
            self.assertGreaterEqual(len(suite.to_dict()["cases"]), 6)

    def test_run_reports_aggregate_counts_and_explicit_detail_shows_observations(self):
        status, result = self.cli("demo", "--json", "--quiet", "--scenario", "repair_pass",
                                  "--with-analyst", "--acceptance", EXAMPLES / "sum.json",
                                  "--output-dir", self.root)
        self.assertEqual(status, 0)
        code, report = self.cli("inspect", result["run_dir"], "--json")
        self.assertEqual(code, 0)
        self.assertEqual(report["versions"][0]["behavior"]["passed"], 5)
        self.assertEqual(report["versions"][1]["behavior"]["passed"], 6)
        self.assertNotIn("expected", json.dumps(report))
        _, report = self.cli("inspect", result["run_dir"], "--json", "--show-cases")
        first = report["versions"][0]["behavior"]["cases"][0]
        self.assertEqual((first["expected"], first["actual_json"]), (0, "null"))

    def test_wrong_expected_prevents_success_and_malformed_file_creates_no_run(self):
        path = self.root / "cases.json"
        path.write_text(IMPOSSIBLE, "utf-8")
        args = ["demo", "--json", "--quiet", "--max-repairs", 0,
                "--acceptance", path, "--output-dir", self.root/"results"]
        status, result = self.cli(*args)
        self.assertEqual(status, 3)
        self.assertEqual(result["state"]["status"], "needs_attention")
        status, report = self.cli("inspect", result["run_dir"], "--json")
        self.assertNotIn("390004", json.dumps(report))
        self.assertNotIn("private_case", json.dumps(report))
        self.assertEqual(report["versions"][0]["behavior"]["reviewer_verdict"], "pass")
        for raw in [b"{}", b"\xff", b" " * 16385]:
            path.write_bytes(raw)
            status, result = self.cli(*args)
            self.assertEqual(status, 2)
            self.assertIn("error", result)
        self.assertEqual(len(list((self.root/"results").iterdir())), 1)

    def test_web_restart_and_evidence_tampering(self):
        manager = JobManager(root=self.root)
        identifier = manager.submit({"mode": "mock", "with_analyst": True, "scenario": "repair_pass",
                                     "acceptance": SUM})["id"]
        manager.close()
        manager = JobManager(root=self.root)
        self.addCleanup(manager.close)
        snapshot = manager.snapshot(identifier)
        self.assertEqual(snapshot["status"], "succeeded", snapshot.get("error"))
        checks = snapshot["behavior"]
        self.assertEqual([item["status"] for item in checks], ["failed", "passed"])
        self.assertEqual(checks[0]["cases"][0]["reason"], "mismatch")
        self.assertEqual(checks[1]["cases"][0]["actual_json"], "0")
        self.assertNotIn("expected", json.dumps(snapshot["inspection"]))
        self.assertEqual(manager.download(identifier), GOOD_CODE.encode())
        run = next((self.root / "artifacts" / identifier).iterdir())
        evidence = run / "checks/v2.json"
        evidence.write_bytes(evidence.read_bytes().replace(b"matched", b"alias"))
        with self.assertRaises(ApiError):
            manager.download(identifier)

    def test_web_does_not_authorize_an_incorrect_review_or_assume_a_success(self):
        for suite, expected in [(IMPOSSIBLE, "needs_attention"), (None, "succeeded")]:
            manager = JobManager(root=self.root)
            fields = {"acceptance": suite} if suite else {}
            identifier = manager.submit({"mode": "mock", "max_repairs": 0, **fields})["id"]
            manager.close()
            snapshot = manager.snapshot(identifier)
            self.assertEqual(snapshot["status"], expected)
            if suite:
                self.assertEqual(snapshot["behavior"][0]["reviewer_verdict"], "pass")
                self.assertEqual(snapshot["behavior"][0]["status"], "failed")
                with self.assertRaises(ApiError):
                    manager.download(identifier)
            else:
                self.assertEqual(snapshot["behavior"], [])

    def test_escaped_credentials_and_invalid_web_requests_rejected_before_enqueue(self):
        manager = JobManager(root=self.root, settings=Settings(api_key="private_case"))
        self.addCleanup(manager.close)
        for raw in [False, {}, "", "[]", IMPOSSIBLE, IMPOSSIBLE.replace("private", r"\u0070rivate")]:
            with self.assertRaises(ApiError):
                manager.submit({"mode": "mock", "acceptance": raw})
        self.assertFalse(manager.runs()["runs"])
