"""The inspection command is offline and reports saved facts, including failures."""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from se02 import cli
from se02.domain import Task
from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.workflow import Workflow


class InspectCliTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def workflow(self, mode="repair_pass"):
        result = Workflow(MockProvider(mode), root=self.root).run(
            Task(task_id="private", description="private task details"))
        return Path(result.run_dir)

    def invoke(self, directory, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(cli, "load_config", side_effect=AssertionError("loaded provider config")), \
                patch.object(Workflow, "run", side_effect=AssertionError("reran workflow")), \
                patch.dict(os.environ, {"SE02_API_KEY": "unused-secret"}):
            code = cli.main(["inspect", str(directory), *extra])
        self.assertNotIn("unused-secret", out.getvalue() + err.getvalue())
        self.assertNotIn(str(directory), out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def test_summary_excludes_task_source_and_event_text(self):
        path = self.workflow()
        status, stdout, stderr = self.invoke(path, "--json")
        self.assertEqual((status, stderr), (0, ""))
        summary = json.loads(stdout)
        self.assertNotIn("private task details", stdout)
        self.assertNotIn("return sum(", stdout)
        self.assertNotIn("detail", stdout)
        self.assertEqual(summary["run_id"], path.name)
        self.assertEqual([v["verdict"] for v in summary["versions"]], ["fail", "pass"])
        self.assertEqual(summary["versions"][1]["addressed_ids"], ["EMPTY_SUM"])
        self.assertEqual(summary["versions"][1]["sha256"], hashlib.sha256(GOOD_CODE.encode()).hexdigest())
        self.assertEqual(summary["message_count"], 11)
        self.assertEqual(summary["provider_attempts"], 0)
        self.assertEqual([s["node"] for s in summary["steps"] if s["status"] == "completed"],
                         ["coder", "review_0", "repair_1", "review_1"])

    def test_a_valid_failed_run_is_still_inspectable(self):
        path = self.workflow("call_failure")
        status, stdout, stderr = self.invoke(path)
        self.assertEqual((status, stderr), (0, ""))
        self.assertIn("failed", stdout)
        self.assertIn("coder", stdout)
        self.assertNotIn("Injected offline", stdout)

    def test_corrupt_and_missing_directories_get_one_stable_error(self):
        path = self.workflow()
        (path / "state.json").write_bytes(b"not valid: do not echo")
        for folder in (path, self.root / "no run"):
            status, stdout, stderr = self.invoke(folder, "--json")
            self.assertEqual((status, stderr), (2, ""))
            self.assertEqual(set(json.loads(stdout)), {"error"})
            self.assertNotIn("do not echo", stdout)

    def test_text_identifies_the_behavior_change(self):
        status, stdout, stderr = self.invoke(self.workflow())
        self.assertEqual((status, stderr), (0, ""))
        self.assertIn("v1", stdout)
        self.assertIn("v2", stdout)
        self.assertIn("EMPTY_SUM", stdout)
        self.assertNotIn("private task details", stdout)

    def test_masking_precedes_serialization_and_preserves_numbers(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            cli._print_json({"count": 1, "values": ["a1", 1]}, lambda text: text.replace("1", "*"))
        self.assertEqual(json.loads(output.getvalue()), {"count": 1, "values": ["a*", 1]})
