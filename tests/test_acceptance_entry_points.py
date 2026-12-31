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
