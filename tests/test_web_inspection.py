"""The browser can only download the final source of a verified, accepted run."""

import json
from pathlib import Path
import tempfile
import unittest

from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.web.manager import ApiError, JobManager


class WebInspectionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def done(self, body=None):
        manager = JobManager(root=self.root, provider_factory=lambda: MockProvider("repair_pass"))
        identifier = manager.submit(body or {"mode": "mock", "scenario": "repair_pass"})["id"]
        manager.close()
        folder = next((self.root / "artifacts" / identifier).iterdir())
        return manager, identifier, folder

    def test_completed_projection_matches_journal_and_explains_the_fix(self):
        manager, identifier, _ = self.done()
        snapshot = manager.snapshot(identifier)
        self.assertEqual(snapshot["status"], "succeeded")
        self.assertEqual(snapshot["inspection"]["message_count"], len(snapshot["messages"]))
        self.assertEqual(snapshot["messages"][0], {
            "sender": "user", "receiver": "coder", "kind": "task", "payload_ref": "task.json",
        })
        self.assertEqual(snapshot["fixes"][0]["version"], 2)
        self.assertEqual(set(snapshot["fixes"][0]["changes"]), {"EMPTY_SUM"})
        self.assertNotIn("source", json.dumps(snapshot["inspection"]))
        self.assertEqual(manager.download(identifier), GOOD_CODE.encode("utf-8"))

    def test_changed_journal_or_fix_removes_download_and_fails_closed(self):
        for relative in ["messages.jsonl", "events.jsonl", "fixes/fix_v2.json"]:
            with self.subTest(relative=relative):
                manager, identifier, folder = self.done()
                (folder / relative).write_bytes(b"{}\n")
                value = manager.snapshot(identifier)
                self.assertEqual(value["status"], "failed")
                self.assertFalse(value["versions"])
                self.assertIsNone(value["inspection"])
                with self.assertRaises(ApiError):
                    manager.download(identifier)

    def test_restarted_job_must_correspond_to_the_stored_upload(self):
        _, identifier, _ = self.done({"mode": "http", "filename": "demo.py", "source": "print(1)"})
        path = self.root / "ui_metadata" / (identifier + ".json")
        meta = json.loads(path.read_text(encoding="utf-8"))
        meta["uploaded_source"] = "print(2)"
        path.write_text(json.dumps(meta), encoding="utf-8")
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        self.assertEqual(restored.snapshot(identifier)["status"], "failed")
        with self.assertRaises(ApiError):
            restored.download(identifier)

    def test_unavailable_review_does_not_inherit_the_rejected_one(self):
        manager, identifier, _ = self.done({"mode": "mock", "scenario": "call_failure"})
        snapshot = manager.snapshot(identifier)
        self.assertEqual(snapshot["status"], "failed")
        self.assertIsNone(snapshot["review"])
        self.assertEqual(snapshot["inspection"]["current_node"], "coder")
        self.assertNotIn("Injected offline", json.dumps(snapshot))
        with self.assertRaises(ApiError):
            manager.download(identifier)

    def test_persistent_rejection_does_not_claim_success_in_change_notes(self):
        manager, identifier, _ = self.done({"mode": "mock", "scenario": "always_reject", "max_repairs": 2})
        self.assertEqual(manager.runs()["runs"][0]["scenario"], "always_reject")
        snapshot = manager.snapshot(identifier)
        self.assertEqual(snapshot["status"], "needs_attention")
        self.assertEqual(len(snapshot["fixes"]), 2)
        for repair in snapshot["fixes"]:
            self.assertIn("保留原始缺陷", repair["changes"]["EMPTY_SUM"])
        self.assertEqual(snapshot["versions"][0]["source"], snapshot["versions"][-1]["source"])
