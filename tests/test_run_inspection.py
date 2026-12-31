"""Inspect persisted runs after the original workflow object has been discarded."""

import json
from pathlib import Path
import tempfile
import unittest

from se02 import __version__
from se02.domain import CodeArtifact, Task, ValidationError
from se02.inspection import inspect_run
from se02.providers import MockProvider
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="arithmetic", description="A private task to sum a sequence.")


class RunFixture(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def workflow(self, scenario="repair_pass", budget=2, source=None):
        initial = None
        if source is not None:
            initial = CodeArtifact(artifact_id="submission", source=source, version=1, explanation="upload")
        run = Workflow(MockProvider(scenario), root=self.root).run(
            TASK, WorkflowConfig(max_repairs=budget), initial_code=initial)
        return Path(run.run_dir)

    @staticmethod
    def change(path, **fields):
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(fields)
        path.write_text(json.dumps(data), encoding="utf-8")

    def rewrite_log(self, directory, name, mutate):
        path = directory / name
        entries = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        mutate(entries)
        path.write_text("".join(json.dumps(obj) + "\n" for obj in entries), encoding="utf-8")


class InspectionTests(RunFixture):
    def test_terminal_scenarios_are_read_without_modification(self):
        for scenario, budget, status, count in [
            ("direct_pass", 2, "succeeded", 1), ("repair_pass", 1, "succeeded", 2),
            ("always_reject", 0, "needs_attention", 1), ("always_reject", 2, "needs_attention", 3),
            ("call_failure", 2, "failed", 0),
        ]:
            with self.subTest(scenario=scenario, budget=budget):
                path = self.workflow(scenario, budget)
                values = {p: p.read_bytes() for p in path.rglob("*") if p.is_file()}
                record = inspect_run(path)
                self.assertEqual(record.state.run_id, path.name)
                self.assertEqual(record.metadata.workflow_version, __version__)
                self.assertEqual(record.state.status, status)
                self.assertEqual(record.metadata.plan.max_repairs, budget)
                self.assertEqual(len(record.versions), count)
                self.assertEqual(len(record.reviews), count)
                self.assertEqual(len(record.fixes), max(0, count - 1))
                self.assertEqual({p: p.read_bytes() for p in path.rglob("*") if p.is_file()}, values)

    def test_inspection_neither_executes_nor_normalizes_uploaded_source(self):
        marker = self.root / "ran.txt"
        code = f"\ufefffrom pathlib import Path\r\nPath({str(marker)!r}).touch()\r\n"
        data = inspect_run(self.workflow(source=code))
        self.assertEqual(data.metadata.plan.entry, "upload")
        self.assertEqual(data.versions[0].source, code)
        self.assertFalse(marker.exists())
        self.assertEqual(data.reviews[-1].verdict, "pass")
        self.assertEqual(data.fixes[0].code_artifact, data.versions[1])

    def test_missing_or_changed_artifacts_are_rejected(self):
        changes = [
            ("code/v1.py", None), ("code/v2.json", {"source": "a different source"}),
            ("reviews/review_1.json", {"artifact_version": 1}),
            ("fixes/fix_v2.json", {"changes": {}}),
            ("fixes/fix_v2.json", None), ("run.json", None),
            ("run.json", {"run_id": "foreign"}), ("state.json", {"run_id": "other"}),
            ("state.json", {"repair_count": 0}), ("state.json", {"artifact_refs": ["task.json"]}),
            ("state.json", {"status": "needs_attention"}),
            ("state.json", {"message_refs": []}),
        ]
        for relative, edit in changes:
            with self.subTest(relative=relative, edit=edit):
                folder = self.workflow()
                path = folder / relative
                if edit is None:
                    path.unlink()
                else:
                    self.change(path, **edit)
                with self.assertRaises(ValidationError):
                    inspect_run(folder)

    def test_unpublished_versions_do_not_enter_a_download(self):
        path = self.workflow("direct_pass")
        (path / "code/v2.py").write_text("extra", encoding="utf-8")
        with self.assertRaises(ValidationError):
            inspect_run(path)

    def test_a_legacy_run_has_no_invented_workflow_version_or_budget(self):
        folder = self.workflow()
        path = folder / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        state["artifact_refs"].remove("run.json")
        self.change(path, **state)
        with self.assertRaises(ValidationError):
            inspect_run(folder)
        (folder / "run.json").unlink()
        record = inspect_run(folder)
        self.assertIsNone(record.metadata)
        self.assertEqual(record.reviews[-1].verdict, "pass")

    def test_a_single_changed_message_cannot_be_hidden_by_the_index(self):
        path = self.workflow()
        self.rewrite_log(path, "messages.jsonl", lambda rows: rows[0].update(receiver="reviewer"))
        with self.assertRaises(ValidationError):
            inspect_run(path)

    def test_events_from_another_run_cannot_be_replayed(self):
        path = self.workflow()
        self.rewrite_log(path, "events.jsonl", lambda rows: rows[-1].update(run_id="foreign"))
        with self.assertRaises(ValidationError):
            inspect_run(path)

    def test_fix_cannot_substitute_a_different_copy_of_the_same_version(self):
        path = self.workflow() / "fixes/fix_v2.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["code_artifact"]["source"] = "print(2)"
        self.change(path, **value)
        with self.assertRaises(ValidationError):
            inspect_run(path.parent.parent)

    def test_edited_message_file_is_checked_as_a_domain_object(self):
        path = self.workflow()
        ref = next((path / "messages").glob("*.json"))
        self.change(ref, schema_version=True)
        with self.assertRaises(ValidationError):
            inspect_run(path)


class TimelineTests(RunFixture):
    def test_out_of_order_missing_or_invented_steps_fail_closed(self):
        for mutation in [
            lambda e: e.reverse(),
            lambda e: e.pop(2),
            lambda e: e.pop(),
            lambda e: e[3].update(artifact_version=2),
            lambda e: e[0].update(node="upload"),
            lambda e: e[1].update(phase="provider"),
            lambda e: e.append(e[-1]),
        ]:
            with self.subTest(mutation=mutation):
                path = self.workflow()
                self.rewrite_log(path, "events.jsonl", mutation)
                with self.assertRaises(ValidationError):
                    inspect_run(path)

    def test_provider_retries_stay_inside_a_single_node(self):
        def attempts(events):
            additions = [
                dict(events[0], phase="provider", attempt=number, status=status)
                for number, status in [(1, "running"), (1, "failed"), (2, "running"), (2, "completed")]
            ]
            events[1:1] = additions

        path = self.workflow("direct_pass", budget=0)
        self.rewrite_log(path, "events.jsonl", attempts)
        self.assertEqual(inspect_run(path).state.repair_count, 0)
        self.rewrite_log(path, "events.jsonl", lambda e: e[2].update(attempt=2))
        with self.assertRaises(ValidationError):
            inspect_run(path)

    def test_message_route_is_checked_even_if_both_copies_agree(self):
        path = self.workflow()
        ref = json.loads((path / "state.json").read_text(encoding="utf-8"))["message_refs"][0]
        self.change(path / ref, receiver="fixer")
        self.rewrite_log(path, "messages.jsonl", lambda e: e[0].update(receiver="fixer"))
        with self.assertRaises(ValidationError):
            inspect_run(path)

    def test_failed_review_of_an_upload_has_no_stale_verdict(self):
        record = inspect_run(self.workflow("call_failure", source="print(1)"))
        self.assertEqual(record.state.current_node, "review_0")
        self.assertFalse(record.reviews)
        self.assertEqual(len(record.versions), 1)

    def test_failed_repair_publishes_no_new_version(self):
        from se02.domain import ProviderError

        class RejectRepair(MockProvider):
            def complete(self, request):
                if request.role == "fixer":
                    raise ProviderError("offline fixture")
                return super().complete(request)

        result = Workflow(RejectRepair("repair_pass"), root=self.root).run(TASK)
        record = inspect_run(result.run_dir)
        self.assertEqual(record.state.current_node, "repair_1")
        self.assertEqual(record.state.repair_count, 1)
        self.assertEqual(len(record.versions), 1)
        self.assertEqual(record.reviews[-1].verdict, "fail")
