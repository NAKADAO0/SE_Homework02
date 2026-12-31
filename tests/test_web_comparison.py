"""The offline budget comparison must never widen the live request policy."""

import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from se02.providers import MockProvider
from se02.web.manager import ApiError, JobManager


class WebComparisonTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.online = Mock(side_effect=AssertionError("must not request a real model"))
        self.manager = JobManager(root=self.root, provider_factory=self.online)
        self.addCleanup(self.manager.close)

    def test_isolated_archive_per_budget_group_survives_restart(self):
        group = self.manager.submit({"compare": True, "scenario": "repair_pass", "with_analyst": True})
        self.manager.close()
        self.online.assert_not_called()
        report = self.manager.comparison(group["comparison"])
        self.assertTrue(report["comparable"])
        self.assertEqual(report["minimum_passing_budget"], 1)
        self.assertEqual([x["messages"] for x in report["branches"]], [7, 16, 16])
        self.assertEqual({x["comparison"] for x in self.manager.runs()["runs"]}, {group["comparison"]})
        for row in report["branches"]:
            snapshot = self.manager.snapshot(row["id"])
            self.assertEqual(snapshot["comparison"], group["comparison"])
            self.assertEqual(snapshot["criteria"]["task_id"], group["comparison"])
            self.assertEqual(snapshot["max_repairs"], row["max_repairs"])
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        self.assertEqual(restored.comparison(group["comparison"]), report)
        with self.assertRaises(ApiError):
            restored.download(report["branches"][0]["id"])
        self.assertIn(b"return sum", restored.download(report["branches"][1]["id"]))

    def test_only_one_experiment_or_single_run_can_be_active(self):
        overlap, release = threading.Barrier(4, timeout=10), threading.Event()

        class HoldFirstCall(MockProvider):
            def complete(self, request):
                if request.role == "coder":
                    overlap.wait()
                    release.wait(10)
                return super().complete(request)

        with patch("se02.web.manager.MockProvider", HoldFirstCall):
            group = self.manager.submit({"compare": True})
            try:
                overlap.wait()
                report = self.manager.comparison(group["comparison"])
                self.assertEqual([r["status"] for r in report["branches"]], ["running"] * 3)
                for other in ({"mode": "mock"}, {"compare": True}):
                    with self.assertRaises(ApiError) as busy:
                        self.manager.submit(other)
                    self.assertEqual(busy.exception.status, 409)
            finally:
                release.set()
                self.manager.close()
        self.assertEqual(self.manager.comparison(group["comparison"])["minimum_passing_budget"], 1)

    def test_invalid_budget_experiments_cannot_accept_online_data(self):
        for body in ({"compare": False}, {"compare": 1}, {"compare": True, "mode": "http"},
                     {"compare": True, "max_repairs": 1}, {"compare": True, "with_analyst": 1},
                     {"compare": True, "task": "changed"}, {"compare": True, "scenario": "missing"},
                     {"compare": True, "source": "pass", "filename": "file.py"}):
            with self.subTest(body=body), self.assertRaises(ApiError) as error:
                self.manager.submit(body)
            self.assertEqual(error.exception.status, 400)
        self.assertFalse(self.manager.runs()["runs"])
        self.online.assert_not_called()

    def test_a_corrupt_branch_cannot_supply_a_recommendation_or_block_its_siblings(self):
        group = self.manager.submit({"compare": True})["comparison"]
        self.manager.close()
        rows = self.manager.comparison(group)["branches"]
        code = next((self.root / "artifacts" / rows[1]["id"]).glob("*/code/v1.py"))
        code.write_text("changed", encoding="utf-8")
        report = self.manager.comparison(group)
        self.assertFalse(report["comparable"])
        self.assertIsNone(report["minimum_passing_budget"])
        self.assertEqual(report["branches"][1]["status"], "failed")
        self.assertIn(b"return sum", self.manager.download(rows[2]["id"]))

    def test_resume_creates_an_independent_run_outside_the_original_comparison(self):
        group = self.manager.submit({"compare": True, "scenario": "repair_failure"})["comparison"]
        self.manager.close()
        initial = self.manager.comparison(group)
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        child = restored.submit({"resume": initial["branches"][1]["id"]})
        restored.close()
        self.assertEqual(restored.snapshot(child["id"])["status"], "succeeded")
        self.assertFalse(restored.snapshot(child["id"]).get("comparison"))
        self.assertEqual(restored.comparison(group), initial)

    def test_partial_metadata_write_cannot_launch_half_a_comparison(self):
        save = self.manager._save

        def fail_second(job):
            if job["max_repairs"] == 1:
                raise OSError("no space")
            save(job)

        with patch.object(self.manager, "_save", fail_second):
            with self.assertRaises(ApiError) as failure:
                self.manager.submit({"compare": True})
        self.assertEqual(failure.exception.status, 500)
        self.assertFalse(self.manager.runs()["runs"])
        self.assertFalse(list((self.root / "ui_metadata").iterdir()))
        self.assertFalse(list((self.root / "artifacts").iterdir()))

    def test_restoration_rejects_mixed_modes_and_untrusted_group_references(self):
        group = self.manager.submit({"compare": True})["comparison"]
        self.manager.close()
        items = sorted((self.root / "ui_metadata").glob("*.json"))
        for path, patch_data in zip(items, [{"comparison": "../x"}, {"mode": "http"}]):
            metadata = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps({**metadata, **patch_data}), encoding="utf-8")
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        with self.assertRaises(ApiError):
            restored.comparison(group)
        self.assertEqual(len(restored.runs()["runs"]), 1)
