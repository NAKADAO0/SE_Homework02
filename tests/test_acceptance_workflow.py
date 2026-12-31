"""A positive model review alone cannot satisfy an independent behavior check."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from se02.acceptance import Suite
from se02.domain import CodeArtifact, Task, ValidationError
from se02.domain.graph import template
from se02.inspection import inspect_run
from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="arithmetic", description="实现 total(values)，空列表返回 0。")
TESTS = Suite.parse("""{
    "function": "total",
    "cases": [
        {"id":"private_zero", "args":[[]], "expected":0},
        {"id":"private_negative", "args":[[-93071,1]], "expected":-93070}
    ]
}""")


class MistakenReviewer:
    def __init__(self, scenario="repair_pass"):
        self.calls = []
        self.provider = MockProvider(scenario)

    def complete(self, request):
        self.calls.append(request)
        if request.role == "reviewer":
            request = replace(request, code=replace(request.code, source=GOOD_CODE))
        return self.provider.complete(request)


class AcceptanceWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.model = MistakenReviewer()

    def run_graph(self, limit=1, **options):
        config = WorkflowConfig.from_graph(template(limit=limit, **options))
        result = Workflow(self.model, root=self.root).run(TASK, config, acceptance=TESTS)
        self.path = Path(result.run_dir)
        return inspect_run(self.path)

    def test_conflicting_model_pass_is_preserved_and_local_failure_triggers_repair(self):
        for rule in ("always", "major", "unmet"):
            with self.subTest(rule=rule):
                self.model = MistakenReviewer()
                record = self.run_graph(rule=rule)
                self.assertEqual(record.state.status, "succeeded", record.state.error)
                self.assertEqual(record.state.repair_count, 1)
                self.assertEqual(record.suite, TESTS)
                self.assertEqual([x.reviewer.verdict for x in record.evidence], ["pass", "pass"])
                self.assertEqual([x.verdict for x in record.reviews], ["fail", "pass"])
                self.assertEqual([x.status for x in record.evidence], ["failed", "passed"])
                self.assertEqual(record.evidence[0].results[0].actual_json, "null")
                self.assertEqual(record.evidence[1].results[0].actual_json, "0")
                self.assertNotEqual(record.evidence[0].source_sha256, record.evidence[1].source_sha256)
                self.assertEqual([a.role for a in self.model.calls],
                                 ["analyst", "coder", "reviewer", "fixer", "reviewer"])
                self.assertIn("BEHAVIOR", self.model.calls[3].review.issues[0].issue_id)
                self.assertNotIn("93071", repr(self.model.calls))
                self.assertNotIn("private_zero", repr(self.model.calls))
                self.assertNotIn("93071", (self.path/"run.json").read_text("utf-8"))

    def test_coder_and_fixer_get_syntax_limits_but_no_case_data(self):
        self.run_graph()
        for request in self.model.calls:
            with self.subTest(role=request.role):
                self.assertEqual("Bounded Python" in request.system_prompt, request.role in ("coder", "fixer"))
                self.assertNotIn("93071", repr(request))
                self.assertNotIn("private_negative", repr(request))
        plain = MistakenReviewer()
        Workflow(plain, root=self.root).run(TASK)
        self.assertNotIn("Bounded Python", repr(plain.calls))

    def test_no_budget_means_attention_even_when_all_model_cases_are_met(self):
        record = self.run_graph(limit=0)
        self.assertEqual(record.state.status, "needs_attention")
        self.assertTrue(all(case.status == "met" for case in record.reviews[0].assessments))

    def test_unsupported_submission_cannot_be_approved_and_has_no_side_effects(self):
        target = self.root / "must_not_exist"
        code = CodeArtifact(artifact_id="v1", version=1, explanation="upload",
                            source=f"def total(values):\n open({str(target)!r},'w')\n return sum(values)")
        result = Workflow(self.model, root=self.root).run(TASK, WorkflowConfig(max_repairs=0),
                                                        initial_code=code, acceptance=TESTS)
        record = inspect_run(result.run_dir)
        self.assertEqual(record.state.status, "needs_attention")
        self.assertEqual(record.evidence[0].status, "blocked")
        self.assertFalse(target.exists())

    def test_positive_local_result_never_cancels_an_independent_review_issue(self):
        upload = CodeArtifact(artifact_id="good", version=1, source=GOOD_CODE, explanation="upload")
        result = Workflow(MockProvider("always_reject"), root=self.root).run(
            TASK, WorkflowConfig(max_repairs=0), initial_code=upload, acceptance=TESTS)
        record = inspect_run(result.run_dir)
        self.assertEqual(record.evidence[0].status, "passed")
        self.assertEqual(record.reviews[0].verdict, "fail")
        self.assertEqual(record.state.status, "needs_attention")

    def test_no_suite_keeps_review_only_mode_and_legacy_shape(self):
        result = Workflow(self.model, root=self.root).run(TASK)
        record = inspect_run(result.run_dir)
        self.assertEqual(record.state.status, "succeeded")
        self.assertIsNone(record.suite)
        self.assertEqual(record.evidence, ())
        self.assertNotIn("suite_sha256", record.metadata.plan.to_dict())

    def test_archive_recomputes_actual_observations_and_rejects_replaced_inputs(self):
        self.run_graph()
        for name, old, new in (("acceptance.json", "93071", "93072"),
                               ("checks/v1.json", "null", "-1"),
                               ("checks/v2.json", "passed", "failed"),
                               ("checks/v2.json", "matched", "mutation")):
            path = self.path / name
            original = path.read_bytes()
            self.assertIn(old.encode(), original)
            path.write_bytes(original.replace(old.encode(), new.encode()))
            with self.subTest(file=name), self.assertRaises(ValidationError):
                inspect_run(self.path)
            path.write_bytes(original)
        (self.path/"checks/v1.json").unlink()
        with self.assertRaises(ValidationError):
            inspect_run(self.path)

    def test_restart_reuses_the_original_reviewer_and_never_duplicates_a_local_failure(self):
        self.model = MistakenReviewer("repair_failure")
        before = self.run_graph()
        self.assertEqual(before.state.status, "failed")
        model = MistakenReviewer()
        resumed = Workflow(model, root=self.root).resume(self.path)
        after = inspect_run(resumed.run_dir)
        self.assertEqual(after.state.status, "succeeded", after.state.error)
        self.assertEqual([a.role for a in model.calls], ["fixer", "reviewer"])
        self.assertEqual(after.reviews[0], before.reviews[0])
        self.assertEqual(after.evidence[0], before.evidence[0])
        self.assertEqual(after.suite, before.suite)
        obj = json.loads((self.path / "acceptance.json").read_text("utf-8"))
        obj["cases"][0]["expected"] = 9
        (self.path / "acceptance.json").write_text(json.dumps(obj), "utf-8")
        with self.assertRaises(ValidationError):
            Workflow(model, root=self.root).resume(self.path)
        self.assertEqual(len(model.calls), 2)

    def test_invalid_input_rejected_before_provider_or_storage(self):
        with self.assertRaises(ValidationError):
            Workflow(self.model, root=self.root).run(TASK, acceptance={})
        self.assertFalse(self.model.calls)
        self.assertFalse(list(self.root.iterdir()))
