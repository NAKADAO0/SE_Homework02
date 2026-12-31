"""Verify the opt-in rule from the actual CLI and its on-disk reports."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from se02.cli import main


class CheckSyntaxCliTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.task = self.root / "task.txt"
        self.source = self.root / "total.py"
        self.task.write_text("Sum a list, including empty input.", encoding="utf-8")
        self.source.write_bytes(b"def total(values)\r\n    return sum(values)\r\n")

    def run_review(self, *flags, repairs=0):
        out, err = StringIO(), StringIO()
        args = [
            "run", "--task", str(self.task), "--source", str(self.source),
            "--provider", "mock", "--output-dir", str(self.root / "results"),
            "--max-repairs", str(repairs), "--json", "--quiet", *flags,
        ]
        with patch.dict("os.environ", {}, clear=True), redirect_stdout(out), redirect_stderr(err):
            status = main(args)
        self.assertEqual(err.getvalue(), "")
        result = json.loads(out.getvalue())
        run = Path(result["run_dir"])
        self.assertEqual((run / "code/v1.py").read_bytes(), self.source.read_bytes())
        report = json.loads((run / "reviews/review_0.json").read_text(encoding="utf-8"))
        return status, result, report

    def test_syntax_check_is_optional_and_respects_budget(self):
        _, _, original = self.run_review()
        self.assertEqual(original["issues"][0]["issue_id"], "EMPTY_SUM")
        status, result, report = self.run_review("--check-syntax")
        self.assertEqual(status, 3)
        self.assertEqual(result["state"]["status"], "needs_attention")
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(report["issues"][0]["issue_id"], "PYTHON_SYNTAX")
        self.assertEqual(result["final_code_ref"], "code/v1.py")

    def test_repairs_then_rechecks_and_publishes_v2(self):
        status, result, report = self.run_review("--check-syntax", repairs=1)
        self.assertEqual(status, 0)
        self.assertEqual(report["verdict"], "fail")
        self.assertEqual(result["state"]["repair_count"], 1)
        self.assertEqual(result["final_code_ref"], "code/v2.py")
        final = Path(result["run_dir"]) / result["final_review_ref"]
        self.assertEqual(json.loads(final.read_text(encoding="utf-8"))["verdict"], "pass")
