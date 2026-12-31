"""Runtime dispatch, durable decisions and recovery for designed workflows."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from se02.domain import CodeArtifact, Task, ValidationError
from se02.domain.graph import template
from se02.inspection import inspect_run
from se02.inspection.summary import summarize
from se02.providers import MockProvider
from se02.providers.mock import BAD_CODE
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="arithmetic", description="实现 total(values)，返回整数之和。")
CHANGE = "空列表必须返回 0。"


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def flow(self, scenario="repair_pass", decide=None):
        self.provider = Mock(wraps=MockProvider(scenario))
        return Workflow(self.provider, root=self.root, decide=decide)

    def simulate(self, scenario="repair_pass", *, change=None, decide=None, source=None, **options):
        config = WorkflowConfig.from_graph(template(**options))
        result = self.flow(scenario, decide).run(TASK, config, initial_code=source, change_request=change)
        self.directory = Path(result.run_dir)
        self.requests = [item.args[0] for item in self.provider.complete.call_args_list]
        return inspect_run(result.run_dir)

    def test_change_only_reaches_later_roles_and_reviewer_gets_the_same_contract(self):
        saved = self.simulate(analyst="after", change=CHANGE)
        self.assertEqual(saved.state.status, "succeeded", saved.state.error)
        self.assertEqual([r.role for r in self.requests], ["coder", "analyst", "reviewer", "fixer", "reviewer"])
        coder, analyst, *others = self.requests
        self.assertIsNone(coder.criteria)
        self.assertIsNone(analyst.code)
        self.assertEqual(coder.task, TASK)
        self.assertNotIn(CHANGE, coder.task.description)
        self.assertIn(CHANGE, analyst.task.description)
        self.assertEqual(analyst.task, saved.updated_task)
        self.assertTrue(all(r.task == saved.updated_task and r.criteria == saved.criteria for r in others))
        self.assertEqual([m.payload_ref for m in saved.messages if m.kind == "task"],
                         ["task.json"] + ["task_update.json"] * 4)
        summary = summarize(saved)
        self.assertEqual([row["target"] for row in summary["decisions"]], ["fixer", "done"])
        self.assertNotIn(CHANGE, json.dumps(summary, ensure_ascii=False))
        self.assertNotIn(CHANGE, (self.directory / "run.json").read_text("utf8"))

    def test_analyst_first_and_uploaded_source_first_reach_different_roles(self):
        saved = self.simulate()
        self.assertEqual(self.requests[1].criteria, saved.criteria)
        code = CodeArtifact(version=1, source=BAD_CODE, artifact_id="upload", explanation="User input")
        record = self.simulate(entry="upload", analyst="after", source=code)
        self.assertEqual(record.versions[0], code)
        self.assertEqual([r.role for r in self.requests], ["analyst", "reviewer", "fixer", "reviewer"])
        self.assertEqual(record.events[0].node, "upload")

    def test_policy_can_stop_a_real_rejection_without_spending_the_entire_budget(self):
        saved = self.simulate(rule="blocker", limit=2)
        self.assertEqual((saved.state.status, saved.state.repair_count), ("needs_attention", 0))
        self.assertEqual(saved.events[-1].decision.reason, "unmatched")
        saved = self.simulate("always_reject", rule="progress", limit=2)
        self.assertEqual(saved.state.repair_count, 1)
        self.assertEqual(saved.events[-1].decision.reason, "repeated")
        self.assertEqual(saved.state.status, "needs_attention")

    def test_human_decisions_never_bypass_review_or_the_limit(self):
        decide = Mock(side_effect=["repair", "manual"])
        record = self.simulate("always_reject", rule="ask", decide=decide, limit=2)
        self.assertEqual([args.args[0].artifact_version for args in decide.call_args_list], [1, 2])
        self.assertEqual([r.role for r in self.requests][-2:], ["fixer", "reviewer"])
        self.assertEqual(record.state.status, "needs_attention")
        self.assertEqual(record.events[-1].decision.reason, "declined")
        unused = Mock(side_effect=AssertionError)
        passed = self.simulate("direct_pass", rule="ask", decide=unused)
        unused.assert_not_called()
        self.assertEqual(passed.state.status, "succeeded")
        denied = self.simulate(limit=0, analyst="off")
        self.assertEqual(denied.events[-1].decision.reason, "budget")

    def test_invalid_inputs_are_rejected_before_jobs_or_remote_requests(self):
        agent = self.flow()
        for config, change in [(template(), CHANGE), (template(analyst="after"), " "),
                               (template(analyst="after"), "a" * 10000), (template(entry="upload"), None)]:
            with self.assertRaises(ValidationError):
                agent.run(TASK, WorkflowConfig.from_graph(config), change_request=change)
        self.provider.complete.assert_not_called()
        self.assertFalse(any(self.root.iterdir()))

    def test_recovery_reuses_only_verified_steps_in_graph_order(self):
        first = self.simulate("repair_failure", analyst="after", change=CHANGE,
                              rule="ask", decide=lambda *_: "repair")
        self.assertEqual(first.state.status, "failed")
        before = {p: p.read_bytes() for p in self.directory.rglob("*") if p.is_file()}
        ask = Mock(side_effect=AssertionError)
        result = self.flow(decide=ask).resume(self.directory)
        ask.assert_not_called()
        second = inspect_run(result.run_dir)
        self.assertEqual(second.state.status, "succeeded", second.state.error)
        self.assertEqual(first.updated_task, second.updated_task)
        self.assertEqual(second.metadata.reused_nodes, ("coder", "analyst", "review_0"))
        self.assertEqual([item.args[0].role for item in self.provider.complete.call_args_list], ["fixer", "reviewer"])
        self.assertEqual(before, {p: p.read_bytes() for p in self.directory.rglob("*") if p.is_file()})

    def test_recovery_when_a_late_analyst_fails_keeps_the_first_draft(self):
        underlying = MockProvider("repair_pass")
        provider = Mock()
        provider.complete.side_effect = lambda request: (
            "bad" if request.role == "analyst" else underlying.complete(request))
        config = WorkflowConfig.from_graph(template(analyst="after"))
        first = Workflow(provider, root=self.root).run(TASK, config, change_request=CHANGE)
        failed = inspect_run(first.run_dir)
        self.assertEqual(failed.state.current_node, "analyst")
        self.assertIsNone(failed.criteria)
        recovered = self.flow().resume(first.run_dir)
        second = inspect_run(recovered.run_dir)
        self.assertEqual(second.metadata.reused_nodes, ("coder",))
        self.assertEqual(second.versions[0], failed.versions[0])
        self.assertEqual(second.state.status, "succeeded")

    def test_misrouted_or_missing_decisions_and_altered_message_references_are_rejected(self):
        self.simulate(analyst="after", change=CHANGE)
        file = self.directory / "events.jsonl"
        events = [json.loads(row) for row in file.read_text("utf8").splitlines()]
        index = next(i for i, e in enumerate(events) if e["phase"] == "route")
        wrong = dict(events[index], decision={"target": "done", "reason": "passed"})
        for rows in (events[:index] + events[index+1:], events[:index] + [wrong] + events[index+1:],
                     events[:index] + events[index+1:] + [events[index]], events + [events[index]]):
            file.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf8")
            with self.assertRaises(ValidationError):
                inspect_run(self.directory)
        file.write_text("".join(json.dumps(row) + "\n" for row in events), "utf8")
        messages = self.directory / "messages.jsonl"
        rows = [json.loads(row) for row in messages.read_text("utf8").splitlines()]
        rows[0]["payload_ref"] = "task_update.json"
        messages.write_text("".join(json.dumps(row) + "\n" for row in rows), "utf8")
        (self.directory / "messages" / (rows[0]["message_id"] + ".json")).write_text(json.dumps(rows[0]), "utf8")
        with self.assertRaises(ValidationError):
            inspect_run(self.directory)


if __name__ == "__main__":
    unittest.main()
