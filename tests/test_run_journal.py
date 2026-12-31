"""Check what an observer can really read when a node reports completion."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from se02.domain import CodeArtifact, RunState, StorageError, Task, ValidationError
from se02.providers import MockProvider
from se02.storage import ArtifactStore
from se02.workflow import RunPlan, Workflow
from se02.workflow.journal import RunJournal


TASK = Task(task_id="total", description="Implement total(values). Return zero for empty input.")


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_completion_points_to_durable_artifacts_and_messages(self):
        snapshots = {}

        def observe(event):
            if event.phase != "node" or event.status != "completed":
                return
            directory = self.root / event.run_id
            state = RunState.from_dict(json.loads((directory / "state.json").read_text(encoding="utf-8")))
            snapshots[event.node] = (state, records(directory / "messages.jsonl"))

        result = Workflow(MockProvider("repair_pass"), root=self.root, on_event=observe).run(TASK)
        self.assertEqual(result.state.status, "succeeded", result.state.error)
        expected = {
            "coder": ("code/v1.py", 1),
            "review_0": ("reviews/review_0.json", 4),
            "repair_1": ("fixes/fix_v2.json", 8),
            "review_1": ("reviews/review_1.json", 11),
        }
        self.assertEqual(list(snapshots), list(expected))
        for node, (ref, count) in expected.items():
            state, messages = snapshots[node]
            self.assertEqual(state.current_node, node)
            self.assertIn(ref, state.artifact_refs)
            self.assertEqual(len(state.message_refs), count)
            self.assertEqual(len(messages), count)
            self.assertEqual([f"messages/{m['message_id']}.json" for m in messages],
                             list(state.message_refs))
            self.assertTrue(all(m["payload_ref"] in state.artifact_refs for m in messages))

    def test_upload_is_visible_to_observers_before_review(self):
        source = CodeArtifact(artifact_id="upload", version=1, source="def total(xs): return sum(xs)",
                              explanation="input")
        observed = []

        def observe(event):
            if event.node == "upload" and event.status == "completed":
                path = self.root / event.run_id / "state.json"
                observed.extend(json.loads(path.read_text(encoding="utf-8"))["artifact_refs"])

        result = Workflow(MockProvider("direct_pass"), root=self.root, on_event=observe).run(
            TASK, initial_code=source)
        self.assertEqual(result.state.status, "succeeded")
        self.assertIn("code/v1.py", observed)
        self.assertIn("code/v1.json", observed)
        self.assertNotIn("reviews/review_0.json", observed)

    def test_snapshot_failure_cannot_publish_premature_completion(self):
        save = ArtifactStore.save_state

        def fail_coder_snapshot(store, state):
            if state.status == "running" and "code/v1.py" in state.artifact_refs:
                raise StorageError("unavailable snapshot")
            return save(store, state)

        with patch.object(ArtifactStore, "save_state", new=fail_coder_snapshot):
            result = Workflow(MockProvider(), root=self.root).run(TASK)
        events = records(Path(result.run_dir) / "events.jsonl")
        self.assertEqual(result.state.status, "failed")
        self.assertEqual(result.state.current_node, "coder")
        self.assertEqual([e["status"] for e in events], ["running", "failed"])
        self.assertIn("code/v1.py", result.state.artifact_refs)

    def test_failed_review_delivery_stops_before_success_event(self):
        send = ArtifactStore.append_message

        def fail_delivery(store, message):
            if message.kind == "review" and message.receiver == "workflow":
                raise StorageError("cannot deliver report")
            return send(store, message)

        with patch.object(ArtifactStore, "append_message", new=fail_delivery):
            result = Workflow(MockProvider("repair_pass"), root=self.root).run(TASK)
        self.assertEqual(result.state.current_node, "review_0")
        self.assertEqual(result.state.status, "failed")
        events = records(Path(result.run_dir) / "events.jsonl")
        self.assertEqual([e["node"] for e in events if e["status"] == "completed"], ["coder"])
        self.assertEqual(result.state.repair_count, 0)
        self.assertEqual(result.final_review_ref, "reviews/review_0.json")
        self.assertFalse((Path(result.run_dir) / "code/v2.py").exists())

    def test_existing_unregistered_file_cannot_become_a_message(self):
        journal = RunJournal(ArtifactStore.create(self.root))
        journal.prepare(TASK, RunPlan(entry="task", max_repairs=1))
        (journal.store.run_dir / "stray.txt").write_text("stray file", encoding="utf-8")
        with self.assertRaises(ValidationError):
            journal.send("workflow", "reviewer", "code", "stray.txt")
        self.assertFalse((journal.store.run_dir / "messages.jsonl").exists())

    def test_reusing_workflow_concurrently_does_not_mix_any_journals(self):
        workflow = Workflow(MockProvider("repair_pass"), root=self.root)
        tasks = [Task(task_id=f"run{i}", description=f"Task number {i}") for i in range(3)]
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(workflow.run, tasks))
        self.assertEqual(len({r.state.run_id for r in results}), len(tasks))
        for task, result in zip(tasks, results):
            self.assertEqual(result.state.status, "succeeded", result.state.error)
            directory = Path(result.run_dir)
            self.assertEqual(json.loads((directory / "task.json").read_text(encoding="utf-8")), task.to_dict())
            for log in ("messages.jsonl", "events.jsonl"):
                self.assertEqual({row["run_id"] for row in records(directory / log)}, {result.state.run_id})
