"""Durable scheduling inputs for later inspection, without prompts or credentials."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from se02 import __version__
from se02.domain import CodeArtifact, StorageError, Task, ValidationError
from se02.domain.plan import RunMetadata, RunPlan
from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.storage import ArtifactStore
from se02.web.manager import ApiError, JobManager
from se02.workflow import Workflow, WorkflowConfig, check_python_syntax


TASK = Task(task_id="test", description="Student task text that must not appear in metadata.")


class RunMetadataTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_metadata_precedes_the_first_node_and_omits_private_configuration(self):
        seen = []

        def observe(event):
            if not seen:
                directory = self.root / event.run_id
                seen.append(json.loads((directory / "run.json").read_text(encoding="utf-8")))

        def project_specific_check(task, code):
            return None

        code = CodeArtifact(artifact_id="upload", version=1, source=GOOD_CODE,
                            explanation="user input")
        result = Workflow(MockProvider("direct_pass"), root=self.root, on_event=observe,
                          review_checks=[check_python_syntax, project_specific_check]).run(
                              TASK, WorkflowConfig(max_repairs=0), initial_code=code)
        self.assertEqual(result.state.status, "succeeded", result.state.error)
        self.assertIn("run.json", result.state.artifact_refs)
        self.assertEqual(seen, [{
            "run_id": result.state.run_id, "workflow_version": __version__,
            "plan": {"entry": "upload", "max_repairs": 0, "schema_version": 1,
                     "review_checks": ["python_syntax", "custom"]},
        }])

    def test_metadata_publish_failure_stops_before_agent_calls(self):
        provider = MockProvider()
        with patch.object(ArtifactStore, "save_run_metadata", side_effect=StorageError("write rejected")), \
                patch.object(provider, "complete") as invoke:
            result = Workflow(provider, root=self.root).run(TASK)
        invoke.assert_not_called()
        self.assertEqual(result.state.current_node, "setup")
        self.assertEqual(result.state.status, "failed")
        self.assertNotIn("run.json", result.state.artifact_refs)

    def test_server_rejects_mismatched_budget_even_after_restart(self):
        manager = JobManager(root=self.root)
        try:
            identifier = manager.submit({"mode": "mock", "max_repairs": 1})["id"]
            for _ in range(250):
                snapshot = manager.snapshot(identifier)
                if snapshot["status"] not in ("pending", "running"):
                    break
                time.sleep(.01)
            self.assertEqual(snapshot["status"], "succeeded")
            self.assertEqual(snapshot["plan"]["max_repairs"], 1)
        finally:
            manager.close()

        path = next(self.root.glob("artifacts/*/*/run.json"))
        data = json.loads(path.read_text(encoding="utf-8"))
        data["plan"]["max_repairs"] = 2
        path.write_text(json.dumps(data), encoding="utf-8")
        restored = JobManager(root=self.root)
        self.addCleanup(restored.close)
        self.assertEqual(restored.snapshot(identifier)["status"], "failed")
        with self.assertRaises(ApiError):
            restored.download(identifier)

    def test_metadata_belongs_to_its_run_and_is_write_once(self):
        store = ArtifactStore.create(self.root)
        plan = RunPlan(entry="task", max_repairs=1)
        foreign = RunMetadata(run_id="foreign", workflow_version=__version__, plan=plan)
        with self.assertRaises(ValidationError):
            store.save_run_metadata(foreign)
        local = RunMetadata(run_id=store.run_id, workflow_version=__version__, plan=plan)
        path = store.run_dir / store.save_run_metadata(local)
        with self.assertRaises(StorageError):
            store.save_run_metadata(local)
        self.assertEqual(RunMetadata.from_dict(json.loads(path.read_text(encoding="utf-8"))), local)

    def test_pre_metadata_web_history_still_opens(self):
        manager = JobManager(root=self.root)
        self.addCleanup(manager.close)
        identifier = manager.submit({"mode": "mock"})["id"]
        for _ in range(250):
            if manager.snapshot(identifier)["status"] not in ("pending", "running"):
                break
            time.sleep(.01)
        path = next(self.root.glob("artifacts/*/*/state.json"))
        contents = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(contents["status"], "succeeded")
        # Model a v0.4.0 fixture in this test's own temporary run directory.
        contents["artifact_refs"].remove("run.json")
        path.write_text(json.dumps(contents), encoding="utf-8")
        path.with_name("run.json").unlink()
        old = manager.snapshot(identifier)
        self.assertEqual(old["status"], "succeeded")
        self.assertIsNone(old["plan"])
        self.assertEqual(manager.download(identifier), GOOD_CODE.encode("utf-8"))
