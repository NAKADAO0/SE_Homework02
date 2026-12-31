"""Verify the progress gate with an unchanged, incorrectly positive model verdict."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from se02.acceptance import Suite
from se02.application import DEMO_TASK
from se02.domain import Task, ValidationError
from se02.domain.graph import template
from se02.inspection import inspect_run
from se02.providers import MockProvider
from se02.providers.mock import BAD_CODE, GOOD_CODE
from se02.workflow import Workflow, WorkflowConfig

SUITE = Suite.parse((Path(__file__).resolve().parents[1] / "examples/acceptance/sum.json").read_text("utf-8"))
ZERO = "def total(values):\n    return 0\n"
SHIFT = "def total(values):\n    return sum(values) if len(values) != 1 else None\n"
ERROR = "def total(values):\n    return sum(values) if values else 1 // 0\n"


class Versions:
    def __init__(self, sources):
        self.base = MockProvider("repair_pass")
        self.sources = sources
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if request.role == "reviewer":
            return self.base.complete(replace(request, code=replace(request.code, source=GOOD_CODE)))
        result = json.loads(self.base.complete(request))
        if request.role == "coder":
            result["source"] = self.sources[0]
        if request.role == "fixer":
            result["code_artifact"]["source"] = self.sources[request.code.version]
        return json.dumps(result, ensure_ascii=False)


class ProgressTests(unittest.TestCase):
    def simulate(self, *sources):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        graph = template(limit=2, analyst="after", rule="progress")
        self.model = Versions(sources)
        result = Workflow(self.model, root=root.name).run(
            Task(task_id="arithmetic", description=DEMO_TASK), WorkflowConfig.from_graph(graph), acceptance=SUITE)
        self.assertIsNone(result.state.error, result.state.error)
        self.path = Path(result.run_dir)
        archive = inspect_run(self.path)
        self.decisions = [x.decision.reason for x in archive.events if x.decision]
        return archive

    def test_decreasing_failures_use_the_remaining_slot_even_with_same_issue_id(self):
        record = self.simulate(ZERO, BAD_CODE, GOOD_CODE)
        self.assertEqual([x.passed for x in record.evidence], [2, 5, 6])
        self.assertEqual(self.decisions, ["matched", "improved", "passed"])
        self.assertEqual(record.state.status, "succeeded")
        self.assertEqual(record.reviews[0].issues[0].issue_id, record.reviews[1].issues[0].issue_id)
        self.assertNotIn("repeated", repr(self.model.requests))
        self.assertNotIn("negative", repr(self.model.requests))

    def test_equal_counts_compare_case_ids_and_failure_categories(self):
        for first, second, change in [(BAD_CODE, SHIFT, "changed"), (ERROR, BAD_CODE, "improved")]:
            with self.subTest(change=change):
                record = self.simulate(first, second, GOOD_CODE)
                self.assertEqual([x.passed for x in record.evidence], [5, 5, 6])
                self.assertEqual(self.decisions, ["matched", change, "passed"])

    def test_repeat_and_regression_stop_even_with_budget_left(self):
        for second, reason in [(BAD_CODE + "\n", "stalled"), (ZERO, "regressed"), (ERROR, "regressed")]:
            with self.subTest(reason=reason):
                record = self.simulate(BAD_CODE, second)
                self.assertEqual(record.state.status, "needs_attention")
                self.assertEqual(self.decisions, ["matched", reason])
                self.assertEqual(record.state.repair_count, 1)

    def test_inspection_recomputes_gate_from_evidence(self):
        self.simulate(ZERO, BAD_CODE, GOOD_CODE)
        from se02.domain.graph import MESSAGES
        events = self.path / "events.jsonl"
        rows = [json.loads(line) for line in events.read_text("utf-8").splitlines()]
        route = next(row for row in rows if (row.get("decision") or {}).get("reason") == "improved")
        route["decision"]["reason"] = "changed"
        route["detail"] = MESSAGES["changed"]
        events.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf-8")
        with self.assertRaises(ValidationError):
            inspect_run(self.path)
