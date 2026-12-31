"""Restart from verified outputs only. A retry owns a new journal and repair budget state."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from se02.cli import main
from se02.domain import CodeArtifact, Task, ValidationError
from se02.inspection import inspect_run
from se02.inspection.summary import summarize
from se02.providers import MockProvider
from se02.providers.mock import BAD_CODE
from se02.web.manager import ApiError, JobManager
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="sum", description="实现 total(values)，空列表返回 0。")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.provider = Mock(wraps=MockProvider("repair_pass"))

    def fail_repair(self, *, uploaded=False):
        result = Workflow(MockProvider("repair_failure"), root=self.root).run(
            TASK, WorkflowConfig(max_repairs=1, with_analyst=True),
            initial_code=CodeArtifact(artifact_id="upload", version=1, source=BAD_CODE,
                                      explanation="Original") if uploaded else None,
        )
        self.assertEqual(result.state.status, "failed")
        self.assertEqual(result.state.current_node, "repair_1")
        return Path(result.run_dir)

    def test_resume_reuses_only_verified_prefix_and_preserves_prior_bytes(self):
        folder = self.fail_repair()
        original = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        retry = Workflow(self.provider, root=self.root).resume(folder)
        self.assertEqual(retry.state.status, "succeeded", retry.state.error)
        self.assertNotEqual(Path(retry.run_dir), folder)
        self.assertEqual(retry.state.repair_count, 1)
        self.assertEqual([c.args[0].role for c in self.provider.complete.call_args_list], ["fixer", "reviewer"])
        archive = inspect_run(retry.run_dir)
        summary = summarize(archive)
        self.assertEqual(summary["resumed_from"], folder.name)
        self.assertEqual(summary["reused_nodes"], ["analyst", "coder", "review_0"])
        self.assertEqual(archive.metadata.plan.max_repairs, 1)
        self.assertEqual(original, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})
        with self.assertRaises(ValidationError):
            Workflow(self.provider, root=self.root).resume(retry.run_dir)

    def test_interrupted_upload_is_not_a_terminal_run_but_can_resume(self):
        folder = self.fail_repair(uploaded=True)
        self.simulate_interruption(folder)
        with self.assertRaises(ValidationError):
            inspect_run(folder)
        resumed = Workflow(self.provider, root=self.root).resume(folder)
        archive = inspect_run(resumed.run_dir)
        self.assertEqual(archive.versions[0].source, BAD_CODE)
        self.assertEqual(archive.state.status, "succeeded")
        self.assertEqual([c.args[0].role for c in self.provider.complete.call_args_list], ["fixer", "reviewer"])

    @staticmethod
    def simulate_interruption(folder):
        # Reconstruct the persisted boundary immediately before the failed model call returned.
        file = folder / "state.json"
        state = json.loads(file.read_text("utf-8"))
        state.update(status="running", error=None, ended_at=None)
        file.write_text(json.dumps(state), encoding="utf-8")
        events = folder / "events.jsonl"
        events.write_text("\n".join(events.read_text("utf-8").splitlines()[:-1]) + "\n", encoding="utf-8")

    def test_corruption_stops_before_a_new_run_or_any_provider_call(self):
        folder = self.fail_repair()
        (folder / "code/v1.py").write_text("print('different')", encoding="utf-8")
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        with self.assertRaises(ValidationError):
            Workflow(self.provider, root=self.root).resume(folder)
        self.provider.complete.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [folder])
        self.assertEqual(before, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})

    def test_retry_explicitly_selects_transport_and_revalidates_task_for_new_credential(self):
        folder = self.fail_repair()
        with self.assertRaises(ValidationError):
            Workflow(self.provider, root=self.root).resume(folder, credential="total")
        self.provider.complete.assert_not_called()
        response = StringIO()
        with redirect_stdout(response):
            status = main(["resume", str(folder), "--provider", "mock", "--output-dir", str(self.root),
                           "--json", "--quiet"])
        self.assertEqual(status, 0)
        data = json.loads(response.getvalue())
        self.assertEqual(data["state"]["status"], "succeeded")

    def test_interrupted_web_job_requires_a_consistent_snapshot_and_user_action(self):
        manager = JobManager(root=self.root)
        first = manager.submit({"mode": "mock", "with_analyst": True, "scenario": "repair_failure"})["id"]
        manager.close()
        folder = next((self.root / "artifacts" / first).iterdir())
        self.simulate_interruption(folder)
        file = self.root / "ui_metadata" / (first + ".json")
        meta = json.loads(file.read_text("utf-8"))
        meta.update(status="running", error=None, result=None)
        file.write_text(json.dumps(meta), encoding="utf-8")
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        self.assertEqual(len(restored.runs()["runs"]), 1)
        self.assertTrue(restored.snapshot(first)["can_resume"])
        second = restored.submit({"resume": first})["id"]
        restored.close()
        self.assertEqual(restored.snapshot(second)["status"], "succeeded")

    def test_web_retry_is_explicit_and_never_uses_changed_artifacts(self):
        manager = JobManager(root=self.root)
        identifier = manager.submit({"mode": "mock", "with_analyst": True, "scenario": "repair_failure"})["id"]
        manager.close()
        self.assertEqual(manager.snapshot(identifier)["status"], "failed")
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        self.assertTrue(restored.snapshot(identifier)["can_resume"])
        with self.assertRaises(ApiError):
            restored.submit({"resume": identifier, "task": "change requirements"})
        retry = restored.submit({"resume": identifier})["id"]
        restored.close()
        result = restored.snapshot(retry)
        self.assertEqual(result["status"], "succeeded", result["error"])
        self.assertEqual(result["inspection"]["reused_nodes"], ["analyst", "coder", "review_0"])
        self.assertFalse(result["can_resume"])
        self.assertEqual(restored.snapshot(identifier)["status"], "failed")
        newer = JobManager(root=self.root)
        self.addCleanup(newer.close)
        self.assertEqual(newer.snapshot(retry)["status"], "succeeded")
        path = next(self.root.glob(f"artifacts/{identifier}/*/code/v1.py"))
        path.write_text("changed", encoding="utf-8")
        with self.assertRaises(ApiError):
            newer.submit({"resume": identifier})
        self.assertFalse(newer.snapshot(identifier)["can_resume"])
